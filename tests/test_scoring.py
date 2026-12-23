"""The scorers must pass pages known to be right, and catch planted faults."""
import json, re, shutil, sys, wave
from pathlib import Path
import pytest
from harness import suite, tools
from harness.config import PORTS, ROOT, load_task

sys_path = ROOT / "tests/pages"
NAME = {"dashboard": "dashboard.html", "webexplainer": "explainer.html"}
FAULTS = {
    "webapp": [("data.unshift(", "data.push("), ("a <= 0 ?", "a === 0 ?"), ('localStorage.setItem("d", JSON.stringify(data));', "")],
    "game": [("g.score += 10", "g.score += 7"), ("if (g.lives === 0)", "if (g.lives === -99)"), ('b.x + ((keys.ArrowRight || 0) -', 'b.x + ((keys.ArrowUp || 0) -')],
}
FAULTS["solar"] = [("sun.y + p[1] *", "sun.y + 1.4 * p[1] *"), ("run = !run", "run = true"), ('P[i][0] + ": " + P[i][5]', "P[i][0]"), ('["Venus", 80,', '["Venus", 130,')]
FAULTS["dashboard"] = [("if (seen.has(f[0])) continue;", ""), ('split("/")[1]', 'split("/")[0]'), ('bars("products", p);', 'if (g === "All") bars("products", p);')]
FAULTS["webexplainer"] = [("top: 140px; font-size: 26px", "top: 75px; font-size: 14px"), ("#far { position: absolute; left: 80px", "#far { position: absolute; left: 1150px"), ("400 * Math.sin(t)", "400 * Math.random()")]


def page(run_dir, task, faults=()):
    html = (sys_path / f"{task}_good.html").read_text()
    for a, b in faults: assert html.count(a) == 1, a; html = html.replace(a, b)
    (run_dir / "workspace" / NAME.get(task, "index.html")).write_text(html.replace("__CSV__", (ROOT / "tasks/dashboard/workspace/sales.csv").read_text())); speech = []
    if task == "webexplainer":
        import hashlib, math, struct
        text = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(60)); f = run_dir / "workspace/narration.wav"; (run_dir / "workspace/script.txt").write_text(text)
        secs = float(re.search(r"duration\s*=\s*([\d.]+)", html)[1]) * .9
        with wave.open(str(f), "wb") as w: w.setparams((1, 2, 24000, 0, "NONE", "")); w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(int(secs * 24000))))
        speech = [{"hash": hashlib.sha256(f.read_bytes()).hexdigest(), "text": text}]
    return suite.score(load_task(task), run_dir, speech)

@pytest.mark.parametrize("task", FAULTS)
def test_good_page_passes(run_dir, task):
    c = page(run_dir, task); assert all(c.values()), [k for k, v in c.items() if not v]

@pytest.mark.parametrize("task", FAULTS)
def test_faults_are_caught(run_dir, task):
    c = page(run_dir, task, FAULTS[task]); bad = [k for k, v in c.items() if not v]; print(bad); assert len(bad) >= 3

def test_untouched_bugs_fail(run_dir):
    shutil.rmtree(run_dir / "workspace"); shutil.copytree(ROOT / "tasks/bugfix/workspace", run_dir / "workspace"); c = suite.score(load_task("bugfix"), run_dir, [])
    assert c["tests_untouched"] and c["existing_tests_pass"] and not c["month_end"] and not c["split_adds_up"]

def test_missing_page(run_dir): assert suite.score(load_task("game"), run_dir, []) == {"page_exists": False}

def test_stuck_page_does_not_block_the_browser(run_dir):
    (run_dir / "workspace/bad.html").write_text("<script>setTimeout(() => { while (true); }, 100)</script>"); (run_dir / "workspace/ok.html").write_text("<h1>Hi</h1>")
    with suite.services({"browser": True}):
        b = tools.Toolbox(run_dir, ["browser_run", "view_page"]); assert b.call("browser_run", '{"html_path":"bad.html","script":"return 1"}')[0] == "failed"
        assert '"Hi"' in b.call("browser_run", '{"html_path":"ok.html","script":"return document.body.innerText"}')[1]
        assert b.call("view_page", '{"html_path":"ok.html"}')[0] == "ok" and Path(b.extra["media"]).stat().st_size > 1000

def test_hanging_result_counts_against_the_model(run_dir, monkeypatch):
    monkeypatch.setattr(suite, "SCORE_LIMIT", 15); (run_dir / "workspace/index.html").write_text("<script>setTimeout(() => { while (true); }, 600)</script>")
    assert suite.score(load_task("solar"), run_dir, []) == {"page_responds": False}
