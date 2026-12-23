"""harness models | tasks | run | status | report"""
import argparse, json, signal, time

from . import llm, play, report, suite, tools
from .config import CFG, RUNS, all_tasks, load_task


def pick(infos, wanted):
    if wanted == "all": return infos
    out = []
    for w in wanted.split(","):
        hit = [m for m in infos if w.strip().lower() in (m["key"].lower(), m["display_name"].lower())] or [m for m in infos if w.strip().lower() in m["key"].lower()]
        if len(hit) != 1: raise SystemExit(f"'{w}' matches {len(hit)} models. See: harness models")
        out += [h for h in hit if h not in out]
    return out


def main():
    ap = argparse.ArgumentParser(prog="harness", description="Runs local models as agents on the same tasks and compares them."); sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("models", help="the models in LM Studio, and whether they can be tested here"); sub.add_parser("tasks", help="the tasks")
    r = sub.add_parser("run", help="test models, carrying on with anything unfinished")
    r.add_argument("--models", default="all", help="all, or names separated by commas"); r.add_argument("--tasks", default="all"); r.add_argument("--repeats", type=int, default=CFG["repeats"])
    r.add_argument("--live", action="store_true", help="show the model's words as they stream in"); r.add_argument("--plan", action="store_true", help="only show what would run")
    r.add_argument("--retry-failed", action="store_true", help="try runs again that broke for technical reasons"); r.add_argument("--unload-others", action="store_true", help="unload models you have open in LM Studio")
    sub.add_parser("status", help="how far the queue is"); sub.add_parser("report", help="write the leaderboard")
    p = sub.add_parser("plays", help="every flight and playtest of a game run"); p.add_argument("run", help="the run's folder name in runs/, or part of it")
    f = sub.add_parser("film", help="make smooth videos of recorded flights"); f.add_argument("run"); f.add_argument("flights", nargs="+", help="flight numbers from: harness plays, or all")
    a = ap.parse_args()
    if a.cmd == "models":
        for m in suite.models():
            can = [k for k, v in llm.abilities(m).items() if v]; print(f"{m['key']:42} {m['size_bytes'] / 1e9:5.1f} GB  {', '.join(can):22} {suite.why_not(m) or 'ready'}")
    elif a.cmd == "tasks":
        for t in map(load_task, all_tasks()): print(f"{t['name']:14} {t['title']:42} up to {t['minutes']} min, tools: {', '.join(tools.names_for(t, {'image': True, 'audio': True}))}")
    elif a.cmd == "run":
        infos = pick(suite.models(), a.models); names = all_tasks() if a.tasks == "all" else [t.strip() for t in a.tasks.split(",")]; conn = suite.db()
        if a.plan: conn.execute("begin")
        todo = suite.plan(conn, infos, names, a.repeats, a.retry_failed)
        print(f"{len(todo)} runs to do, at most {sum(load_task(r['task'])['minutes'] for r in todo) / 60:.1f} hours" if todo else "Nothing left to run.")
        if a.plan: conn.execute("rollback"); return
        def stop(*_): raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop)
        if todo: suite.execute(conn, infos, todo, a.unload_others, a.live); print("\nLeaderboard:", report.write(conn))
    elif a.cmd in ("plays", "film"):
        hit = [d for d in sorted(RUNS.iterdir()) if a.run in d.name and (d / "play").is_dir()]
        if len(hit) != 1: raise SystemExit(f"'{a.run}' matches {len(hit)} game runs: {', '.join(d.name for d in hit)}")
        if a.cmd == "plays": print(play.overview(hit[0])); return
        have = sorted(x.stem for x in (hit[0] / "play/flights").glob("*.json")); want = have if a.flights == ["all"] else [x for n in a.flights for x in have if x.startswith(f"{int(n):03d}-")]
        for x in want: t = time.time(); r = play.start({"kind": "film", "run_dir": str(hit[0]), "file": x, "spec": None}); print(r["text"], f"({time.time() - t:.0f} s)" if r["ok"] else "")
    elif a.cmd == "status": report.status(suite.db())
    elif a.cmd == "report": conn = suite.db(); print(report.text(conn)); print("\nPage:", report.write(conn))
