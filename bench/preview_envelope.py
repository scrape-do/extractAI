"""Render saved engine outputs in the proposed output envelope (B: Zyte-shaped data + metadata map with per-field
confidence and flags), using per-field thresholds from field_thresholds.py. No fetching: saved test pages only.
  python bench/preview_envelope.py --rows typegiven-test.jsonl --tasks test.jsonl --thresholds field-thresholds.json --n 4 --out preview.json"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402
from coverage import confidence, title_alternatives  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--rows", required=True)
ap.add_argument("--tasks", required=True)
ap.add_argument("--thresholds", required=True)
ap.add_argument("--n", type=int, default=4)
ap.add_argument("--out", required=True)
a = ap.parse_args()

TH = {f["field"]: f["threshold"] for f in json.load(open(a.thresholds, encoding="utf-8"))["fields"]}
OURS_TO_ZYTE = {"title": "name", "price": "price", "original_price": "regularPrice", "currency": "currency", "sku": "sku",
                "brand": "brand.name", "rating": "aggregateRating.ratingValue", "review_count": "aggregateRating.reviewCount",
                "in_stock": "availability", "breadcrumbs": "breadcrumbs"}
IMPORTANT = {"name", "price", "currency", "regularPrice", "availability", "sku", "brand.name"}
LOW = 0.9  # returned but flagged below this, for fields without a fitted threshold

tasks = {t["url"]: t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["site_type"] == "ecommerce_product"}


def put(d, path, v):
    ks = path.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = v


def envelope(row):
    p = row["pred"]
    f, src = p.get("fields") or {}, p.get("source") or {}
    data, conf, flags = {"url": row["url"]}, {}, []
    for ours, path in OURS_TO_ZYTE.items():
        v = f.get(ours)
        if v in (None, "", []):
            continue
        c = confidence(src.get(ours))
        th = TH.get(ours)
        if ours == "in_stock":
            v = "InStock" if v else "OutOfStock"
        elif ours in ("price", "original_price"):
            v = f"{float(v):.2f}".rstrip("0").rstrip(".") if isinstance(v, (int, float)) else str(v)
        elif ours == "breadcrumbs":
            v = [{"name": x} for x in v]
        if c is not None and src.get(ours, "").startswith("laya:"):
            if path in IMPORTANT and not (th is not None and th > 1):  # no threshold reached the target: score not trusted
                conf[path] = round(c, 2)
            if th is not None and c < th:
                flags.append({"path": path, "code": "WITHHELD_LOW_CONFIDENCE"})
                continue
            if th is None and c < LOW:
                flags.append({"path": path, "code": "LOW_CONFIDENCE"})
        if ours == "currency" and not str(src.get("currency", "")).startswith("laya:"):
            flags.append({"path": path, "code": "CURRENCY_INFERRED"})
        put(data, path, v)
    core = ["name", "price", "currency", "availability", "sku", "brand.name"]
    got = sum(1 for k in core if (data.get(k) if "." not in k else data.get(k.split(".")[0], {}).get(k.split(".")[1])) is not None)
    meta = {"pageType": "product (chosen by the customer)", "model": "laya round 5b, generalist, type given",
            "extractFrom": "httpResponseBody", "fieldConfidence": conf, "flags": flags, "coverage": {"core": round(got / len(core), 2)}}
    return {"data": data, "metadata": meta}


def check(row, env):
    t = tasks[row["url"]]
    out = []
    flat = {"title": env["data"].get("name"), "price": env["data"].get("price"), "sku": env["data"].get("sku"),
            "brand": (env["data"].get("brand") or {}).get("name"),
            "rating": (env["data"].get("aggregateRating") or {}).get("ratingValue"),
            "review_count": (env["data"].get("aggregateRating") or {}).get("reviewCount")}
    for k, v in t["truth"].items():
        got = flat.get(k)
        ok = got is not None and (same(got, v) or (k == "title" and any(same(got, x) for x in title_alternatives(t))))
        out.append({"field": OURS_TO_ZYTE.get(k, k), "truth": v, "returned": got is not None, "right": bool(ok)})
    return out


rows = [r for r in map(json.loads, open(a.rows, encoding="utf-8")) if r["url"] in tasks]
picked, seen_cur = [], set()
for r in rows:
    f = r["pred"].get("fields") or {}
    cur = f.get("currency")
    if len(tasks[r["url"]]["truth"]) < 3 or sum(v not in (None, "", []) for v in f.values()) < 6 or cur in seen_cur:
        continue
    seen_cur.add(cur)
    env = envelope(r)
    picked.append({"envelope": env, "answerKey": check(r, env)})
    if len(picked) == a.n:
        break
json.dump(picked, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
for p in picked:
    print(p["envelope"]["data"]["url"], "| flags:", [f"{x['path']}:{x['code']}" for x in p["envelope"]["metadata"]["flags"]],
          "| key:", [(x["field"], "ok" if x["right"] else ("withheld/absent" if not x["returned"] else "WRONG")) for x in p["answerKey"]])
