r"""The model flies its own game, as a small LangGraph graph.

    START -> look -> decide -> act -> look ...
                \-> debrief -> END when the flight is over

The pilot is a fresh conversation that has never seen the code: it gets the screen, the HUD and the list of controls.
The game stands still while it thinks. Each decision is a new short prompt, so a long flight never fills the context.
Nothing is checkpointed: if the harness is interrupted during a flight, that flight is simply flown again."""
import base64, json, time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import llm

HOLD = 15            # ticks of 1/30 s that each decision lasts
PICTURE_EVERY = 4    # decisions between screenshots
REMEMBER = 8         # earlier decisions the pilot is reminded of
THINK_LIMIT = 3000   # tokens per decision
FLIGHT_LIMIT = 330   # seconds of real time

SYSTEM = """You are playing a game you have never seen before. Mission: {mission}. Try to land safely, or to complete the catch if you control a tower.
The controls:
{controls}
The game is paused while you decide. Each time, call `hold` with the keys to hold for the next {secs} s (an empty list to touch nothing) and a note of at most 12 words saying why.
Holding a key keeps working until you leave it out. Things keep moving after you let go, so act early. Decide quickly."""
def tool(names): return [{"type": "function", "function": {"name": "hold", "description": "Hold these keys for the next moment of the game.", "parameters": {"type": "object", "properties": {"keys": {"type": "array", "items": {"type": "string", "enum": names}}, "note": {"type": "string"}}, "required": ["keys", "note"]}}}]


class Flight(TypedDict):
    now: dict        # the latest state of the game
    log: list        # {"t", "keys", "note", "hud"} for each decision
    picture: str     # the latest screenshot, base64, or "" when this decision goes without
    missed: int      # replies that were not a usable decision
    keys: list
    note: str
    debrief: str


def hud(s): return ", ".join(f"{k}: {v}" for k, v in s["hud"].items()) or "nothing"


def fly(world, job, controls, limit):
    """Returns (flight, notes, debrief)."""
    allowed = {c["key"].lower(): c["key"] for c in controls}; ends = time.time() + FLIGHT_LIMIT; mission, seed = job["mission"], job["seed"]
    system = SYSTEM.format(mission=mission, secs=HOLD / 30, controls="\n".join(f"- {c['key']}: {c['does']}" for c in controls))

    def ask(text, picture, tools):
        content = [{"type": "text", "text": text}] + ([{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{picture}"}}] if picture else [])
        return llm.chat(job["model"], [{"role": "system", "content": system}, {"role": "user", "content": content}], tools, {**job["settings"], "max_tokens": THINK_LIMIT}, max(5, ends - time.time()))

    def look(s: Flight):
        see = job["can_see"] and len(s["log"]) % PICTURE_EVERY == 0
        return {"picture": base64.b64encode(world.picture()).decode() if see else ""}

    def decide(s: Flight):
        past = "\n".join(f"{n['t']:.1f} s: {n['hud']} -> {'+'.join(n['keys']) or 'no keys'} ({n['note']})" for n in s["log"][-REMEMBER:])
        text = (f"Your last decisions:\n{past}\n\n" if past else "") + f"Now, at {s['now']['t']:.1f} s, the screen reads: {hud(s['now'])}." + (" The picture shows this moment." if s["picture"] else "")
        try:
            _, _, calls, _ = llm.chat_retry(lambda: ask(text, s["picture"], tool(list(allowed.values())))); a = json.loads(calls[0]["arguments"]); keys = [allowed[k.strip().lower()] for k in a["keys"] if k.strip().lower() in allowed]   # models are careless about capitals
            if len(keys) < len(a["keys"]): raise ValueError("unknown key")
            return {"keys": keys, "note": str(a.get("note", ""))[:120]}
        except (LookupError, ValueError, TypeError, AttributeError): return {"missed": s["missed"] + 1, "note": "(no usable answer, kept the same keys)"}

    def act(s: Flight):
        now = world.js("([k, n]) => __h.advance(k, n)", s["keys"], HOLD)
        return {"now": now, "log": s["log"] + [{"t": s["now"]["t"], "hud": hud(s["now"]), "keys": s["keys"], "note": s["note"]}]}

    def debrief(s: Flight):
        past = "\n".join(f"{n['t']:.1f} s: {n['hud']} -> {'+'.join(n['keys']) or 'no keys'} ({n['note']})" for n in s["log"][-12:])
        text = f"The flight is over: {s['now']['status']}{', ' + s['now']['reason'] if s['now']['reason'] else ''}.\nYour last decisions:\n{past}\n\nThe screen now reads: {hud(s['now'])}.\nTell the developer in at most 4 short sentences what was confusing, unfair or missing on screen, and what worked. Only mention things you noticed yourself."
        try: said = llm.chat_retry(lambda: ask(text, base64.b64encode(world.picture()).decode() if job["can_see"] else "", []))[0]
        except llm.ServerTrouble: said = ""
        return {"debrief": said.strip()[:1200]}

    def onward(s: Flight): return "decide" if s["now"]["status"] == "flying" and s["now"]["t"] < limit and time.time() < ends else "debrief"

    g = StateGraph(Flight)
    for n, f in (("look", look), ("decide", decide), ("act", act), ("debrief", debrief)): g.add_node(n, f)
    g.add_edge(START, "look"); g.add_conditional_edges("look", onward, ["decide", "debrief"]); g.add_edge("decide", "act"); g.add_edge("act", "look"); g.add_edge("debrief", END)
    first = world.js("([m, s]) => __h.open(m, s, [])", mission, seed)
    end = g.compile().invoke({"now": first, "log": [], "picture": "", "missed": 0, "keys": [], "note": "", "debrief": ""}, {"recursion_limit": 100_000})
    r = world.js("() => __h.finish()"); last = r["last"]; before = end["now"].get("before", first)
    f = {"outcome": "ran out of time" if last["status"] == "flying" else last["status"], "reason": last["reason"], "ticks": r["ticks"], "keys": r["keys"], "trace": r["trace"], "before": before, "last": last, "strange": [], "drift": 0, "missed": end["missed"]}
    return f, end["log"], end["debrief"]
