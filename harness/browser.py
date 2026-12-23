"""Headless browser for model-made pages: no network, fresh profile. Run with python -m harness.browser.
   serve PORT           local service, POST /run {"run_dir","html_path","script"}
   record TASK RUN_DIR   score the page and record the demo"""
import base64, hashlib, json, os, re, signal, subprocess, sys, tempfile, time, wave
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import imageio_ffmpeg
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parent.parent; RUNS = os.path.realpath(os.environ.get("HARNESS_RUNS") or ROOT / "runs"); URL = "http://app.local/"
GPU = ["--use-angle=metal", "--enable-gpu"]   # otherwise 3D is drawn by the processor, far too slowly

def open_page(b, ws, html, w=1280, h=720):
    ctx = b.new_context(viewport={"width": w, "height": h}); page = ctx.new_page(); log = []
    def route(r):
        p = os.path.realpath(os.path.join(ws, r.request.url[len(URL):].split("?")[0])) if r.request.url.startswith(URL) else ""
        if p.startswith(ws + "/") and os.path.isfile(p): r.fulfill(path=p)
        else:
            if not r.request.url.endswith("favicon.ico"): log.append("blocked or missing: " + r.request.url[:120])
            r.fulfill(status=404, body="")
    ctx.route("**/*", route)
    page.on("console", lambda m: log.append(f"{m.type}: {m.text}"[:400])); page.on("pageerror", lambda e: log.append(f"page error: {e}"[:400]))
    page.on("dialog", lambda d: d.dismiss()); page.set_default_timeout(4000); page.goto(URL + html); page.wait_for_timeout(400)
    return page, log

class Film:
    """Records the page through Chrome's screencast and writes an MP4 at 30 fps."""
    def __init__(self, page): self.f = []; self.page = page; self.c = page.context.new_cdp_session(page); self.c.on("Page.screencastFrame", self.on)
    def on(self, e): self.f.append((time.time(), e["data"])); self.c.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})
    def start(self): self.c.send("Page.startScreencast", {"format": "jpeg", "quality": 92}); self.t0 = time.time()
    def stop(self, out):
        self.page.wait_for_timeout(300); self.c.send("Page.stopScreencast"); end = time.time()
        with tempfile.TemporaryDirectory() as d:
            lst = []
            for i, (t, data) in enumerate(self.f):
                open(f"{d}/{i}.jpg", "wb").write(base64.b64decode(data)); nxt = self.f[i + 1][0] if i + 1 < len(self.f) else end
                lst.append(f"file '{d}/{i}.jpg'\nduration {max(nxt - t, .001):.4f}")
            open(f"{d}/l.txt", "w").write("\n".join(lst) + f"\nfile '{d}/{len(self.f)-1}.jpg'\n")
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{d}/l.txt", "-vf", "fps=30,scale=1280:720", "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", str(out)], check=True)

def webapp(b, ws, out):
    R = {}; page, log = open_page(b, ws, "index.html"); film = Film(page); film.start(); pause = lambda ms=500: page.wait_for_timeout(ms)
    def check(n, f):
        try: R[n] = bool(f())
        except Exception as e: R[n] = False; log.append(f"check {n}: {str(e)[:150]}")
    items = lambda: page.locator("#list > .item"); total = lambda: page.locator("#total").inner_text(); chart = lambda: page.locator("#chart").evaluate("e => e.tagName == 'CANVAS' ? e.toDataURL() : e.outerHTML + (e.querySelector('canvas')?.toDataURL() || '')")
    def add(d, a, c):
        page.fill("#desc", ""); page.locator("#desc").press_sequentially(d, delay=45); page.fill("#amount", a); page.select_option("#category", c); pause(350); page.click("#add"); pause(800)
    def adds():
        for x in (("Groceries", "42.50", "Food"), ("Train ticket", "18", "Travel"), ("Cinema", "12.25", "Fun")): add(*x)
        return items().count() == 3
    check("adds_expenses", adds); check("newest_first", lambda: "Cinema" in items().first.inner_text() and "Groceries" in items().last.inner_text())
    check("total_correct", lambda: "72.75" in total())
    def ch(): a = chart(); add("Desk lamp", "30", "Home"); return a != chart() and "102.75" in total()
    check("chart_updates", ch)
    def bad(d, a):
        n = items().count(); add(d, a, "Food"); return items().count() == n and page.locator("#error").is_visible() and page.locator("#error").inner_text().strip() != ""
    check("rejects_empty_description", lambda: bad("", "5")); check("rejects_bad_amount", lambda: bad("Nothing", "0") and bad("Refund", "-3"))
    def filt():
        page.select_option("#filter", "Travel"); pause(1200); vis = [t for t in items().all() if t.is_visible()]; ok = len(vis) == 1 and "Train" in vis[0].inner_text() and "102.75" in total(); page.select_option("#filter", "All"); pause(800); return ok
    check("filter_works", filt)
    def dele(): items().filter(has_text="Train ticket").locator(".delete").click(); pause(1000); return items().count() == 3 and "84.75" in total()
    check("delete_works", dele)
    def rel(): page.reload(); pause(1200); return items().count() == 3 and "84.75" in total()
    check("survives_reload", rel); film.stop(out)
    page.screenshot(path=str(out.with_suffix(".png"))); page.set_viewport_size({"width": 375, "height": 720}); pause()
    check("fits_phone", lambda: page.evaluate("document.documentElement.scrollWidth <= 376")); page.screenshot(path=str(out.with_name("phone.png")))
    R["no_page_errors"] = not any(l.startswith(("page error", "blocked")) for l in log); return R, log

def game(b, ws, out):
    """The same autopilot plays every model's game: it chases stars, then rocks, so both rules get shown."""
    R = {}; page, log = open_page(b, ws, "index.html"); film = Film(page); film.start(); held = None
    G = lambda: page.evaluate("() => { const g = window.game; return g && {state: g.state, score: g.score, lives: g.lives, basket: {...g.basket}, items: (g.items || []).map(i => ({type: i.type, x: i.x, y: i.y}))} }") or {}
    def hold(k):
        nonlocal held
        if k != held:
            if held: page.keyboard.up(held)
            if k: page.keyboard.down(k)
            held = k
    def play(want, avoid, secs, done):
        end = time.time() + secs; g = G()
        while time.time() < end and g.get("state") == "playing" and not done(g):
            bx, by, w = g["basket"]["x"], g["basket"]["y"], g["basket"]["width"]
            t = max((i for i in g["items"] if i["type"] == want and i["y"] < by), key=lambda i: i["y"], default=None)
            goal = t["x"] if t else 640
            for r in g["items"]:
                if avoid and r["type"] == avoid and 0 < by - r["y"] < 200 and abs(r["x"] - goal) < w * .75: goal = r["x"] + (w if goal >= r["x"] else -w)
            hold("ArrowRight" if goal > bx + 12 else "ArrowLeft" if goal < bx - 12 else None); page.wait_for_timeout(16); g = G()
        hold(None); return G()
    try:
        page.wait_for_timeout(2500); R["start_screen"] = G().get("state") == "start"; page.keyboard.press("Enter"); page.wait_for_timeout(500); g = G(); R["enter_starts"] = g.get("state") == "playing"; R["starts_clean"] = g.get("score") == 0 and g.get("lives") == 3
        x0 = g["basket"]["x"]; hold("ArrowRight"); page.wait_for_timeout(350); x1 = G()["basket"]["x"]; hold("ArrowLeft"); page.wait_for_timeout(500); x2 = G()["basket"]["x"]; hold(None); R["arrows_move_basket"] = x1 > x0 + 15 and x2 < x1 - 15
        g = play("star", "rock", 25, lambda g: g["score"] >= 100); R["stars_score_10"] = g["score"] >= 30 and g["score"] % 10 == 0; best = g
        g = play("rock", None, 40, lambda g: False); R["rocks_cost_lives"] = g["lives"] < best["lives"] or g["state"] == "over"; R["game_over"] = g["state"] == "over" and g["lives"] == 0
        page.wait_for_timeout(2000); R["final_score_shown"] = str(g["score"]) in page.evaluate("document.body.innerText") or page.locator("canvas").count() > 0
        page.keyboard.press("Enter"); page.wait_for_timeout(700); g = G(); R["enter_restarts"] = g["state"] == "playing" and g["lives"] == 3 and g["score"] <= 10
    except Exception as e: log.append(f"autopilot: {str(e)[:200]}")
    film.stop(out); page.screenshot(path=str(out.with_suffix(".png"))); R["no_page_errors"] = not any(l.startswith(("page error", "blocked")) for l in log)
    for n in ("start_screen", "enter_starts", "starts_clean", "arrows_move_basket", "stars_score_10", "rocks_cost_lives", "game_over", "final_score_shown", "enter_restarts"): R.setdefault(n, False)
    return R, log

def checker(R, log):
    def check(n, f):
        try: R[n] = bool(f())
        except Exception as e: R[n] = False; log.append(f"check {n}: {str(e)[:200]}")
    return check

def dashboard(b, ws, out):
    R = {}; page, log = open_page(b, ws, "dashboard.html"); film = Film(page); film.start(); check = checker(R, log); pause = lambda ms: page.wait_for_timeout(ms); pause(2500)
    A = json.loads((ROOT / "tasks/dashboard/answers.json").read_text()); num = lambda s: float(re.sub(r"[^\d.-]", "", s))
    # Numbers are judged by what the page shows. If a required id is missing, the closest named element is read instead, and only ids_as_asked fails.
    NEAR = {"revenue": '[id*="revenue" i]', "orders": '[id*="order" i]', "top-product": '[id*="product" i]:not([id*="chart" i])', "monthly": '[id*="month" i]', "products": '[id*="product" i][id*="chart" i]'}
    el = lambda i: page.locator(f"#{i}") if page.locator(f"#{i}").count() else page.locator(NEAR[i]).first
    shot = lambda i: el(i).screenshot(timeout=4000)
    def right(g):
        a = A[g]; d = page.evaluate("window.dash"); txt = lambda i: el(i).inner_text(timeout=4000)
        return {"revenue": abs(num(txt("revenue")) - a["revenue"]) < .006, "orders": num(txt("orders")) == a["orders"], "top_product": a["top"].lower() in txt("top-product").lower(),
                "monthly": all(abs(d["monthly"].get(k, 0) - v) < .006 for k, v in a["monthly"].items()) and abs(sum(d["monthly"].values()) - a["revenue"]) < .02}
    try: first = right("All")
    except Exception as e: first = {}; log.append(f"values: {e}")
    for k in ("revenue", "orders", "top_product", "monthly"): R[f"{k}_correct"] = first.get(k, False)
    seen = {}
    def regions():
        ok = True
        for g in ("North", "South", "East", "West"):
            page.select_option("#region", g); pause(1700); ok &= all(right(g).values()); seen[g] = (shot("monthly"), shot("products"))
        return ok
    check("every_region_correct", regions); check("charts_change_with_region", lambda: all(seen["North"][i] != seen["East"][i] for i in (0, 1)))
    def back(): page.select_option("#region", "All"); pause(1800); return all(right("All").values())
    check("back_to_all", back); check("fits_without_scrolling", lambda: page.evaluate("document.documentElement.scrollHeight <= 722 && document.documentElement.scrollWidth <= 1282"))
    check("ids_as_asked", lambda: all(page.locator(f"#{i}").count() == 1 for i in (*NEAR, "region")))
    film.stop(out); page.screenshot(path=str(out.with_suffix(".png"))); R["no_page_errors"] = not any(l.startswith(("page error", "blocked")) for l in log); return R, log

def solar(b, ws, out):
    import math
    R = {}; page, log = open_page(b, ws, "index.html"); film = Film(page); film.start(); check = checker(R, log); pause = lambda ms: page.wait_for_timeout(ms); ORDER = ["Mercury", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]
    S = lambda: page.evaluate("() => ({t: performance.now(), sun: {...window.solar.sun}, planets: window.solar.planets.map(p => ({name: p.name, x: p.x, y: p.y, r: p.r}))})")
    track = []
    def watch(ms):
        end = time.time() + ms / 1000
        while time.time() < end: track.append(S()); pause(50)
    def turned(tr):   # total angle each planet has moved, seen on screen
        o = {}
        for n in ORDER:
            a = [math.atan2(p["y"] - s["sun"]["y"], p["x"] - s["sun"]["x"]) for s in tr for p in s["planets"] if p["name"] == n]; o[n] = sum(abs(math.remainder(y - x, math.tau)) for x, y in zip(a, a[1:]))
        return o
    def moved(ms): a = S(); pause(ms); z = S(); return sum(math.hypot(p["x"] - q["x"], p["y"] - q["y"]) for p, q in zip(a["planets"], z["planets"]))
    speed = lambda v: page.locator("#speed").evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})) }", str(v))
    check("eight_planets", lambda: sorted(p["name"] for p in S()["planets"]) == sorted(ORDER)); check("planets_move", lambda: moved(1500) > 3)
    def order():
        speed(5); watch(7000); far = {n: max(math.hypot(p["x"] - s["sun"]["x"], p["y"] - s["sun"]["y"]) for s in track for p in s["planets"] if p["name"] == n) for n in ORDER[:4]}
        rest = [n["name"] for n in sorted(track[-1]["planets"], key=lambda p: ORDER.index(p["name"]))]; return rest == ORDER and all(far[a] < far[b] for a, b in zip(ORDER, ORDER[1:4]))
    check("inner_planets_in_order", order); check("inner_planets_faster", lambda: (lambda t: t["Mercury"] > t["Earth"] > t["Jupiter"] > 0)(turned(track)))
    check("stay_in_window", lambda: all(p["r"] <= p["x"] <= 1280 - p["r"] and p["r"] <= p["y"] <= 720 - p["r"] for s in track for p in s["planets"]))
    def sp(): speed(1); pause(300); a = moved(1200); speed(8); pause(300); b8 = moved(400) * 3; speed(1); return b8 > 2 * a
    check("speed_works", sp)
    def pz(): page.click("#pause"); pause(400); return moved(900) < .5
    check("pause_works", pz)
    def click():
        ok = 0
        for n in ("Earth", "Jupiter", "Saturn"):
            p = next(p for p in S()["planets"] if p["name"] == n); page.mouse.move(p["x"], p["y"], steps=12); page.mouse.click(p["x"], p["y"]); pause(1900); t = page.locator("#info").inner_text(); ok += n.lower() in t.lower() and len(t) > len(n) + 15 and page.locator("#info").is_visible()
        return ok == 3
    check("click_shows_planet", click)
    def res(): page.click("#pause"); pause(300); return moved(1500) > 3
    check("resume_works", res); speed(3); pause(3500); film.stop(out); page.screenshot(path=str(out.with_suffix(".png"))); R["no_page_errors"] = not any(l.startswith(("page error", "blocked")) for l in log); return R, log

WORDS = """() => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
 while (w.nextNode()) { const n = w.currentNode, e = n.parentElement; if (!n.textContent.trim() || e.closest('script,style,title,defs')) continue;
  let o = 1, hid = false; for (let p = e; p; p = p.parentElement) { const c = getComputedStyle(p); o *= +c.opacity; if (c.display == 'none' || c.visibility == 'hidden') hid = true }
  o *= e.closest('svg') ? +getComputedStyle(e).fillOpacity : 1; if (hid || o < .6) continue;
  const r = document.createRange(); r.selectNodeContents(n); for (const b of r.getClientRects()) if (b.width > 2 && b.height > 2) out.push({s: n.textContent.trim().slice(0, 60), x: b.left, y: b.top, w: b.width, h: b.height}) } return out }"""

def webexplainer(b, ws, out):
    run_dir = out.parent.parent; ctx = json.loads((run_dir / "ctx.json").read_text()); R = {}; page, log = open_page(b, ws, "explainer.html"); check = checker(R, log); seek = lambda t: page.evaluate("t => window.seek(t)", t)
    try: dur = float(page.evaluate("window.duration")); seek(0)
    except Exception as e: dur = 0; log.append(f"seek: {str(e)[:200]}")
    R["length_25_to_45s"] = 25 <= dur <= 45.05; wav = Path(ws) / "narration.wav"; wl = 0
    try:
        with wave.open(str(wav)) as w: wl = w.getnframes() / w.getframerate()
    except Exception as e: log.append(f"narration: {e}")
    R["narration_from_tts"] = wav.exists() and hashlib.sha256(wav.read_bytes()).hexdigest() in ctx["tts_hashes"]; R["narration_fits"] = dur > 0 and dur * .6 <= wl <= dur + .05
    words = lambda s: set(re.findall(r"[a-z']+", s.lower())); sp = Path(ws) / "script.txt"; sc = words(sp.read_text()) if sp.exists() else set(); R["narration_matches_script"] = len(sc) > 25 and len(sc & words(" ".join(ctx["tts_texts"]))) / len(sc) > .9
    if not dur or dur > 120: return {**R, **{k: False for k in ("captions_throughout", "text_big_enough", "text_inside_frame", "text_never_overlaps", "same_picture_for_same_time", "picture_keeps_moving", "no_page_errors")}}, log
    small, cut, over, has, bad = {}, {}, {}, [], []
    ts = [i * .5 for i in range(int(dur * 2))]
    for t in ts:
        try: seek(t); L = page.evaluate(WORDS)
        except Exception as e: log.append(f"page error at {t}: {str(e)[:150]}"); break
        L = [a for a in L if a["x"] + a["w"] > 0 and a["x"] < 1280 and a["y"] + a["h"] > 0 and a["y"] < 720]; has.append(any(len(a["s"]) > 7 for a in L))
        for a in L:
            if a["h"] < 19.5: small.setdefault(a["s"], []).append(t)
            if a["x"] < -2 or a["y"] < -2 or a["x"] + a["w"] > 1282 or a["y"] + a["h"] > 722: cut.setdefault(a["s"], []).append(t)
        for i, a in enumerate(L):
            for c in L[i + 1:]:
                ox = min(a["x"] + a["w"], c["x"] + c["w"]) - max(a["x"], c["x"]); oy = min(a["y"] + a["h"], c["y"] + c["h"]) - max(a["y"], c["y"])
                if ox > 4 and oy > .35 * min(a["h"], c["h"]): over.setdefault(f"{a['s']} / {c['s']}", []).append(t)
    long = lambda d: {k: v for k, v in d.items() if len(v) >= 3}   # half-second samples: ignores quick transitions
    for n, d in (("too small", small), ("cut off", cut), ("overlap", over)):
        for k, v in long(d).items(): log.append(f"{n}: {k!r} from {v[0]} to {v[-1]} s")
    third = max(1, len(has) // 3); R["captions_throughout"] = len(has) == len(ts) and all(sum(has[i * third:(i + 1) * third]) >= third * .5 for i in range(3))
    R["text_big_enough"], R["text_inside_frame"], R["text_never_overlaps"] = (bool(has) and not long(d) for d in (small, cut, over))
    def same():   # ignores differences nobody could see: under 0.05% of pixels, or tiny colour shifts
        import io, numpy as np; from PIL import Image
        g = lambda: np.array(Image.open(io.BytesIO(page.screenshot())).convert("RGB")).astype(int)
        seek(dur * .4); a = g(); seek(dur * .8); seek(2); seek(dur * .4); return (np.abs(a - g()).max(2) > 12).mean() < .0005
    check("same_picture_for_same_time", same); n = int(dur * 24)
    with tempfile.TemporaryDirectory() as d:
        def part(k):
            with sync_playwright() as p:
                bb = p.chromium.launch(); pg, _ = open_page(bb, ws, "explainer.html")
                for i in range(k, n, 4): pg.evaluate("t => window.seek(t)", i / 24); pg.screenshot(path=f"{d}/{i:05d}.jpg", type="jpeg", quality=93)
                bb.close()
        def film():
            with ThreadPoolExecutor(4) as ex: list(ex.map(part, range(4)))
            snd = ["-i", str(wav)] if wl else []; subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-framerate", "24", "-i", f"{d}/%05d.jpg", *snd, "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", *(["-c:a", "aac", "-af", "apad", "-t", f"{n / 24:.3f}"] if wl else []), str(out)], check=True); return True
        check("recorded", film)
    from harness.media import probe
    R["picture_keeps_moving"] = R.pop("recorded") and (lambda m: m["still_share"] < .4 and m["blank_share"] < .15)(probe(str(out)))
    R["no_page_errors"] = not any(l.startswith(("page error", "blocked")) for l in log); return R, log

PAGE = {"dashboard": "dashboard.html", "webexplainer": "explainer.html"}

def record(task, run_dir):
    run_dir = Path(os.path.realpath(run_dir)); ws = str(run_dir / "workspace"); out = run_dir / "recording"; out.mkdir(exist_ok=True)
    if not os.path.isfile(ws + "/" + PAGE.get(task, "index.html")): return {"page_exists": False}
    with sync_playwright() as p:
        b = p.chromium.launch(); R, log = {"webapp": webapp, "game": game, "dashboard": dashboard, "solar": solar, "webexplainer": webexplainer}[task](b, ws, out / "demo.mp4"); b.close()
    (out / "browser.log").write_text("\n".join(log)); return {"page_exists": True, **R}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): self.reply(200, {"ok": True})
    def reply(self, code, o):
        b = json.dumps(o).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        r = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); ws = os.path.realpath(os.path.join(r["run_dir"], "workspace"))
        if not ws.startswith(RUNS + "/") or not os.path.isfile(os.path.join(ws, r["html_path"])): return self.reply(400, {"error": f"no such page: {r['html_path']}"})
        # Each page gets its own process, so one stuck in an endless loop can be stopped without taking the service down.
        p = subprocess.Popen([sys.executable, "-m", "harness.browser", "once"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try: out, err = p.communicate(json.dumps({**r, "ws": ws}), timeout=60)
        except subprocess.TimeoutExpired: os.killpg(p.pid, signal.SIGKILL); p.communicate(); return self.reply(200, {"ok": False, "error": "the page stopped responding, perhaps because of an endless loop", "console": []})
        line = [l for l in out.splitlines() if l.startswith("RESULT")]
        self.reply(200, json.loads(line[-1][6:]) if line else {"ok": False, "error": "the browser failed: " + err[-500:], "console": []})

def once(r):
    out = {"ok": True}; log = []
    with sync_playwright() as p:
        b = p.chromium.launch(args=GPU if r.get("gpu") else [])
        try:
            page, log = open_page(b, r["ws"], r["html_path"])
            if r.get("script"):
                out["result"] = page.evaluate("async ([s, ms]) => await Promise.race([(new (Object.getPrototypeOf(async function(){}).constructor)(s))(), new Promise((_, no) => setTimeout(() => no(new Error('script took over 30 s')), ms))])", [r["script"], 30000])
            if r.get("shot"): page.wait_for_timeout(350); out["jpeg"] = base64.b64encode(page.screenshot(type="jpeg", quality=80)).decode(); out.pop("result", None)
        except Exception as e: out = {"ok": False, "error": str(e)[:1500]}
        finally: b.close()
    return {**out, "console": log[-40:]}

if __name__ == "__main__":
    if sys.argv[1] == "serve": HTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()
    elif sys.argv[1] == "once": print("RESULT" + json.dumps(once(json.load(sys.stdin))))
    else: print("RESULT" + json.dumps(record(sys.argv[2], sys.argv[3])))
