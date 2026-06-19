"""
brain.py - pluggable AI engine for Riposte.

Default backend: Google Gemini free tier (aistudio.google.com/apikey) with
Search Grounding -- one call both reasons AND googles, returning sources.

Backends:
  - "gemini"  : real fact-checking + grounded web sources (needs GEMINI_API_KEY)
  - "offline" : zero-key heuristic fallback so the pipeline/UI runs with no key

Every backend exposes one function:
    ask(prompt, grounded=False, want_json=False) -> {"text": str, "sources": [ {title,url}... ]}

Only stdlib is used for HTTP so the tool stays dependency-light.
"""
import os, re, json, time, urllib.request, urllib.error

# ---- config ---------------------------------------------------------------
GEMINI_KEY   = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("RIPOSTE_GEMINI_MODEL", "gemini-2.5-flash")
_GEMINI_URL  = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"

# local LLM (Ollama / any OpenAI-compatible server). Local-first: if a local
# server is actually running we prefer it; cloud (Gemini) is the opt-in cheat.
LOCAL_URL    = os.environ.get("RIPOSTE_LOCAL_URL", "").strip()
LOCAL_MODEL  = os.environ.get("RIPOSTE_LOCAL_MODEL", "").strip()


def _detect_local():
    """Return (base_url, model, flavor) if a local LLM server answers, else None."""
    import json as _j
    candidates = []
    if LOCAL_URL:
        candidates.append(LOCAL_URL.rstrip("/"))
    # 11435 = Riposte's OWN dedicated Ollama (idle GPU) so it never fights Cue;
    # 11434 = the shared Ollama; 1234 = LM Studio.
    candidates += ["http://localhost:11435", "http://localhost:11434", "http://localhost:1234"]
    for base in candidates:
        # Ollama native
        try:
            with urllib.request.urlopen(base + "/api/tags", timeout=2) as r:
                tags = _j.loads(r.read().decode())
                models = [m["name"] for m in tags.get("models", [])]
                if models:
                    return (base, LOCAL_MODEL or models[0], "ollama")
        except Exception:
            pass
        # OpenAI-compatible (LM Studio, llama-server, vLLM)
        try:
            with urllib.request.urlopen(base + "/v1/models", timeout=2) as r:
                data = _j.loads(r.read().decode())
                ids = [m["id"] for m in data.get("data", [])]
                if ids:
                    return (base, LOCAL_MODEL or ids[0], "openai")
        except Exception:
            pass
    return None


_forced = os.environ.get("RIPOSTE_BACKEND", "").strip()
_LOCAL = None
if _forced == "local" or (not _forced):
    _LOCAL = _detect_local()

if _forced in ("gemini", "local", "offline"):
    BACKEND = _forced
    if _forced == "local" and not _LOCAL:
        _LOCAL = ("http://localhost:11434", LOCAL_MODEL or "llama3.2", "ollama")
elif _LOCAL:
    BACKEND = "local"            # local-first: a running local model wins
elif GEMINI_KEY:
    BACKEND = "gemini"           # the cloud "cheat", only if asked for via key
else:
    BACKEND = "offline"          # evidence-only: gather receipts, you judge

# polite pacing so we never hammer Google (per the polite-scraping rule)
_MIN_GAP = float(os.environ.get("RIPOSTE_MIN_GAP", "1.1"))
_last_call = [0.0]


def backend_name():
    return BACKEND


def _pace():
    wait = _MIN_GAP - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


# ---- JSON helpers ---------------------------------------------------------
def extract_json(text):
    """Pull the first JSON object/array out of a model reply (handles ```json fences)."""
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    body = m.group(1) if m else text
    # try direct, then bracket-scan
    for candidate in (body, text):
        candidate = candidate.strip()
        try:
            return json.loads(candidate)
        except Exception:
            pass
        for opener, closer in (("[", "]"), ("{", "}")):
            i, j = candidate.find(opener), candidate.rfind(closer)
            if 0 <= i < j:
                try:
                    return json.loads(candidate[i:j + 1])
                except Exception:
                    continue
    return None


# ---- Gemini ---------------------------------------------------------------
def _gemini(prompt, grounded, want_json, retries=3):
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
    }
    if grounded:
        body["tools"] = [{"google_search": {}}]      # the "googling" half
    elif want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"

    url = _GEMINI_URL.format(model=GEMINI_MODEL, key=GEMINI_KEY)
    data = json.dumps(body).encode("utf-8")

    for attempt in range(retries):
        _pace()
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300]
            if e.code in (429, 500, 503) and attempt < retries - 1:
                time.sleep(2 ** attempt * 2)
                continue
            raise RuntimeError(f"Gemini HTTP {e.code}: {detail}")
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt * 2)
                continue
            raise RuntimeError(f"Gemini network error: {e}")

    cand = (payload.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()

    sources = []
    meta = cand.get("groundingMetadata") or {}
    for chunk in meta.get("groundingChunks") or []:
        web = chunk.get("web") or {}
        if web.get("uri"):
            sources.append({"title": web.get("title") or web["uri"], "url": web["uri"]})
    # de-dup by url, preserve order
    seen, uniq = set(), []
    for s in sources:
        if s["url"] not in seen:
            seen.add(s["url"]); uniq.append(s)
    return {"text": text, "sources": uniq}


# ---- offline (no key) -----------------------------------------------------
def _offline(prompt, grounded, want_json):
    """
    Deterministic placeholder so segmentation/UI work with zero key.
    Real fact-checking requires a backend; this just keeps the pipe flowing.
    """
    if "RETURN_JSON_CLAIMS" in prompt:          # segmentation sentinel
        return {"text": "[]", "sources": []}
    txt = ('{"verdict":"unverified","confidence":0.0,'
           '"explanation":"Offline mode: no AI engine configured. '
           'Set GEMINI_API_KEY to fact-check this claim.","subclaims":[]}')
    return {"text": txt, "sources": []}


# ---- local LLM (Ollama / OpenAI-compatible) -------------------------------
def _local(prompt, want_json):
    base, model, flavor = _LOCAL
    if flavor == "ollama":
        url = base + "/api/chat"
        body = {"model": model, "stream": False,
                "messages": [{"role": "user", "content": prompt}],
                "options": {"temperature": 0.2}}
        if want_json:
            body["format"] = "json"
    else:  # openai-compatible
        url = base + "/v1/chat/completions"
        body = {"model": model, "temperature": 0.2,
                "messages": [{"role": "user", "content": prompt}]}
        if want_json:
            body["response_format"] = {"type": "json_object"}
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            payload = json.loads(resp.read().decode())
    except Exception as e:
        raise RuntimeError(f"Local LLM error ({url}): {e}")
    if flavor == "ollama":
        text = (payload.get("message") or {}).get("content", "")
    else:
        text = (payload["choices"][0]["message"]["content"]
                if payload.get("choices") else "")
    return {"text": text.strip(), "sources": []}   # local can't google; spider supplies evidence


def ask(prompt, grounded=False, want_json=False):
    if BACKEND == "gemini":
        return _gemini(prompt, grounded, want_json)
    if BACKEND == "local":
        return _local(prompt, want_json)
    return _offline(prompt, grounded, want_json)


def engine_info():
    if BACKEND == "gemini":
        return f"gemini ({GEMINI_MODEL})"
    if BACKEND == "local":
        return f"local ({_LOCAL[2]}:{_LOCAL[1]} @ {_LOCAL[0]})"
    return "offline / evidence-only (no LLM)"


if __name__ == "__main__":
    print("backend:", engine_info())
    if BACKEND != "offline":
        r = ask("In one sentence, what is the capital of France?", grounded=True)
        print("text:", r["text"][:200])
        print("sources:", r["sources"][:3])
