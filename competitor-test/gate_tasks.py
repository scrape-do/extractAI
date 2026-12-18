"""Tasks for our engine from the stored copies of the product gate set (60 shops, 180 pages, gate_set.py).

  python competitor-test/gate_tasks.py <out.jsonl>

One line per page: uid, url, site_type, site (the shop's domain), raw (the page as fetched on 15 Dec 2026) and hidden
(the same page without its structured data, by the patterns of bench/common.py HIDE, as v10_tasks.py does it). truth
stays empty: the gate is scored against the truth its own PREREG.md describes, not by the bench.
Building this file reads no model and no provider answer.
"""
import gzip
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.pop("CT_DATA", None)
import v10_tasks as T  # noqa: E402  (its hide() and the check against bench/common.py)

GATE = os.environ.get("GATE_DIR") or os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run"), "gate_product_2026-12")   # GATE_DIR: a later gate set, same layout


def main():
    out = sys.argv[1]
    src = open(os.path.join(HERE, "..", "bench", "common.py"), encoding="utf-8").read()
    for pat in T.HIDE_SRC:
        if pat not in src:
            sys.exit("STOP: bench/common.py HIDE no longer holds this pattern: " + pat)
    n = 0
    with open(out, "w", encoding="utf-8") as f:
        for line in open(os.path.join(GATE, "pages.jsonl"), encoding="utf-8"):
            p = json.loads(line)
            with gzip.open(os.path.join(GATE, "html", p["uid"] + ".html.gz"), "rt", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
            f.write(json.dumps({"uid": p["uid"], "url": p["url"], "site_type": "ecommerce_product", "phase": "cold", "site": p["domain"],
                                "truth": {}, "label_sources": {}, "hidden": T.hide(raw), "raw": raw}, ensure_ascii=False) + "\n")
            n += 1
    print(f"{n} gate pages -> {out}")


if __name__ == "__main__":
    main()
