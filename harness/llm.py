"""Streams one reply from LM Studio and measures it.
This is a small client of our own because LangChain's chat models drop the reasoning text and the exact timings."""
import base64, json, time, urllib.error, urllib.request
from pathlib import Path

from .config import CFG, url


class ContextFull(Exception): pass
class BadRequest(Exception): pass          # the server refused the request: trying again will not help
class ServerTrouble(Exception): pass       # crash, dropped connection or 5xx: worth trying again


def post(address, body, timeout):
    req = urllib.request.Request(address, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def settings_for(info):
    """Request settings for a model, from config.toml and what LM Studio says the model can do."""
    s = dict(CFG.get("sampling", {}).get(info["key"], {}))
    levels = ((info.get("capabilities") or {}).get("reasoning") or {}).get("allowed_options") or []
    ladder = ["low", "medium", "high", "xhigh"]
    want = CFG["reasoning"]
    if want in levels: s["reasoning_effort"] = want
    elif near := [l for l in ladder if l in levels]: s["reasoning_effort"] = min(near, key=lambda l: abs(ladder.index(l) - ladder.index(want)))
    elif "on" in levels: s["reasoning_effort"] = "on"
    return s


def quick(settings):
    """The same settings with little thinking, for a pilot that makes a decision every half second of the game."""
    return {**settings, "reasoning_effort": "low"} if settings.get("reasoning_effort") not in (None, "on") else settings


MEDIA = {".jpg": ("image", "jpeg"), ".jpeg": ("image", "jpeg"), ".png": ("image", "png"), ".webp": ("image", "webp"), ".wav": ("audio", "wav"), ".mp3": ("audio", "mp3")}


def media_kind(path):
    """'image', 'audio' or None, from the file's ending."""
    return MEDIA.get(Path(path).suffix.lower(), (None,))[0]


def abilities(info):
    """What a model can take in. LM Studio reports vision. Audio, or a correction, can be set under [abilities] in config.toml."""
    c = info.get("capabilities") or {}
    return {"image": bool(c.get("vision")), "audio": bool(c.get("audio")), "tools": bool(c.get("trained_for_tool_use")), **CFG.get("abilities", {}).get(info["key"], {})}


def with_media(messages):
    """Images and audio are kept as files, so checkpoints stay small. They are put into the request here."""
    def part(p):
        if p["type"] != "file": return p
        kind, fmt = MEDIA[Path(p["path"]).suffix.lower()]; data = base64.b64encode(Path(p["path"]).read_bytes()).decode()
        return {"type": "image_url", "image_url": {"url": f"data:image/{fmt};base64,{data}"}} if kind == "image" else {"type": "input_audio", "input_audio": {"data": data, "format": fmt}}
    return [{**m, "content": [part(p) for p in m["content"]]} if isinstance(m["content"], list) else m for m in messages]


def classify(text, code=None):
    if "context" in text.lower() and any(w in text.lower() for w in ("length", "overflow", "exceed", "full")): return ContextFull(text)
    return BadRequest(text) if code and 400 <= code < 500 else ServerTrouble(text)


def chat_retry(ask, tries=3):
    """For callers outside the main graph, which has its own retries."""
    for i in range(tries):
        try: return ask()
        except ServerTrouble:
            if i == tries - 1: raise
            time.sleep(2)


def chat(model, messages, tools, settings, seconds_left, on_delta=lambda kind, text: None):
    """Returns (text, reasoning, tool calls, metrics). on_delta gets each piece as it arrives: 'text', 'reasoning' or 'tool'."""
    body = {"model": model, "messages": with_media(messages), **({"tools": tools} if tools else {}), "stream": True, "stream_options": {"include_usage": True}, **settings}
    t0 = time.time(); first = last = finish = None; text = think = ""; calls = {}; usage = {}
    try:
        with post(url("lmstudio") + "/v1/chat/completions", body, 600) as resp:
            for line in resp:
                if line.startswith(b"data: ") and line.strip() != b"data: [DONE]":
                    d = json.loads(line[6:])
                    if "error" in d: raise classify(str(d["error"]))
                    usage = d.get("usage") or usage
                    for c in d.get("choices", []):
                        finish = c.get("finish_reason") or finish; x = c.get("delta", {})
                        if x.get("content") or x.get("reasoning_content") or x.get("tool_calls"):
                            last = time.time(); first = first or last
                        text += x.get("content") or ""; think += x.get("reasoning_content") or ""
                        if x.get("content"): on_delta("text", x["content"])
                        if x.get("reasoning_content"): on_delta("reasoning", x["reasoning_content"])
                        for tc in x.get("tool_calls") or []:
                            k = calls.setdefault(tc["index"], {"id": "", "name": "", "arguments": ""}); f = tc.get("function", {})
                            k["id"] = tc.get("id") or k["id"]; k["name"] += f.get("name") or ""; k["arguments"] += f.get("arguments") or ""
                            on_delta("tool", (f.get("name") or "") + (f.get("arguments") or ""))
                if time.time() - t0 > seconds_left: finish = "deadline"; break
    except urllib.error.HTTPError as e: raise classify(f"HTTP {e.code}: {e.read().decode(errors='replace')[:1000]}", e.code) from e
    except (OSError, ValueError) as e: raise ServerTrouble(repr(e)) from e
    if finish is None: raise ServerTrouble("the reply stopped before it was complete")
    out = usage.get("completion_tokens", 0); span = (last - first) if first else 0
    return text, think, [calls[i] for i in sorted(calls)], {
        "ttft_s": round(first - t0, 3) if first else None, "total_s": round(time.time() - t0, 3), "finish": finish,
        "prompt_tokens": usage.get("prompt_tokens") or 0, "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"), "output_tokens": out,
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "decode_tps": round((out - 1) / span, 2) if out > 20 and span > 0 else None}
