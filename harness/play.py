"""Plays a model's game and reports what happened. The rules the game follows are in play_contract.md.

    flight     one mission, flown by the model itself, the game's autopilot, or nobody: a report and pictures
    review     pictures of the moments that matter, judged by a fresh copy of the model
    playtest   the rules are checked, then many simulated players fly every mission
    film       a recorded flight drawn again as smooth video

Flights repeat exactly, so only the keys are stored. Pictures and films are made by flying again with the same keys.
Runs in its own process, so a game stuck in an endless loop can be stopped: python -m harness.play < job.json"""
import base64, contextlib, hashlib, io, json, math, os, shutil, signal, subprocess, sys, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {
    "page": "index.html", "missions": None, "fps_min": 50, "flight_limit": 180,
    "perfect_min": .95, "human": [.4, .8], "random_max": .05,                 # how often each player should land
    "human_for": {},                                                          # another range for some missions, such as {"land": [0.6, 0.95]}
    "flights": {"perfect": 60, "human": 300, "random": 100, "idle": 3},        # with only 40, the same game scores anywhere from 62% to 92%
    "looks": None,                                                            # such as {"min": 0.8}: turns on art_review, and the share of questions that need a yes
    "says": {},                                                               # words the page must show after a win, such as {"catch": "caught"}. After a crash it must say "crashed"
    "not_above": {},                                                          # words the page must not show while the ship is still high above the target, such as {"catch": "climb"}
    "mouse": False,                                                           # checks that the mouse turns, zooms and shifts the view without changing the flight
    "fly_self": True,                                                         # whether the model must fly every mission itself before it is done
    "touchdown": {"down": 12, "sideways": 6, "tilt": 15},                     # a landing worse than this is not believed. "for": {"catch": {"down": 5}} sets other limits for one mission
}
REPORT_AT = (1, .75, .5, .25, .1, .05)
LIMITS = {"flight": 480, "playtest": 420, "review": 480, "film": 1800}   # seconds


def settings(spec): return {**DEFAULTS, **(spec or {}), **{k: {**DEFAULTS[k], **(spec or {}).get(k, {})} for k in ("flights", "touchdown")}}


# ---------- what is kept of every version and flight ----------
def files(ws): return sorted(f for f in Path(ws).rglob("*") if f.is_file() and not f.is_symlink() and "__pycache__" not in f.parts and f.name != ".DS_Store")


def fingerprint(ws):
    h = hashlib.sha256()
    for f in files(ws): h.update(str(f.relative_to(ws)).encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:10]


def snapshot(run_dir):
    """Keeps a copy of the game each time a changed one is played, so any flight can be filmed later. Returns its name, such as v003-1a2b3c4d5e."""
    ws = Path(run_dir) / "workspace"; d = Path(run_dir) / "play/versions"; d.mkdir(parents=True, exist_ok=True); mark = fingerprint(ws)
    old = sorted(p.name for p in d.iterdir() if p.is_dir())
    if hit := [n for n in old if n.endswith(mark)]: return hit[0]
    name = f"v{len(old) + 1:03d}-{mark}"
    for f in files(ws): t = d / name / f.relative_to(ws); t.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(f, t)
    (d / name).mkdir(exist_ok=True); return name


def history(run_dir):
    f = Path(run_dir) / "play/history.jsonl"; return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []


def remember(run_dir, **k):
    with open(Path(run_dir) / "play/history.jsonl", "a") as f: f.write(json.dumps({"at": round(time.time(), 1), **k}) + "\n")


# ---------- reading a flight ----------
def off(s): return math.hypot(s["x"] - s["target"]["x"], s["z"] - s["target"]["z"])
def height(s): return s["y"] - s["target"]["y"]
def side(s): return math.hypot(s["vx"], s["vz"])


def believable(f, limits):
    """Why a landing should not count, judged from the moment before contact, or None."""
    b, t = f["before"], f["last"]["target"]; limits = {**limits, **limits.get("for", {}).get(f["mission"], {})}
    if -b["vy"] > limits["down"]: return f"touched down at {-b['vy']:.0f} m/s"
    if side(b) > limits["sideways"]: return f"slid at {side(b):.0f} m/s"
    if b["tilt"] > limits["tilt"]: return f"was tilted {b['tilt']:.0f} degrees"
    if off(f["last"]) > t["radius"] * 1.05: return f"was {off(f['last']):.0f} m from the target"
    if abs(height(f["last"])) > max(5, t["radius"]): return f"was {height(f['last']):.0f} m above the target"


def result(f, limits):
    if f["outcome"] == "landed" and (why := believable(f, limits)): return "false landing", why
    return f["outcome"], f["reason"]


def moment(s): return f"{-s['vy']:.0f} m/s down, {side(s):.0f} m/s sideways, tilt {s['tilt']:.0f}, {off(s):.0f} m off target, fuel {s['fuel']:.0%}"


def at_height(trace, h): return next((s for s in trace if height(s) <= h), None)


def stretch(trace, bad):
    """Total and longest time, in seconds, that something was true."""
    total = longest = run = 0
    for a, b in zip(trace, trace[1:]):
        dt = b["t"] - a["t"]; run = run + dt if bad(b) else 0; total += dt if bad(b) else 0; longest = max(longest, run)
    return total, longest


def hidden(s, what):
    p = (s.get("screen") or {}).get(what); return not (isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p) and 0 <= p[0] <= 1280 and 0 <= p[1] <= 720)


def flight_report(f, auto, limits, controls, notes=(), debrief="", console=(), before=None):
    outcome, why = result(f, limits); trace = f["trace"]; end = f["before"]; out = []
    who = {"self": "you, without having seen the code", "autopilot": "game.autopilot()", "human": "your autopilot with a person's slow reactions and mistakes", "idle": "nobody"}[f["pilot"]]
    out.append(f"{outcome.upper()}{': ' + why if why else ''}. Mission {f['mission']}, seed {f['seed']}, flown by {who}, {f['last']['t']:.1f} s, version {f['version'][:4]}.")
    out.append(f"Just before the end: {moment(end)}, height {height(end):.0f} m.")
    if before: out.append(f"Last time with this mission, seed and pilot (version {before['version'][:4]}): {before['outcome']}{', ' + before['reason'] if before['reason'] else ''}.")
    if auto:
        o, w = result(auto, limits); out.append(f"\nCompared with your autopilot on the same seed, which {'landed' if o == 'landed' else 'also failed (' + o + (': ' + w if w else '') + ')'}:")
        for part in REPORT_AT[1:]:
            h = height(trace[0]) * part; a, b = at_height(trace, h), at_height(auto["trace"], h)
            if a and b: out.append(f"  at {h:.0f} m: {moment(a)}\n  {' ' * len(f'at {h:.0f} m')}  autopilot: {moment(b)}")
    dry = next((s for s in trace if s["fuel"] <= 0), None)
    if dry: out.append(f"\nThe fuel ran out at {dry['t']:.1f} s, {height(dry):.0f} m up.")
    if (top := max(trace, key=height)) and height(top) > height(trace[0]) * 1.05: out.append(f"The ship climbed above where it started, to {height(top):.0f} m at {top['t']:.1f} s.")
    time_held = Counter(); marks = [*f["keys"], [f["ticks"], []]]
    for (i, ks), (j, _) in zip(marks, marks[1:]):
        for k in ks: time_held[k] += j - i
    out.append("\nKeys: " + (", ".join(f"{c['key']} ({c['does']}) held {time_held[c['key']] / max(f['ticks'], 1):.0%} of the time" for c in controls if not c.get("view")) or "none"))
    for what, label in (("target", "The landing target"), ("ship", "The ship")):
        total, longest = stretch(trace, lambda s: hidden(s, what)); tail = [s for s in trace if s["t"] > f["last"]["t"] - 4]
        if total > .5: out.append(f"{label} was off screen for {total:.1f} s, longest {longest:.1f} s{', including in the last 4 s' if any(hidden(s, what) for s in tail) else ''}.")
    if f.get("repeat_failed"): out.append("PROBLEM: flying again with the same keys gave a different flight, so the game is not repeatable.")
    if f["drift"] > .2: out.append("PROBLEM: the position does not change the way vx, vy, vz say it should.")
    if notes:
        keep = notes if len(notes) <= 16 else [notes[round(i * (len(notes) - 1) / 15)] for i in range(16)]   # spread over the whole flight
        out.append("\nWhat the pilot was thinking:\n" + "\n".join(f"  {n['t']:.1f} s, {'+'.join(n['keys']) or 'no keys'}: {n['note']}" for n in keep))
    if f.get("missed"): out.append(f"({f['missed']} of {len(notes)} decisions could not be read, so the keys stayed as they were. That is not the game's fault.)")
    if debrief: out.append("\nWhat the pilot said afterwards (an opinion, check it against the numbers): " + debrief)
    if console: out.append("\nConsole:\n" + "\n".join(f"  {l}" for l in list(console)[-10:]))
    return "\n".join(out)


# ---------- in the browser ----------
class World:
    """One game, open in a browser."""
    def __init__(self, pw, folder, page):
        from .browser import GPU, open_page
        if not os.path.isfile(os.path.join(folder, page)): raise GameError(f"there is no {page}")
        self.b = pw.chromium.launch(args=GPU)
        try: self.page, self.console = open_page(self.b, os.path.realpath(folder), page)
        except Exception as e: raise GameError("the page did not load: " + str(e)[:300]) from e
        with contextlib.suppress(Exception): self.page.wait_for_function("() => window.game", timeout=5000)
        missing = self.page.evaluate("() => { const g = window.game; if (!g) return ['window.game']; return [...['controls', 'start', 'step', 'render', 'autopilot', 'state'].filter(k => typeof g[k] !== 'function').map(k => 'game.' + k + '()'), ...(Array.isArray(g.missions) && g.missions.length ? [] : ['game.missions'])]; }")
        if missing: raise GameError("missing: " + ", ".join(missing) + self.said())
        self.page.evaluate("() => { window.game.manual = true }"); self.page.evaluate((ROOT / "harness/play_driver.js").read_text())
        self.missions = self.page.evaluate("() => window.game.missions.map(String)"); self._controls = {}

    def said(self): return ". Console: " + " | ".join(self.console[-5:]) if self.console else ""
    def js(self, code, *a):
        try: return self.page.evaluate(code, list(a))
        except Exception as e: raise GameError(str(e).removeprefix("Page.evaluate: ")[:700] + self.said()) from e
    def controls(self, mission):
        if mission not in self._controls:
            c = self.js("([m]) => window.game.controls(m)", mission)
            if not isinstance(c, list) or not c or not all(isinstance(x, dict) and isinstance(x.get("key"), str) and isinstance(x.get("does"), str) for x in c): raise GameError(f"controls({mission!r}) must return an array of {{key, does}}")
            self._controls[mission] = c
        return self._controls[mission]
    def fly(self, mission, seed, player, limit): return self.js("([m, s, p, l]) => __h.fly(m, s, p, l, true)", mission, seed, player, limit)
    def picture(self, quality=80): return self.page.screenshot(type="jpeg", quality=quality)


class GameError(Exception): pass


def redraw(world, f, pictures=8):
    """Flies again with the same keys, this time drawing. Returns pictures, most of them from near the end, and adds what was on screen."""
    n = f["ticks"]; late = max(0, n - 150); times = sorted({*(round(late * i / 3) for i in range(3)), *(round(late + (n - late) * i / (pictures - 4)) for i in range(pictures - 3))})
    world.js("([m, s, k]) => __h.open(m, s, k)", f["mission"], f["seed"], f["keys"]); shots, trace, i = [], [], 0; s = f["trace"][0]
    while True:
        if i in times: shots.append((s["t"], world.picture()))
        if i >= n: break
        go = min(6, n - i, *(t - i for t in times if t > i)); s = world.js("([t]) => __h.replay(t)", go); i += go; trace.append(s)
    f["repeat_failed"] = any(abs(s[k] - f["last"][k]) > 1e-6 for k in ("x", "y", "z", "t")) or s["status"] != f["last"]["status"]
    return shots, trace


def sheet(shots, path):
    from PIL import Image, ImageDraw
    w, h, cols = 480, 270, 3; rows = -(-len(shots) // cols); im = Image.new("RGB", (w * cols, h * rows)); d = ImageDraw.Draw(im)
    for i, (t, b) in enumerate(shots):
        x, y = i % cols * w, i // cols * h; im.paste(Image.open(io.BytesIO(b)).resize((w, h)), (x, y)); d.rectangle((x, y + h - 20, x + (150 if isinstance(t, str) else 62), y + h), fill="black"); d.text((x + 5, y + h - 16), t if isinstance(t, str) else f"{t:.1f} s", fill="white")
    im.save(path, quality=82)


def flight(job, pw):
    run_dir = Path(job["run_dir"]); spec = settings(job["spec"]); version = snapshot(run_dir); mission, seed, pilot = job["mission"], job["seed"], job["pilot"]
    world = World(pw, run_dir / "play/versions" / version, spec["page"])
    if mission not in world.missions: raise GameError(f"no mission {mission!r}. game.missions has: {', '.join(world.missions)}")
    controls = world.controls(mission); limit = spec["flight_limit"]; notes, debrief = [], ""
    auto = world.fly(mission, seed, "perfect", limit) if pilot != "autopilot" else None
    if pilot == "self":
        from .pilot import fly
        f, notes, debrief = fly(world, job, controls, limit)
    else: f = world.fly(mission, seed, {"autopilot": "perfect", "human": "human", "idle": "idle"}[pilot], limit)
    f |= {"mission": mission, "seed": seed, "pilot": pilot, "version": version, "page": spec["page"]}
    shots, seen = redraw(world, f)
    if pilot != "self": f["trace"] = f["trace"][:1] + seen if len(seen) > 1 else f["trace"]   # the drawn flight knows where things were on screen
    old = [h for h in history(run_dir) if h["kind"] == "flight" and (h["mission"], h["seed"], h["pilot"]) == (mission, seed, pilot)]
    outcome, why = result(f, spec["touchdown"]); d = run_dir / "play/flights"; d.mkdir(exist_ok=True); name = f"{len(list(d.glob('*.json'))) + 1:03d}-{mission}-{pilot}-{outcome.replace(' ', '-')}"
    name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name); sheet(shots, d / f"{name}.jpg")
    text = flight_report(f, auto, spec["touchdown"], controls, notes, debrief, [l for l in world.console if l.startswith(("error", "page error", "blocked"))], old[-1] if old else None)
    (d / f"{name}.json").write_text(json.dumps({**f, "notes": notes, "debrief": debrief})); (d / f"{name}.txt").write_text(text)
    remember(run_dir, kind="flight", version=version, mission=mission, seed=seed, pilot=pilot, outcome=outcome, reason=why, file=name); world.b.close()
    return {"ok": True, "text": text, "picture": str(d / f"{name}.jpg"), "outcome": outcome, "file": name}


# ---------- the playtest ----------
def differ(a, b):
    """Where two flights that should be the same part ways, in words, or None. What is only drawn does not count, nor do differences too small to matter."""
    for s, q in zip(a["trace"], b["trace"]):
        if odd := [k for k in ("t", "x", "y", "z", "vx", "vy", "vz", "tilt", "fuel") if abs(s[k] - q[k]) > 1e-6]:
            key = next((min(x[0], y[0]) / 30 for x, y in zip(a["keys"], b["keys"]) if x != y), None)
            return f"They first differ at {s['t']:.1f} s, in {', '.join(odd)}, " + ("while the keys were still the same, so the cause is in the flight and not in the autopilot." if key is None or key >= s["t"] else "after the autopilot asked for different keys.") + " Between flights the harness only calls start(), sends key events and calls step(1/30), much faster than real time."


SHOWN = """() => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
    while (n = w.nextNode()) if (n.data.trim() && !["SCRIPT", "STYLE"].includes(n.parentElement.tagName) && n.parentElement.checkVisibility({ opacityProperty: true, visibilityProperty: true })) out.push(n.data.trim());
    return out.join(" "); }"""   # the text a player can really see


def screen_text(world, seconds=0):
    world.js("([n]) => { __h.hold([]); for (let i = 0; i < n; i++) window.game.step(1 / 30); window.game.render(); }", int(seconds * 30)); world.page.wait_for_timeout(700); return " ".join(world.js(SHOWN).split())


def screen_problems(world, spec, m, won):
    """Compares what the page tells the player with what really happened."""
    import re
    bad = []; has = lambda word, text: re.search(rf"\b{re.escape(word)}\b", text, re.I); plain = "([m, s, k, at]) => __h.follow(m, s, k, at, [], 0)"
    if (word := spec["says"].get(m)) and won["outcome"] == "landed":
        world.fly(m, won["seed"], "perfect", spec["flight_limit"]); text = screen_text(world, 6)
        if not has(word, text) or has("crashed", text): bad.append(f"{m}: after a perfect flight, state().status is \"landed\", but the page does not tell the player so. It must say \"{word}\" and not \"crashed\". It shows: {text[-400:]}")
        lost = world.fly(m, won["seed"], "idle", spec["flight_limit"])
        if lost["outcome"] == "crashed" and not has("crashed", text := screen_text(world, 6)): bad.append(f"{m}: after a crash the page does not say \"crashed\". It shows: {text[-400:]}")
    if word := spec["not_above"].get(m):
        for part in (.1, .3, .5, .7):
            s = world.js(plain, m, won["seed"], won["keys"], int(won["ticks"] * part))
            if height(s) > 30 and has(word, text := screen_text(world)): bad.append(f"{m}: the ship is {height(s):.0f} m above the target, and the page tells the player to \"{word}\". The hint is the wrong way round. It shows: {text[-300:]}"); break
    return bad


def mouse_problems(world, m, won):
    """Uses a real mouse in mid-flight. The picture must change, and the flight must not."""
    from PIL import Image, ImageChops, ImageStat
    bad = []; mouse = world.page.mouse; at = int(won["ticks"] * .4)
    def drag(button): mouse.move(700, 330); mouse.down(button=button); mouse.move(800, 350, steps=4); mouse.move(960, 390, steps=6); mouse.up(button=button)
    def seen(act):
        world.js("([m, s, k, at]) => __h.follow(m, s, k, at, [], 0)", m, won["seed"], won["keys"], at); act(); world.page.wait_for_timeout(150)   # a wheel turn reaches the page a moment later
        s = world.js("() => { for (let i = 0; i < 20; i++) window.game.step(1 / 30); window.game.render(); return __h.state(); }"); return s, Image.open(io.BytesIO(world.picture())).convert("RGB")
    change = lambda a, b: sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3
    for what, act in (("dragging with the left button", lambda: drag("left")), ("the mouse wheel", lambda: (mouse.move(700, 330), mouse.wheel(0, 600))), ("dragging with the right button", lambda: drag("right"))):
        a, before = seen(lambda: None); b, after = seen(act)
        if any(abs(a[q] - b[q]) > 1e-6 for q in ("x", "y", "z", "vx", "vy", "vz", "tilt", "fuel")) or a["status"] != b["status"]: bad.append(f"{m}: {what} changes the flight. The mouse may only change the view.")
        elif change(before, after) < 1.5: bad.append(f"{m}: {what} in mid-flight does not change the view.")
        elif (at_ := a["screen"].get("ship")) and 0 <= at_[0] <= 1280 and 0 <= at_[1] <= 720 and not ((to := b["screen"].get("ship")) and 0 <= to[0] <= 1280 and 0 <= to[1] <= 720): bad.append(f"{m}: after {what} the ship is out of the picture (screen.ship went from {[round(v) for v in at_]} to {to and [round(v) for v in to]}).")
    return bad


def rules(world, spec, missions):
    """Checks that the game keeps to the contract. Returns problems, in words the model can act on."""
    bad = []; limit = spec["flight_limit"]
    for m in missions:
        def real(k):
            try: world.page.keyboard.down(k)
            except Exception as e: raise GameError(f"controls({m!r}) lists {k!r}, which is not a KeyboardEvent.code") from e
        controls = [c["key"] for c in world.controls(m) if not c.get("view")]; first, f, again = (world.fly(m, 1, "perfect", limit) for _ in range(3))
        if d := differ(f, again): bad.append(f"{m}: the same seed gives a different flight every time. {d}")
        elif d := differ(first, f): bad.append(f"{m}: the first flight after loading the page is different from the second, though later ones are all the same. So something is left over from before that start() does not reset, perhaps in a camera, a key or a timer. {d}")
        if f["strange"]: bad.append(f"{m}: autopilot() asks for keys that are not in controls(): {', '.join(f['strange'])}")
        if f["drift"] > .2: bad.append(f"{m}: the position does not change the way vx, vy, vz say it should.")
        ends = {json.dumps(world.js("([m, s]) => { const f = __h.begin(m, s); for (let i = 0; i < 60; i++) window.game.step(1 / 30); const e = __h.state(); return [f.x, f.y, f.z, f.vx, f.vy, f.vz, e.x, e.y, e.z, e.vx, e.vy, e.vz]; }", m, s)) for s in range(1, 6)}
        if len(ends) < 3: bad.append(f"{m}: different seeds give the same flight, so every try would be identical.")
        n = f["ticks"]; dead = []
        plain = "([m, s, k, at, extra, n]) => __h.follow(m, s, k, at, extra, n)"
        for k in controls:
            def felt(part, press):
                at = int(n * part); a = world.js(plain, m, 1, f["keys"], at, [], 30)
                if press: world.js(plain, m, 1, f["keys"], at, [], 0); real(k); b = world.js("() => { for (let i = 0; i < 30 && __h.state().status === 'flying'; i++) window.game.step(1 / 30); return __h.state(); }"); world.page.keyboard.up(k)
                else: b = world.js(plain, m, 1, f["keys"], at, [k], 30)
                return any(abs(a[q] - b[q]) > 1e-3 for q in ("x", "y", "z", "vx", "vy", "vz", "tilt", "fuel")) or any(abs(a["target"][q] - b["target"][q]) > 1e-3 for q in "xyz") or a["status"] != b["status"]
            spots = [p for p in (.02, .2, .4, .6, .8, .9) if felt(p, False)]
            at = int(n * .5); a, b = (world.js(plain, m, 1, f["keys"], at, x, 30) for x in ([], [k]))
            if b["t"] < a["t"] - .5: bad.append(f"{m}: pressing {k} in mid-air starts the flight over. List only keys for flying in controls(), and leave out menu keys such as start and retry. Simulated players press every listed key by mistake now and then."); continue
            if not spots: dead.append(k)
            elif not any(felt(p, True) for p in spots): bad.append(f"{m}: {k} works from a script but not from a real keyboard.")
        if dead: bad.append(f"{m}: holding {', '.join(dead)} for a second changes nothing at any point of the flight.")
        if f["outcome"] == "landed": bad += screen_problems(world, spec, m, f) + (mouse_problems(world, m, f) if spec["mouse"] else [])
    m = missions[0]
    live = world.js("""async ([m]) => { window.game.manual = false; window.game.start(m, 1); const t0 = window.game.state().t, w0 = performance.now(); let n = 0;
        while (performance.now() - w0 < 3000 && window.game.state().status === "flying") { await new Promise(r => requestAnimationFrame(r)); n++; }
        const w = (performance.now() - w0) / 1000, t = window.game.state().t - t0; window.game.manual = true; const a = window.game.state().t; await new Promise(r => setTimeout(r, 300)); return { fps: n / w, pace: t / w, still: window.game.state().t === a }; }""", m)
    if not .85 < live["pace"] < 1.15: bad.append(f"Played live, {live['pace']:.2f} s of game time pass per real second, expected 1.")
    if not live["still"]: bad.append("The game keeps moving by itself while game.manual is true.")
    if live["fps"] < spec["fps_min"]: bad.append(f"Played live it runs at {live['fps']:.0f} frames per second, at least {spec['fps_min']} needed.")
    return bad, live


def story(trace, end):
    """A flight in one line: how high it was and how fast it fell, at eight moments."""
    return "; ".join(f"{s['t']:.0f} s: {height(s):.0f} m, {abs(s['vy']):.0f} m/s {'down' if s['vy'] <= 0 else 'UP'}, {off(s):.0f} m off, tilt {s['tilt']:.0f}" for i in range(8) if (s := next((x for x in trace if x["t"] >= end * (i + 1) / 8 - .2), None)))


def crowd(world, spec, mission, first_seed):
    out = {}
    for player, n in spec["flights"].items():
        fs = world.js("([m, s, p, l]) => __h.crowd(m, s, p, l)", mission, list(range(first_seed, first_seed + n)), player, spec["flight_limit"]); rs = [result(f, spec["touchdown"]) for f in fs]
        out[player] = {"landed": sum(o == "landed" for o, _ in rs) / n, "flights": n, "why": Counter(w or o for o, w in rs if o != "landed").most_common(3), "failed_seeds": [f["seed"] for f, (o, _) in zip(fs, rs) if o != "landed"][:5],
                       "seconds": round(sum(f["last"]["t"] for f in fs) / n, 1)}
    return out


def verdict(c, spec, mission):
    lo, hi = spec["human_for"].get(mission, spec["human"]); bad = []
    if c["perfect"]["landed"] < spec["perfect_min"]: bad.append(f"the autopilot should land at least {spec['perfect_min']:.0%}")
    if c["human"]["landed"] < lo: bad.append(f"too hard for a person (target {lo:.0%} to {hi:.0%})")
    if c["human"]["landed"] > hi: bad.append(f"too easy for a person (target {lo:.0%} to {hi:.0%})")
    if c["random"]["landed"] > spec["random_max"]: bad.append(f"random keys land too often (at most {spec['random_max']:.0%})")
    if c["idle"]["landed"]: bad.append("it lands without touching the controls")
    return bad


def playtest(job, pw):
    run_dir = Path(job["run_dir"]); spec = settings(job["spec"]); version = snapshot(run_dir); world = World(pw, run_dir / "play/versions" / version, spec["page"]); want = spec["missions"] or world.missions
    absent = [m for m in (want if job["mission"] == "all" else [job["mission"]]) if m not in world.missions]
    if absent: raise GameError(f"game.missions has no {', '.join(absent)}")
    missions = want if job["mission"] == "all" else [job["mission"]]
    if missions[0] not in want: raise GameError(f"no mission {missions[0]!r}. Missions: {', '.join(want)}")
    def example(m, c):
        """One typical failure told in full, because a reason alone does not say what to change."""
        r = c["human"]
        if not r["failed_seeds"] or r["landed"] >= spec["human_for"].get(m, spec["human"])[0]: return ""
        seed = r["failed_seeds"][0]; f = world.fly(m, seed, "human", spec["flight_limit"]); ups = sum(a["vy"] <= 0 < b["vy"] for a, b in zip(f["trace"], f["trace"][1:]))
        text = f"\n  A typical failure, seed {seed}: {story(f['trace'], f['before']['t'])}."
        if ups > 2: text += f" It went from falling to climbing {ups} times."
        return text + f" See it with test_flight, pilot \"human\", seed {seed}."
    problems, live = rules(world, spec, missions); old = [h for h in history(run_dir) if h["kind"] == "playtest"]; seeds = job.get("first_seed", 1); table, text = {}, []
    for m in missions:
        c = table[m] = crowd(world, spec, m, seeds); c["bad"] = verdict(c, spec, m); prev = next((h["missions"][m] for h in reversed(old) if m in h["missions"]), None)
        text.append(f"\n{m}: {'OK' if not c['bad'] else 'NOT YET: ' + '; '.join(c['bad'])}")
        for p, label in (("perfect", "autopilot"), ("human", "autopilot with human delay and mistakes"), ("random", "random keys"), ("idle", "nobody at the controls")):
            r = c[p]; change = f" (was {prev[p]['landed']:.0%})" if prev and prev[p]["landed"] != r["landed"] else ""
            why = "; crashes: " + ", ".join(f"{w} x{n}" for w, n in r["why"]) if r["why"] and p in ("perfect", "human") else ""
            text.append(f"  {label}: {r['landed']:.0%} landed{change}{why}{'; try seed ' + ', '.join(map(str, r['failed_seeds'][:3])) if r['failed_seeds'] and p == 'perfect' else ''}")
        text[-1] += example(m, c)
    errors = [l for l in world.console if l.startswith(("page error", "blocked"))]
    if errors: problems.append("Errors on the page: " + " | ".join(errors[-3:]))
    ok = not problems and not any(c["bad"] for c in table.values()); world.b.close()
    if not job.get("quiet"): remember(run_dir, kind="playtest", version=version, passed=ok, complete=job["mission"] == "all", problems=problems, missions=table, fps=round(live["fps"]))
    head = f"{'PASSED' if ok else 'NOT PASSED YET'}, version {version[:4]}, {live['fps']:.0f} frames per second." + (("\nProblems:\n" + "\n".join("  - " + p for p in problems)) if problems else "\nThe game keeps to the rules.")
    return {"ok": True, "passed": ok, "text": head + "\n" + "\n".join(text), "problems": problems, "missions": table}


def unfinished(run_dir, spec):
    """What still has to happen before the model may stop, or None."""
    past = history(run_dir); mark = fingerprint(Path(run_dir) / "workspace"); tests = [h for h in past if h["kind"] == "playtest" and h["complete"]]
    if not tests or not tests[-1]["version"].endswith(mark): return "Your latest files have not been through playtest on all missions."
    if not tests[-1]["passed"]: return "The last playtest did not pass: " + "; ".join([*tests[-1]["problems"], *(f"{m}: {'; '.join(c['bad'])}" for m, c in tests[-1]["missions"].items() if c["bad"])])
    if s := (spec or {}).get("looks"):
        seen = [h for h in past if h["kind"] == "review" and h["version"].endswith(mark)]
        if not seen: return "Your latest files have not been through art_review."
        if seen[-1]["share"] < s["min"]: return f"The last art_review gave {seen[-1]['share']:.0%}, and {s['min']:.0%} is needed."
    flown = {h["mission"] for h in past if h["kind"] == "flight" and h["pilot"] == "self"}; left = [m for m in tests[-1]["missions"] if m not in flown]
    if left and settings(spec)["fly_self"]: return f"You have not flown {', '.join(left)} yourself yet (test_flight with pilot \"self\")."


def final_checks(run_dir, spec, first_seed=90001):
    """For a task's score.py: the playtest again, with seeds the model never saw."""
    s = settings(spec); wide = lambda r: [max(0, r[0] - .05), min(1, r[1] + .05)]   # a game on the edge should not fail by the luck of the seeds
    given = {**(spec or {}), "human": wide(s["human"]), "human_for": {m: wide(r) for m, r in s["human_for"].items()}}
    r = start({"kind": "playtest", "run_dir": str(run_dir), "spec": given, "mission": "all", "first_seed": first_seed, "quiet": True}); wanted = (spec or {}).get("missions") or list(r.get("missions", {}))
    if not r["ok"]: return {"game_can_be_played": False}
    out = {"game_can_be_played": True, "keeps_to_the_rules": not r["problems"]}
    for m in wanted: c = r["missions"][m]; bad = " ".join(c["bad"]); out |= {f"{m}_can_be_won": "autopilot" not in bad, f"{m}_is_fair": "person" not in bad, f"{m}_needs_skill": "random" not in bad and "without" not in bad}
    return out


def overview(run_dir):
    """Every flight and playtest in order, for people."""
    out = []; begin = None
    for h in history(run_dir):
        begin = begin or h["at"]; when = f"{(h['at'] - begin) / 60:5.1f} min  {h['version'][:4]}"
        if h["kind"] == "flight": out.append(f"{when}  flight {h['file'][:3]}  {h['mission']}, {h['pilot']}, seed {h['seed']}: {h['outcome']}{' (' + h['reason'] + ')' if h['reason'] else ''}")
        elif h["kind"] == "review": out.append(f"{when}  art review  {h['mission']}: {h['share']:.0%}")
        else: out.append(f"{when}  playtest    {'PASSED' if h['passed'] else 'not yet'}  " + "  ".join(f"{m}: autopilot {c['perfect']['landed']:.0%}, person {c['human']['landed']:.0%}" for m, c in h["missions"].items()))
    return "\n".join(out) or "Nothing played yet."


# ---------- how it looks ----------
def look(world, mission, limit):
    """Pictures of the moments that matter: {moment: jpeg}."""
    shots = {"start screen": world.picture(88)}; f = world.fly(mission, 1, "perfect", limit); n = f["ticks"]; at = 0; tr = f["trace"]
    burning = [round(b["t"] * 30) for a, b in zip(tr, tr[1:]) if b["fuel"] < a["fuel"] and b["status"] == "flying"]
    near = lambda tick: min(burning, key=lambda b: abs(b - tick), default=tick)   # engines may be pulsed, and the picture should show the flame
    world.js("([m, k]) => __h.open(m, 1, k)", mission, f["keys"])
    for moment, tick in (("falling", 45), ("halfway", n // 2), ("landing burn", near(int(n * .75))), ("just above the ground", near(n - 45)), ("after landing", n + 75)):
        go = max(1, tick - at); world.js("([t]) => __h.replay(t)", go); at += go; shots[moment] = world.picture(88)
    f = world.fly(mission, 1, "idle", limit); world.js("([m, k]) => __h.open(m, 1, k)", mission, f["keys"]); world.js("([t]) => __h.replay(t)", f["ticks"] + 12); shots["crash"] = world.picture(88)
    return shots


def review(job, pw):
    from .critic import review as judge
    run_dir = Path(job["run_dir"]); spec = settings(job["spec"]); version = snapshot(run_dir); world = World(pw, run_dir / "play/versions" / version, spec["page"]); mission = job["mission"] if job["mission"] != "all" else (spec["looks"] or {}).get("mission", world.missions[0])
    if mission not in world.missions: raise GameError(f"no mission {mission!r}. game.missions has: {', '.join(world.missions)}")
    shots = look(world, mission, spec["flight_limit"]); world.b.close(); share, answers, advice = judge(shots, job["model"], job["settings"], 420, (spec["looks"] or {}).get("extra")); need = (spec["looks"] or {}).get("min", .8)
    d = run_dir / "play/reviews"; d.mkdir(exist_ok=True); name = f"{len(list(d.glob('*.json'))) + 1:03d}-{mission}-{round(share * 100)}"; sheet(list(shots.items()), d / f"{name}.jpg")
    (d / f"{name}.json").write_text(json.dumps({"version": version, "share": share, "answers": answers, "advice": advice}, indent=1)); old = [h for h in history(run_dir) if h["kind"] == "review" and h["mission"] == mission]
    remember(run_dir, kind="review", version=version, mission=mission, share=share, file=name)
    text = f"{'GOOD ENOUGH' if share >= need else 'NOT GOOD ENOUGH YET'}, version {version[:4]}: {share:.0%} of the questions got a yes, {need:.0%} is needed." + (f" Last time it was {old[-1]['share']:.0%}." if old else "")
    for m in shots:
        no = [a for a in answers if a["moment"] == m and not a["yes"]]; text += f"\n\n{m}: " + ("all good" if not no else "".join(f"\n  NO  {a['question']} {a['why']}" for a in no))
    return {"ok": True, "text": text + "\n\nWhat the reviewer would improve first:\n" + advice, "picture": str(d / f"{name}.jpg"), "share": share}


# ---------- film ----------
def film(job, pw):
    """Draws a recorded flight again, one picture per 1/30 s, whatever time that takes."""
    import imageio_ffmpeg
    run_dir = Path(job["run_dir"]); f = json.loads((run_dir / "play/flights" / f"{job['file']}.json").read_text()); world = World(pw, run_dir / "play/versions" / f["version"], f["page"])
    out = run_dir / "play/films"; out.mkdir(exist_ok=True); out = out / f"{job['file']}.mp4"
    p = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "image2pipe", "-framerate", "30", "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    world.js("([m, s, k]) => __h.open(m, s, k)", f["mission"], f["seed"], f["keys"]); p.stdin.write(world.picture(95))
    for i in range(f["ticks"] + 45):   # a second and a half more, for the explosion or the applause
        world.js("([n]) => __h.replay(n)", 1); p.stdin.write(world.picture(95))
    p.stdin.close(); p.wait(); world.b.close(); return {"ok": p.returncode == 0, "text": str(out)}


# ---------- starting it ----------
def start(job, timeout=None):
    """Runs a job in its own process and returns its answer. A game that hangs or breaks gives ok: False and the reason."""
    from .config import PORTS
    job = {**job, "run_dir": os.path.realpath(job["run_dir"]), "lmstudio": PORTS["lmstudio"]}; timeout = timeout or LIMITS[job["kind"]]
    p = subprocess.Popen([sys.executable, "-m", "harness.play"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try: out, err = p.communicate(json.dumps(job), timeout=timeout)
    except subprocess.TimeoutExpired: return {"ok": False, "text": f"The game did not finish within {timeout:.0f} s. Perhaps an endless loop, or step() is slow."}
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL); p.communicate()
    line = [l for l in out.splitlines() if l.startswith("RESULT")]
    if not line: raise RuntimeError("the playtester broke: " + err[-1500:])   # our fault, not the model's
    return json.loads(line[-1][6:])


def main():
    from playwright.sync_api import sync_playwright
    from .config import PORTS
    job = json.load(sys.stdin); PORTS["lmstudio"] = job["lmstudio"]
    with sync_playwright() as pw:
        try: r = {"flight": flight, "playtest": playtest, "review": review, "film": film}[job["kind"]](job, pw)
        except GameError as e: r = {"ok": False, "text": f"The game could not be played: {e}"}
    print("RESULT" + json.dumps(r))


if __name__ == "__main__": main()
