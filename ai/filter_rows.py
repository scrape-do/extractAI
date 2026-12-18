"""Drop Laya training rows of pages whose label is known to be wrong (e.g. listed by bench/type_diff.py --out).
Every row carries its page URL in state.url, so all three kinds (type, pick, verify) of such a page go together.
  python ai/filter_rows.py --rows train_r3/train.jsonl --drop type_diff_wdc.jsonl,type_diff_crux.jsonl --out train_r3/train.clean.jsonl
"""
import argparse
import json
from collections import Counter

ap = argparse.ArgumentParser()
ap.add_argument("--rows", required=True)
ap.add_argument("--drop", required=True, help="jsonl files with a 'url' per line, comma-separated")
ap.add_argument("--out", required=True)
a = ap.parse_args()
drop = {json.loads(l)["url"] for p in a.drop.split(",") for l in open(p, encoding="utf-8") if l.strip()}
kept, gone = Counter(), Counter()
with open(a.out, "w", encoding="utf-8") as out:
    for l in open(a.rows, encoding="utf-8"):
        r = json.loads(l)
        kind = "type" if "site_type" in r["questions"] else ("verify" if all(isinstance(v, bool) for v in r["expected"].values()) else "pick")
        if (r.get("state") or {}).get("url") in drop:
            gone[kind] += 1
            continue
        kept[kind] += 1
        out.write(l)
print(f"{len(drop)} pages to drop; rows kept {dict(kept)}, dropped {dict(gone)} -> {a.out}")
