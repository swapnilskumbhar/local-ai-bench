import json, os, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
os.environ["HARNESS_RUNS"] = os.environ.get("HARNESS_RUNS") or tempfile.mkdtemp(prefix="harness-test-")
import pytest
from harness import config


class FakeStudio:
    """Stands in for LM Studio: streams scripted replies, and remembers what it was sent.
    A reply is text, a list of (tool, arguments), or a number for an HTTP error."""
    def __init__(self, replies, tokens=100):
        me = self; self.seen = []; self.replies = list(replies)
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                me.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))); r = me.replies.pop(0)
                if isinstance(r, tuple): self.send_response(r[0]); self.end_headers(); self.wfile.write(r[1].encode()); return
                self.send_response(200); self.end_headers(); send = lambda d: self.wfile.write(b"data: " + json.dumps(d).encode() + b"\n\n")
                if isinstance(r, str): deltas, fin = [{"content": w + " "} for w in r.split()], "stop"
                else: deltas, fin = [{"reasoning_content": "hmm"}] + [{"tool_calls": [{"index": i, "id": f"c{i}", "function": {"name": n, "arguments": json.dumps(a)}}]} for i, (n, a) in enumerate(r)], "tool_calls"
                for d in deltas: send({"choices": [{"delta": d}]})
                send({"choices": [{"delta": {}, "finish_reason": fin}]}); send({"choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 30}}); self.wfile.write(b"data: [DONE]\n\n")
        self.srv = HTTPServer(("127.0.0.1", 0), H); self.port = self.srv.server_port; threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def studio(monkeypatch):
    def start(*replies, **k):
        s = FakeStudio(replies, **k); monkeypatch.setitem(config.PORTS, "lmstudio", s.port); return s
    return start


@pytest.fixture
def run_dir():
    from pathlib import Path
    d = Path(tempfile.mkdtemp(dir=os.path.realpath(os.environ["HARNESS_RUNS"]))); (d / "workspace").mkdir(); return d
