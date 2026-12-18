"""Blind judging package for disputed values: no provider names, ours not marked, everything shuffled.

  python blind_pack.py make <pack> [--keys all-manual | <file with one uid|field per line>] [--sample N]
      -> data/blind/<pack>/items.json      what the judge sees: field, rules, URL, candidate values V1..Vn, page copies
         data/blind/<pack>/pages/Pnn/      anonymised copies of every saved page of that URL (ours and providers')
         data/blind/<pack>/JUDGE.md        instructions for the judge
         data/blind/<pack>/.key.json       labels -> sources and the original decision (the judge must not open it)
  python blind_pack.py score <pack>      -> re-score with the judge's data/blind/<pack>/decisions.json replacing the
                                            original manual decisions for those keys; prints old vs blind accuracy
"""
import json
import os
import random
import shutil
import sys

import analyze as A
import ctlib
import normalize as N
import schemas

HTML = os.path.join(ctlib.DATA, "html")
RULES = """\
- title, address: format differences are fine (case, punctuation, a transliterated or translated title of the same item).
- sku: any product code the page shows for this product counts (SKU, model, MPN, EAN/UPC, ASIN). A URL slug, an image id
  or a code of a different product does not.
- brand: the brand or manufacturer. A shop's own name counts only when the shop sells its own brand and the page says so.
- price / original_price: the current price a buyer pays / the old price shown next to a discount. Not a per-month, per-m2
  or related product's price. Another market's price for the same item (geo variant, other currency) counts.
- in_stock: can the main item be bought now.
- numbers: within 1% (area 2%, rating 0.05).
- empty: leaving a field empty is right when the page does not show it."""


def make(pack, keys_arg, sample):
    table = A.build()
    tr = A.truths(table)
    dec = A.load_decisions()
    if keys_arg in (None, "all-manual"):
        keys = sorted(dec)
    else:
        with open(keys_arg, encoding="utf-8") as f:
            keys = [x.strip() for x in f if x.strip()]
    rnd = random.Random(20261028)
    if sample and sample < len(keys):
        keys = rnd.sample(keys, sample)
    out_dir = os.path.join(ctlib.DATA, "blind", pack)
    if os.path.exists(out_dir):
        sys.exit(f"{out_dir} exists: pick a new pack name")
    os.makedirs(os.path.join(out_dir, "pages"))
    uids = sorted({k.split("|")[0] for k in keys})
    rnd.shuffle(uids)
    page_id = {u: f"P{i + 1:03}" for i, u in enumerate(uids)}
    page_files = {}
    for u in uids:
        srcs = [d for d in sorted(os.listdir(HTML)) if os.path.exists(os.path.join(HTML, d, u + ".html"))]
        rnd.shuffle(srcs)
        pd = os.path.join(out_dir, "pages", page_id[u])
        os.makedirs(pd)
        page_files[u] = []
        for i, s in enumerate(srcs):
            name = f"copy-{i + 1}.html"
            shutil.copyfile(os.path.join(HTML, s, u + ".html"), os.path.join(pd, name))
            page_files[u].append((f"pages/{page_id[u]}/{name}", s))
    items, key = [], {}
    order = list(keys)
    rnd.shuffle(order)
    for n, k in enumerate(order):
        uid, f = k.split("|")
        t = table[uid]
        pt = t["item"]["page_type"]
        vals = {s: r["norm"].get(f) for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is not None}
        cl = A.clusters(f, vals)
        rnd.shuffle(cl)
        empty = sorted(s for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is None)
        iid = f"B{n + 1:03}"
        cands = [{"label": f"V{i + 1}", "value": c[0]} for i, c in enumerate(cl)]
        items.append({"id": iid, "page_type": pt, "field": f, "definition": schemas.PROPS[pt][f]["description"],
                      "url": t["item"]["url"], "candidates": cands, "some_sources_left_it_empty": bool(empty),
                      "page_copies": [p for p, _ in page_files[uid]]})
        key[iid] = {"key": k, "labels": {f"V{i + 1}": {"value": c[0], "sources": c[1]} for i, c in enumerate(cl)},
                    "empty": empty, "copies": dict(page_files[uid]), "original": dec.get(k), "original_rule": tr[k][1]}
    ctlib.save_json(os.path.join(out_dir, "items.json"), items)
    ctlib.save_json(os.path.join(out_dir, ".key.json"), key)
    with open(os.path.join(out_dir, "JUDGE.md"), "w", encoding="utf-8") as fh:
        fh.write(f"""# Judging {len(items)} disputed values

Each item in items.json is one field of one web page, with the values different extractors returned (V1, V2, ...)
in random order. Which extractor gave which value is hidden on purpose. Decide from the page itself.

Evidence: the saved copies of the page listed in page_copies (the same URL fetched by different services, so they can
differ: geo, rendering, a block page). Read them with grep / python (visible text, JSON-LD, meta tags, scripts).
A copy that is a block page, an error page or a different page is not evidence for this item.

Rules (apply exactly these):
{RULES}

Write decisions.json next to items.json, one entry per item id:
  "B001": {{"right": ["V2"], "empty_ok": false, "other": null, "copy_used": "copy-2", "note": "JSON-LD offers.price 49.90"}}
- right: every candidate label that is an acceptable answer (can be several, or none).
- empty_ok: true when leaving the field empty is also right (the page does not show it, or shows it only in a way the
  rules exclude).
- other: the right value when no candidate is right and the page shows one, else null.
- note: the evidence in under 20 words.
Never open .key.json. Do not look at any file outside this folder.
""")
    print(f"{len(items)} items, {len(uids)} pages -> {out_dir}")


def score(pack):
    out_dir = os.path.join(ctlib.DATA, "blind", pack)
    key = ctlib.load_json(os.path.join(out_dir, ".key.json"))
    blind = ctlib.load_json(os.path.join(out_dir, "decisions.json"))
    table = A.build()
    tr_old = A.truths(table)
    tr_new = dict(tr_old)
    flips = {"same": 0, "changed": 0, "missing": 0}
    for iid, kk in key.items():
        b = blind.get(iid)
        if b is None:
            flips["missing"] += 1
            continue
        f = kk["key"].split("|")[1]
        tv = [kk["labels"][lab]["value"] for lab in b.get("right") or [] if lab in kk["labels"]]
        if b.get("other") not in (None, ""):
            tv.append(N.normalize(f, b["other"]))
        if b.get("empty_ok"):
            tv.append(A.ABSENT)
        tv = A.ABSENT if tv == [A.ABSENT] else (tv or A.ABSENT)
        old = tr_old[kk["key"]][0]
        flips["same" if json.dumps(old, default=str, sort_keys=True) == json.dumps(tv, default=str, sort_keys=True) else "changed"] += 1
        tr_new[kk["key"]] = (tv, "blind", None)
    print("blind vs original truth:", flips)
    for name, tr in (("original", tr_old), ("blind", tr_new)):
        print(f"\n{name}")
        for pt in schemas.SCORED:
            row = []
            for p in A.SOURCES:
                c = j = 0
                for uid, t in table.items():
                    r = t["row"].get(p)
                    if t["item"]["page_type"] != pt or not r or not r["ok"]:
                        continue
                    for f in schemas.SCORED[pt]:
                        tv = tr[A.key(uid, f)][0]
                        if tv is None:
                            continue
                        v, alts = r["norm"].get(f), r["norm"].get("_sku_alts")
                        if tv == A.ABSENT:
                            j += v is not None
                            continue
                        if v is None and A.ABSENT in tv:
                            continue
                        j += 1
                        c += v is not None and any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != A.ABSENT)
                if j:
                    row.append(f"{p} {100 * c / j:.1f}")
            print(f"  {pt}: " + " | ".join(row))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "make":
        ks = a[a.index("--keys") + 1] if "--keys" in a else None
        sm = int(a[a.index("--sample") + 1]) if "--sample" in a else None
        make(a[1], ks, sm)
    elif a and a[0] == "score":
        score(a[1])
    else:
        sys.exit(__doc__)
