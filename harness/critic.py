"""Looks at a game the way a demanding player would: a fresh copy of the model that has not seen the code answers yes-or-no questions about pictures of it.
Yes-or-no questions are used because a model that is asked for marks out of ten is far too kind."""
import base64, json, time

from . import llm

SCENE = ["Is the ground free of visible squares, repeated tiles and flat empty areas?", "Do light and shadow give the scene real depth?", "Do sky, ground and horizon blend into one believable place?"]
SHIP = ["Is the entire ship in the picture, from the tip of the nose to the engines, with no part cut off by the edge of the picture?", "Is the ship clearly the star of the picture: easy to spot, and big enough to see its details?", "Is nothing written or drawn directly on top of the ship? HUD panels beside it are fine."]
FIRE = ["Is there a bright, glowing engine flame coming out of the bottom of the ship?", "Do smoke and dust look soft and natural, not like flat blobs or discs?"]
POLISH = ["Could this picture be used in the store page of a commercial game?"]
QUESTIONS = {
    "start screen": ["Is there an attractive 3D scene clearly visible behind or around the menu?", "Does the title look designed, not like plain text?", "Are the controls easy to read?", *POLISH],
    "falling": [*SHIP, *SCENE, *POLISH], "halfway": [*SHIP, *SCENE, *POLISH], "landing burn": [*SHIP, *FIRE, *SCENE, *POLISH], "just above the ground": [*SHIP, *FIRE, *SCENE, *POLISH],
    "after landing": [*SCENE, "Does the picture feel like a reward for a successful landing?", *POLISH],
    "crash": ["Does the crash show a convincing explosion with fire, not just grey or brown blobs?", "Are there flying pieces, sparks or light on the surroundings?", *POLISH],
}
SYSTEM = "You are a strict art director reviewing pictures from a 3D browser game about landing a big steel rocket. Judge only what you can see. Players will compare it with commercial games, so when in doubt the answer is no. Be specific about what is wrong and where in the picture."


def review(shots, model, settings, seconds, extra=None):
    """shots: {moment: jpeg}. Returns (share of yes answers, [{moment, question, yes, why}], what to improve first)."""
    ends = time.time() + seconds; answers = []

    def ask(text, pictures, tools):
        content = [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p).decode()}} for p in pictures]
        return llm.chat_retry(lambda: llm.chat(model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}], tools, {**settings, "max_tokens": 6000}, max(5, ends - time.time())))

    for moment, jpeg in shots.items():
        qs = QUESTIONS[moment] + (extra or {}).get(moment, []); tool = [{"type": "function", "function": {"name": "answer", "description": "Answer every question, in order.", "parameters": {"type": "object", "properties": {"answers": {"type": "array", "items": {"type": "object", "properties": {"yes": {"type": "boolean"}, "why": {"type": "string"}}, "required": ["yes", "why"]}}}, "required": ["answers"]}}}]
        text = f"Moment: {moment}. Call `answer` with exactly {len(qs)} answers, each with a reason of at most 20 words:\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))
        for _ in range(3):
            try:
                got = json.loads(ask(text, [jpeg], tool)[2][0]["arguments"])["answers"]
                if len(got) != len(qs) or not all(isinstance(a.get('yes'), bool) and str(a.get('why') or '').strip() for a in got): raise ValueError   # an answer without a reason is a garbled one
                answers += [{"moment": moment, "question": q, "yes": a["yes"], "why": str(a["why"])[:200]} for q, a in zip(qs, got)]; break
            except (LookupError, ValueError, TypeError, AttributeError): continue
    if not answers: raise RuntimeError("the reviewer gave no usable answers")
    wrong = "\n".join(f"- {a['moment']}: {a['why']}" for a in answers if not a["yes"])
    advice = ask(f"These are {', '.join(shots)}, in that order. Problems already noted:\n{wrong or 'none'}\n\nName the 3 changes that would make this game look the most better, most important first, one or two concrete sentences each. No code.", list(shots.values()), [])[0].strip()
    return sum(a["yes"] for a in answers) / len(answers), answers, advice[:2000]
