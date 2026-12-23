r"""The agent, as a LangGraph graph.

    START -> agent -> tool -> (tool, until every call is done) -> tidy -> agent ...
                 \-> END when the model stops calling tools, or a limit is reached
                     (a game that has not passed its playtest goes back to the agent instead)

Every step is saved to SQLite before the next begins, so a run that is interrupted carries on where it stopped.
Tools run one per step: after a crash, at most one tool call is repeated."""
import json, os, time
from pathlib import Path
from typing import TypedDict

os.environ["LANGSMITH_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"   # nothing leaves this Mac
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from . import llm, play, tools
from .config import CFG, context

SYSTEM = """You are an autonomous agent working in a workspace folder. Use the tools to complete the task fully.
All paths are relative to the workspace. There is no network access and nobody can answer questions.
Check your own work before finishing. When the task is complete, reply with a short summary and no tool call; that ends the run."""


LONGEST_REPLY = 24_000   # tokens, for tasks with "play". A model that goes round in circles is stopped here instead of filling its whole context


class State(TypedDict):
    messages: list      # the conversation, in the chat API's own format
    pending: list       # tool calls still to run from the latest reply
    media: list         # screenshots, images and sounds opened since the latest reply
    turns: list         # measurements of each reply
    used: list          # name, outcome and time of each tool call
    speech: list        # what text_to_speech produced, for scoring
    trims: int
    active_s: float     # working time. Time spent interrupted does not count against the limit
    cut: int            # replies in a row that were stopped for being too long
    nudged_at: int      # tool calls made when the model was last told its game is not finished
    status: str         # empty while working, then why the run ended


def first_state(prompt, attachments=()):
    if attachments: prompt = [{"type": "text", "text": prompt}] + [{"type": "file", "path": str(p)} for p in attachments]
    return State(messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                 pending=[], media=[], turns=[], used=[], speech=[], trims=0, active_s=0.0, cut=0, nudged_at=-1, status="")


def forget_code(messages, keep):
    """For long builds: also drops old thinking, and old copies of files the model wrote, which it can read again. The latest replies stay whole."""
    out = [dict(m) for m in messages]; n = 0
    for m in [m for m in out if m["role"] == "assistant"][:-keep]:
        if m.get("reasoning_content"): m["reasoning_content"] = ""; n += 1
        calls = []
        for c in m.get("tool_calls") or []:
            try: a = json.loads(c["function"]["arguments"])
            except ValueError: a = None
            if isinstance(a, dict) and (big := [k for k, v in a.items() if isinstance(v, str) and len(v) > 600]):
                a = {**a, **{k: a[k][:120] + " ... [removed to save space; read the file to see what it holds now]" for k in big}}; c = {**c, "function": {**c["function"], "arguments": json.dumps(a)}}; n += 1
            calls.append(c)
        if calls: m["tool_calls"] = calls
    return out, n


def going_round(messages):
    """True when the latest call has been made, word for word, at least 3 times among the last 16 replies: the model is copying itself."""
    said = [json.dumps([c["function"] for c in m.get("tool_calls") or []]) for m in messages if m["role"] == "assistant"][-16:]
    return bool(said) and said[-1] != "[]" and said.count(said[-1]) >= 4


def break_pattern(messages):
    """Takes the repeated replies and their results out of the conversation, since a model that sees its own pattern keeps following it."""
    count = {}
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"): k = json.dumps([c["function"] for c in m["tool_calls"]]); count[k] = count.get(k, 0) + 1
    drop = {c["id"] for m in messages if m["role"] == "assistant" and m.get("tool_calls") and count[json.dumps([c["function"] for c in m["tool_calls"]])] >= 3 for c in m["tool_calls"]}
    return [m for m in messages if not (m["role"] == "tool" and m["tool_call_id"] in drop) and not (m["role"] == "assistant" and any(c["id"] in drop for c in m.get("tool_calls") or []))]


def shorten(messages, keep):
    """Shortens old tool output so a long run fits. The same rule for every model. The task itself (the first two messages) is never touched."""
    out = [dict(m) for m in messages]; n = 0
    for m in [m for m in out[2:] if isinstance(m["content"], list)][:-2]: m["content"] = "[older image or audio removed to save space]"; n += 1
    for m in [m for m in out if m["role"] == "tool"][:-keep]:
        if len(m["content"]) > 400: m["content"] = m["content"][:200] + "\n[older output removed to save space; run the tool again if needed]"; n += 1
    return out, n


def build(model, settings, tool_names, run_dir, limits, checkpointer, can=None, say=lambda s: None):
    box = tools.Toolbox(run_dir, tool_names, can, {"spec": limits.get("play"), "model": model, "settings": llm.quick(settings)}); specs = tools.schemas(tool_names); seconds = limits["minutes"] * 60

    def log(kind, **k):
        with open(Path(run_dir) / "transcript.jsonl", "a") as f: f.write(json.dumps({"at": round(time.time(), 2), "kind": kind, **k}) + "\n")

    def agent(s: State):
        t0 = time.time(); send = get_stream_writer()
        try: text, think, calls, m = llm.chat(model, s["messages"], specs, {**settings, **({"max_tokens": LONGEST_REPLY} if limits.get("play") else {})}, seconds - s["active_s"], lambda kind, piece: send({"kind": kind, "text": piece}))
        except (llm.ContextFull, llm.BadRequest) as e:
            log("error", error=str(e)); return {"status": "context_full" if isinstance(e, llm.ContextFull) else "api_error", "active_s": s["active_s"] + time.time() - t0}
        except llm.ServerTrouble as e: log("error", error=str(e)); raise
        log("model", text=text, reasoning=think, calls=calls, metrics=m)
        active = s["active_s"] + time.time() - t0
        say(f"  {active:5.0f}s  turn {len(s['turns']) + 1}: {m['output_tokens']} tokens at {m['decode_tps'] or '-'}/s -> {', '.join(c['name'] for c in calls) or m['finish']}")
        new = {"turns": s["turns"] + [m], "active_s": active}
        if m["finish"] == "deadline": return {**new, "status": "time_limit"}
        if m["finish"] == "length" and limits.get("play") and m["output_tokens"] >= LONGEST_REPLY * .98 and s.get("cut", 0) < 3:   # the long reply itself is left out, so it does not drag the model back in
            log("cut_off", tokens=m["output_tokens"])
            return {**new, "cut": s.get("cut", 0) + 1, "messages": s["messages"] + [{"role": "user", "content": "Your last reply was stopped because it ran very long without using a tool, so nothing from it was kept. Do not work it all out in your head: pick the simplest next step, do it with a tool now, and learn from the result."}]}
        if m["finish"] == "length": return {**new, "status": "context_full" if m["prompt_tokens"] + m["output_tokens"] > context(limits) * .99 else "output_truncated"}
        if not calls:
            left = play.unfinished(run_dir, limits["play"]) if limits.get("play") else None
            if not left or not text.strip(): return {**new, "status": "finished" if text.strip() else "empty_reply"}
            if s.get("nudged_at", -1) == len(s["used"]): return {**new, "status": "gave_up"}   # told already, and did nothing about it
            log("nudge", text=left)
            return {**new, "nudged_at": len(s["used"]), "messages": s["messages"] + [{"role": "assistant", "content": text, "reasoning_content": think}, {"role": "user", "content": f"The game is not finished yet. {left} Keep going with the tools."}]}
        reply = {"role": "assistant", "content": text, "reasoning_content": think,
                 "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]}
        return {**new, "messages": s["messages"] + [reply], "pending": calls, "cut": 0}

    def tool(s: State):
        c = s["pending"][0]; t0 = time.time(); kind, text = box.call(c["name"], c["arguments"]); dt = time.time() - t0
        log("tool", name=c["name"], result=kind, seconds=round(dt, 2), output=text)
        x = box.extra
        return {"pending": s["pending"][1:], "active_s": s["active_s"] + dt, "messages": s["messages"] + [{"role": "tool", "tool_call_id": c["id"], "content": text}],
                "used": s["used"] + [{"name": c["name"], "arguments": c["arguments"][:2000], "kind": kind, "seconds": round(dt, 2)}],
                "media": s["media"] + ([x["media"]] if "media" in x else []), "speech": s["speech"] + ([x["speech"]] if "speech" in x else [])}

    def tidy(s: State):
        """Hands over new images and sounds, keeps the conversation inside the context, and applies the limits."""
        msgs, trims = s["messages"], s["trims"]
        if s["media"]:   # images and sounds can only travel in a user message
            what = "Screenshot" if all("screenshots" in p for p in s["media"]) else "File"
            label = f"{what}s, in the order you asked for them:" if len(s["media"]) > 1 else f"{what}:"
            msgs = msgs + [{"role": "user", "content": [{"type": "text", "text": label}] + [{"type": "file", "path": p} for p in s["media"]]}]
        if s["turns"][-1]["prompt_tokens"] > context(limits) * CFG["trim_at"]:
            msgs, n = shorten(msgs, CFG["keep_results"])
            if limits.get("play"): msgs, k = forget_code(msgs, CFG["keep_results"]); n += k
            trims += n > 0
        if limits.get("play") and going_round(msgs):
            log("going_round", call=s["used"][-1]); msgs = break_pattern(msgs) + [{"role": "user", "content": "You have made the same calls again and again without changing anything, so those repeats were removed. You already know what they return. Decide on one concrete change, make it, and look at the result with view_page. If nothing important is left to change, run playtest and art_review."}]
        status = "time_limit" if s["active_s"] > seconds else "turn_limit" if len(s["turns"]) >= limits["max_turns"] else ""
        return {"messages": msgs, "media": [], "trims": trims, "status": status}

    g = StateGraph(State)
    g.add_node("agent", agent, retry_policy=RetryPolicy(max_attempts=3, initial_interval=5, retry_on=llm.ServerTrouble))
    g.add_node("tool", tool); g.add_node("tidy", tidy)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", lambda s: END if s["status"] else "tool" if s["pending"] else "tidy", ["tool", "tidy", END])
    g.add_conditional_edges("tool", lambda s: "tool" if s["pending"] else "tidy", ["tool", "tidy"])
    g.add_conditional_edges("tidy", lambda s: END if s["status"] else "agent", ["agent", END])
    return g.compile(checkpointer=checkpointer)


def run(graph, saver, thread, prompt, attachments=(), on_delta=lambda d: None):
    """Starts a run, or carries on with it if a checkpoint exists. Returns (final state, whether it was resumed)."""
    cfg = {"configurable": {"thread_id": thread}, "recursion_limit": 100_000}
    old = saver.get_tuple(cfg) is not None
    state = None
    for mode, x in graph.stream(None if old else first_state(prompt, attachments), cfg, stream_mode=["custom", "values"], durability="sync"):
        if mode == "custom": on_delta(x)
        else: state = x
    return state or graph.get_state(cfg).values, old
