# Riposte

Transcribe a dense op-ed video, **fact-check it line by line** against live web
search, build a spider-web fact-tree you can dig into, write a **line-for-line
retort** (agree / disagree + *here's why*), and turn that into a **response-video
script**.

```
INGEST → SEGMENT → SPIDER (fact-tree) → SAVE → RETORT → SCRIPT
```

## Engines (local-first — no key needed)
Riposte auto-picks, in order: **local > gemini > offline**.

**1. Local (default, NO KEY) — Ollama.** Riposte does the googling itself with
**keyless** search (DuckDuckGo + Wikipedia, `src/search.py`) and feeds the evidence
to your local model, which writes the verdict. Verified with `hermes3:8b`.
```powershell
ollama pull hermes3:8b        # or any general instruct model
```

**2. Offline / Evidence Mode (NO KEY, NO MODEL).** Heuristic claim-splitter +
keyless evidence. No automatic verdict — it gathers the receipts and **you** judge
(verdict shows as `needs-review`). Runs anywhere, instantly, $0.

**3. Gemini (the opt-in "cheat").** Free tier + Search Grounding: one call reasons
*and* googles, returning sources. Get a free key (no card):
https://aistudio.google.com/apikey then `setx GEMINI_API_KEY "..."`.

### Dedicated GPU instance (so Riposte never fights other Ollama apps)
This rig has an idle GTX 1660 SUPER (GPU0) next to the RTX 3060 (GPU1, used by Cue).
Run Riposte's own Ollama on the idle card — it auto-detects port **11435 first**:
```powershell
.\serve-dedicated.ps1          # CUDA_VISIBLE_DEVICES=0, OLLAMA_HOST=127.0.0.1:11435
```
Leave that window open while fact-checking. Without it, Riposte falls back to the
shared Ollama on :11434.

The engine is pluggable (`src/brain.py`): swap in Claude API or anything else later.

## Install
```powershell
python -m pip install --upgrade yt-dlp youtube-transcript-api
```

## Use
```powershell
# one shot (cap the fact-checks while testing quota):
python riposte.py run "https://www.youtube.com/watch?v=J0Yh8-h5Ie0" --slug epstein --limit 40

# or stage by stage (each saves; safe to stop/resume):
python riposte.py ingest  "https://youtu.be/J0Yh8-h5Ie0" --slug epstein
python riposte.py segment epstein
python riposte.py check   epstein --limit 20 --depth 1   # resume = run again
python riposte.py retort  epstein --polish               # --polish = on-camera VO voice
python riposte.py script  epstein
python riposte.py ui      epstein                         # writes data/epstein.ui.json
```

## See it
Open `ui/index.html` and **Load project .json** (`data/<slug>.ui.json`).
Tabs: **Fact Tree** (verdict + sources + dig-deeper children), **Retort**
(stance + why), **Script** (export .md), **Transcript**.

## Knobs (env)
| var | default | meaning |
|-----|---------|---------|
| `RIPOSTE_BACKEND` | auto | force `local` / `gemini` / `offline` (auto = local>gemini>offline) |
| `RIPOSTE_LOCAL_MODEL` | first model found | e.g. `hermes3:8b` (avoid Cue's `cue-hermes`) |
| `RIPOSTE_LOCAL_URL` | auto (`:11435`→`:11434`) | override the Ollama/OpenAI endpoint |
| `GEMINI_API_KEY` | — | free key; enables the Gemini grounding path |
| `RIPOSTE_GEMINI_MODEL` | `gemini-2.5-flash` | grounding-capable model |
| `RIPOSTE_MIN_GAP` | `1.1` | seconds between Gemini calls (polite pacing) |
| `RIPOSTE_SEARCH_GAP` | `1.5` | seconds between keyless searches per host |

`--depth N` controls how far the spider web recurses on each claim's sub-claims;
`--limit N` caps how many claims get checked per run (quota control).

## Notes
- Long videos = many claims = many grounded calls. Free tier has per-minute /
  per-day limits; `check` is incremental and resumable, so just re-run to continue.
- Captions are auto-punctuated and rough; claim-splitting is tolerant of that.
- Be skeptical in both directions: the prompts tell the checker to distrust the
  speaker *and* viral counter-narratives, and to return "mixed" when sources conflict.
