"""Blind judging package for the second run (B, C2, C3): a copy of blind_pack.py that reads the new data.
No provider names, ours not marked, everything shuffled. The original blind_pack.py is unchanged.

  python blind_pack_bc.py make <pack> --sets c3,b[,c2]
      -> <run folder>/competitor-test/blind_bc/<pack>/items.json   what the judge sees: field, rules, URL,
                                                                        candidate values V1..Vn, page copies
         .../<pack>/pages/Pnnn/copy-k.html   every saved copy of that URL (our Scrape.do copy and providers'), unzipped
         .../<pack>/JUDGE.md                 instructions for the judge
         .../<pack>/.key.json                labels -> sources (the judge must not open it)
      Keys already in an earlier pack under blind_bc/ are left out, so a later pack only adds new ones.
  python blind_pack_bc.py score <pack>
      -> merges the judge's decisions.json into data/<set>/decisions_blind.json (read by analyze_bc.py)
Run without CT_DATA.
"""
import gzip
import json
import os
import random
import shutil
import sys

import analyze_bc as A
import ctlib
import normalize as N
import schemas

ROOT = os.path.join(A.BIG, "blind_bc")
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


def packed_keys():
    out = set()
    if os.path.isdir(ROOT):
        for p in os.listdir(ROOT):
            k = os.path.join(ROOT, p, ".key.json")
            if os.path.exists(k):
                out |= {v["set"] + ":" + v["key"] for v in ctlib.load_json(k).values()}
    return out


def first_truth_values(uid, f):
    """C2: the first run's settled truth values for this key, offered as candidates like any other."""
    _, tr0 = A.first_run_truth()
    tv = tr0[A.key(uid, f)][0]
    return [] if tv in (None, A.ABSENT) else [x for x in tv if x != A.ABSENT]


def make(pack, sets):
    out_dir = os.path.join(ROOT, pack)
    if os.path.exists(out_dir):
        sys.exit(f"{out_dir} exists: pick a new pack name")
    done = packed_keys()
    rnd = random.Random(f"bc-{pack}")
    todo = []  # (set, key, table)
    tables = {}
    for ds in sets:
        ks, table, tr = A.blind_keys(ds)
        tables[ds] = (table, tr)
        todo += [(ds, k) for k in ks if ds + ":" + k not in done]
    if not todo:
        sys.exit("nothing new to judge")
    os.makedirs(os.path.join(out_dir, "pages"))
    pages_needed = sorted({(ds, k.split("|")[0]) for ds, k in todo})
    rnd.shuffle(pages_needed)
    page_id = {p: f"P{i + 1:03}" for i, p in enumerate(pages_needed)}
    page_files = {}
    for ds, uid in pages_needed:
        srcs = A.pages(ds, uid)
        rnd.shuffle(srcs)
        pd = os.path.join(out_dir, "pages", page_id[(ds, uid)])
        os.makedirs(pd)
        page_files[(ds, uid)] = []
        for i, (s, path) in enumerate(srcs):
            name = f"copy-{i + 1}.html"
            dst = os.path.join(pd, name)
            if path.endswith(".gz"):
                with gzip.open(path, "rb") as fi, open(dst, "wb") as fo:
                    shutil.copyfileobj(fi, fo)
            else:
                shutil.copyfile(path, dst)
            page_files[(ds, uid)].append((f"pages/{page_id[(ds, uid)]}/{name}", s))
    items, key = [], {}
    rnd.shuffle(todo)
    for n, (ds, k) in enumerate(todo):
        uid, f = k.split("|")
        table, tr = tables[ds]
        t = table[uid]
        pt = t["item"]["page_type"]
        vals = {s: r["norm"].get(f) for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is not None}
        if ds == "c2":
            for i, x in enumerate(first_truth_values(uid, f)):
                vals[f"first-run-truth-{i}"] = x
        cl = A.clusters(f, vals)
        rnd.shuffle(cl)
        empty = sorted(s for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is None)
        iid = f"Q{n + 1:03}"
        cands = [{"label": f"V{i + 1}", "value": c[0]} for i, c in enumerate(cl)]
        items.append({"id": iid, "page_type": pt, "field": f, "definition": schemas.PROPS[pt][f]["description"],
                      "url": t["item"]["url"], "candidates": cands, "some_sources_left_it_empty": bool(empty),
                      "page_copies": [p for p, _ in page_files[(ds, uid)]]})
        key[iid] = {"set": ds, "key": k, "labels": {f"V{i + 1}": {"value": c[0], "sources": c[1]} for i, c in enumerate(cl)},
                    "empty": empty, "copies": dict(page_files[(ds, uid)]), "rule": tr[k][1]}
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
  "Q001": {{"right": ["V2"], "empty_ok": false, "other": null, "copy_used": "copy-2", "note": "JSON-LD offers.price 49.90"}}
- right: every candidate label that is an acceptable answer (can be several, or none).
- empty_ok: true when leaving the field empty is also right (the page does not show it, or shows it only in a way the
  rules exclude).
- other: the right value when no candidate is right and the page shows one, else null.
- note: the evidence in under 20 words.
Never open .key.json. Do not look at any file outside this folder.
""")
    by = {}
    for ds, _ in todo:
        by[ds] = by.get(ds, 0) + 1
    print(f"{len(items)} items {by}, {len(pages_needed)} pages -> {out_dir}")


def score(pack):
    out_dir = os.path.join(ROOT, pack)
    key = ctlib.load_json(os.path.join(out_dir, ".key.json"))
    blind = ctlib.load_json(os.path.join(out_dir, "decisions.json"))
    merged, missing = {}, 0
    for iid, kk in key.items():
        b = blind.get(iid)
        if b is None:
            missing += 1
            continue
        f = kk["key"].split("|")[1]
        tv = [kk["labels"][lab]["value"] for lab in b.get("right") or [] if lab in kk["labels"]]
        if b.get("other") not in (None, ""):
            o = N.normalize(f, b["other"])
            if o is not None:
                tv.append(o)
        if b.get("empty_ok"):
            tv.append(A.ABSENT)
        tv = A.ABSENT if (not tv or tv == [A.ABSENT]) else tv
        merged.setdefault(kk["set"], {})[kk["key"]] = tv
    for ds, d in merged.items():
        path = os.path.join(A.ds_dir(ds), "decisions_blind.json")
        cur = ctlib.load_json(path, {})
        cur.update(d)
        ctlib.save_json(path, cur)
        print(f"{ds}: {len(d)} decisions -> {path}")
    print(f"missing decisions: {missing}")


if __name__ == "__main__":
    if os.environ.get("CT_DATA"):
        sys.exit("run without CT_DATA")
    a = sys.argv[1:]
    if a and a[0] == "make":
        ss = a[a.index("--sets") + 1].split(",") if "--sets" in a else ["c3", "b"]
        make(a[1], ss)
    elif a and a[0] == "score":
        score(a[1])
    else:
        sys.exit(__doc__)
