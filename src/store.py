"""
store.py - one JSON file per project. Save after every stage so a long
fact-checking run can be stopped and resumed, and the UI can load it.
"""
import os, json

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def path_for(slug):
    os.makedirs(ROOT, exist_ok=True)
    return os.path.join(ROOT, f"{slug}.json")


def load(slug):
    p = path_for(slug)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {"slug": slug, "stage": "new"}


def save(project):
    p = path_for(project["slug"])
    with open(p, "w", encoding="utf-8") as f:
        json.dump(project, f, ensure_ascii=False, indent=2)
    return p
