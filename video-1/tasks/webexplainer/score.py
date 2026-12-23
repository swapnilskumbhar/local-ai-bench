import json, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent.parent
def score(run_dir, ctx):
    r = subprocess.run([str(ROOT / ".venv-rec/bin/python"), str(ROOT / "browser.py"), "record", "webexplainer", str(run_dir)], capture_output=True, text=True, timeout=300)
    line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
    if not line: raise RuntimeError(r.stderr[-1500:])
    return json.loads(line[-1][6:])
