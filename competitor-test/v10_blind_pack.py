"""Blind judging pack for later models scored on part B (v10_score.py): the new values that lie outside the settled
truth and that a saved copy of the page shows. Same instructions and rules as blind_pack_bc.py. Nothing is written into
data/ or into blind_bc/, and the key (which source gave which value) is kept outside the folders a judge is given.

  python v10_blind_pack.py make <tasks.jsonl> <outside.json> <pack dir> name=<preds jsonl> [name=...] [--parts N]
      -> <pack dir>/part<k>/items.json, pages/Pnnn/copy-j.html, JUDGE.md     one folder per judge
         <pack dir>/_keys/part<k>.key.json                                    labels -> sources and the truth key
  python v10_blind_pack.py score <pack dir> <decisions out.json>
      -> {"<uid>|<field>": [accepted normalised values, or "__ABSENT__"]}, the file v10_score.py --decisions takes
Run without CT_DATA.
"""
import gzip
import json
import os
import random
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_bc as A  # noqa: E402
import blind_pack_bc as B  # noqa: E402
import normalize as N  # noqa: E402
import schemas  # noqa: E402
import v10_score as S  # noqa: E402

PT = "ecommerce_product"


def make(tasks_path, outside_path, pack, pairs, parts):
    if os.path.exists(pack):
        sys.exit(f"{pack} exists: pick a new pack folder")
    uids, table, tr, new = S.load_new(tasks_path, pairs)
    outside = json.load(open(outside_path, encoding="utf-8"))
    keys = sorted({(o["uid"], o["field"]) for o in outside if o["shown_on_a_saved_copy"]})
    if not keys:
        sys.exit("nothing to judge")
    rnd = random.Random("v10-" + os.path.basename(pack))
    by_page = {}
    for uid, f in keys:
        by_page.setdefault(uid, []).append(f)
    pages = sorted(by_page)
    rnd.shuffle(pages)
    groups = [pages[i::parts] for i in range(parts)]
    os.makedirs(os.path.join(pack, "_keys"))
    total = 0
    for gi, group in enumerate(groups):
        pd = os.path.join(pack, f"part{gi + 1}")
        os.makedirs(os.path.join(pd, "pages"))
        items, key = [], {}
        todo = [(uid, f) for uid in group for f in by_page[uid]]
        rnd.shuffle(todo)
        page_id = {uid: f"P{i + 1:03}" for i, uid in enumerate(group)}
        page_files = {}
        for uid in group:
            srcs = A.pages("b", uid)
            rnd.shuffle(srcs)
            d = os.path.join(pd, "pages", page_id[uid])
            os.makedirs(d)
            page_files[uid] = []
            for i, (s, path) in enumerate(srcs):
                name = f"copy-{i + 1}.html.gz"  # kept gzipped: 193 pages unzipped took 5.7 GB of a nearly full disk
                shutil.copyfile(path, os.path.join(d, name))
                page_files[uid].append((f"pages/{page_id[uid]}/{name}", s))
        for n, (uid, f) in enumerate(todo):
            t = table[uid]
            vals = {s: r["norm"].get(f) for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is not None}
            tv = tr[A.key(uid, f)][0]
            if tv not in (None, A.ABSENT):
                for i, x in enumerate(v for v in tv if v != A.ABSENT):
                    vals[f"settled-{i}"] = x
            cl = A.clusters(f, vals)
            rnd.shuffle(cl)
            empty = sorted(s for s, r in t["row"].items() if r["ok"] and r["norm"] and r["norm"].get(f) is None)
            iid = f"Q{n + 1:03}"
            items.append({"id": iid, "page_type": PT, "field": f, "definition": schemas.PROPS[PT][f]["description"],
                          "url": t["item"]["url"], "candidates": [{"label": f"V{i + 1}", "value": c[0]} for i, c in enumerate(cl)],
                          "some_sources_left_it_empty": bool(empty) or tv == A.ABSENT or (tv is not None and A.ABSENT in tv),
                          "page_copies": [p for p, _ in page_files[uid]]})
            key[iid] = {"key": A.key(uid, f), "labels": {f"V{i + 1}": {"value": c[0], "sources": c[1]} for i, c in enumerate(cl)},
                        "empty": empty, "copies": dict(page_files[uid]), "rule": tr[A.key(uid, f)][1], "settled": tv}
        json.dump(items, open(os.path.join(pd, "items.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        json.dump(key, open(os.path.join(pack, "_keys", f"part{gi + 1}.key.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        with open(os.path.join(pd, "JUDGE.md"), "w", encoding="utf-8") as fh:
            fh.write(f"""# Judging {len(items)} disputed values

Each item in items.json is one field of one web page, with the values different extractors returned (V1, V2, ...)
in random order. Which extractor gave which value is hidden on purpose. Decide from the page itself.

Evidence: the saved copies of the page listed in page_copies (the same URL fetched by different services, so they can
differ: geo, rendering, a block page). The copies are gzipped: read them with zgrep or Python's gzip module (visible
text, JSON-LD, meta tags, scripts) and do not unzip them to disk.
A copy that is a block page, an error page or a different page is not evidence for this item.

Rules (apply exactly these):
{B.RULES}

Write decisions.json next to items.json, one entry per item id:
  "Q001": {{"right": ["V2"], "empty_ok": false, "other": null, "copy_used": "copy-2", "note": "JSON-LD offers.price 49.90"}}
- right: every candidate label that is an acceptable answer (can be several, or none).
- empty_ok: true when leaving the field empty is also right (the page does not show it, or shows it only in a way the
  rules exclude).
- other: the right value when no candidate is right and the page shows one, else null.
- note: the evidence in under 20 words.
Do not look at any file outside this folder.
""")
        total += len(items)
        print(f"part{gi + 1}: {len(items)} items on {len(group)} pages -> {pd}")
    print(f"{total} items, {len(pages)} pages, {parts} parts")


def score(pack, out_path):
    merged, missing = {}, 0
    kd = os.path.join(pack, "_keys")
    for fn in sorted(os.listdir(kd)):
        part = fn.split(".")[0]
        key = json.load(open(os.path.join(kd, fn), encoding="utf-8"))
        dp = os.path.join(pack, part, "decisions.json")
        blind = json.load(open(dp, encoding="utf-8")) if os.path.exists(dp) else {}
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
            merged[kk["key"]] = A.ABSENT if (not tv or tv == [A.ABSENT]) else tv
    json.dump(merged, open(out_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"{len(merged)} decisions -> {out_path}; missing: {missing}")


if __name__ == "__main__":
    if os.environ.get("CT_DATA"):
        sys.exit("run without CT_DATA")
    a = sys.argv[1:]
    if a and a[0] == "make":
        parts = int(a[a.index("--parts") + 1]) if "--parts" in a else 1
        rest = [x for i, x in enumerate(a[1:]) if x != "--parts" and (i == 0 or a[i] != "--parts")]
        make(rest[0], rest[1], rest[2], [x.split("=", 1) for x in rest[3:]], parts)
    elif a and a[0] == "score":
        score(a[1], a[2])
    else:
        sys.exit(__doc__)
