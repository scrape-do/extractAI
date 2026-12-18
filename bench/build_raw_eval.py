"""An eval set that keeps each page's served HTML ("raw", markup included) next to the markup-stripped copy ("hidden"),
so a run can read the page as served (BENCH_MARKUP=1, the both-readers mode) and the screenshot answer key can judge it.
25 Oct 2026: fresh held-out shops (none in training or any other eval set).
  python bench/build_raw_eval.py --corpus $SCRAPE_AI_RUN/fresh/corpus --out $SCRAPE_AI_RUN/data/product_fresh_raw.jsonl
"""
import argparse
import collections
import gzip
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--type", default="ecommerce_product")
    a = ap.parse_args()
    tasks = common.load_tasks(a.corpus, need_fields=False)
    files = {}
    for line in open(os.path.join(a.corpus, "manifest.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if r.get("file"):
            files[r["url"]] = r["file"]
    print(len(tasks), "tasks", collections.Counter(t["site_type"] for t in tasks).most_common(6))
    kept = 0
    with open(a.out, "w", encoding="utf-8") as out:
        for t in tasks:
            if t["site_type"] != a.type or t["url"] not in files:
                continue
            p = files[t["url"]]
            p = p if os.path.isabs(p) else os.path.join(a.corpus, p)
            if not os.path.exists(p):  # fetch_bulk keeps pages under html/
                p = os.path.join(a.corpus, "html", os.path.basename(p))
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                t["raw"] = f.read()
            common.clean_truth(t, visible_only=True)
            out.write(json.dumps(t, ensure_ascii=False) + "\n")
            kept += 1
    print(f"{kept} {a.type} tasks with raw HTML -> {a.out}")


if __name__ == "__main__":
    main()
