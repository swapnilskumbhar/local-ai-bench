"""Run one local model on one task as an agent, log every step, then score it.
   python runner.py --task bugfix --model thinkingmachines/inkling-2-mini"""
import argparse, hashlib, importlib.util, json, os, re, shutil, statistics, subprocess, sys, threading, time, urllib.error, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "services"))
import sandbox

LMS, BLENDER, TTS, BROWSER = "http://127.0.0.1:1235", "http://127.0.0.1:8801", "http://127.0.0.1:8802", "http://127.0.0.1:8803"
MAX_OUT = 12000
TRIM_AT, KEEP = 44000, 8   # past this many prompt tokens, old tool output is cut, except for the latest calls
SYSTEM = """You are an autonomous agent working in a workspace folder. Use the tools to complete the task fully.
All paths are relative to the workspace. There is no network access and nobody can answer questions.
Check your own work before finishing. When the task is complete, reply with a short summary and no tool call; that ends the run."""

def tool(name, desc, **props):
    opt = props.pop("optional", [])
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object",
            "properties": props, "required": [p for p in props if p not in opt]}}}
S, I = {"type": "string"}, {"type": "integer"}
TOOLS = [
    tool("read_file", "Read a text file.", path=S),
    tool("write_file", "Create or overwrite a text file.", path=S, content=S),
    tool("edit_file", "Replace old_text, which must occur exactly once in the file, with new_text.", path=S, old_text=S, new_text=S),
    tool("run_command", "Run a bash command in the workspace (120 s limit). python3 is available.", command=S),
    tool("blender_run", "Run a Python script file from the workspace (give its path, not code) inside Blender 5.3 in background mode and return its output. The working directory is the workspace.",
         script_path=S, timeout_seconds=I, optional=["timeout_seconds"]),
    tool("text_to_speech", "Generate spoken audio from text and save it as a WAV file in the workspace.", text=S, output_path=S),
]

BROWSER_TOOL = tool("browser_run", "Open an HTML file from the workspace in a fresh 1280x720 browser page, optionally run JavaScript in it (the body of an async function; use return to get a value back), and return the result and console messages. There is no network.",
                    html_path=S, script=S, optional=["script"])

VIEW_TOOL = tool("view_page", "Open an HTML file from the workspace in a fresh 1280x720 browser page, optionally run JavaScript in it first (the body of an async function), then take a screenshot, which is shown to you as an image.",
                 html_path=S, script=S, optional=["script"])
# each maker's own recommended sampling settings
SAMPLING = {"qwen4-35b-a3b": {"temperature": 1.0, "top_p": .95, "top_k": 20}, "muse-glimmer-1.5": {"temperature": 1.0, "top_p": .95, "top_k": 64}, "inkling-2-mini": {"temperature": 1.0}}

def post(url, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)

class Tools:
    def __init__(self, run_dir): self.run_dir, self.ws, self.tts_hashes, self.tts_texts, self.images = run_dir, run_dir / "workspace", [], [], []
    def path(self, p):
        q = Path(os.path.realpath(self.ws / p))
        if not q.is_relative_to(self.ws): raise ValueError("path is outside the workspace")
        return q
    def read_file(self, path): return self.path(path).read_text()
    def write_file(self, path, content):
        p = self.path(path); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content); return f"wrote {len(content)} characters"
    def edit_file(self, path, old_text, new_text):
        p = self.path(path); s = p.read_text(); n = s.count(old_text)
        if n != 1: raise ValueError(f"old_text occurs {n} times, expected exactly 1")
        p.write_text(s.replace(old_text, new_text)); return "edited"
    @staticmethod
    def shell(r):
        note = " (timed out)" if r["timed_out"] else ""
        return r["exit_code"] == 0, f"exit code {r['exit_code']}{note}, {r['seconds']} s\n{r['output']}"
    def run_command(self, command): return self.shell(sandbox.run(["/bin/bash", "-c", command], str(self.run_dir), 120))
    def blender_run(self, script_path, timeout_seconds=180):
        return self.shell(json.load(post(BLENDER + "/run", {"run_dir": str(self.run_dir), "script": script_path, "timeout": timeout_seconds}, 660)))
    def text_to_speech(self, text, output_path):
        p = self.path(output_path)
        for i in range(60):   # the service may be restarting to free memory
            try: b = post(TTS + "/tts", {"text": text}, 600).read(); break
            except urllib.error.HTTPError: raise
            except (urllib.error.URLError, ConnectionError):
                if i == 59: raise
                time.sleep(1)
        p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b); self.tts_hashes.append(hashlib.sha256(b).hexdigest()); self.tts_texts.append(text)
        return f"saved {output_path}, {(len(b) - 44) / 48000:.2f} s of audio"
    def browser_run(self, html_path, script=""):
        r = json.load(post(BROWSER + "/run", {"run_dir": str(self.run_dir), "html_path": html_path, "script": script}, 120))
        return r["ok"], json.dumps(r, indent=1)
    def view_page(self, html_path, script=""):
        r = json.load(post(BROWSER + "/run", {"run_dir": str(self.run_dir), "html_path": html_path, "script": script, "shot": True}, 120)); img = r.pop("jpeg", None)
        if img: self.images.append(img); r["screenshot"] = "shown in the next message"
        return r["ok"], json.dumps(r, indent=1)
    def call(self, name, args):
        """Returns (ok, text, kind): kind separates malformed calls from tools that ran and failed."""
        if name not in {t["function"]["name"] for t in TOOLS}: return False, f"error: unknown tool {name}", "malformed"
        try: a = json.loads(args or "{}"); assert isinstance(a, dict)
        except Exception as e: return False, f"error: arguments are not valid JSON: {e}", "malformed"
        try: r = getattr(self, name)(**a)
        except TypeError as e: return False, f"error: {e}", "malformed"
        except urllib.error.HTTPError as e: return False, f"error: {e.read().decode()[:500]}", "failed"
        except Exception as e: return False, f"error: {type(e).__name__}: {e}", "failed"
        ok, text = r if isinstance(r, tuple) else (True, r)
        if len(text) > MAX_OUT: text = text[:MAX_OUT // 2] + f"\n... [{len(text) - MAX_OUT} characters cut] ...\n" + text[-MAX_OUT // 2:]
        return ok, text, "ok" if ok else "failed"

def stream_chat(model, messages, args, deadline):
    body = {"model": model, "messages": messages, "tools": TOOLS, "stream": True, "stream_options": {"include_usage": True},
            **args.sampling, "reasoning_effort": args.reasoning}
    t0 = time.time(); first = last = None; text = think = ""; calls = {}; usage = {}; finish = None
    with post(LMS + "/v1/chat/completions", body, 600) as resp:
        for line in resp:
            if not line.startswith(b"data: ") or line.strip() == b"data: [DONE]": continue
            d = json.loads(line[6:])
            if "error" in d: raise RuntimeError(str(d["error"]))
            usage = d.get("usage") or usage
            for c in d.get("choices", []):
                finish = c.get("finish_reason") or finish; x = c.get("delta", {})
                if x.get("content") or x.get("reasoning_content") or x.get("tool_calls"):
                    last = time.time(); first = first or last
                text += x.get("content") or ""; think += x.get("reasoning_content") or ""
                for tc in x.get("tool_calls") or []:
                    k = calls.setdefault(tc["index"], {"id": "", "name": "", "arguments": ""})
                    k["id"] = tc.get("id") or k["id"]; f = tc.get("function", {})
                    k["name"] += f.get("name") or ""; k["arguments"] += f.get("arguments") or ""
            if time.time() > deadline: finish = "deadline"; break
    out = usage.get("completion_tokens", 0); span = (last - first) if first else 0
    m = {"ttft_s": round(first - t0, 3) if first else None, "total_s": round(time.time() - t0, 3), "prompt_tokens": usage.get("prompt_tokens"),
         "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"), "output_tokens": out,
         "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
         "decode_tps": round((out - 1) / span, 2) if out > 20 and span > 0 else None, "finish": finish}
    return text, think, [calls[i] for i in sorted(calls)], m

class MemSampler(threading.Thread):
    """Peak memory in use across the whole Mac, not just the model."""
    def __init__(self): super().__init__(daemon=True); self.peak = 0; self.swap = 0; self.stop = threading.Event()
    def run(self):
        while not self.stop.wait(2):
            v = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
            g = lambda k: int(re.search(k + r":\s+(\d+)", v).group(1)) * 16384 / 2**30
            self.peak = max(self.peak, g("Anonymous pages") + g("Pages wired down") + g("Pages occupied by compressor"))
            self.swap = max(self.swap, float(re.search(r"used = ([\d.]+)M", subprocess.run(["sysctl", "vm.swapusage"], capture_output=True, text=True).stdout).group(1)) / 1024)

def trim(messages):
    """Shorten old tool output so a long run does not fill the context. Same rule for every model."""
    old = [m for m in messages if m["role"] == "tool"][:-KEEP]; n = 0
    for m in [m for m in messages if isinstance(m["content"], list)][:-2]: m["content"] = "[older screenshot removed to save space]"; n += 1
    for m in old:
        if len(m["content"]) > 400: m["content"] = m["content"][:200] + "\n[older output removed to save space; run the tool again if needed]"; n += 1
    return n

def swap_gb(): return float(re.search(r"used = ([\d.]+)M", subprocess.run(["sysctl", "vm.swapusage"], capture_output=True, text=True).stdout).group(1)) / 1024

def speed(turns):
    """Tokens per second over replies of 200+ tokens. Short replies arrive in a burst and give false speeds."""
    big = [t for t in turns if t["decode_tps"] and t["output_tokens"] >= 200]
    secs = sum((t["output_tokens"] - 1) / t["decode_tps"] for t in big)
    return round(sum(t["output_tokens"] - 1 for t in big) / secs, 1) if secs else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True); ap.add_argument("--model", required=True); ap.add_argument("--reasoning", default="high")
    ap.add_argument("--temperature", type=float);
    args = ap.parse_args()
    free = int(re.search(r"free percentage: (\d+)%", subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout).group(1))
    if free < 10: sys.exit(f"Not starting: only {free}% of memory is free, results would not be valid.")
    task = ROOT / "tasks" / args.task; limits = json.loads((task / "task.json").read_text()); args.minutes, args.max_turns = limits["minutes"], limits["max_turns"]
    args.sampling = {**SAMPLING.get(args.model.split("/")[-1], {}), **({"temperature": args.temperature} if args.temperature is not None else {})}
    if limits.get("browser"): TOOLS.extend([BROWSER_TOOL, VIEW_TOOL])
    TOOLS[:] = [t for t in TOOLS if (t["function"]["name"] != "blender_run" or limits.get("blender")) and (t["function"]["name"] != "text_to_speech" or limits.get("tts"))]
    run_dir = ROOT / "runs" / f"{time.strftime('%m%d-%H%M%S')}-{args.model.split('/')[-1]}-{args.task}"
    run_dir.mkdir(parents=True); ws = run_dir / "workspace"
    if (task / "workspace").exists(): shutil.copytree(task / "workspace", ws)
    else: ws.mkdir()
    shutil.copy(task / "prompt.md", run_dir / "prompt.md")
    info = [m for m in json.load(urllib.request.urlopen(LMS + "/api/v1/models"))["models"] if m["key"] == args.model][0]
    tools = Tools(run_dir); mem = MemSampler(); mem.start()
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": (task / "prompt.md").read_text()}]
    log = open(run_dir / "transcript.jsonl", "w")
    def write(kind, **k): log.write(json.dumps({"t": round(time.time() - t0, 2), "kind": kind, **k}) + "\n"); log.flush()
    t0 = time.time(); deadline = t0 + args.minutes * 60; turns, used, status, seen, trims, swap0 = [], [], "turn_limit", {}, 0, swap_gb()
    for n in range(args.max_turns):
        try: text, think, calls, m = stream_chat(args.model, messages, args, deadline)
        except Exception as e:
            body = e.read().decode()[:1000] if hasattr(e, "read") else ""
            status = "context_full" if "context_length" in f"{e!r}{body}" else "api_error"; write("error", error=f"{e!r} {body}"); break
        turns.append(m); write("model", text=text, reasoning=think, calls=calls, metrics=m)
        print(f"[{time.time()-t0:6.0f}s] turn {n+1}: ttft {m['ttft_s']}s, {m['output_tokens']} tok @ {m['decode_tps']}/s -> {[c['name'] for c in calls] or m['finish']}", flush=True)
        if m["finish"] == "deadline": status = "time_limit"; break
        if m["finish"] == "length": status = "context_full" if (m["prompt_tokens"] or 0) + m["output_tokens"] > 65000 else "output_truncated"; break
        if not calls: status = "finished" if text.strip() else "empty_reply"; break
        messages.append({"role": "assistant", "content": text, "reasoning_content": think, "tool_calls": [{"id": c["id"], "type": "function",
                         "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]})
        for c in calls:
            t = time.time(); ok, res, kind = tools.call(c["name"], c["arguments"]); dt = round(time.time() - t, 2)
            key = c["name"] + c["arguments"]; seen[key] = seen.get(key, 0) + 1
            used.append({"name": c["name"], "kind": kind, "seconds": dt}); write("tool", name=c["name"], result=kind, seconds=dt, output=res)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": res})
        if tools.images:   # pictures can only travel in a user message
            messages.append({"role": "user", "content": [{"type": "text", "text": "Screenshot" + ("s, in the order you asked for them:" if len(tools.images) > 1 else ":")}] + [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + i}} for i in tools.images]}); tools.images = []
        if (m["prompt_tokens"] or 0) > TRIM_AT:
            k = trim(messages); trims += k > 0; write("trim", error=f"shortened {k} old tool outputs")
        if time.time() > deadline: status = "time_limit"; break
    wall = time.time() - t0; mem.stop.set()
    (run_dir / "ctx.json").write_text(json.dumps({"tts_hashes": tools.tts_hashes, "tts_texts": tools.tts_texts}))
    spec = importlib.util.spec_from_file_location("score", task / "score.py"); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    checks = mod.score(run_dir, {"tts_hashes": tools.tts_hashes, "tts_texts": tools.tts_texts}); passed = all(checks.values())
    half = len(turns) // 2
    med = lambda x: round(statistics.median(x), 2) if x else None
    result = {"model": args.model, "task": args.task, "status": status, "passed": passed, "score": round(sum(checks.values()) / len(checks), 3),
        "clean_finish": status == "finished", "false_done": status == "finished" and not passed, "wall_s": round(wall, 1), "model_s": round(sum(t["total_s"] for t in turns), 1),
        "tool_s": round(sum(u["seconds"] for u in used), 1), "turns": len(turns),
        "ttft_first_s": turns[0]["ttft_s"] if turns else None, "ttft_median_s": med([t["ttft_s"] for t in turns if t["ttft_s"]]),
        "decode_tps": speed(turns), "decode_tps_first_half": speed(turns[:half]), "decode_tps_second_half": speed(turns[half:]),
        "output_tokens": sum(t["output_tokens"] for t in turns), "max_prompt_tokens": max([t["prompt_tokens"] or 0 for t in turns], default=0),
        "tool_calls": len(used), "tool_failed": sum(u["kind"] == "failed" for u in used), "tool_malformed": sum(u["kind"] == "malformed" for u in used),
        "repeated_calls": sum(v - 1 for v in seen.values()), "peak_system_memory_gb": round(mem.peak, 1), "peak_swap_gb": round(mem.swap, 1), "memory_ok": mem.swap - swap0 < 4, "context_trims": trims,
        "settings": {**vars(args), "quantization": info["quantization"], "loaded": info["loaded_instances"]}, "checks": checks, "per_turn": turns}
    (run_dir / "result.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items() if k not in ("per_turn", "settings")}, indent=1)); print(run_dir.name)

if __name__ == "__main__": main()
