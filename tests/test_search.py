import io, json
import pytest
from harness import graph, search, tools

def test_only_known_sites():
    for bad in ("http://en.wikipedia.org/x", "https://example.com/", "https://en.wikipedia.org.evil.com/", "file:///etc/passwd"):
        with pytest.raises(ValueError): search.get(bad)

def test_photos_are_saved_logged_and_shown(run_dir, monkeypatch):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (900, 600), "red").save(b, "PNG"); asked = []
    def get(address, **k):
        if "api.php" not in address: return b.getvalue()
        asked.append(k["gsrsearch"]); return json.dumps({} if len(asked) == 1 else {"query": {"pages": {"1": {"index": 1, "title": "File:Ship.jpg", "imageinfo": [{"url": "https://upload.wikimedia.org/a.png", "extmetadata": {"Artist": {"value": "<b>Ann</b>"}, "LicenseShortName": {"value": "CC0"}}}]}}}})
    monkeypatch.setattr(search, "get", get); box = tools.Toolbox(run_dir, ["search_photos"], {"image": True}); kind, text = box.call("search_photos", '{"query": "ship landing burn"}')
    assert kind == "ok" and asked == ["ship landing burn filetype:bitmap", "ship landing filetype:bitmap"] and "reference/photo01.jpg" in text and (run_dir / "workspace/reference/photo01.jpg").exists() and box.extra["media"]
    assert json.loads((run_dir / "searches.jsonl").read_text())["found"][0]["author"] == "Ann"

def test_only_search_tasks_can_search():
    can = {"image": True, "audio": False}; assert "search_text" not in tools.names_for({"play": {}, "browser": True}, can) and {"search_text", "search_photos"} <= set(tools.names_for({"search": True}, can)) and "search_photos" not in tools.names_for({"search": True}, {"image": False, "audio": False})

def test_circles_are_noticed_and_removed():
    def turn(i, cmd): return [{"role": "assistant", "content": "look again", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "run_command", "arguments": cmd}}]}, {"role": "tool", "tool_call_id": f"c{i}", "content": "same"}]
    start = [{"role": "system", "content": ""}, {"role": "user", "content": "go"}, *turn(99, "useful")]; msgs = start + [m for i in range(9) for m in turn(i, "abc"[i % 3])]
    assert not graph.going_round(msgs) and graph.going_round(msgs + turn(9, "a")) and graph.break_pattern(msgs + turn(9, "a")) == start

def test_waits_when_asked_to_slow_down(monkeypatch):
    import urllib.error
    slept, tries = [], []
    class Opener:
        def open(self, req, timeout):
            tries.append(1)
            if len(tries) == 1: raise urllib.error.HTTPError(req.full_url, 429, "slow down", {"Retry-After": "7"}, None)
            return io.BytesIO(b"fine")
    monkeypatch.setattr(search.urllib.request, "build_opener", lambda *a: Opener()); monkeypatch.setattr(search.time, "sleep", slept.append)
    assert search.get("https://en.wikipedia.org/x") == b"fine" and 7 in slept
