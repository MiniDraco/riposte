"""
script.py - turn the saved retort into a response-video script.

Produces a beat-by-beat shooting script: cold-open hook, the strongest
counter-points first, on-screen citation cues, and an outro. If a real engine
is present it writes spoken VO; offline it assembles a clean structured draft.
"""
from . import brain

_SCRIPT_PROMPT = """You are scripting a response video that rebuts an op-ed, point by point.
Below is a fact-checked retort (each line: claim, stance, why, sources).

Write a tight YouTube response-video script with this structure:
1. COLD OPEN (2-3 sentences): the single most important correction, as a hook.
2. SETUP (2-3 sentences): what the original video claims overall and how you'll handle it.
3. BODY: group the lines into 4-7 segments by theme. For each segment give:
   - a SECTION TITLE
   - spoken VO that states the claim, your stance, and the evidence in plain confident language
   - [ON SCREEN: ...] cues for the key citation/source to display
4. OUTRO (2-3 sentences): the honest bottom line -- what was right, what was wrong, what's unproven.

Voice: sharp, fair, evidence-first, not sneering. Lead with the strongest disagreements.
Use the speaker's own claims as quotes to react to.

RETORT DATA (JSON):
{data}
"""


def build_script(retort, title="Response"):
    if brain.backend_name() == "offline":
        return _offline_script(retort, title)
    import json
    # trim sources to keep the prompt lean
    compact = {"lines": [{
        "claim": l["claim"], "stance": l["stance"], "why": l["why"],
        "verdict": l.get("verdict"), "src": [s["url"] for s in l.get("sources", [])[:2]],
    } for l in retort["lines"]]}
    res = brain.ask(_SCRIPT_PROMPT.format(data=json.dumps(compact)[:24000]))
    return res["text"] or _offline_script(retort, title)["__fallback__"]


def _offline_script(retort, title):
    """Deterministic structured draft when no engine is configured."""
    order = {"disagree": 0, "partly": 1, "unproven": 2, "rebut": 3, "agree": 4}
    lines = sorted(retort["lines"], key=lambda l: order.get(l["stance"], 9))
    out = [f"# Response Script - {title}\n",
           "## COLD OPEN", "(Open on your strongest correction below.)\n",
           "## BODY"]
    for l in lines:
        tag = l["stance"].upper()
        out.append(f"\n**[{tag}]** \"{l['claim']}\"")
        if l["why"]:
            out.append(f"VO: {l['why']}")
        for s in l.get("sources", [])[:2]:
            out.append(f"[ON SCREEN: {s['title']} - {s['url']}]")
    counts = retort["summary"]
    out.append("\n## OUTRO")
    out.append("Bottom line: " + ", ".join(f"{v} {k}" for k, v in counts.items()) + ".")
    text = "\n".join(out)
    return {"text": text, "__fallback__": text}
