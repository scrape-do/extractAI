"""Brand questions made from product names alone (round product-v10, 27 Nov 2026).

Why: on a quarter of the screenshot-keyed pages the brand is a word inside the product title ("Газовая колонка Ariston
FAST", "Montre Connectée Maxwell GTX12"). Telling which word of a title is a brand is knowledge of names. It came from
a name list read at serving time (removed from the engine on 18 Dec 2026); the owner's rule is that nothing built from
data runs at serving time. So the names go into the model: public product markup (Web Data Commons, schema.org
Product, 2024-12) gives millions of (product name, brand) pairs, kept by the harvest of 27 Nov 2026 in
$SCRAPE_AI_RUN/brand_names/pairs (its tool went with the list), and each pair becomes one brand question in the format
the engine asks, with the title's own words as options (ai/brand_read.options_live(wide=True) on a page that is only
its title).
  the brand is one of the options  -> that option
  it is not written in the name    -> "none of these" (the first word of a title is not a brand by itself)
Rules only; no model output writes a label. Shops of the held-out and test splits were already left out by the
harvest (its skip list of held-out domains).

  python training/name_rows.py build --pairs $SCRAPE_AI_RUN/brand_names/pairs --rows-out names_t.jsonl [--max 200000]
"""
import argparse
import collections
import glob
import gzip
import html
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lib  # noqa: E402

ROW_ENV = {"SPANS": "0", "CAND_MODE": "elements", "CAND_K": "10", "PRODUCT_EXTRA_LABELS": "1", "REQUIRED_FILL": "1",
           "PRICE_CUR_EXT": "1", "BRAND_RANK": "1", "BRAND_OPTS": "3", "PYTHONUTF8": "1"}
for _kv in os.environ.get("NAME_ROW_ENV", "").split(","):   # the option format of the model these rows are for, e.g. OPT_FMT=2
    if "=" in _kv:
        ROW_ENV.__setitem__(*_kv.split("=", 1))
_W = {}


def _setup():
    if _W:
        return
    for k, v in ROW_ENV.items():
        os.environ[k] = v
    lib.add_paths()
    import brand_read
    import cand_modes
    import candidates
    import common
    import engine
    import spans
    spans.ENABLED = False
    cand_modes.MODE, cand_modes.K = "elements", int(ROW_ENV["CAND_K"])
    candidates.set_page_type("ecommerce_product")
    fields = common.FIELDS["ecommerce_product"]
    _W.update(br=brand_read, engine=engine, Page=candidates.Page, fields=fields, f=next(x for x in fields if x["name"] == "brand"))


def row_of(name, brand, dom, inside):
    """One pair -> (row or None, what happened)."""
    _setup()
    br, engine = _W["br"], _W["engine"]
    url = f"https://www.{dom}/"
    doc = f"<html><head><title>{html.escape(name)}</title></head><body><h1>{html.escape(name)}</h1></body></html>"
    page = _W["Page"](doc, url)
    cands = engine.field_candidates(page, _W["f"], _W["fields"], {})
    if not cands:
        return None, "no options"
    k = br.key_of(brand)
    hit = next((i for i, c in enumerate(cands) if br.key_of(c["value"]) == k), None)
    if hit is None and inside:
        return None, "in the name, not offered"   # dropped: "none" would be the wrong lesson
    q = engine.pick_questions({"brand": (_W["f"], cands)})["brand"]
    row = {"state": engine.summary_state(page, url, chars=400), "questions": {"brand": q},
           "expected": {"brand": f"c{hit}" if hit is not None else "none"}}
    return row, ("label" if hit is not None else "none")


def _job(p):
    try:
        return row_of(*p)
    except Exception as e:
        return None, f"error {type(e).__name__}"


def cmd_build(a):
    import multiprocessing as mp
    pairs, per_dom = [], collections.Counter()
    for path in sorted(glob.glob(os.path.join(a.pairs, "pairs_*.jsonl.gz"))):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                name, brand, dom, inside = json.loads(line)
                if per_dom[dom] >= a.per_shop:
                    continue
                per_dom[dom] += 1
                pairs.append((name, brand, dom, bool(inside)))
    random.Random(a.seed).shuffle(pairs)
    if a.max:
        pairs = pairs[:a.max]
    print(f"{len(pairs)} pairs of {len(per_dom)} shops", flush=True)
    st, lines = collections.Counter(), []
    with mp.get_context("spawn").Pool(a.workers) as pool:
        for row, what in pool.imap_unordered(_job, pairs, chunksize=64):
            st[what] += 1
            if row is not None:
                lines.append(json.dumps(row, ensure_ascii=False) + "\n")
    # at most as many "none" rows as a third of the labelled ones: the lesson is "which word", not "never"
    lab = [l for l in lines if '"brand": "none"' not in l[-40:]]
    non = [l for l in lines if '"brand": "none"' in l[-40:]]
    non = non[:len(lab) // 3]
    out = lab + non
    random.Random(a.seed).shuffle(out)
    with open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        fo.writelines(out)
    rep = {"rows_out": a.rows_out, "pairs": len(pairs), "shops": len(per_dom), "rows": len(out), "labelled": len(lab),
           "none kept": len(non), "outcome": dict(st), "env": ROW_ENV}
    lib.write_json(a.rows_out + ".report.json", rep)
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    print("NAME-ROWS-OK")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--pairs", required=True, help="folder of pairs_<k>.jsonl.gz (the 27 Nov 2026 harvest of public product markup)")
    p.add_argument("--rows-out", required=True)
    p.add_argument("--max", type=int, default=0)
    p.add_argument("--per-shop", type=int, default=12, help="at most this many pairs of one shop")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    {"build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
