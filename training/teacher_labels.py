"""Training labels that follow the screenshot answer keys' sense of each field (round product-v10, 27 Nov 2026).

Why: the labels page markup gives are not what a reader of the page would write down. The markup names the shop as the
brand, a list price while the page shows a lower one, a review count the page does not print, "in stock" on a page
that says sold out. Rules that read the page again (ai/fix_price.py, fix_codes.py, fix_stock.py, brand_read.py) closed
most of that gap when they ran after the model. The owner's instruction of 27 Nov: the model is the product, helpers may
only give it live input. So the same rules now write the training labels and the model learns to read that way; at
serving time they do not run.

  teacher(raw, hidden, url, truth) -> (labels, notes)
      labels: truth with each field replaced by what the rules read; notes: {field: rule that changed it}
      Rules only. No model output writes or filters a label: the rules get the markup's values as the answer to repair
      and an empty "model's own picks".

  python training/teacher_labels.py check --tasks fresh2_raw.jsonl --gold gold_fresh2.jsonl   (design sets only)
"""
import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lib  # noqa: E402

ROW_ENV = {"SPANS": "0", "CAND_MODE": "elements", "CAND_K": "10", "PRODUCT_EXTRA_LABELS": "1", "DROP_NONE_MISS": "1",
           "REQUIRED_FILL": "1", "PRICE_CUR_EXT": "1", "BRAND_RANK": "1", "PYTHONUTF8": "1"}
FIELDS = ("title", "price", "original_price", "currency", "in_stock", "brand", "sku", "rating", "review_count")
_F = {}


def _setup():
    if _F:
        return
    for k, v in ROW_ENV.items():
        os.environ.setdefault(k, v)
    lib.add_paths()
    import brand_rerow
    brand_rerow._setup()   # first: it sets the option switches before ai/cand_modes.py is imported
    import cand_modes
    import candidates
    import engine
    import fix_codes
    import fix_price
    import fix_stock
    candidates.set_page_type("ecommerce_product")
    _F.update(Page=candidates.Page, engine=engine, clean_code=cand_modes.clean_code, silver=brand_rerow.silver,
              mods=(("price", fix_price), ("codes", fix_codes), ("stock", fix_stock)))


def teacher(raw, hidden, url, truth, brand=True):
    """-> (labels, notes). `truth`: the markup's labels for this page. Fields the rules do not touch stay as they are."""
    _setup()
    engine = _F["engine"]
    page = _F["Page"](raw, url)
    data = {k: truth.get(k) for k in FIELDS}
    source = {k: "structured:0.95" for k, v in data.items() if v not in (None, "", [])}
    notes = {}
    if isinstance(data.get("sku"), str):
        v = engine.code_tail(_F["clean_code"](data["sku"]))
        if v != data["sku"]:
            data["sku"], notes["sku"] = v, "code cleaned"
    if data.get("review_count") in (None, "") and data.get("rating") in (None, "") and engine.zero_reviews(page):
        data["review_count"], source["review_count"], notes["review_count"] = 0, "page-zero:0.90", "review0"
    for name, mod in _F["mods"]:
        try:
            fixed = dict(mod.apply(page, url, data, source, {}))
        except Exception as e:  # a rule set that fails on a page leaves its labels as the markup gave them
            notes["_error_" + name] = type(e).__name__
            continue
        for f, (v, tag) in fixed.items():
            data[f], source[f], notes[f] = v, tag, str(tag).split(":")[0]
    op, pr = data.get("original_price"), data.get("price")
    if op is not None and (not isinstance(op, (int, float)) or not isinstance(pr, (int, float)) or op <= pr or op > 10 * pr):
        data["original_price"], notes["original_price"] = None, "dropped: not an old price"
    if brand:
        label, how = _F["silver"](_F["Page"](hidden, url), url, truth.get("brand"), truth.get("title"))
        if label != truth.get("brand"):
            notes["brand"] = how.split("+")[0]
        data["brand"] = label
    out = dict(truth)
    for k in FIELDS:
        if data.get(k) in (None, "", []):
            out.pop(k, None)
        else:
            out[k] = data[k]
    return out, notes


def _job(t):
    try:
        lab, notes = teacher(t["raw"], t["hidden"], t["url"], t.get("truth") or {})
        return t["url"], t.get("truth") or {}, lab, notes
    except Exception as e:
        return t["url"], t.get("truth") or {}, None, {"_error": f"{type(e).__name__}: {str(e)[:100]}"}


def cmd_check(a):
    """Design sets only: markup labels and rule-made labels against the screenshot key, field by field."""
    import multiprocessing as mp
    lib.add_paths()
    sys.path.insert(0, os.path.join(lib.REPO, "bench"))
    from score_gold import gold_value, match
    st, changed = collections.defaultdict(collections.Counter), collections.Counter()
    for tasks, goldp in zip(a.tasks.split(","), a.gold.split(",")):
        gold = {}
        for line in open(goldp, encoding="utf-8"):
            r = json.loads(line)
            if (r.get("gold") or {}).get("page_ok"):
                gold[r["url"]] = r["gold"]
        todo = [t for t in map(json.loads, open(tasks, encoding="utf-8")) if t["url"] in gold]
        with mp.get_context("spawn").Pool(a.workers) as pool:
            for url, truth, lab, notes in pool.imap_unordered(_job, todo, chunksize=4):
                g = gold[url]
                if lab is None:
                    st["_errors"][notes.get("_error", "?")[:40]] += 1
                    continue
                for k, v in notes.items():
                    changed[(k, v)] += 1
                for f in FIELDS:
                    want = gold_value(g, f)
                    for who, d in (("markup", truth), ("rules", lab)):
                        have = d.get(f)
                        if want is None:
                            st[f][(who, "key empty, label given" if have not in (None, "") else "key empty, no label")] += 1
                        elif have in (None, ""):
                            st[f][(who, "no label")] += 1
                        else:
                            st[f][(who, "right" if match(f, have, want, g) else "wrong")] += 1
    print(f"{'field':15} {'':7} {'right':>6} {'wrong':>6} {'none':>6} {'% of labels right':>18} {'label where key is empty':>25}")
    tot = collections.Counter()
    for f in FIELDS:
        for who in ("markup", "rules"):
            c = st[f]
            r, w, n, x = c[(who, "right")], c[(who, "wrong")], c[(who, "no label")], c[(who, "key empty, label given")]
            tot[(who, "r")] += r; tot[(who, "w")] += w; tot[(who, "n")] += n; tot[(who, "x")] += x
            print(f"{f:15} {who:7} {r:6} {w:6} {n:6} {100 * r / max(r + w, 1):18.1f} {x:25}")
    for who in ("markup", "rules"):
        r, w, n, x = (tot[(who, k)] for k in "rwnx")
        print(f"{'all':15} {who:7} {r:6} {w:6} {n:6} {100 * r / max(r + w, 1):18.1f} {x:25}")
    print("changes by the rules:", dict(changed.most_common(40)))
    if st["_errors"]:
        print("errors:", dict(st["_errors"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--tasks", required=True, help="comma list of <set>_raw.jsonl")
    p.add_argument("--gold", required=True, help="comma list of gold_<set>.jsonl, same order")
    p.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    {"check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
