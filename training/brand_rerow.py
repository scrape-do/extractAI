"""Brand questions rebuilt for a finished rows file (round product-v10, 26 Nov 2026).

Why: 85% of the brand labels that page markup gives are the shop's own name, also on pages that name the product's
brand in a "Brand:" row or in the title, and on half of the misses the right brand was not among the options at all.
This tool rewrites only the brand question of each training row:
  options  rebuilt with BRAND_OPTS=1 (ai/brand_read.options: brand rows, brand elements, the start of the title, the
           shop's name as printed, then the usual page elements)
  label    the markup's brand when the page supports it; a shop-name label is replaced by the brand the page names
           (ai/brand_read.evidence, rules only: no model output writes a label); an unsupported label is dropped
Every other question of the row stays byte for byte as it was.
Until 18 Dec 2026 both also read the brand name list (a known name in the title); the list and the `names` command that
fed its builder are gone, so rows built now differ from the November rounds' on such pages.

  python training/brand_rerow.py rerow --split <round>/work/split.jsonl --rows-in new_only.jsonl --rows-out new_only_b.jsonl
  python training/brand_rerow.py drop  --rows-in old_rebuilt.jsonl --rows-out old_rebuilt_nb.jsonl
  python training/brand_rerow.py check --tasks fresh2_raw.jsonl --gold gold_fresh2.jsonl      (design sets only)
"""
import argparse
import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lib  # noqa: E402

ROW_ENV = {"SPANS": "0", "CAND_MODE": "elements", "CAND_K": "10", "PRODUCT_EXTRA_LABELS": "1", "DROP_NONE_MISS": "1",
           "REQUIRED_FILL": "1", "PRICE_CUR_EXT": "1", "BRAND_RANK": "1", "BRAND_OPTS": "1", "PYTHONUTF8": "1"}
KEEP_AT = 3.0     # evidence a markup brand needs to stay a label when it is not the shop's name
RELABEL_AT = 3.0  # evidence another brand needs to replace a shop-name label

_F = {}


def _setup():
    if _F:
        return
    for k, v in ROW_ENV.items():
        os.environ[k] = v
    lib.add_paths()
    import brand_read
    import cand_modes
    import candidates
    import common  # bench/common
    import engine
    import spans
    from eval import same
    spans.ENABLED = False
    cand_modes.MODE, cand_modes.K = "elements", 10
    assert cand_modes.BRAND_OPTS, "BRAND_OPTS did not reach ai/cand_modes.py"
    candidates.set_page_type("ecommerce_product")
    fields = common.FIELDS["ecommerce_product"]
    _F.update(br=brand_read, engine=engine, Page=candidates.Page, hide=common.hide, same=same, fields=fields,
              f=next(x for x in fields if x["name"] == "brand"))


def silver(page, url, truth_brand, title):
    """-> (label or None, how). Rules only. how: real | relabel:<evidence> | shop | drop:<why> | none."""
    br = _F["br"]
    shops, label_key = br.shop_keys(page, url)
    tb = br.clean(truth_brand) if isinstance(truth_brand, str) else ""
    tb_shop = bool(tb) and (br.is_shop(tb, shops) or bool(br._DOMAINISH.match(tb)))
    cands, _, _ = br.evidence(page, url, tb if tb and not tb_shop else None, title)
    best = max((e for e in cands.values() if not e[3]), key=lambda e: e[1], default=None)
    if tb and not tb_shop:
        e = cands.get(br.key_of(tb))
        if e and e[1] >= KEEP_AT:
            return e[0], "real"
        if best and best[1] >= RELABEL_AT + 1.0 and br.key_of(best[0]) != br.key_of(tb):
            return best[0], "relabel:" + "+".join(best[2])
        return None, "drop:unsupported markup brand"
    if best and best[1] >= RELABEL_AT:
        return best[0], "relabel:" + "+".join(best[2])
    if tb_shop:
        return (br.printed_shop_name(page, label_key) or br.tidy_pick(tb) or tb), "shop"
    return None, "none"


def page_job(job):
    """One page -> (url, question or None, expected or None, how)."""
    url, path, truth = job
    try:
        _setup()
        import build_dataset as bd
        raw = bd.read_html(path)
        return brand_question(url, _F["hide"](raw), truth)
    except Exception as e:  # never silent
        return url, None, None, f"error:{type(e).__name__}: {str(e)[:80]}"


def brand_question(url, hidden, truth):
    br, engine = _F["br"], _F["engine"]
    page = _F["Page"](hidden, url)
    label, how = silver(page, url, truth.get("brand"), truth.get("title"))
    if label is None:
        return url, None, None, how
    cands = engine.field_candidates(page, _F["f"], _F["fields"], {})
    if not cands:
        return url, None, None, "drop:no options"
    k = br.key_of(label)
    hit = next((i for i, c in enumerate(cands) if br.key_of(c["value"]) == k and " " in str(c["value"]).strip()), None)
    if hit is None:
        hit = next((i for i, c in enumerate(cands) if br.key_of(c["value"]) == k), None)
    if hit is None:
        hit = next((i for i, c in enumerate(cands) if _F["same"](c["value"], label)), None)
    if hit is None and how == "shop":
        return url, None, None, "drop:shop name not offered"
    q = engine.pick_questions({"brand": (_F["f"], cands)})["brand"]
    return url, q, (f"c{hit}" if hit is not None else "none"), how + ("" if hit is not None else " (not offered)")


def cmd_rerow(a):
    import multiprocessing as mp
    pages = {}
    for sp in a.split.split(","):
        for p in lib.read_jsonl(sp):
            if p.get("split") == "train":
                pages[p["url"]] = (p["url"], p["path"], {"brand": (p.get("truth") or {}).get("brand"), "title": (p.get("truth") or {}).get("title")})
    urls = []
    with open(a.rows_in, encoding="utf-8") as f:
        for line in f:
            u = json.loads(line)["state"]["url"]
            if u in pages:
                urls.append(u)
    todo = sorted(set(urls))
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo)} pages of {a.rows_in} to re-read ({len(pages)} train pages in the split)", flush=True)
    res, hows, t0 = {}, collections.Counter(), time.time()
    with mp.get_context("spawn").Pool(a.workers) as pool:
        for i, (u, q, exp, how) in enumerate(pool.imap_unordered(page_job, [pages[u] for u in todo], chunksize=16), 1):
            res[u] = (q, exp)
            hows[how.split(":")[0] if how.startswith("error") else how.split("+")[0] if how.startswith("relabel") else how] += 1
            if i % 2000 == 0:
                print(f"  {i}/{len(todo)} in {time.time() - t0:.0f} s", flush=True)
    n = changed = dropped = added = kept = 0
    shop_per_dom = collections.Counter()
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            u = r["state"]["url"]
            choice = any(isinstance(q, dict) and q.get("type") == "choice" for q in r["questions"].values())
            if u in res and choice:
                q, exp = res[u]
                had = "brand" in r["questions"]
                if q is not None and exp is not None:
                    shop_label = False
                    if exp != "none":
                        ctx = q["criteria"].get(exp, "")
                        shop_label = ctx.endswith("| the shop's name") or ctx.endswith("| © line") or ctx.endswith("| <title> suffix") or ctx.endswith("| domain name")
                    d = lib.domain(u)
                    if shop_label and a.shop_cap and shop_per_dom[d] >= a.shop_cap:
                        q = None
                    elif shop_label:
                        shop_per_dom[d] += 1
                if q is None or exp is None:
                    if had:
                        del r["questions"]["brand"]
                        del r["expected"]["brand"]
                        dropped += 1
                else:
                    r["questions"]["brand"], r["expected"]["brand"] = q, exp
                    changed += had
                    added += not had
            elif "brand" in r["questions"]:
                kept += 1
            if r["questions"]:
                fo.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
    rep = {"rows_in": a.rows_in, "rows_out": a.rows_out, "rows": n, "pages_read": len(todo), "decisions": dict(hows.most_common()),
           "brand questions rewritten": changed, "added": added, "dropped": dropped, "left as they were (page not in the split)": kept,
           "seconds": round(time.time() - t0, 1), "env": ROW_ENV, "shop_cap": a.shop_cap}
    lib.write_json(a.rows_out + ".report.json", rep)
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    print("REROW-OK")


def cmd_drop(a):
    n = d = 0
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            if "brand" in r["questions"]:
                del r["questions"]["brand"]
                del r["expected"]["brand"]
                d += 1
            if r["questions"]:
                fo.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
    print(f"DROP-OK {n} rows, {d} brand questions removed -> {a.rows_out}")


def cmd_check(a):
    """Design sets only: the rule-made label against the screenshot key, on the markup-free page (what training sees)."""
    _setup()
    sys.path.insert(0, os.path.join(lib.REPO, "bench"))
    from score_gold import gold_value, match
    gold = {}
    for line in open(a.gold, encoding="utf-8"):
        r = json.loads(line)
        if (r.get("gold") or {}).get("page_ok"):
            gold[r["url"]] = r["gold"]
    st, offered = collections.Counter(), collections.Counter()
    for line in open(a.tasks, encoding="utf-8"):
        t = json.loads(line)
        g = gold.get(t["url"])
        if not g:
            continue
        want = gold_value(g, "brand")
        u, q, exp, how = brand_question(t["url"], t["hidden"], t.get("truth") or {})
        kind = how.split(":")[0].split(" ")[0]
        if want is None:
            st[("key has no brand", kind)] += 1
            continue
        if q is None:
            st[("no question", kind)] += 1
            continue
        if exp == "none":
            st[("label not offered", kind)] += 1
            continue
        val = q["criteria"][exp].split(" | ", 1)[0]
        ok = bool(match("brand", val, want, g))
        st[("label right" if ok else "label wrong", kind)] += 1
        opts = [v.split(" | ", 1)[0] for k, v in q["criteria"].items() if k != "none"]
        offered["key's brand among the options"] += any(match("brand", o, want, g) for o in opts)
        offered["questions"] += 1
        if a.show and not ok:
            print(f"  wrong [{g.get('brand_where')}] label {val!r} ({how}) key {want!r}  {t['url'][:70]}")
    for k in sorted(st):
        print(k, st[k])
    print(dict(offered))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("rerow")
    p.add_argument("--split", required=True)
    p.add_argument("--rows-in", required=True)
    p.add_argument("--rows-out", required=True)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--shop-cap", type=int, default=0, help="at most this many shop-name brand labels per shop (0 = no cap)")
    p = sub.add_parser("drop")
    p.add_argument("--rows-in", required=True)
    p.add_argument("--rows-out", required=True)
    p = sub.add_parser("check")
    p.add_argument("--tasks", required=True)
    p.add_argument("--gold", required=True)
    p.add_argument("--show", action="store_true")
    a = ap.parse_args()
    {"rerow": cmd_rerow, "drop": cmd_drop, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
