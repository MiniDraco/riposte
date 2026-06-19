"""
segment.py - turn a raw transcript into a list of atomic, checkable CLAIMS.

A claim is one self-contained factual assertion ("Epstein was a government
informant", "He ran the Wexner foundation"). Opinions/rhetoric are kept but
flagged, because the retort still answers them -- just not with a fact-check.
"""
import re
import json
from . import brain

_SYS = """You are a fact-checking analyst. Break the following monologue/op-ed transcript
into a numbered list of ATOMIC CLAIMS. Rules:
- One discrete assertion per claim. Split compound sentences.
- Preserve the speaker's meaning; do not soften or editorialize.
- Tag each claim's "kind": "factual" (checkable against evidence),
  "opinion" (value judgment / prediction), or "rhetorical" (framing, question).
- Keep the rough order of the transcript.
- Aim for completeness: every substantive statement should appear once.

RETURN_JSON_CLAIMS
Return ONLY a JSON array, each item:
{"id": <int>, "text": "<the claim, self-contained>", "kind": "factual|opinion|rhetorical", "quote": "<short verbatim snippet it came from>"}

TRANSCRIPT:
"""


def segment(transcript_text, max_chars=14000):
    """Returns list of claim dicts. Chunks long transcripts to stay within limits."""
    if brain.backend_name() == "offline":
        return segment_heuristic(transcript_text)   # no-LLM fallback
    chunks = _chunk(transcript_text, max_chars)
    claims, next_id = [], 1
    for idx, chunk in enumerate(chunks):
        prompt = _SYS + chunk
        res = brain.ask(prompt, grounded=False, want_json=True)
        parsed = brain.extract_json(res["text"]) or []
        for c in parsed:
            text = (c.get("text") or "").strip()
            if not text:
                continue
            claims.append({
                "id": next_id,
                "text": text,
                "kind": c.get("kind", "factual"),
                "quote": (c.get("quote") or "").strip(),
                "chunk": idx,
            })
            next_id += 1
    return claims


_OPINION = re.compile(r"\b(I think|I believe|I feel|in my opinion|probably|maybe|"
                      r"should|ought to|seems|i'd argue|my guess)\b", re.I)
_FILLER = re.compile(r"\b(um|uh|you know|like i said|basically|so anyway)\b", re.I)
_TAG = re.compile(r"\[[^\]]*\]|\([^)]*\)")          # [music], [applause], (laughs)
# YouTube-script meta / framing / calls-to-action -- not claims, drop them
_META = re.compile(
    r"\b(by the end of this video|in (today's|this) video|in this clip|"
    r"subscribe|like and subscribe|hit the bell|link in (the )?description|"
    r"you('| wi)ll (understand|learn|see|find out)|stick around|stay tuned|"
    r"let me (tell|show) you|i want to start this story|before we (begin|start)|"
    r"welcome back|my name is|don't forget to|smash that)\b", re.I)


def segment_heuristic(text):
    """
    No-LLM claim splitter: break into sentences, drop video-script meta/filler,
    keep substantive declaratives. Crude vs an LLM, but it lets Evidence Mode run
    with zero key and zero model -- and cleaner claims = better searches.
    """
    claims, next_id = [], 1
    for s in _sentences(text):
        s = _TAG.sub(" ", s)               # strip [music] etc.
        s = _FILLER.sub("", s)
        s = re.sub(r"\s+", " ", s).strip(" -—")
        words = s.split()
        if len(words) < 6:                 # drop fragments / interjections
            continue
        if _META.search(s):                # drop narration / CTAs
            continue
        if s.endswith("?"):
            kind = "rhetorical"
        elif _OPINION.search(s):
            kind = "opinion"
        else:
            kind = "factual"
        claims.append({"id": next_id, "text": s, "kind": kind, "quote": s[:80], "chunk": 0})
        next_id += 1
    return claims


# very common words that look capitalized but aren't entities
_STOP_CAP = {"The", "A", "An", "And", "But", "So", "He", "She", "It", "They",
             "We", "I", "You", "This", "That", "These", "Those", "His", "Her",
             "If", "When", "Now", "Then", "Because", "From", "In", "On", "As",
             "But", "Or", "What", "Why", "How", "There", "Here", "My", "Your"}


def top_entities(text, k=6):
    """
    Heuristic entity extraction: the most frequent Capitalized tokens / proper-noun
    phrases. Used to ANCHOR pronoun-led claims so searches aren't subject-less
    ('His real job...' -> anchored with 'Epstein').
    """
    from collections import Counter
    phrases = re.findall(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b", text)
    counts = Counter()
    for p in phrases:
        head = p.split()[0]
        if head in _STOP_CAP and " " not in p:
            continue
        # strip a leading stopword-cap ("The Epstein" -> "Epstein")
        words = [w for w in p.split() if w not in _STOP_CAP] or p.split()
        clean = " ".join(words)
        if len(clean) > 2:
            counts[clean] += 1
    return [w for w, _ in counts.most_common(k)]


def _chunk(text, max_chars):
    """Split on sentence-ish boundaries without exceeding max_chars."""
    if len(text) <= max_chars:
        return [text]
    out, buf = [], ""
    for sentence in _sentences(text):
        if len(buf) + len(sentence) > max_chars and buf:
            out.append(buf); buf = ""
        buf += sentence + " "
    if buf.strip():
        out.append(buf.strip())
    return out


def _sentences(text):
    import re
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
