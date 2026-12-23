"""Video helpers, run with .venv-rec. media.py probe FILE"""
import json, re, subprocess, sys
import imageio_ffmpeg, numpy as np
FF = imageio_ffmpeg.get_ffmpeg_exe()
def probe(path):
    info = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
    v = re.search(r"Video: (\w+).*?(\d{3,5})x(\d{3,5}).*?([\d.]+) fps", info); a = re.search(r"Audio: (\w+)", info); d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
    if not v: return {}
    out = {"seconds": round(int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]), 2) if d else 0, "vcodec": v[1], "size": [int(v[2]), int(v[3])], "fps": float(v[4]), "acodec": a and a[1]}
    raw = subprocess.run([FF, "-v", "error", "-i", path, "-vf", "fps=2,scale=160:90,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    f = np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(int); out["frames"] = len(f)
    if len(f): out["blank_share"] = round(float(np.mean(f.std((1, 2)) < 4)), 3)
    if len(f) > 1: out["still_share"] = round(float(np.mean(np.abs(np.diff(f, axis=0)).max((1, 2)) < 6)), 3)
    if a:
        s = np.frombuffer(subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout, np.int16).astype(float)
        w = s[:len(s) // 1600 * 1600].reshape(-1, 1600); rms = np.sqrt((w ** 2).mean(1)) if len(w) else np.zeros(1)
        out["voiced_share"] = round(float((rms > 200).mean()), 3); out["end_quiet"] = bool(rms[-1:].max() < 600)
    return out
if __name__ == "__main__": print(json.dumps(probe(sys.argv[2])))
