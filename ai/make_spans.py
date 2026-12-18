"""Training data for the span extractor (GLiNER2), from our confident labels.
Each example = the exact text the engine gives GLiNER2 at runtime (title + first SPANS_CHARS of page text) and,
for every labelled field, the surface string(s) of the true value found in that text. Fields of the page type that
are not in the text get an empty list (a negative), so the model also learns when to say nothing.
Test-set hosts are excluded.
  python ai/make_spans.py --corpus bigcorpus,bigcorpus2 --exclude-tasks t1.jsonl,t2.jsonl --out spans_train.jsonl
"""
import argparse
import json
import multiprocessing as mp
import os
import re
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bench"))
import common  # noqa: E402
from candidates import Page  # noqa: E402
from fields import FIELDS  # noqa: E402
from spans import LABELS  # noqa: E402
from eval import as_day  # noqa: E402

CHARS = int(os.environ.get("SPANS_CHARS", "4000"))


def surface_forms(value):
    """Strings the value can appear as in page text."""
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)) or re.fullmatch(r"-?\d+(\.\d+)?", str(value)):
        x = float(value)
        forms = {f"{x:,.2f}", f"{x:.2f}", f"{x:,.1f}", f"{x:.1f}", f"{x:,.0f}", f"{x:.0f}", str(value),
                 f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")}
        if x.is_integer():
            forms |= {f"{int(x):,}", str(int(x)), f"{int(x):,}".replace(",", ".")}
        return sorted(forms, key=len, reverse=True)
    return [str(value)]


def find_mentions(text, value):
    low = text.lower()
    d = as_day(value) if not isinstance(value, (int, float)) else None
    if d:
        # the date as the page writes it, in any of the supported languages/formats (ai/dates.py)
        from dates import find_all
        from eval import _day_close
        for iso, raw in find_all(text):
            if _day_close(str(value), iso, d, tuple(iso.split("-"))):
                return [raw]
        return []
    for f in surface_forms(value):
        if not f:
            continue
        pat = re.escape(f.lower())
        if re.fullmatch(r"[\d.,]+", f):
            pat = r"(?<![\d.,])" + pat + r"(?![\d])"
        m = re.search(pat, low)
        if m:
            return [text[m.start():m.end()]]
    return []


def example(task):
    page = Page(task["hidden"], task["url"])
    text = page.title_tag + "\n" + page.text(CHARS)
    ents, found = {}, 0
    for f in FIELDS.get(task["site_type"], []):
        n = f["name"]
        if n not in LABELS or not f.get("question"):
            continue
        if n in task["truth"]:
            m = find_mentions(text, task["truth"][n])
            if m:
                ents[LABELS[n]] = m
                found += 1
            # truth exists but not in this text window: leave the label out (neither positive nor negative)
        # no label for the field is NOT evidence the page lacks it (labels are only the confident ones),
        # so no negatives are written: they would teach the model to miss real values
    return {"text": text, "entities": ents} if found else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--exclude-tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    held = set()
    for p in a.exclude_tasks.split(","):
        for l in open(p, encoding="utf-8"):
            held.add(common.host_of(json.loads(l)["url"]))
    tasks = [t for t in common.load_tasks(a.corpus, a.limit) if common.host_of(t["url"]) not in held]
    with mp.get_context("spawn").Pool(32) as pool:
        exs = [e for e in pool.imap(example, tasks, chunksize=16) if e]
    with open(a.out, "w", encoding="utf-8") as f:
        for e in exs:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    pos = sum(1 for e in exs for v in e["entities"].values() if v)
    print(f"{len(exs)} span examples from {len(tasks)} pages ({pos} positive labels) -> {a.out}")


if __name__ == "__main__":
    main()
