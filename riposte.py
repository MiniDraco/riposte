#!/usr/bin/env python
"""
Riposte - CLI orchestrator.

Pipeline (each stage saves, so a long run is resumable):
  ingest  <url|id>      -> transcript
  segment <slug>        -> atomic claims
  check   <slug>        -> spider fact-tree (grounded web fact-check, incremental)
  retort  <slug>        -> line-by-line agree/disagree + why
  script  <slug>        -> response-video script
  run     <url|id>      -> ingest + segment + check + retort + script in one go
  ui      <slug>        -> write data the web UI loads, then point you at it

Examples:
  python riposte.py run https://www.youtube.com/watch?v=J0Yh8-h5Ie0 --slug epstein --limit 40
  python riposte.py check epstein --limit 20 --depth 1     # resume / go deeper
"""
import sys, os, argparse, json, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import ingest, segment, spider, retort as retort_mod, script as script_mod, store, brain


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "project"


def cmd_ingest(args):
    data = ingest.fetch_transcript(args.url)
    slug = args.slug or _slug(data["video_id"])
    proj = store.load(slug)
    proj.update({"slug": slug, "url": args.url, "video_id": data["video_id"],
                 "transcript": data, "stage": "ingested"})
    store.save(proj)
    print(f"[ingest] {len(data['segments'])} segments, "
          f"{len(data['text'].split())} words -> data/{slug}.json")
    return slug


def cmd_segment(args):
    proj = store.load(args.slug)
    if "transcript" not in proj:
        sys.exit(f"No transcript for '{args.slug}'. Run ingest first.")
    print(f"[segment] engine={brain.backend_name()} ... splitting into claims")
    claims = segment.segment(proj["transcript"]["text"])
    proj["claims"] = claims
    proj["entities"] = segment.top_entities(proj["transcript"]["text"])
    proj["stage"] = "segmented"
    store.save(proj)
    if proj["entities"]:
        print(f"[segment] topic entities: {', '.join(proj['entities'])}")
    kinds = {}
    for c in claims:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    print(f"[segment] {len(claims)} claims {kinds} -> data/{args.slug}.json")


def cmd_check(args):
    proj = store.load(args.slug)
    claims = proj.get("claims") or []
    if not claims:
        sys.exit(f"No claims for '{args.slug}'. Run segment first.")
    if brain.backend_name() == "offline":
        print("[check] WARNING: offline mode (no GEMINI_API_KEY) -> verdicts will be 'unverified'.")
    tree = proj.get("tree", {})
    factual = [c for c in claims if c["kind"] == "factual"]
    todo = [c for c in factual if str(c["id"]) not in tree]
    if args.limit:
        todo = todo[:args.limit]
    anchor = (proj.get("entities") or [None])[0]
    print(f"[check] {len(todo)} claims to check (depth={args.depth}, "
          f"anchor={anchor!r}); {len(tree)}/{len(factual)} already done.")
    for i, c in enumerate(todo, 1):
        node = spider.build_tree(c["text"], context=_context(claims, c),
                                 max_depth=args.depth, anchor=anchor)
        tree[str(c["id"])] = node
        proj["tree"] = tree
        proj["stage"] = "checking"
        store.save(proj)                      # save after EACH (resumable)
        print(f"  [{i}/{len(todo)}] #{c['id']} {node['verdict']:<12} "
              f"({node['confidence']:.2f}) {c['text'][:60]}")
    done = len([c for c in factual if str(c['id']) in tree])
    if done == len(factual):
        proj["stage"] = "checked"; store.save(proj)
    print(f"[check] {done}/{len(factual)} factual claims checked.")


def _context(claims, c, window=1):
    ids = [x["id"] for x in claims]
    i = ids.index(c["id"])
    near = claims[max(0, i - window): i + window + 1]
    return " ".join(x["text"] for x in near if x["id"] != c["id"])[:400]


def cmd_retort(args):
    proj = store.load(args.slug)
    claims = proj.get("claims") or []
    tree = {int(k): v for k, v in proj.get("tree", {}).items()}
    if not claims:
        sys.exit("Run segment + check first.")
    r = retort_mod.build_retort(claims, tree, polish=args.polish)
    proj["retort"] = r
    proj["stage"] = "retorted"
    store.save(proj)
    print(f"[retort] {len(r['lines'])} lines, stance counts: {r['summary']}")


def cmd_script(args):
    proj = store.load(args.slug)
    if "retort" not in proj:
        sys.exit("Run retort first.")
    s = script_mod.build_script(proj["retort"], title=proj.get("video_id", args.slug))
    proj["script"] = s
    proj["stage"] = "scripted"
    store.save(proj)
    out = os.path.join(store.ROOT, f"{args.slug}.script.md")
    open(out, "w", encoding="utf-8").write(s)
    print(f"[script] written -> {out}\n")
    print(s[:600] + ("..." if len(s) > 600 else ""))


def cmd_ui(args):
    """Flatten the project into a single JSON the static UI can fetch/import."""
    proj = store.load(args.slug)
    out = os.path.join(store.ROOT, f"{args.slug}.ui.json")
    json.dump(proj, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[ui] -> {out}\nOpen ui/index.html and load this file.")


def cmd_run(args):
    slug = cmd_ingest(args)
    args.slug = slug
    cmd_segment(args)
    cmd_check(args)
    cmd_retort(args)
    cmd_script(args)
    cmd_ui(args)
    print(f"\nDone. Project '{slug}' -> data/{slug}.json")


def main():
    p = argparse.ArgumentParser(prog="riposte", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("ingest"); a.add_argument("url"); a.add_argument("--slug"); a.set_defaults(fn=cmd_ingest)
    a = sub.add_parser("segment"); a.add_argument("slug"); a.set_defaults(fn=cmd_segment)
    a = sub.add_parser("check"); a.add_argument("slug")
    a.add_argument("--limit", type=int, default=0); a.add_argument("--depth", type=int, default=1)
    a.set_defaults(fn=cmd_check)
    a = sub.add_parser("retort"); a.add_argument("slug")
    a.add_argument("--polish", action="store_true"); a.set_defaults(fn=cmd_retort)
    a = sub.add_parser("script"); a.add_argument("slug"); a.set_defaults(fn=cmd_script)
    a = sub.add_parser("ui"); a.add_argument("slug"); a.set_defaults(fn=cmd_ui)
    a = sub.add_parser("run"); a.add_argument("url"); a.add_argument("--slug")
    a.add_argument("--limit", type=int, default=0); a.add_argument("--depth", type=int, default=1)
    a.add_argument("--polish", action="store_true"); a.set_defaults(fn=cmd_run)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
