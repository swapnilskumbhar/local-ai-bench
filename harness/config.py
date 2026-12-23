"""Settings from config.toml, and the tasks folder."""
import hashlib, json, os, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = tomllib.loads((ROOT / "config.toml").read_text())
RUNS = Path(os.path.realpath(os.environ.get("HARNESS_RUNS") or ROOT / "runs"))
LMS = str(Path(CFG["lms"]).expanduser())
PORTS = CFG["ports"]

# Raise this when a change to the harness could change how well models do.
# Results from different versions are never mixed on the leaderboard.
HARNESS_VERSION = "1"


def context(task=None):
    """Tokens of context for a task. A task can ask for more than the usual amount in its task.json."""
    return (task or {}).get("context", CFG["context"])


PLAY_RULES = ROOT / "harness/play_contract.md"


def url(service):
    return f"http://127.0.0.1:{PORTS[service]}"


def all_tasks():
    return sorted(p.parent.name for p in (ROOT / "tasks").glob("*/task.json"))


def load_task(name):
    folder = ROOT / "tasks" / name
    if not (folder / "task.json").exists():
        raise SystemExit(f"Unknown task '{name}'. Tasks: {', '.join(all_tasks())}")
    task = {"name": name, "folder": folder, "prompt": (folder / "prompt.md").read_text(), **json.loads((folder / "task.json").read_text())}
    if task.get("play"): task["prompt"] += PLAY_RULES.read_text()   # how the harness will play the game
    return task


def version(task_name):
    """Changes when the harness version, the settings that affect models, or anything in the task changes."""
    h = hashlib.sha256(HARNESS_VERSION.encode())
    h.update(json.dumps([CFG[k] for k in ("context", "trim_at", "keep_results", "reasoning")]).encode())
    folder = ROOT / "tasks" / task_name
    if load_task(task_name).get("play"): h.update(PLAY_RULES.read_bytes())
    for f in sorted(folder.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.name != ".DS_Store":
            h.update(str(f.relative_to(folder)).encode() + f.read_bytes())
    return h.hexdigest()[:10]
