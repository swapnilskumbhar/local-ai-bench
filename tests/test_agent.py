import json, os, signal, subprocess, sys, time
import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from harness import graph, llm, tools
from harness.config import CFG, ROOT

FILES = ["read_file", "write_file", "edit_file", "run_command", "open_media"]
LIMITS = {"minutes": 5, "max_turns": 20}

def go(run_dir, attachments=(), can=None, limits=LIMITS, seen=None):
    with SqliteSaver.from_conn_string(str(run_dir / "c.sqlite")) as saver:
        return graph.run(graph.build("m", {}, FILES, run_dir, limits, saver, can), saver, "t", "do it", attachments, (seen if seen is not None else []).append)

def test_uses_tools_streams_and_finishes(studio, run_dir):
    s = studio([("write_file", {"path": "a.txt", "content": "hi"}), ("read_file", {"path": "a.txt"})], "all done"); seen = []
    out, resumed = go(run_dir, seen=seen)
    assert out["status"] == "finished" and not resumed and (run_dir / "workspace/a.txt").read_text() == "hi"
    assert [m["content"] for m in s.seen[1]["messages"] if m["role"] == "tool"] == ["wrote 2 characters", "hi"]
    assert {d["kind"] for d in seen} == {"text", "reasoning", "tool"} and "".join(d["text"] for d in seen if d["kind"] == "text") == "all done "

def test_image_and_audio_reach_the_model(studio, run_dir):
    (run_dir / "in.png").write_bytes(b"png"); (run_dir / "workspace/v.wav").write_bytes(b"wav")
    s = studio([("open_media", {"path": "v.wav"})], "done"); go(run_dir, [run_dir / "in.png"], {"image": True, "audio": True})
    first = s.seen[0]["messages"][1]["content"]; last = s.seen[1]["messages"][-1]["content"]
    assert first[0]["text"] == "do it" and first[1]["image_url"]["url"].startswith("data:image/png;base64,") and last[1] == {"type": "input_audio", "input_audio": {"data": "d2F2", "format": "wav"}}

def test_media_a_model_cannot_take_is_refused(studio, run_dir):
    (run_dir / "workspace/v.wav").write_bytes(b"wav"); studio([("open_media", {"path": "v.wav"})], "done")
    assert go(run_dir, can={"image": True})[0]["used"][0]["kind"] == "failed"

def test_server_hiccup_is_retried(studio, run_dir, monkeypatch):
    s = studio((500, "crashed"), "fine"); assert go(run_dir)[0]["status"] == "finished" and len(s.seen) == 2

def test_full_context_and_refused_requests_end_the_run(studio, run_dir):
    studio((400, "context length exceeded")); assert go(run_dir)[0]["status"] == "context_full"

def test_turn_limit(studio, run_dir):
    studio(*[[("run_command", {"command": "true"})]] * 5); assert go(run_dir, limits={"minutes": 5, "max_turns": 3})[0]["status"] == "turn_limit"

def test_old_output_is_shortened_but_not_the_task():
    msgs = graph.first_state("x" * 900, ["a.png"])["messages"] + [{"role": "tool", "content": "y" * 900} for _ in range(5)]
    out, n = graph.shorten(msgs, 2); assert n == 3 and out[1] == msgs[1] and out[-1] == msgs[-1] and len(out[2]["content"]) < 300

def test_long_run_is_trimmed(studio, run_dir):
    s = studio(*[[("run_command", {"command": "seq 300"})]] * 12, "done", tokens=int(CFG["context"] * .9)); out, _ = go(run_dir)
    assert out["trims"] > 0 and sum("older output" in m["content"] for m in s.seen[-1]["messages"] if m["role"] == "tool") == 4

def test_bad_calls_and_escapes(run_dir):
    b = tools.Toolbox(run_dir, FILES); c = lambda n, **a: b.call(n, json.dumps(a))
    assert b.call("read_file", "{oops")[0] == c("read_file")[0] == c("read_file", path="a", more=1)[0] == c("view_page", html_path="x")[0] == "malformed"
    assert c("read_file", path="../c.sqlite")[0] == c("write_file", path="/tmp/x", content="")[0] == "failed"

def test_sandbox(run_dir):
    b = tools.Toolbox(run_dir, FILES); c = lambda s: b.call("run_command", json.dumps({"command": s}))
    assert c("python3 -c 'print(6*7)' > ok && cat ok")[1].endswith("42\n")
    assert c("curl -sm 5 http://127.0.0.1:1235/v1/models")[0] == c(f"touch '{ROOT}/escaped'")[0] == c(f"cat '{ROOT}/config.toml'")[0] == c("ls ~/../../.. && cat /Users/*/.zshrc")[0] == "failed"

def test_picks_the_closest_reasoning_level():
    f = lambda o: llm.settings_for({"key": "x", "capabilities": {"reasoning": {"allowed_options": o}}}).get("reasoning_effort")
    assert [f(["low", "high"]), f(["low", "medium"]), f(["off", "on"]), f([])] == ["high", "medium", "on", None]

def test_killed_run_carries_on(studio, run_dir):
    """The process is killed during the second of three tools. The first must not run again, and nothing may be lost."""
    s = studio([("run_command", {"command": "echo 1 >> log"}), ("run_command", {"command": "echo 2 >> log; sleep 3"}), ("run_command", {"command": "echo 3 >> log"})], "done")
    code = f"import sys; sys.path.insert(0, {str(ROOT / 'tests')!r})\nfrom pathlib import Path\nfrom harness import config; config.PORTS['lmstudio'] = {s.port}\nfrom test_agent import go; go(Path({str(run_dir)!r}))"
    p = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT); log = run_dir / "workspace/log"
    for _ in range(200):
        if log.exists() and "2" in log.read_text(): break
        time.sleep(.1)
    os.kill(p.pid, signal.SIGKILL); p.wait(); out, resumed = go(run_dir)
    assert resumed and out["status"] == "finished" and len(s.seen) == 2 and log.read_text().split() == ["1", "2", "2", "3"] and len(out["used"]) == 3
    again, _ = go(run_dir); assert again["status"] == "finished" and len(s.seen) == 2   # a finished run is not started over

def test_long_builds_forget_old_code_but_keep_the_calls():
    call = lambda i: {"role": "assistant", "content": "", "reasoning_content": "r" * 50, "tool_calls": [{"id": str(i), "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": f"{i}.js", "content": "x" * 5000})}}]}
    msgs = [call(i) for i in range(5)]; out, n = graph.forget_code(msgs, 2); a = json.loads(out[0]["tool_calls"][0]["function"]["arguments"])
    assert n == 6 and a["path"] == "0.js" and len(a["content"]) < 300 and out[0]["reasoning_content"] == "" and out[3:] == msgs[3:] and len(msgs[0]["tool_calls"][0]["function"]["arguments"]) > 5000

def test_endless_reply_is_cut_and_the_build_goes_on(studio, run_dir, monkeypatch):
    real = llm.chat; n = iter(range(9))
    def chat(*a, **k): out = real(*a, **k); return (*out[:3], {**out[3], "finish": "length", "output_tokens": graph.LONGEST_REPLY}) if next(n) == 0 else out
    monkeypatch.setattr(llm, "chat", chat); s = studio("round and round", [("run_command", {"command": "true"})], "done"); monkeypatch.setattr(graph.play, "unfinished", lambda *a: None)
    with SqliteSaver.from_conn_string(str(run_dir / "c.sqlite")) as saver: out, _ = graph.run(graph.build("m", {}, FILES, run_dir, {**LIMITS, "play": {"x": 1}}, saver), saver, "t", "go")
    assert out["status"] == "finished" and s.seen[0]["max_tokens"] == graph.LONGEST_REPLY and "ran very long" in s.seen[1]["messages"][-1]["content"] and "round and round" not in json.dumps(s.seen[1]["messages"])
