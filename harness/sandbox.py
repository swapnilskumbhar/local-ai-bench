"""Run model-written code with no network, no writes outside its run folder, and no reads of the home folder."""
import os, signal, subprocess, time
from pathlib import Path

HOME = str(Path.home())
UV = f"{HOME}/.local/share/uv"
PY = f"{UV}/python/cpython-3.11-macos-aarch64-none/bin"

def profile(run_dir):
    return f'''(version 1)
(allow default)
(deny network*)
(deny appleevent-send)
(deny lsopen)
(deny signal (target others))
(deny file-write*)
(allow file-write* (subpath "{run_dir}/workspace") (subpath "{run_dir}/tmp") (subpath "/private/var/folders") (subpath "/dev"))
(deny file-read-data (subpath "{HOME}"))
(allow file-read-data (subpath "{run_dir}/workspace") (subpath "{run_dir}/tmp") (subpath "{UV}"))
'''

def run(argv, run_dir, timeout):
    run_dir = os.path.realpath(run_dir)
    ws, tmp = f"{run_dir}/workspace", f"{run_dir}/tmp"
    os.makedirs(tmp, exist_ok=True)
    env = {"PATH": f"{PY}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": tmp, "TMPDIR": tmp, "LANG": "en_US.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1"}
    t = time.time()
    p = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", profile(run_dir), *argv], cwd=ws, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    timed_out = False
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
    return {"exit_code": p.returncode, "timed_out": timed_out, "seconds": round(time.time() - t, 2),
            "output": out.decode("utf-8", "replace")}
