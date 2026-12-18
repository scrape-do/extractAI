"""A held-out product test set with every product field labelled, from the autoparser's replay cache (the demo's 25
shops, none of them in training; cached pages keep their markup, so the new labels can be read). 24 Oct 2026.
  python bench/build_demo_eval.py --out $SCRAPE_AI_RUN/data/product_demo_v5.jsonl
"""
import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--type", default="ecommerce_product")
a = ap.parse_args()
AP = os.path.join(HERE, "..", "autoparser")
if not os.path.isfile(os.path.join(AP, "demo_urls.json")):   # not in the release: the demo's own URL list
    sys.exit("autoparser/demo_urls.json is missing (the demo's URL list is not part of the release)")
urls = json.load(open(os.path.join(AP, "demo_urls.json"), encoding="utf-8"))[a.type]
index = {}
for l in open(os.path.join(AP, "data", "cache", "index.jsonl"), encoding="utf-8"):
    r = json.loads(l)
    index[r["url"]] = os.path.join(AP, "data", "cache", r["file"])
n = kept = 0
fields, dropped = collections.Counter(), 0
with open(a.out, "w", encoding="utf-8") as f:
    for host, us in urls.items():
        for u in us:
            if u not in index:
                continue
            t = common._task((u, index[u], False))
            n += 1
            if not t or t["site_type"] != a.type:
                continue
            dropped += common.clean_truth(t, visible_only=True)
            if not t["truth"]:
                continue
            kept += 1
            fields.update(t["truth"].keys())
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
print(f"pages read {n}, kept {kept} (labels dropped as not visible / implausible: {dropped})")
print("labels per field:", dict(fields.most_common()))
