"""
spider.py - the fact-tree / "spider web".

For each claim we ask the grounded engine to (a) judge it against real web
search results and (b) suggest deeper sub-claims worth chasing. Each node holds
its verdict, confidence, explanation, the sources Google returned, and children.
Depth is bounded so a recursive dig doesn't explode.
"""
from . import brain, search

_VERDICTS = {"true", "mostly-true", "mixed", "misleading", "false",
             "unverifiable", "needs-review"}

_FC_PROMPT = """You are a rigorous fact-checker WITH live web search. Investigate this single claim.

CLAIM: "{claim}"
CONTEXT (the surrounding argument): {context}

Search the web, weigh the best available evidence, and respond.
Return ONLY a JSON object:
{{
  "verdict": "true | mostly-true | mixed | misleading | false | unverifiable",
  "confidence": <0.0-1.0>,
  "explanation": "<2-4 sentences. What the evidence actually shows. Cite specifics.>",
  "key_facts": ["<crisp supporting/contradicting fact>", ...],
  "subclaims": ["<a narrower factual question this claim depends on, worth checking on its own>", ...]
}}
Be skeptical of both the speaker AND of viral counter-narratives. If sources conflict, say "mixed" and explain."""

# local LLM can't google itself, so we hand it the evidence we gathered
_FC_PROMPT_LOCAL = _FC_PROMPT + """

EVIDENCE (real web search results -- base your verdict ONLY on these, do not invent):
{evidence}
"""


def _fmt_evidence(items):
    lines = []
    for i, e in enumerate(items, 1):
        snip = (e.get("snippet") or "").strip()
        lines.append(f"[{i}] {e['title']}\n    {e['url']}" + (f"\n    {snip}" if snip else ""))
    return "\n".join(lines) if lines else "(no results found)"


def check_claim(claim_text, context="", grounded=True, anchor=None):
    """
    Fact-check one claim. Routing by engine:
      gemini  -> Gemini googles itself, returns verdict + its sources
      local   -> we gather keyless evidence, the local LLM judges it
      offline -> we gather keyless evidence; verdict = needs-review (you judge)
    anchor: topic entity used to disambiguate pronoun-led claims when searching.
    """
    if brain.BACKEND == "offline":
        return _evidence_node(claim_text, anchor)

    if brain.BACKEND == "local":
        evidence = search.gather(claim_text, anchor=anchor)
        prompt = _FC_PROMPT_LOCAL.format(claim=claim_text, context=context or "(none)",
                                         evidence=_fmt_evidence(evidence))
        res = brain.ask(prompt, grounded=False)
        res = {"text": res["text"], "sources": evidence}   # attach the real receipts
    else:  # gemini
        prompt = _FC_PROMPT.format(claim=claim_text, context=context or "(none)")
        res = brain.ask(prompt, grounded=grounded)

    parsed = brain.extract_json(res["text"]) or {}
    verdict = (parsed.get("verdict") or "unverifiable").lower().strip()
    if verdict not in _VERDICTS:
        verdict = "unverifiable"
    try:
        conf = max(0.0, min(1.0, float(parsed.get("confidence", 0.0))))
    except Exception:
        conf = 0.0
    return {
        "claim": claim_text,
        "verdict": verdict,
        "confidence": conf,
        "explanation": (parsed.get("explanation") or "").strip(),
        "key_facts": parsed.get("key_facts") or [],
        "sources": res["sources"],
        "subclaims": [s for s in (parsed.get("subclaims") or []) if s and s.strip()],
        "children": [],
    }


def _evidence_node(claim_text, anchor=None):
    """No-LLM Evidence Mode: gather the receipts, leave the verdict to the human."""
    evidence = search.gather(claim_text, anchor=anchor)
    facts = [e["snippet"] for e in evidence if e.get("snippet")][:4]
    return {
        "claim": claim_text,
        "verdict": "needs-review",
        "confidence": 0.0,
        "explanation": ("Evidence gathered below — no AI verdict in offline mode. "
                        "Read the snippets and judge it yourself, or set up a local "
                        "model (Ollama) / Gemini key for an automatic verdict."),
        "key_facts": facts,
        "sources": evidence,
        "subclaims": [],
        "children": [],
    }


def build_tree(claim_text, context="", depth=0, max_depth=1, max_children=3, anchor=None):
    """Recursively expand a claim into a fact-tree up to max_depth."""
    node = check_claim(claim_text, context, anchor=anchor)
    if depth < max_depth:
        for sub in node["subclaims"][:max_children]:
            node["children"].append(
                build_tree(sub, context=claim_text, depth=depth + 1,
                           max_depth=max_depth, max_children=max_children, anchor=anchor)
            )
    return node


def expand_node(node, max_children=3):
    """On-demand 'dig deeper': fact-check this node's subclaims one level down."""
    existing = {c["claim"] for c in node["children"]}
    for sub in node["subclaims"]:
        if sub in existing:
            continue
        if len(node["children"]) >= max_children:
            break
        node["children"].append(check_claim(sub, context=node["claim"]))
    return node
