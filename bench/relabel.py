"""Rebuild a tasks file for the SAME URLs with the current labelling rules (from the original HTML).
  python bench/relabel.py --tasks tasks_1500.jsonl --corpus bigcorpus --out tasks_1500_v2.jsonl
Prints how many labels were dropped/changed, so the effect of a labelling change is visible.
"""
import argparse
import json
import multiprocessing as mp
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--visible-only", action="store_true",
                    help="keep a label only if a reader can see the value on the page without its structured data")
    a = ap.parse_args()
    old = [json.loads(l) for l in open(a.tasks, encoding="utf-8")]
    files = {}
    for l in open(os.path.join(a.corpus, "manifest.jsonl"), encoding="utf-8"):
        r = json.loads(l)
        if r.get("ok"):
            files[r["url"]] = os.path.join(a.corpus, "html", r["file"])
    jobs = [(t["url"], files[t["url"]], False) for t in old if t["url"] in files]
    with mp.get_context("spawn").Pool(a.workers) as pool:
        new = {t["url"]: t for t in pool.imap(common._task, jobs, chunksize=8) if t}
    # implausible labels always go; with --visible-only also values the page never shows: the benchmark hides the
    # structured data, so nobody can extract those
    gone = sum(common.clean_truth(t, visible_only=a.visible_only) for t in new.values())
    print(f"dropped {gone} implausible{' or invisible' if a.visible_only else ''} labels", flush=True)
    dropped = changed = kept = 0
    with open(a.out, "w", encoding="utf-8") as f:
        for t in old:
            n = new.get(t["url"])
            if not n:
                continue
            for k, v in t["truth"].items():
                if k not in n["truth"]:
                    dropped += 1
                elif not common.same(n["truth"][k], v):
                    changed += 1
                else:
                    kept += 1
            f.write(json.dumps(n, ensure_ascii=False, default=str) + "\n")
    print(f"{len(new)} of {len(old)} tasks relabelled -> {a.out}; labels kept {kept}, dropped {dropped}, changed {changed}, "
          f"now {sum(len(t['truth']) for t in new.values())} labels")


if __name__ == "__main__":
    main()
