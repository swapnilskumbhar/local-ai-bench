"""Chatterbox as a local service. POST /tts {"text", "seed"?} -> WAV bytes. One job at a time."""
import gc, io, json, os, re, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
os.environ["HF_HUB_OFFLINE"] = "1"
# Speech is generated step by step with buffers that keep growing, and PyTorch hoards every old size.
# These caps (shares of GPU memory) make it reuse them instead of growing by tens of gigabytes.
os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.25"; os.environ["PYTORCH_MPS_LOW_WATERMARK_RATIO"] = "0.15"
import soundfile as sf, torch
from chatterbox.tts import ChatterboxTTS

model = ChatterboxTTS.from_local(str(Path(__file__).parent.parent / "models/chatterbox"), "mps")

# TTS_VOICE=/path/to/recording.wav speaks in that voice. Unset, it is the default voice the models use.
if os.environ.get("TTS_VOICE"): model.prepare_conditionals(os.environ["TTS_VOICE"])

def chunks(text, limit=280):
    cur = ""
    for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        if cur and len(cur) + len(s) > limit:
            yield cur; cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur: yield cur

def speak(text, seed, energy=0.5, cfg=0.5):   # 0.5 and 0.5 are Chatterbox's defaults
    torch.manual_seed(seed)
    gap = torch.zeros(1, int(model.sr * 0.25)); parts = []
    for c in chunks(text):
        with torch.inference_mode(): parts += [model.generate(c, exaggeration=energy, cfg_weight=cfg).cpu(), gap]
        gc.collect(); torch.mps.empty_cache()   # without this the service grows by gigabytes per clip
    b = io.BytesIO(); sf.write(b, torch.cat(parts[:-1], 1).squeeze(0).numpy(), model.sr, format="WAV", subtype="PCM_16")
    return b.getvalue()

speak("Warming up the speech model.", 0)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, ctype, b):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.reply(200, "application/json", json.dumps({"ok": True, "gpu_gb": round(torch.mps.driver_allocated_memory() / 2**30, 2)}).encode())
    def do_POST(self):
        r = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        text = r.get("text", "").strip()
        if not text or len(text) > 5000:
            return self.reply(400, "application/json", b'{"error": "text must be 1-5000 characters"}')
        self.close_connection = True
        try: self.reply(200, "audio/wav", speak(text, r.get("seed", 0), r.get("energy", 0.5), r.get("cfg", 0.5)))
        except Exception as e: self.reply(500, "application/json", json.dumps({"error": repr(e)}).encode())

srv = HTTPServer(("127.0.0.1", 8802), H)
while True:
    srv.handle_request()
    if torch.mps.driver_allocated_memory() > float(os.environ.get("TTS_RESTART_GB", 6)) * 2**30:   # memory still creeps up on long texts: start afresh
        srv.server_close(); sys.stdout.flush(); os.execv(sys.executable, [sys.executable, *sys.argv])
