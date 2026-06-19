"""
search.py - KEYLESS web evidence. No API key, no cost.

For each claim we gather real sources + snippets from:
  - DuckDuckGo HTML endpoint (general web)
  - Wikipedia search + extracts (solid factual context)

This is the "google the hell out of it" layer. It does NOT judge a claim -- it
collects the receipts. A brain (Gemini / local LLM) turns evidence into a verdict;
with no brain at all, Evidence Mode shows you the snippets so you judge yourself.

Polite by design (per the polite-scraping rule): serialized per-host, min gap +
jitter, and an on-disk cache so re-runs don't re-hit anyone.
"""
import os, re, json, time, html, hashlib
import urllib.request, urllib.parse, urllib.error

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "cache")
_MIN_GAP = float(os.environ.get("RIPOSTE_SEARCH_GAP", "1.5"))
_last = {}   # per-host last-call time


def _pace(host):
    now = time.time()
    wait = _MIN_GAP - (now - _last.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    # tiny deterministic jitter from host hash (no Math.random equivalent needed)
    time.sleep((int(hashlib.md5(host.encode()).hexdigest(), 16) % 400) / 1000.0)
    _last[host] = time.time()


def _cache_path(key):
    os.makedirs(_CACHE, exist_ok=True)
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
    return os.path.join(_CACHE, h + ".json")


def _cached(key, ttl=7 * 24 * 3600):
    p = _cache_path(key)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl:
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return None
    return None


def _store(key, value):
    json.dump(value, open(_cache_path(key), "w", encoding="utf-8"), ensure_ascii=False)
    return value


def _get(url, timeout=20):
    host = urllib.parse.urlparse(url).netloc
    _pace(host)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def _post(url, params, timeout=20):
    host = urllib.parse.urlparse(url).netloc
    _pace(host)
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": _UA, "Accept-Language": "en-US,en",
        "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


# ---- DuckDuckGo (keyless, POST -- the GET endpoint serves an anti-bot shell)
def ddg(query, n=5):
    key = "ddg:" + query
    hit = _cached(key)
    if hit is not None:
        return hit[:n]
    results = []
    for base in ("https://html.duckduckgo.com/html/", "https://lite.duckduckgo.com/lite/"):
        try:
            page = _post(base, {"q": query, "kl": "us-en"})
        except Exception:
            continue
        results = _parse_ddg(page)
        if results:
            break
    _store(key, results)
    return results[:n]


def _parse_ddg(page):
    out, seen = [], set()
    # html endpoint: result__a anchors (hrefs are direct now) + parallel result__snippet
    anchors = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
    snippets = [_strip(s) for s in re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S)]
    for i, (href, title) in enumerate(anchors):
        url = _ddg_unwrap(href)
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"title": _strip(title), "url": url,
                    "snippet": snippets[i] if i < len(snippets) else ""})
    # lite endpoint fallback: any external result anchor
    if not out:
        for href, title in re.findall(r'<a[^>]+href="(https?://[^"]+)"[^>]*class="result-link"[^>]*>(.*?)</a>', page, re.S):
            url = _ddg_unwrap(href)
            if url and url not in seen and "duckduckgo.com" not in url:
                seen.add(url)
                out.append({"title": _strip(title), "url": url, "snippet": ""})
    return out


def _ddg_unwrap(href):
    if href.startswith("//"):
        href = "https:" + href
    m = re.search(r"[?&]uddg=([^&]+)", href)
    if m:
        return urllib.parse.unquote(m.group(1))
    return href if href.startswith("http") else ""


# ---- Wikipedia (keyless API) ---------------------------------------------
def wikipedia(query, n=2):
    key = "wiki:" + query
    hit = _cached(key)
    if hit is not None:
        return hit[:n]
    out = []
    try:
        api = ("https://en.wikipedia.org/w/api.php?action=query&list=search&format=json"
               "&srlimit=%d&srsearch=%s" % (n, urllib.parse.quote(query)))
        data = json.loads(_get(api))
        for hitr in data.get("query", {}).get("search", []):
            title = hitr["title"]
            summary = _wiki_summary(title)
            out.append({
                "title": "Wikipedia: " + title,
                "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
                "snippet": summary or _strip(hitr.get("snippet", "")),
            })
    except Exception:
        pass
    _store(key, out)
    return out[:n]


def _wiki_summary(title):
    try:
        url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
        return json.loads(_get(url)).get("extract", "")
    except Exception:
        return ""


_PRONOUN_START = re.compile(r"^(he|his|him|she|her|they|their|them|it|its|this|"
                            r"that|these|those|we|our|i|you|there)\b", re.I)


def build_query(claim, anchor=None):
    """
    Turn a raw claim into a good search query:
      - strip [music]/(laughs) tags and filler punctuation
      - anchor pronoun-led or very short claims with the topic entity
        ('His real job...' + anchor 'Epstein' -> 'Epstein His real job...')
      - cap length so the query stays focused
    """
    q = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", claim)
    q = re.sub(r"\s+", " ", q).strip(" -—.?!,")
    if anchor and (_PRONOUN_START.match(q) or len(q.split()) < 6):
        if anchor.lower() not in q.lower():
            q = f"{anchor} {q}"
    words = q.split()
    return " ".join(words[:18])             # keep it tight


# ---- combined -------------------------------------------------------------
def gather(claim, web_n=5, wiki_n=2, anchor=None):
    """Return de-duplicated evidence list [{title,url,snippet}] for one claim."""
    q = build_query(claim, anchor)
    results = wikipedia(q, wiki_n) + ddg(q, web_n)
    seen, out = set(), []
    for r in results:
        u = r.get("url", "")
        if u and u not in seen:
            seen.add(u)
            out.append(r)
    return out


def _strip(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "The Eiffel Tower was completed in 1889"
    for r in gather(q):
        print("-", r["title"][:70], "\n   ", r["url"])
        if r["snippet"]:
            print("   ", r["snippet"][:160])
