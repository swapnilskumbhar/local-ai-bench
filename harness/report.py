"""The leaderboard, as text and as a page. Only results from the current version of each task are compared."""
import html, json, statistics
from .config import RUNS, all_tasks, load_task, version


def rows(conn):
    """One entry per model: which tasks were tried, how often the result fully worked, and how long it took."""
    now = {t: version(t) for t in all_tasks()}; by = {}
    for r in conn.execute("select * from runs where status='done' order by id"):
        if now.get(r["task"]) == r["version"]: by.setdefault(r["model"], {}).setdefault(r["task"], []).append({**json.loads(r["result"]), "run_dir": r["run_dir"]})
    out = []
    for key, tasks in by.items():
        every = [x for v in tasks.values() for x in v]; med = lambda k: statistics.median([x[k] for x in every if x[k] is not None] or [0])
        broke = conn.execute("select count(*) from runs where status='failed' and model=?", (key,)).fetchone()[0]
        out.append({"key": key, "name": every[0]["name"], "tasks": tasks, "worked": statistics.mean(sum(x["works"] for x in v) / len(v) for v in tasks.values()),
                    "minutes": sum(statistics.median(x["seconds"] for x in v) for v in tasks.values()) / 60, "tps": med("tokens_per_s"), "first": med("first_token_s"), "memory": max(x["peak_memory_gb"] for x in every), "broke": broke})
    return sorted(out, key=lambda m: (-len(m["tasks"]), -m["worked"], m["minutes"])), list(now)


def cell(v):
    if not v: return "not run", ""
    t = [x["seconds"] / 60 for x in v]; span = f"{min(t):.0f} to {max(t):.0f} min" if round(min(t)) != round(max(t)) else f"{t[0]:.0f} min"
    return f"{sum(x['works'] for x in v)} of {len(v)}", span


def text(conn):
    ms, tasks = rows(conn)
    if not ms: return "No finished runs yet."
    line = lambda c: "  ".join(str(x).ljust(w) for x, w in zip(c, [22, *[13] * len(tasks), 9, 8]))
    return "\n".join([line(["Fully working runs", *tasks, "minutes", "tokens/s"])] + [line([m["name"][:22], *[cell(m["tasks"].get(t))[0] for t in tasks], f"{m['minutes']:.0f}", f"{m['tps']:.0f}"]) for m in ms])


def status(conn):
    for s, n in conn.execute("select status, count(*) from runs group by status"): print(f"{s:8} {n}")
    for r in conn.execute("select * from runs where status in ('running','failed')"): print(f"  {r['status']}: {r['model']}, {r['task']}, run {r['rep']}{' - ' + r['note'] if r['note'] else ''}")


CSS = """body{margin:0;padding:40px 24px;background:#dfe5e8;color:#22313a;font:17px/1.5 Rockwell,'Roboto Slab',Georgia,serif}main{max-width:1200px;margin:auto}h1{font-size:34px;margin:0 0 6px}p{max-width:75ch;margin:0 0 20px}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:12px 14px 12px 0;border-bottom:1px solid #a9b7be;vertical-align:top;white-space:nowrap}thead th{border-bottom:2px solid #22313a}
td small{display:block;color:#4b5d67;font-size:14px}a{color:#0f4c6b;margin-right:8px}.all{font-weight:700}"""


def write(conn):
    ms, tasks = rows(conn); e = html.escape; pages = {"dashboard": "dashboard.html", "webexplainer": "explainer.html", "bugfix": None}; body = ""
    for m in ms:
        tds = ""
        for t in tasks:
            v = m["tasks"].get(t); a, b = cell(v); links = ""
            for x in v or []:
                f = next((p for p in (f"{x['run_dir']}/workspace/{pages.get(t, 'index.html')}", f"{x['run_dir']}/transcript.jsonl") if (RUNS / p).exists()), None)
                if f: links += f'<a href="{e(f)}">run {x["rep"]}</a>'
            tds += f'<td{" class=all" if v and all(x["works"] for x in v) else ""}>{a}<small>{b}</small><small>{links}</small></td>'
        note = f"<small>{m['broke']} runs broke for technical reasons</small>" if m["broke"] else ""
        body += f"<tr><th scope=row>{e(m['name'])}{note}</th>{tds}<td>{m['minutes']:.0f} min</td><td>{m['tps']:.0f}</td><td>{m['first']:.1f} s</td><td>{m['memory']:.0f} GB</td></tr>"
    head = "".join(f"<th scope=col>{e(load_task(t)['title'])}</th>".replace(" ", " ") for t in tasks)
    doc = f"""<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width"><title>Local model results</title><style>{CSS} thead th{{white-space:normal;min-width:110px}}</style><main>
<h1>Local model results</h1><p>Every model gets the same prompt, tools and limits, one at a time on this Mac. Each cell shows how many runs produced something that fully works, with the time they took.</p>
<div class=wrap><table><thead><tr><th scope=col>Model</th>{head}<th scope=col>One of each task</th><th scope=col>Tokens per second</th><th scope=col>First token</th><th scope=col>Peak memory, whole Mac</th></tr></thead><tbody>{body or '<tr><td>No finished runs yet</td></tr>'}</tbody></table></div></main></html>"""
    RUNS.mkdir(parents=True, exist_ok=True); p = RUNS / "leaderboard.html"; p.write_text(doc); return p
