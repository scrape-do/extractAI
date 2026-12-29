"""Failure-site pages -> training tasks for the next Laya round (core/failures.py keeps them).
Each task is what ai/make_train.py --tasks reads: {url, site_type, truth, label_sources, hidden}; truth = the verified
parser's values (plausible, scalar), hidden = the page with its markup removed (as every training page). Sites in any
--exclude-tasks file (sealed and eval sets) are never exported, so training pages can not leak into a test.
  ..\\.venv\\Scripts\\python.exe tools/export_failures.py --out <run folder>/failures_tasks.jsonl ^
      --exclude-tasks <run folder>/data/product_test.jsonl,<run folder>/lockbox/product_lockbox_raw.jsonl
"""
import argparse
import collections
import gzip
import json
import os
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "..", "ai"))
sys.path.insert(0, os.path.join(ROOT, "..", "bench"))
from core import failures  # noqa: E402


def host(u):
    return (urlparse(u).hostname or "").lower().removeprefix("www.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--root", default=failures.ROOT, help="failure store (default: the autoparser's data/failures)")
    ap.add_argument("--exclude-tasks", default="", help="comma-separated tasks jsonl files whose hosts are never exported")
    ap.add_argument("--max-per-site", type=int, default=200, help="cap per site, so no single site dominates a round")
    ap.add_argument("--sources", default="build,check,traffic,harvest")
    a = ap.parse_args()
    import common  # bench/common.py: hide(), clean_truth() and the field catalogue
    blocked = set()
    for p in [x for x in a.exclude_tasks.split(",") if x]:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    blocked.add(host(json.loads(line)["url"]))
                except (json.JSONDecodeError, KeyError):
                    pass
    want = set(a.sources.split(","))
    stats = collections.Counter()
    with open(a.out, "w", encoding="utf-8") as out:
        for name in sorted(os.listdir(a.root)) if os.path.isdir(a.root) else []:
            d = os.path.join(a.root, name)
            meta_p, pages_p = os.path.join(d, "meta.json"), os.path.join(d, "pages.jsonl")
            if not (os.path.exists(meta_p) and os.path.exists(pages_p)):
                continue
            meta = json.load(open(meta_p, encoding="utf-8"))
            n = 0
            for line in open(pages_p, encoding="utf-8"):
                row = json.loads(line)
                if host(row["url"]) in blocked:
                    stats["excluded (test site)"] += 1
                    continue
                if row["provenance"]["source"] not in want or n >= a.max_per_site:
                    continue
                with gzip.open(os.path.join(d, "html", row["html"]), "rt", encoding="utf-8") as f:
                    raw = f.read()
                truth = {k: v for k, v in (row.get("labels") or {}).items() if v not in (None, "", []) and not isinstance(v, (list, dict))}
                t = {"url": row["url"], "site_type": meta["page_type"], "truth": truth,
                     "label_sources": {k: [f"parser-verified:v{row['provenance']['parser_version']}:{row['provenance']['source']}"] for k in truth},
                     "hidden": common.hide(raw), "failure_site": meta["key"], "laya_acc_on_site": (meta.get("grade") or {}).get("acc")}
                common.clean_truth(t, visible_only=True)  # the same label rules as every training page
                if not t["truth"]:
                    stats["no label left"] += 1
                    continue
                out.write(json.dumps(t, ensure_ascii=False) + "\n")
                n += 1
                stats["tasks"] += 1
            stats["sites"] += n > 0
    print(json.dumps(dict(stats)), "->", a.out)


if __name__ == "__main__":
    main()
