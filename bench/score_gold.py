"""Score runs, and our markup-built answer key itself, against the screenshot answer key (bench/gold_label.py).
Per field, on pages whose screenshot shows the field: right / wrong / empty. On pages that do not show it: how often
a value came back anyway (from markup it can be correct; the screenshot cannot judge it).
  python bench/score_gold.py --gold gold_demo.jsonl --tasks product_demo.jsonl key mine=run.jsonl mine+markup=run2.jsonl
"key" scores the tasks' own truth (the answer key the benchmarks use). --show FIELD prints the disagreements.
"""
import argparse
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import same  # noqa: E402

FIELDS = ["title", "price", "original_price", "currency", "in_stock", "brand", "sku", "rating", "review_count"]
FIELDS_BY_TYPE = {"ecommerce_product": FIELDS, "real_estate_listing": ["title", "price", "currency", "bedrooms", "bathrooms", "area", "address"]}


def gold_value(g, f):
    v = g.get(f)
    if f == "currency" and isinstance(v, str):
        v = v.upper().strip()
    if f == "brand" and g.get("brand_where") == "none":
        v = None
    return v


def _num(v):
    return v.get("value") if isinstance(v, dict) else v


def match(f, got, want, g):
    if got in (None, "", []):
        return None
    if f == "title":
        return same(got, want) or same(str(got).split(" | ")[0], want)
    if f == "sku":
        a, b = re.sub(r"[\s\-_.]", "", str(got)).lower(), re.sub(r"[\s\-_.]", "", str(want)).lower()
        return a == b
    if f == "brand":
        return same(got, want)
    if f == "area":
        got = _num(got)
    if f in ("price", "original_price", "rating", "bedrooms", "bathrooms", "area"):
        try:
            return abs(float(got) - float(want)) <= max(0.011, abs(float(want)) * 0.005)
        except (TypeError, ValueError):
            return same(got, want)
    if f == "review_count":
        try:
            return int(float(got)) == int(want)
        except (TypeError, ValueError):
            return False
    return same(got, want)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--show", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--type", default="ecommerce_product")
    ap.add_argument("runs", nargs="+", help="'key' or label=path.jsonl")
    a = ap.parse_args()
    global FIELDS
    FIELDS = FIELDS_BY_TYPE[a.type]
    gold = {}
    for l in open(a.gold, encoding="utf-8"):
        r = json.loads(l)
        if r.get("gold", {}).get("page_ok"):
            gold[r["url"]] = r["gold"]
    tasks = {t["url"]: t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["url"] in gold}
    urls = [u for u in gold if u in tasks]
    report = {"pages": len(urls), "runs": {}}
    print(f"{len(urls)} pages with a screenshot answer key (page_ok)\n")
    for spec in a.runs:
        name, path = (spec, None) if spec == "key" else spec.split("=", 1)
        if path:
            preds = {r["url"]: ((r.get("pred") or {}).get("fields") or {}) for r in map(json.loads, open(path, encoding="utf-8"))}
        else:
            preds = {u: tasks[u]["truth"] for u in urls}
        st = {f: collections.Counter() for f in FIELDS}
        bad = collections.defaultdict(list)
        for u in urls:
            p, g = preds.get(u, {}), gold[u]
            for f in FIELDS:
                want = gold_value(g, f)
                got = p.get(f)
                if want is None:
                    st[f]["not_shown"] += 1
                    st[f]["filled_not_shown"] += got not in (None, "", [])
                    continue
                st[f]["shown"] += 1
                m = match(f, got, want, g)
                st[f]["right" if m else "empty" if m is None else "wrong"] += 1
                if not m:
                    bad[f].append((u, got, want, g.get("price_text") if f in ("price", "original_price") else g.get("sku_label") if f == "sku" else g.get("brand_where") if f == "brand" else None))
        report["runs"][name] = {f: dict(st[f]) for f in FIELDS}
        print(f"## {name}")
        print("| field | shown | right | wrong | empty | not shown: filled anyway |")
        print("|---|---|---|---|---|---|")
        tot = collections.Counter()
        for f in FIELDS:
            s = st[f]
            n = s["shown"] or 1
            tot.update({k: s[k] for k in ("shown", "right", "wrong", "empty")})
            print(f"| {f} | {s['shown']} | {100 * s['right'] / n:.1f}% | {100 * s['wrong'] / n:.1f}% | {100 * s['empty'] / n:.1f}% | "
                  f"{s['filled_not_shown']}/{s['not_shown']} |")
        n = tot["shown"] or 1
        print(f"| **all** | {tot['shown']} | **{100 * tot['right'] / n:.1f}%** | {100 * tot['wrong'] / n:.1f}% | {100 * tot['empty'] / n:.1f}% | |\n")
        if a.show:
            for u, got, want, extra in bad.get(a.show, [])[:40]:
                print(f"  {a.show}: got {json.dumps(got, ensure_ascii=False)[:60]} | screenshot {json.dumps(want, ensure_ascii=False)[:60]} | {extra} | {u[:80]}")
            print()
    if a.out:
        json.dump(report, open(a.out, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
