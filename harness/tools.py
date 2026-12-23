"""The tools a model can use. Arguments are checked with Pydantic, and each task only gets the tools it needs."""
import base64, hashlib, json, os, time, urllib.error
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import play, sandbox, search
from .config import url
from .llm import media_kind, post

MAX_OUT = 12000   # characters of tool output a model gets to see


class Args(BaseModel): model_config = ConfigDict(extra="forbid")
class ReadFile(Args): path: str
class WriteFile(Args): path: str; content: str
class EditFile(Args): path: str; old_text: str; new_text: str
class RunCommand(Args): command: str
class Speak(Args): text: str; output_path: str
class OpenMedia(Args): path: str
class Page(Args): html_path: str; script: str = ""
class TestFlight(Args): mission: str; pilot: Literal["self", "autopilot", "human", "idle"] = "self"; seed: int = 1
class Playtest(Args): mission: str = "all"
class ArtReview(Args): mission: str = "all"
class Query(Args): query: str

# name: (arguments, description, what the task or model must have)
SPECS = {
    "read_file": (ReadFile, "Read a text file.", None),
    "write_file": (WriteFile, "Create or overwrite a text file.", None),
    "edit_file": (EditFile, "Replace old_text, which must occur exactly once in the file, with new_text.", None),
    "run_command": (RunCommand, "Run a bash command in the workspace (120 s limit). python3 is available.", None),
    "text_to_speech": (Speak, "Generate spoken audio from text and save it as a WAV file in the workspace.", "tts"),
    "browser_run": (Page, "Open an HTML file from the workspace in a fresh 1280x720 browser page, optionally run JavaScript in it (the body of an async function; use return to get a value back), and return the result and console messages. There is no network.", "browser"),
    "view_page": (Page, "Open an HTML file from the workspace in a fresh 1280x720 browser page, optionally run JavaScript in it first (the body of an async function), then take a screenshot, which is shown to you as an image.", "view"),
    "open_media": (OpenMedia, "Open an image (jpg, png, webp) or audio file (wav, mp3) from the workspace, which is then given to you to see or hear.", "media"),
    "test_flight": (TestFlight, "Fly one mission of your game and get a report of what happened, with pictures. pilot is self (a fresh copy of you plays, seeing only the screen and controls; takes a few minutes), autopilot (your game.autopilot()), human (your autopilot with slow reactions and mistakes, as in playtest) or idle (no keys). The same seed gives the same conditions.", "play"),
    "playtest": (Playtest, "Check that the game keeps to the rules, then let many simulated players fly it and compare how often they land with the targets. mission is all, or one mission id.", "play"),
    "art_review": (ArtReview, "Let a strict art director, who has not seen your code, look at pictures of your game from the start screen to the landing and the crash. Returns what is wrong with each picture and what to improve first.", "looks"),
    "search_text": (Query, "Look something up on Wikipedia. Use a few plain words. Returns the passages that fit best.", "search"),
    "search_photos": (Query, "Find real photos on Wikimedia Commons. Use two to four plain words. Shows you up to 4 photos and saves them in reference/.", "photos"),
}


def names_for(task, can):
    has = {None, *(k for k in ("tts", "browser", "play", "search") if task.get(k)), *(["photos"] if task.get("search") and can["image"] else []), *(["looks"] if (task.get("play") or {}).get("looks") else []), *(["view"] if task.get("browser") and can["image"] else []), *(["media"] if task.get("media") and (can["image"] or can["audio"]) else [])}
    return [n for n, (_, _, need) in SPECS.items() if need in has]


def schemas(names):
    out = []
    for n in names:
        args, desc, _ = SPECS[n]; s = args.model_json_schema()
        props = {k: {"type": v["type"]} for k, v in s["properties"].items()}
        out.append({"type": "function", "function": {"name": n, "description": desc, "parameters": {"type": "object", "properties": props, "required": s.get("required", [])}}})
    return out


class Toolbox:
    def __init__(self, run_dir, names, can=None, player=None):
        self.player = player or {}   # for games: the task's play settings, and the model that flies
        self.run_dir = Path(os.path.realpath(run_dir)); self.ws = self.run_dir / "workspace"; self.names = names; self.can = can or {}
        self.extra = {}   # what the last call produced besides text: an image or sound, or a record of speech

    def path(self, p):
        q = Path(os.path.realpath(self.ws / p))
        if not q.is_relative_to(self.ws): raise ValueError("path is outside the workspace")
        return q

    def read_file(self, a): return True, self.path(a.path).read_text()

    def write_file(self, a):
        p = self.path(a.path); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(a.content)
        return True, f"wrote {len(a.content)} characters"

    def edit_file(self, a):
        p = self.path(a.path); s = p.read_text(); n = s.count(a.old_text)
        if n != 1: raise ValueError(f"old_text occurs {n} times, expected exactly 1")
        p.write_text(s.replace(a.old_text, a.new_text)); return True, "edited"

    def run_command(self, a):
        r = sandbox.run(["/bin/bash", "-c", a.command], str(self.run_dir), 120)
        return r["exit_code"] == 0, f"exit code {r['exit_code']}{' (timed out)' if r['timed_out'] else ''}, {r['seconds']} s\n{r['output']}"

    def text_to_speech(self, a):
        p = self.path(a.output_path)
        for i in range(60):   # the speech service restarts itself now and then to free memory
            try: b = post(url("tts") + "/tts", {"text": a.text}, 600).read(); break
            except urllib.error.HTTPError: raise
            except OSError:
                if i == 59: raise
                time.sleep(1)
        p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b)
        self.extra = {"speech": {"hash": hashlib.sha256(b).hexdigest(), "text": a.text}}
        return True, f"saved {a.output_path}, {(len(b) - 44) / 48000:.2f} s of audio"

    def browser_run(self, a, shot=False):
        r = json.load(post(url("browser") + "/run", {"run_dir": str(self.run_dir), "html_path": a.html_path, "script": a.script, "shot": shot, "gpu": "playtest" in self.names}, 120))
        if img := r.pop("jpeg", None):
            d = self.run_dir / "screenshots"; d.mkdir(exist_ok=True); f = d / f"{len(list(d.iterdir())) + 1:04d}.jpg"
            f.write_bytes(base64.b64decode(img)); self.extra = {"media": str(f)}; r["screenshot"] = "shown in the next message"
        return r["ok"], json.dumps(r, indent=1)

    def played(self, r):
        if r.get("picture") and self.can.get("image"): self.extra = {"media": r["picture"]}; r["text"] += "\n\nThe pictures are in the next message."
        return r["ok"], r["text"]

    def test_flight(self, a):
        return self.played(play.start({"kind": "flight", "run_dir": str(self.run_dir), "spec": self.player.get("spec"), "mission": a.mission, "seed": a.seed, "pilot": a.pilot,
                                       "model": self.player.get("model"), "settings": self.player.get("settings", {}), "can_see": bool(self.can.get("image"))}))

    def playtest(self, a): return self.played(play.start({"kind": "playtest", "run_dir": str(self.run_dir), "spec": self.player.get("spec"), "mission": a.mission}))

    def search_text(self, a): return True, search.articles(self.run_dir, a.query)

    def search_photos(self, a):
        text, picture = search.photos(self.run_dir, a.query)
        if picture: self.extra = {"media": picture}; text += "\nThe photos are in the next message."
        return True, text

    def art_review(self, a):
        return self.played(play.start({"kind": "review", "run_dir": str(self.run_dir), "spec": self.player.get("spec"), "mission": a.mission, "model": self.player.get("model"), "settings": self.player.get("settings", {})}))

    def view_page(self, a): return self.browser_run(a, shot=True)

    def open_media(self, a):
        p = self.path(a.path); kind = media_kind(p)
        if not p.is_file(): raise ValueError(f"no such file: {a.path}")
        if not kind: raise ValueError("not an image or audio file that can be opened")
        if not self.can.get(kind): raise ValueError(f"this model cannot take in {kind}")
        d = self.run_dir / "opened"; d.mkdir(exist_ok=True); f = d / f"{len(list(d.iterdir())) + 1:04d}{p.suffix.lower()}"
        f.write_bytes(p.read_bytes()); self.extra = {"media": str(f)}   # a copy: the model may change the original later
        return True, f"{a.path} is in the next message"

    def call(self, name, arguments):
        """Returns (kind, text). 'malformed' is a call that could not be understood, 'failed' is a tool that ran and failed."""
        self.extra = {}
        if name not in self.names: return "malformed", f"error: unknown tool {name}"
        try: a = SPECS[name][0].model_validate_json(arguments or "{}")
        except ValidationError as e: return "malformed", "error: " + "; ".join(f"{'.'.join(map(str, x['loc'])) or 'arguments'}: {x['msg']}" for x in e.errors())
        try: ok, text = getattr(self, name)(a)
        except urllib.error.HTTPError as e: return "failed", f"error: {e.read().decode(errors='replace')[:500]}"
        except Exception as e: return "failed", f"error: {type(e).__name__}: {e}"
        if len(text) > MAX_OUT: text = text[:MAX_OUT // 2] + f"\n... [{len(text) - MAX_OUT} characters cut] ...\n" + text[-MAX_OUT // 2:]
        return ("ok" if ok else "failed"), text
