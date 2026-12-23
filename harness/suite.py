"""The queue: every model x task x repeat is one row in SQLite. Asking for the same work twice only runs what is missing."""
import contextlib, fcntl, importlib.util, json, os, re, shutil, signal, sqlite3, statistics, subprocess, sys, threading, time, urllib.request
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from . import graph, llm, tools
from .config import CFG, LMS, PORTS, ROOT, RUNS, context, load_task, url, version

SCHEMA = """create table if not exists runs(id integer primary key, model text, task text, rep integer, version text,
 status text default 'queued', attempts integer default 0, run_dir text, note text, result text, unique(model, task, rep, version))"""


SCORE_LIMIT = 600   # seconds


def db():
    RUNS.mkdir(parents=True, exist_ok=True); c = sqlite3.connect(RUNS / "results.sqlite", isolation_level=None, timeout=30)
    c.row_factory = sqlite3.Row; c.execute("pragma journal_mode=wal"); c.execute(SCHEMA); return c


def sh(*a, timeout=60): return subprocess.run(a, capture_output=True, text=True, timeout=timeout)
def alive(service):
    try: urllib.request.urlopen(url(service), timeout=3); return True
    except urllib.error.HTTPError: return True
    except OSError: return False
def total_ram(): return int(sh("sysctl", "-n", "hw.memsize").stdout)


# ---------- LM Studio ----------
def start_server():
    if not alive("lmstudio"): sh(LMS, "server", "start", "--port", str(PORTS["lmstudio"]))
    for _ in range(30):
        if alive("lmstudio"): return
        time.sleep(1)
    raise SystemExit("LM Studio's server did not start. Open LM Studio once, then try again.")


def models():
    start_server(); return [m for m in json.load(urllib.request.urlopen(url("lmstudio") + "/api/v1/models", timeout=30))["models"] if m["type"] == "llm"]


def why_not(info, task=None):
    """The reason this model cannot do this task on this Mac, or None."""
    share = info["size_bytes"] / total_ram(); can = llm.abilities(info)
    if share > CFG["max_model_share"]: return f"too big: {share:.0%} of this Mac's memory"
    if info.get("max_context_length", 1e9) < context(task): return f"its context is only {info['max_context_length']} tokens"
    if not can["tools"]: return "not trained to use tools"
    for need in sorted({llm.media_kind(a) for a in (task or {}).get("attach", [])}):
        if not can[need]: return f"cannot take in {need}"


def load(key, tokens=None):
    sh(LMS, "unload", "--all"); time.sleep(3)
    r = sh(LMS, "load", key, "-c", str(tokens or CFG["context"]), "--parallel", "1", "-y", timeout=900)
    if r.returncode: raise RuntimeError("could not load: " + " ".join((r.stdout + r.stderr).split())[-400:])
    llm.chat(key, [{"role": "user", "content": "Say hi"}], [], {"max_tokens": 50}, 300)   # the first reply is slower, so it is not measured


def engines(): return [l.split()[0] for l in sh(LMS, "runtime", "ls").stdout.splitlines() if "@" in l]


# ---------- helpers that run beside a task ----------
@contextlib.contextmanager
def service(name, argv, env=None):
    if alive(name): raise RuntimeError(f"port {PORTS[name]} is already in use, so the {name} service cannot start")
    out = open(RUNS / f"{name}.log", "a"); p = subprocess.Popen(argv, cwd=ROOT, env={**os.environ, "HARNESS_RUNS": str(RUNS), **(env or {})}, stdout=out, stderr=out)
    try:
        for _ in range(180):
            if alive(name): break
            if p.poll() is not None: raise RuntimeError(f"the {name} service stopped, see {name}.log")
            time.sleep(1)
        else: raise RuntimeError(f"the {name} service did not start in time")
        yield
    finally: p.terminate(); p.wait(20); out.close()


@contextlib.contextmanager
def services(task):
    with contextlib.ExitStack() as s:
        if task.get("browser"): s.enter_context(service("browser", [sys.executable, "-m", "harness.browser", "serve", str(PORTS["browser"])]))
        if task.get("tts"):
            t = CFG["tts"]   # not resolved: following the link would leave the speech environment
            s.enter_context(service("tts", [str(ROOT / t["python"]), str(ROOT / "harness/tts_server.py")], {"TTS_MODEL": str(ROOT / t["model"]), "TTS_PORT": str(PORTS["tts"])}))
        yield


def swap_gb(): return float(re.search(r"used = ([\d.]+)M", sh("sysctl", "vm.swapusage").stdout)[1]) / 1024


class Memory(threading.Thread):
    """Peak memory in use across the whole Mac, not just the model."""
    def __init__(self): super().__init__(daemon=True); self.peak = 0; self.swap0 = self.swap = swap_gb(); self.done = threading.Event()
    def run(self):
        while not self.done.wait(2):
            v = sh("vm_stat").stdout; page = int(re.search(r"page size of (\d+)", v)[1]); g = lambda k: int(re.search(k + r":\s+(\d+)", v)[1]) * page / 2**30
            self.peak = max(self.peak, g("Anonymous pages") + g("Pages wired down") + g("Pages occupied by compressor")); self.swap = max(self.swap, swap_gb())


# ---------- one run ----------
def score(task, run_dir, speech):
    ctx = {"tts_hashes": [s["hash"] for s in speech], "tts_texts": [s["text"] for s in speech]}; (run_dir / "ctx.json").write_text(json.dumps(ctx))
    own = task["folder"] / "score.py"
    if own.exists():
        spec = importlib.util.spec_from_file_location("score", own); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod.score(run_dir, ctx)
    p = subprocess.Popen([sys.executable, "-m", "harness.browser", "record", task["name"], str(run_dir)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try: out, err = p.communicate(timeout=SCORE_LIMIT)
    except subprocess.TimeoutExpired: os.killpg(p.pid, signal.SIGKILL); p.communicate(); return {"page_responds": False}   # a page that hangs is the model's fault
    line = [l for l in out.splitlines() if l.startswith("RESULT")]
    if not line: raise RuntimeError("scoring failed: " + err[-1500:])
    return json.loads(line[-1][6:])


def speed(turns):
    """Tokens per second over replies of 200+ tokens. Short replies arrive in a burst and give false speeds."""
    big = [t for t in turns if t["decode_tps"] and t["output_tokens"] >= 200]; secs = sum((t["output_tokens"] - 1) / t["decode_tps"] for t in big)
    return round(sum(t["output_tokens"] - 1 for t in big) / secs, 1) if secs else None


def summary(s, checks, mem, resumed, extra):
    turns, used = s["turns"], s["used"]; good = all(checks.values()); firsts = [t["ttft_s"] for t in turns if t["ttft_s"]]
    calls = [(u["name"], u["arguments"]) for u in used]
    return {"works": good, "score": round(sum(checks.values()) / len(checks), 3), "ended": s["status"], "claimed_done_but_broken": s["status"] == "finished" and not good,
            "seconds": round(s["active_s"], 1), "turns": len(turns), "tokens_per_s": speed(turns), "first_token_s": round(statistics.median(firsts), 2) if firsts else None,
            "output_tokens": sum(t["output_tokens"] for t in turns), "biggest_prompt": max([t["prompt_tokens"] for t in turns], default=0), "tool_calls": len(used),
            "tool_failed": sum(u["kind"] == "failed" for u in used), "tool_malformed": sum(u["kind"] == "malformed" for u in used), "repeated_calls": len(calls) - len(set(calls)),
            "context_trims": s["trims"], "peak_memory_gb": round(mem.peak, 1), "swap_grew_gb": round(mem.swap - mem.swap0, 1), "resumed": resumed, "checks": checks, "per_turn": turns, **extra}


def one(row, info, saver, conn, say, on_delta):
    task = load_task(row["task"]); can = llm.abilities(info); names = tools.names_for(task, can); settings = llm.settings_for(info)
    run_dir = RUNS / (row["run_dir"] or f"{time.strftime('%Y%m%d-%H%M%S')}-{info['key'].split('/')[-1]}-{task['name']}-{row['rep']}"); thread = f"run-{row['id']}"
    if not row["run_dir"]:
        saver.delete_thread(thread); run_dir.mkdir()
        shutil.copytree(task["folder"] / "workspace", run_dir / "workspace") if (task["folder"] / "workspace").exists() else (run_dir / "workspace").mkdir()
        (run_dir / "prompt.md").write_text(task["prompt"])
        for a in task.get("attach", []): (run_dir / "attachments").mkdir(exist_ok=True); shutil.copy(task["folder"] / a, run_dir / "attachments" / Path(a).name)
    conn.execute("update runs set status='running', run_dir=?, attempts=attempts+1, note=null where id=?", (run_dir.name, row["id"]))
    mem = Memory(); mem.start()
    try:
        with services(task):
            g = graph.build(info["key"], settings, names, run_dir, task, saver, can, say)
            final, resumed = graph.run(g, saver, thread, task["prompt"], [run_dir / "attachments" / Path(a).name for a in task.get("attach", [])], on_delta)
    finally: mem.done.set()
    if final["status"] == "api_error": raise llm.BadRequest("LM Studio refused a request, see transcript.jsonl")
    checks = score(task, run_dir, final["speech"])
    res = summary(final, checks, mem, resumed, {"model": info["key"], "name": info["display_name"], "task": task["name"], "rep": row["rep"], "tools": names, "settings": settings,
                  "quantization": info.get("quantization"), "size_bytes": info["size_bytes"], "context": context(task), "engines": engines()})
    (run_dir / "result.json").write_text(json.dumps(res, indent=1))
    conn.execute("update runs set status='done', result=? where id=?", (json.dumps({k: v for k, v in res.items() if k != "per_turn"}), row["id"]))
    saver.delete_thread(thread)   # the transcript has everything, the checkpoints are only needed while running
    return res


# ---------- the queue ----------
def plan(conn, infos, task_names, reps, retry=False):
    todo = []
    for m in infos:
        for t in task_names:
            v = version(t); task = load_task(t)
            if why := why_not(m, task): print(f"Skipping {m['display_name']} on {t}: {why}"); continue
            for r in range(1, reps + 1):
                conn.execute("insert or ignore into runs(model, task, rep, version) values(?,?,?,?)", (m["key"], t, r, v))
                if retry: conn.execute("update runs set status='queued', run_dir=null, attempts=0 where status='failed' and model=? and task=? and rep=? and version=?", (m["key"], t, r, v))
                row = conn.execute("select * from runs where model=? and task=? and rep=? and version=?", (m["key"], t, r, v)).fetchone()
                if row["status"] in ("queued", "running"): todo.append(row)
    return todo


def execute(conn, infos, todo, unload_others=False, live=False):
    lock = open(RUNS / "lock", "w")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: raise SystemExit("Another harness run is already going. Only one can run at a time, or the timings would be wrong.")
    mine = {r["model"] for r in todo}; loaded = [m["display_name"] for m in models() if m["loaded_instances"]]
    if loaded and not unload_others: raise SystemExit(f"{', '.join(loaded)} is loaded in LM Studio. Unload it first, or add --unload-others.")
    awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())]); say = lambda s: print(s, flush=True); n = 0
    def on_delta(d):
        if live: print(f"\033[2m{d['text']}\033[0m" if d["kind"] != "text" else d["text"], end="", flush=True)
    try:
        with SqliteSaver.from_conn_string(str(RUNS / "checkpoints.sqlite")) as saver:
            for info in [m for m in infos if m["key"] in mine]:
                rows = sorted((r for r in todo if r["model"] == info["key"]), key=lambda r: context(load_task(r["task"]))); say(f"\n== {info['display_name']}: {len(rows)} runs, loading"); size = context(load_task(rows[0]["task"]))
                try: load(info["key"], size)
                except Exception as e:
                    say(f"   {e}")
                    for r in rows: conn.execute("update runs set status='failed', note=? where id=?", (str(e)[:500], r["id"]))
                    continue
                for row in rows:
                    n += 1; need = context(load_task(row["task"]))
                    say(f"\n[{n}/{len(todo)}] {info['display_name']}, {row['task']}, run {row['rep']} ({time.strftime('%H:%M')})")
                    for attempt in (1, 2):
                        try:
                            if need != size: load(info["key"], need); size = need
                            r = one(conn.execute("select * from runs where id=?", (row["id"],)).fetchone(), info, saver, conn, say, on_delta)
                            say(f"   {'works' if r['works'] else 'has problems: ' + ', '.join(k for k, v in r['checks'].items() if not v)} | {r['seconds'] / 60:.1f} min | {r['ended']}"); break
                        except Exception as e:   # trouble with the tooling, not with the model's work
                            say(f"   stopped: {type(e).__name__}: {str(e)[:300]}")
                            if attempt == 2 or isinstance(e, llm.BadRequest): conn.execute("update runs set status='failed', note=? where id=?", (f"{type(e).__name__}: {e}"[:500], row["id"])); break
                            say("   reloading the model and carrying on from the last step")
                            with contextlib.suppress(Exception): load(info["key"], need); size = need
                    if n < len(todo): time.sleep(CFG["cooldown_seconds"])
    except KeyboardInterrupt: say("\nStopped. Run the same command again to carry on from here.")
    finally: sh(LMS, "unload", "--all"); awake.terminate()
