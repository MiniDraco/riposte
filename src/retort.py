"""
retort.py - build the line-by-line counter-argument.

Walks every checked claim and produces a stance (agree / disagree / partly /
unproven) with a "here's why" backed by the fact-tree's verdict + sources.
This is the saved artifact the video script is built from.
"""
from . import brain

_STANCE_BY_VERDICT = {
    "true": "agree",
    "mostly-true": "agree",
    "mixed": "partly",
    "misleading": "disagree",
    "false": "disagree",
    "unverifiable": "unproven",
    "needs-review": "review",
}

_POLISH_PROMPT = """You are writing a sharp, fair rebuttal. For the claim below you already have a
fact-check verdict. Write ONE punchy "here's why" line (1-2 sentences) that states the
stance and the strongest reason, in a confident on-camera voice. No hedging filler.

CLAIM: "{claim}"
VERDICT: {verdict} (confidence {conf})
EVIDENCE: {explanation}
KEY FACTS: {facts}

Return ONLY the rebuttal line."""


def build_retort(claims, tree_by_id, polish=False):
    """
    claims     : list from segment.py
    tree_by_id : {claim_id: fact-tree node}
    polish     : if True, ask the engine to rewrite each 'why' in on-camera voice
                 (costs one call per claim; off by default to save quota)
    """
    lines = []
    for c in claims:
        node = tree_by_id.get(c["id"])
        if c["kind"] != "factual" or not node:
            # opinions/rhetoric: answer on the merits, not with a fact-check
            lines.append({
                "id": c["id"], "claim": c["text"], "kind": c["kind"],
                "stance": "rebut" if c["kind"] != "factual" else "unproven",
                "why": node["explanation"] if node else "",
                "verdict": node["verdict"] if node else "n/a",
                "confidence": node["confidence"] if node else 0.0,
                "sources": node["sources"] if node else [],
            })
            continue

        stance = _STANCE_BY_VERDICT.get(node["verdict"], "unproven")
        why = node["explanation"]
        if polish and brain.backend_name() != "offline":
            res = brain.ask(_POLISH_PROMPT.format(
                claim=c["text"], verdict=node["verdict"],
                conf=round(node["confidence"], 2), explanation=node["explanation"],
                facts="; ".join(node["key_facts"][:4])))
            if res["text"].strip():
                why = res["text"].strip()

        lines.append({
            "id": c["id"], "claim": c["text"], "kind": "factual",
            "stance": stance, "why": why,
            "verdict": node["verdict"], "confidence": node["confidence"],
            "key_facts": node["key_facts"], "sources": node["sources"],
        })
    return {"lines": lines, "summary": _summarize(lines)}


def _summarize(lines):
    counts = {}
    for ln in lines:
        counts[ln["stance"]] = counts.get(ln["stance"], 0) + 1
    return counts
