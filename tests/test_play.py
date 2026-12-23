"""The playtester must trust a sound game, catch planted faults, and keep the model working until its game passes."""
import json
import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from harness import config, graph, play, tools
from harness.config import ROOT

GOOD = (ROOT / "tests/pages/lander.html").read_text()
SPEC = {"human_for": {"pad": [.6, 1], "sea": [.5, .9]}, "fps_min": 20}
NAMES = ["write_file", "test_flight", "playtest"]


def game(run_dir, *faults):
    html = GOOD
    for a, b in faults: assert html.count(a) == 1, a; html = html.replace(a, b)
    (run_dir / "workspace/index.html").write_text(html); return run_dir

def test(run_dir, mission="pad", **k): return play.start({"kind": "playtest", "run_dir": str(run_dir), "spec": SPEC, "mission": mission, **k})
def flight(run_dir, pilot, mission="pad", seed=1): return play.start({"kind": "flight", "run_dir": str(run_dir), "spec": SPEC, "mission": mission, "seed": seed, "pilot": pilot, "model": "m", "settings": {}, "can_see": True})
test.__test__ = False


def test_sound_game_passes(run_dir):
    r = test(game(run_dir), "all"); assert r["passed"], r["text"]
    assert all(play.final_checks(run_dir, SPEC).values()) and len(play.history(run_dir)) == 1   # final scoring leaves no trace

FAULTS = {
    "different flight every time": [("+ g.wind) * dt; g.vy", "+ g.wind + Math.random()) * dt; g.vy")],
    "the first flight after loading the page is different": [("lean: 0, fuel: 1", "lean: window.warm ? 0 : (window.warm = 1, 9), fuel: 1"), ('start("pad", 1);\nwindow', "window")],
    "same flight": [("rng(seed * 7919", "rng(7919")],
    "ArrowLeft for a second changes nothing": [("(keys.ArrowLeft ? 1 : 0)", "0")],
    "not from a real keyboard": [('addEventListener("keydown", e => {', 'addEventListener("keydown", e => { if (e.isTrusted) return;')],
    "does not change the way": [("vy: g.vy, vz", "vy: g.vy / 3, vz")],
    "not in controls": [('out.push("ArrowUp")', 'out.push("ArrowUp", "KeyQ")')],
    "keeps moving by itself": [("if (!game.manual) { step(dt)", "if (true) { step(dt)")],
    "of game time pass per real second": [("if (!game.manual) { step(dt)", "if (!game.manual) { step(dt * 2)")],
    "autopilot should land": [("wantV = -clamp(h * .16, 3.2, 45)", "wantV = -30")],
    "touched down at 30 m/s": [("wantV = -clamp(h * .16, 3.2, 45)", "wantV = -30"), ("g.vy < -7 ?", "g.vy < -999 ?")],
    "without touching the controls": [("g.reason ? \"crashed\" : \"landed\"", '"landed"'), ("vy: g.vy, vz", "vy: -1, vz"), ("off > 14 ?", "off > 9999 ?"), ("radius: 14", "radius: 9999")],
    "ArrowLeft in mid-air starts the flight over": [("keys[e.code] = true;", 'keys[e.code] = true; if (e.code === "ArrowLeft") start(g.mission, 1);')],
    "expected a number": [("tilt: Math.abs(g.lean)", "tilt: undefined")],
    "missing: game.autopilot()": [("step, render, autopilot,", "step, render,")],
}

@pytest.mark.parametrize("words", FAULTS)
def test_faults_are_named(run_dir, words):
    r = test(game(run_dir, *FAULTS[words])); assert not r.get("passed") and words in r["text"], r["text"]

def test_reports_versions_and_film(run_dir):
    game(run_dir); a = flight(run_dir, "autopilot"); b = flight(run_dir, "idle"); assert a["outcome"] == "landed" and b["outcome"] == "crashed" and "autopilot:" in b["text"]
    game(run_dir, ("vy: -45", "vy: -40")); c = flight(run_dir, "idle"); assert "Last time with this mission, seed and pilot (version v001)" in c["text"] and "PROBLEM" not in a["text"] + c["text"]
    assert sorted(p.name[:4] for p in (run_dir / "play/versions").iterdir()) == ["v001", "v002"] and "flight 003" in play.overview(run_dir)
    r = play.start({"kind": "film", "run_dir": str(run_dir), "file": b["file"], "spec": None}); assert r["ok"] and (run_dir / f"play/films/{b['file']}.mp4").stat().st_size > 10_000

def test_off_screen_is_reported(run_dir):
    assert "landing target was off screen" in flight(game(run_dir, ("target: px(g.tx, 0) }", "target: null }")), "autopilot")["text"]

def test_model_flies(studio, run_dir):
    """The pilot gets the screen and the HUD but no code, and a useless reply does not end the flight."""
    s = studio("no idea", *[[("hold", {"keys": ["arrowup"], "note": "slow down"})]] * 8, *[[("hold", {"keys": [], "note": "fall"})]] * 200)
    r = flight(game(run_dir), "self"); saved = json.loads((run_dir / f"play/flights/{r['file']}.json").read_text()); first = s.seen[0]["messages"]
    assert r["ok"] and saved["missed"] >= 1 and saved["keys"] and "slow down" in r["text"] and "PROBLEM" not in r["text"]
    assert first[1]["content"][1]["type"] == "image_url" and "height: 500 m" in first[1]["content"][0]["text"] and "fire the engine" in first[0]["content"] and "autopilot" not in json.dumps(first)

def test_stuck_game_is_stopped(run_dir):
    r = play.start({"kind": "playtest", "run_dir": str(game(run_dir, ("g.t += dt;", "while (g.t > 2); g.t += dt;"))), "spec": SPEC, "mission": "pad"}, timeout=15); assert not r["ok"] and "endless loop" in r["text"]

def test_cannot_stop_before_the_game_passes(studio, run_dir):
    s = studio("all done", [("playtest", {})], "done now", "really done"); game(run_dir); task = {"minutes": 9, "max_turns": 20, "play": SPEC}
    with SqliteSaver.from_conn_string(str(run_dir / "c.sqlite")) as saver: out, _ = graph.run(graph.build("m", {}, NAMES, run_dir, task, saver), saver, "t", "make it")
    told = [m["content"] for m in s.seen[-1]["messages"] if m["role"] == "user"]
    assert out["status"] == "gave_up" and "not been through playtest" in told[1] and "have not flown pad, sea yourself" in told[2]
    for m in ("pad", "sea"): play.remember(run_dir, kind="flight", version="x", mission=m, pilot="self", seed=1, outcome="crashed", reason="", file="x")
    assert play.unfinished(run_dir, SPEC) is None; game(run_dir, ("vy: -45", "vy: -44")); assert "latest files" in play.unfinished(run_dir, SPEC)

def test_only_game_tasks_get_these_tools_and_rules(tmp_path, monkeypatch):
    can = {"image": True, "audio": False}; assert not {"test_flight", "playtest"} & set(tools.names_for({"browser": True}, can)) and {"test_flight", "playtest"} <= set(tools.names_for({"play": SPEC}, can))
    assert tools.schemas(["test_flight"])[0]["function"]["parameters"]["properties"]["pilot"] == {"type": "string"}
    d = tmp_path / "tasks/x"; d.mkdir(parents=True); (d / "prompt.md").write_text("Make a game."); (d / "task.json").write_text(json.dumps({"play": SPEC})); monkeypatch.setattr(config, "ROOT", tmp_path)
    assert "game.autopilot()" in config.load_task("x")["prompt"]

def test_a_mission_can_have_stricter_limits():
    s = {"x": 0, "y": 0, "z": 0, "vx": 0, "vy": -4, "vz": 0, "tilt": 0, "target": {"x": 0, "y": 0, "z": 0, "radius": 5}}; f = lambda m: {"mission": m, "before": s, "last": s}
    limits = play.settings({"touchdown": {"for": {"catch": {"down": 3}}}})["touchdown"]; assert play.believable(f("land"), limits) is None and "4 m/s" in play.believable(f("catch"), limits)

PANEL = ('start("pad", 1);\nwindow', '''const box = document.createElement("div"); box.style = "position:fixed;right:0;top:0;color:#fff"; document.body.append(box); let view = 0, down = false;
addEventListener("mousedown", () => { down = true; }); addEventListener("mouseup", () => { down = false; }); addEventListener("mousemove", e => { if (down) view += e.movementX; }); addEventListener("wheel", e => { view += e.deltaY; });
const draw = render; render = () => { cv.setTransform(1, 0, 0, 1, 0, 0); cv.fillRect(0, 0, 1280, 720); cv.setTransform(1, 0, 0, 1, view, 0); draw(); box.textContent = g.status === "landed" ? "Landed" : g.status === "crashed" ? "Crashed" : "Descend"; };
start("pad", 1);\nwindow''')
@pytest.mark.parametrize("words, faults", [(None, []), ("does not tell the player so", [('"landed" ? "Landed"', '"landed" ? "Crashed"')]), ("wrong way round", [('"Descend"', '"Climb"')]),
                                           ("the mouse wheel in mid-flight does not change the view", [("view += e.deltaY", "0")]), ("after the mouse wheel the ship is out of the picture", [("ship: px(g.x, g.y)", "ship: view > 400 ? null : px(g.x, g.y)")]), ("left button changes the flight", [("view += e.movementX", "g.x += 1, view += e.movementX")])])
def test_screen_and_mouse(run_dir, words, faults):
    game(run_dir, PANEL, *faults); r = play.start({"kind": "playtest", "run_dir": str(run_dir), "spec": {**SPEC, "says": {"pad": "landed"}, "not_above": {"pad": "climb"}, "mouse": True}, "mission": "pad"})
    assert (r["passed"] if words is None else not r["passed"] and words in r["text"]), r["text"]
