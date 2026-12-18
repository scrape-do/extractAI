"""Today's training labels on the fetched pages, computed exactly as the training data is built:
bench/common._task (site's own markup + agreeing open-source finders, PRODUCT_EXTRA_LABELS) then
clean_truth(visible_only=True) (bench/build_demo_eval.py does the same).
  python flywheel/labels_now.py  -> data/labels_now.jsonl  {url, host, task: bool, truth, sources, dropped}
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402


def one(rec):
    import common
    if os.environ.get("FIX_COMMA") == "1":
        fwlib.patch_visible()
    path = os.path.join(fwlib.HTML_DIR, rec["file"])
    t = common._task((rec["url"], path, False))
    if not t:
        return {"url": rec["url"], "host": rec["host"], "task": False, "truth": {}, "sources": {}, "raw": {}, "dropped": []}
    raw = dict(t["truth"])
    st = t["site_type"]
    if st != "ecommerce_product":
        return {"url": rec["url"], "host": rec["host"], "task": False, "site_type": st, "truth": {}, "sources": {}, "raw": raw, "dropped": []}
    common.clean_truth(t, visible_only=True)
    dropped = sorted(set(raw) - set(t["truth"]))
    return {"url": rec["url"], "host": rec["host"], "task": True, "site_type": st, "truth": t["truth"],
            "sources": t.get("label_sources", {}), "raw": raw, "dropped": dropped}


def main():
    pages = [json.loads(l) for l in open(os.path.join(fwlib.OUT, "pages.jsonl"), encoding="utf-8")]
    pages = [p for p in pages if p.get("product")]
    out = os.path.join(fwlib.OUT, "labels_now_fix.jsonl" if os.environ.get("FIX_COMMA") == "1" else "labels_now.jsonl")
    with ProcessPoolExecutor(8) as ex, open(out, "w", encoding="utf-8", newline="\n") as f:
        n = 0
        for r in ex.map(one, pages, chunksize=4):
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            n += 1
    print(f"{n} pages labelled -> {out}")


if __name__ == "__main__":
    main()
