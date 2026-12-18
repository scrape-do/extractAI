"""Today's labels vs the verified parser's labels on the same pages, and a blind AI referee on a sample.
  python flywheel/compare.py table              agreement table per field (no API calls)
  python flywheel/compare.py sample             choose the referee sample -> data/referee_sample.json
  python flywheel/compare.py referee [--threads 3]   blind A/B referee calls -> data/referee/<host>.json
  python flywheel/compare.py report             per-field coverage + accuracy of both sources
"""
import argparse
import collections
import hashlib
import json
import os
import random
import re
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
import parsers as P  # noqa: E402

FIELDS = P.FIELDS
REF_DIR = os.path.join(fwlib.OUT, "referee")
os.makedirs(REF_DIR, exist_ok=True)


def clean_parser_labels(shops):
    """The same post-filter today's labels get (bench/common.clean_truth(visible_only=True)): implausible values
    (price 0, a 10-character description) and values the page with structured data hidden never shows are dropped.
    Cached in data/par_clean.json."""
    path = os.path.join(fwlib.OUT, "par_clean.json")
    cache = fwlib.jload(path, {})
    pages = {json.loads(l)["url"]: json.loads(l) for l in open(os.path.join(fwlib.OUT, "pages.jsonl"), encoding="utf-8")}
    changed = False
    import common
    fwlib.patch_visible()  # the parser's labels get the decimal-comma fix (its prices are read off the page)
    for h, d in shops.items():
        for lab in d["labels"]:
            key = lab["url"]
            sig = hashlib.md5(json.dumps(lab["data"], sort_keys=True, default=str).encode()).hexdigest()
            if key in cache and cache[key]["sig"] == sig:
                continue
            html = fwlib.load_html(os.path.join(fwlib.HTML_DIR, pages[key]["file"]))
            t = {"url": key, "site_type": "ecommerce_product", "hidden": common.hide(html),
                 "truth": {k: v for k, v in lab["data"].items() if v is not None}}
            before = set(t["truth"])
            common.clean_truth(t, visible_only=True)
            cache[key] = {"sig": sig, "dropped": sorted(before - set(t["truth"]))}
            changed = True
    if changed:
        fwlib.jdump(cache, path)
    return cache


def load(clean=True, now_file="labels_now.jsonl"):
    now = {}
    for l in open(os.path.join(fwlib.OUT, now_file), encoding="utf-8"):
        r = json.loads(l)
        now[r["url"]] = r
    shops = {}
    base = os.path.join(fwlib.OUT, "shops")
    for h in sorted(os.listdir(base)):
        p = os.path.join(base, h, "parser_labels.json")
        if os.path.exists(p):
            shops[h] = fwlib.jload(p)
    drop = clean_parser_labels(shops) if clean else {}
    rows = []
    for h, d in shops.items():
        for lab in d["labels"]:
            cur = now.get(lab["url"], {})
            gone = set(drop.get(lab["url"], {}).get("dropped", []))
            par = {k: (None if k in gone else v) for k, v in lab["data"].items()}
            rows.append({"host": h, "url": lab["url"], "role": lab["role"], "cur": cur.get("truth", {}),
                         "cur_task": cur.get("task", False), "par": par, "par_raw": lab["data"], "used": lab["used"]})
    return rows, shops


def norm_cur(f, v):
    return v


def status(f, cur, par):
    c, p = cur.get(f), par.get(f)
    if f == "original_price":  # the parser's runtime drops an old price not above the price; same rule for both
        pass
    if c is None and p is None:
        return "none"
    if c is None:
        return "par_only"
    if p is None:
        return "cur_only"
    return "agree" if P.same_val(f, p, c) else "conflict"


def table(rows):
    out = {}
    for f in FIELDS:
        cnt = collections.Counter(status(f, r["cur"], r["par"]) for r in rows)
        out[f] = cnt
    n = len(rows)
    print(f"pages: {n}  shops: {len({r['host'] for r in rows})}")
    print(f"{'field':15} {'cur':>5} {'par':>5} {'agree':>6} {'conflict':>8} {'cur_only':>8} {'par_only':>8} {'none':>5}")
    for f in FIELDS:
        c = out[f]
        print(f"{f:15} {c['agree'] + c['conflict'] + c['cur_only']:>5} {c['agree'] + c['conflict'] + c['par_only']:>5} "
              f"{c['agree']:>6} {c['conflict']:>8} {c['cur_only']:>8} {c['par_only']:>8} {c['none']:>5}")
    return out


# ---------------------------------------------------------------- sample

def sample(rows, max_pages=72, per_bucket=10, seed=7):
    rnd = random.Random(seed)
    need = collections.Counter()
    page_items = {}
    for r in rows:
        items = []
        for f in FIELDS:
            s = status(f, r["cur"], r["par"])
            if s in ("conflict", "cur_only", "par_only"):
                items.append((f, s))
        page_items[r["url"]] = items
    for r in rows:
        for f, s in page_items[r["url"]]:
            need[(f, s)] += 1
    target = {k: min(v, per_bucket) for k, v in need.items()}
    got = collections.Counter()
    by_host = collections.defaultdict(list)
    for r in rows:
        by_host[r["host"]].append(r)
    for h in by_host:
        rnd.shuffle(by_host[h])
    chosen, per_host = [], collections.Counter()
    # round-robin over shops; take a page when it adds to a bucket still under target
    while len(chosen) < max_pages:
        progressed = False
        for h in sorted(by_host):
            if per_host[h] >= 6:
                continue
            for r in list(by_host[h]):
                gain = sum(1 for k in page_items[r["url"]] if got[k] < target[k])
                if gain:
                    chosen.append(r)
                    by_host[h].remove(r)
                    per_host[h] += 1
                    for k in page_items[r["url"]]:
                        got[k] += 1
                    progressed = True
                    break
            if len(chosen) >= max_pages:
                break
        if not progressed:
            break
    # every shop gets at least 2 pages (agreement controls come from these too)
    for h in sorted(by_host):
        while per_host[h] < 2 and by_host[h]:
            chosen.append(by_host[h].pop())
            per_host[h] += 1
    items = []
    for r in chosen:
        dis = page_items[r["url"]]
        agree = [f for f in FIELDS if status(f, r["cur"], r["par"]) == "agree"]
        rnd.shuffle(agree)
        ctrl = agree[:2]
        for f, s in dis + [(f, "agree") for f in ctrl]:
            a_is_cur = rnd.random() < 0.5
            items.append({"host": r["host"], "url": r["url"], "field": f, "status": s,
                          "cur": r["cur"].get(f), "par": r["par"].get(f), "a_is_cur": a_is_cur})
    fwlib.jdump(items, os.path.join(fwlib.OUT, "referee_sample.json"))
    print(f"referee sample: {len(chosen)} pages, {len(items)} items")
    print("bucket sizes (all / sampled):")
    sc = collections.Counter((it["field"], it["status"]) for it in items)
    for k in sorted(need):
        print(f"  {k[0]:15} {k[1]:9} {need[k]:>4} / {sc[k]:>3}")
    print("controls:", sum(1 for it in items if it["status"] == "agree"))
    return items


# ---------------------------------------------------------------- referee

def show(f, v):
    if v is None:
        return "(no value: this method says the page does not show it)"
    if f == "in_stock":
        return "true (in stock / can be bought)" if v is True else ("false (out of stock / unavailable)" if v is False else str(v))
    if f == "description":
        s = re.sub(r"\s+", " ", str(v))
        return json.dumps(s[:240] + ("..." if len(s) > 240 else ""), ensure_ascii=False)
    return json.dumps(v, ensure_ascii=False)


def context(text, v, f):
    if v is None or isinstance(v, bool):
        return None
    forms = []
    if isinstance(v, (int, float)):
        x = float(v)
        forms = [f"{x:,.2f}", f"{x:.2f}", f"{x:.2f}".replace(".", ","), f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                 f"{int(x):,}".replace(",", ".") if x.is_integer() else "", str(int(x)) if x.is_integer() else ""]
    elif f == "image":
        return None
    else:
        s = re.sub(r"\s+", " ", str(v)).strip()
        forms = [s[:50], s[:25]]
    low = text.lower()
    for fm in forms:
        if fm and len(fm) >= 2:
            i = low.find(fm.lower())
            if i >= 0:
                return text[max(0, i - 90): i + len(fm) + 90].replace("\n", " | ")
    return None


def img_xpath(url):
    stem = (url or "").split("?")[0].rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    stem = re.sub(r"_\d+x\d*$|_(?:small|medium|large|grande|master)$", "", stem)[:40]
    if len(stem) < 4 or "'" in stem:
        return None
    return (f"//img[contains(@src,'{stem}') or contains(@data-src,'{stem}') or contains(@srcset,'{stem}') "
            f"or contains(@data-srcset,'{stem}')]")


def referee_shop(host, items):
    out_path = os.path.join(REF_DIR, host + ".json")
    if os.path.exists(out_path):
        return fwlib.jload(out_path)
    pages = {p["url"]: p for p in P.shop_pages(host)}
    by_url = collections.OrderedDict()
    for it in items:
        by_url.setdefault(it["url"], []).append(it)
    urls = list(by_url)
    results = []
    for c0 in range(0, len(urls), 4):  # at most 4 pages per call
        chunk = urls[c0:c0 + 4]
        blocks, index = [], {}
        for k, u in enumerate(chunk, 1):
            p = pages[u]
            outl = []
            for it in by_url[u]:
                if it["field"] == "image":
                    a, b = (it["cur"], it["par"]) if it["a_is_cur"] else (it["par"], it["cur"])
                    for lab, val in (("A image", a), ("B image", b)):
                        x = img_xpath(val) if val else None
                        if x:
                            outl.append((lab, "xpath", x))
            sh = P.shot(p["html"], u, outlines=outl or None, tiles=2)
            P.save_tiles(host, u, "r", sh["tiles"])
            blocks += fwlib.image_blocks(sh["tiles"])
            text = P.Page(p["html"], u).text(10 ** 6)
            lines = []
            for j, it in enumerate(by_url[u], 1):
                key = f"{k}.{j}"
                index[key] = it
                a, b = (it["cur"], it["par"]) if it["a_is_cur"] else (it["par"], it["cur"])
                line = f"  [{key}] {it['field']}: A = {show(it['field'], a)} | B = {show(it['field'], b)}"
                ev = []
                for lab, val in (("A", a), ("B", b)):
                    if it["field"] == "image" and val:
                        bx = (sh.get("boxes") or {}).get(f"{lab} image") or {}
                        ev.append(f"{lab}'s image: " + ("outlined on the screenshot" if bx.get("found") and bx.get("visible")
                                                       else "not found as a visible <img> in the rendered top of the page"))
                    else:
                        cx = context(text, val, it["field"])
                        if val is not None and not isinstance(val, bool):
                            ev.append(f"{lab} in page text: " + (f"...{cx}..." if cx else "not found verbatim"))
                if ev:
                    line += "\n      " + "; ".join(ev)
                lines.append(line)
            blocks.append({"type": "text", "text": f"=== Page {k}: {u}\nItems to judge:\n" + "\n".join(lines)
                           + f"\nVisible text from the product heading on:\n{P.page_text(p['html'], u, 3000)}"})
        blocks.append({"type": "text", "text": "Judge every item above. In your answer, `page` is the page number and "
                                               "`item` the item key (e.g. \"1.2\")."})
        data, usage, _ = fwlib.writer(P.REFEREE_SYS, blocks, P.verdict_schema("item", ("A", "B", "both", "neither")),
                                    "referee", host)
        for v in data["items"]:
            it = index.get(v["item"])
            if not it:
                continue
            verdict = v["verdict"]
            cur_ok = verdict == "both" or (verdict == "A" and it["a_is_cur"]) or (verdict == "B" and not it["a_is_cur"])
            par_ok = verdict == "both" or (verdict == "A" and not it["a_is_cur"]) or (verdict == "B" and it["a_is_cur"])
            if verdict == "neither":
                cur_ok = par_ok = False
            results.append({**it, "verdict": verdict, "correct": v["correct"], "confidence": v["confidence"],
                            "note": v["note"], "cur_ok": cur_ok, "par_ok": par_ok})
    fwlib.jdump(results, out_path)
    P.log(host, f"referee: {len(results)} of {len(items)} items judged")
    return results


def run_referee(threads):
    items = fwlib.jload(os.path.join(fwlib.OUT, "referee_sample.json"))
    by_host = collections.defaultdict(list)
    for it in items:
        by_host[it["host"]].append(it)

    def job(h):
        try:
            return referee_shop(h, by_host[h])
        except Exception as e:
            P.log(h, f"referee FAILED {type(e).__name__}: {fwlib.redact(e)[:300]}")
            traceback.print_exc()
            return []
        finally:
            sh = getattr(P._tl, "sh", None)
            if sh is not None:
                sh.__exit__(None, None, None)
                P._tl.sh = None

    with ThreadPoolExecutor(threads) as ex:
        list(ex.map(job, sorted(by_host)))
    print(f"total writer spend: ${fwlib.writer_spent():.3f}")


# ---------------------------------------------------------------- report

def report(rows):
    tab = {f: collections.Counter(status(f, r["cur"], r["par"]) for r in rows) for f in FIELDS}
    res = []
    for fn in sorted(os.listdir(REF_DIR)):
        res += fwlib.jload(os.path.join(REF_DIR, fn))
    by_url = {r["url"]: r for r in rows}
    kept = [x for x in res if status(x["field"], by_url[x["url"]]["cur"], by_url[x["url"]]["par"]) == x["status"]]
    print(f"referee items: {len(res)}; {len(res) - len(kept)} left out because the parser value was filtered out")
    res = kept
    n = len(rows)
    print(f"\nReferee items judged: {len(res)} (pages {len({r['url'] for r in res})})")
    acc = {}
    print(f"\n{'field':15} {'status':9} {'n_all':>5} {'judged':>6} {'cur_ok':>7} {'par_ok':>7} {'neither':>7}")
    for f in FIELDS:
        for s in ("agree", "conflict", "cur_only", "par_only"):
            js = [r for r in res if r["field"] == f and r["status"] == s]
            if not js and not tab[f][s]:
                continue
            co = sum(r["cur_ok"] for r in js)
            po = sum(r["par_ok"] for r in js)
            ne = sum(r["verdict"] == "neither" for r in js)
            acc[(f, s)] = (len(js), co, po)
            print(f"{f:15} {s:9} {tab[f][s]:>5} {len(js):>6} {co:>7} {po:>7} {ne:>7}")
    print(f"\nEstimated per field (all {n} pages; judged rates extrapolated to each bucket; controls for 'agree'):")
    print(f"{'field':15} {'cur_cov':>7} {'par_cov':>7} {'cur_prec':>8} {'par_prec':>8} {'cur_good/100p':>13} {'par_good/100p':>13}")
    summary = {}
    for f in FIELDS:
        t = tab[f]
        # agreement correctness from the controls of this field (pooled over fields when < 3 controls)
        jn, co, po = acc.get((f, "agree"), (0, 0, 0))
        if jn < 3:
            allc = [r for r in res if r["status"] == "agree"]
            jn, co, po = len(allc), sum(r["cur_ok"] for r in allc), sum(r["par_ok"] for r in allc)
        p_agree_c = co / jn if jn else 1.0
        p_agree_p = po / jn if jn else 1.0

        def rate(s, who):
            j = acc.get((f, s))
            if not j or not j[0]:
                return None
            return (j[1] if who == "cur" else j[2]) / j[0]
        cur_n = t["agree"] + t["conflict"] + t["cur_only"]
        par_n = t["agree"] + t["conflict"] + t["par_only"]
        cur_good = t["agree"] * p_agree_c + t["conflict"] * (rate("conflict", "cur") or 0) + t["cur_only"] * (rate("cur_only", "cur") or 0)
        par_good = t["agree"] * p_agree_p + t["conflict"] * (rate("conflict", "par") or 0) + t["par_only"] * (rate("par_only", "par") or 0)
        summary[f] = {"cur_labels": cur_n, "par_labels": par_n, "cur_good": round(cur_good, 1), "par_good": round(par_good, 1),
                      "cur_prec": round(cur_good / cur_n, 3) if cur_n else None, "par_prec": round(par_good / par_n, 3) if par_n else None}
        print(f"{f:15} {cur_n / n:>7.0%} {par_n / n:>7.0%} {(cur_good / cur_n if cur_n else 0):>8.0%} "
              f"{(par_good / par_n if par_n else 0):>8.0%} {100 * cur_good / n:>13.1f} {100 * par_good / n:>13.1f}")
    fwlib.jdump({"table": {f: dict(tab[f]) for f in FIELDS}, "summary": summary, "pages": n}, os.path.join(fwlib.OUT, "report.json"))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["table", "sample", "referee", "report"])
    ap.add_argument("--now", default="labels_now.jsonl", help="today's labels file (labels_now_fix.jsonl = with the decimal-comma fix)")
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--max-pages", type=int, default=72)
    a = ap.parse_args()
    rows, shops = load(now_file=a.now)
    if a.cmd == "table":
        table(rows)
    elif a.cmd == "sample":
        sample(rows, max_pages=a.max_pages)
    elif a.cmd == "referee":
        run_referee(a.threads)
    else:
        table(rows)
        report(rows)


if __name__ == "__main__":
    main()
