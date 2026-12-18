"""A label-policy variant of existing training rows: where the taught answer is "none" although the page's own data
holds a value for the field, teach that value instead.

  python decision_bench/relabel_pagedata.py --rows-in train_25.jsonl --rows-out train_25_pd.jsonl [--fields sku,rating,review_count]

Why: the rows of round v10 take their labels from screenshots, so a product code, rating or review count that sits in
the page's own data but is not printed was taught as "none" (82% of 5,303 such code questions). The competitor
benchmark, like every provider, counts those values. This script changes nothing else: same pages, same questions,
same options. A question is relabelled only when exactly one option carries the page's own data (its text holds
"[page data" in one of the three marks ai/engine.py writes) and the taught answer was "none".
"""
import argparse
import collections
import json
import re

MARK = re.compile(r"\[page data[^\]]*\]")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows-in", required=True)
    ap.add_argument("--rows-out", required=True)
    ap.add_argument("--fields", default="sku,rating,review_count")
    a = ap.parse_args()
    fields = set(a.fields.split(","))
    seen = collections.Counter()
    changed = collections.Counter()
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            for f, q in r["questions"].items():
                if f not in fields or q.get("type") != "choice":
                    continue
                seen[f] += 1
                if r["expected"].get(f) != "none":
                    continue
                pd = [k for k, v in q["criteria"].items() if k != "none" and MARK.search(str(v))]
                if len(pd) == 1:
                    r["expected"][f] = pd[0]
                    changed[f] += 1
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("RELABEL-OK " + ", ".join(f"{f}: {changed[f]} of {seen[f]} questions now teach the page's own data" for f in sorted(seen)) + f" -> {a.rows_out}")


if __name__ == "__main__":
    main()
