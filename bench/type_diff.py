"""How a change to the declared-type rule (engine.structured_type) moves the labels of a tasks file.
Re-reads each page's original HTML, applies the current rule, and lists old -> new type changes with sample URLs.
  python bench/type_diff.py --tasks tasks_crux_dev_full.jsonl --corpus /workspace/bigcorpus2 [--out changed.jsonl]
"""
import argparse
import gzip
import json
import multiprocessing as mp
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ai"))


def _new_type(job):
    url, path = job
    from candidates import Page
    import engine
    try:
        raw = (gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.endswith(".gz") else open(path, encoding="utf-8", errors="replace")).read()
        st, why = engine.structured_type(Page(raw, url), url)
        return url, st, why
    except Exception as e:
        return url, None, f"error:{type(e).__name__}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--corpus", required=True, help="one or more corpus dirs, comma-separated")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", default="", help="write {url, old, new, why} for every changed page")
    a = ap.parse_args()
    old = {t["url"]: t["site_type"] for t in (json.loads(l) for p in a.tasks.split(",") for l in open(p, encoding="utf-8"))}
    files = {}
    for cdir in a.corpus.split(","):
        for l in open(os.path.join(cdir, "manifest.jsonl"), encoding="utf-8"):
            r = json.loads(l)
            if r.get("ok") and r["url"] in old:
                files[r["url"]] = os.path.join(cdir, "html", r["file"])
    with mp.get_context("spawn").Pool(a.workers) as pool:
        res = list(pool.imap(_new_type, files.items(), chunksize=16))
    moves, ex = Counter(), defaultdict(list)
    out = open(a.out, "w", encoding="utf-8") if a.out else None
    for url, st, why in res:
        st = st if st and not st.startswith("listing?") else None  # tasks only keep declared types
        if st != old[url]:
            moves[(old[url], st)] += 1
            ex[(old[url], st)].append(url)
            if out:
                out.write(json.dumps({"url": url, "old": old[url], "new": st, "why": why}) + "\n")
    print(f"{len(res)} pages re-typed; {sum(moves.values())} change ({100 * sum(moves.values()) / max(len(res), 1):.1f}%)")
    for (o, n), c in moves.most_common(15):
        print(f"{c:5}  {o:22} -> {n}")
        for u in ex[(o, n)][:3]:
            print(f"         {u[:105]}")


if __name__ == "__main__":
    main()
