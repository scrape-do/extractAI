"""Accuracy of the Laya parser on the corpus (corpus/manifest.json).

Site type: Laya's choice vs the type expected from the corpus entry (industry + listing/detail).
Fields:    ground truth = the site's own structured data (JSON-LD / meta / itemprop).
           That data is HIDDEN from the picker: Laya only sees candidates found in the visible page.
           recall  = the true value is among the candidates at all (parsing quality)
           laya    = Laya picked the true value                    (model quality)
           first   = baseline: always take the first candidate
  python ai/eval.py [--limit N] [--out results.json]
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from candidates import Page, structured, dom_candidates  # noqa: E402
from fields import FIELDS  # noqa: E402
import engine  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
EXPECTED = {
    ("ecommerce", "detail"): "ecommerce_product", ("ecommerce", "listing"): "ecommerce_listing",
    ("fashion", "detail"): "ecommerce_product", ("fashion", "listing"): "ecommerce_listing",
    ("real-estate", "detail"): "real_estate_listing", ("real-estate", "listing"): "real_estate_search",
    ("travel", "detail"): "hotel_or_travel", ("travel", "listing"): "hotel_or_travel",
    ("local", "detail"): "local_business", ("local", "listing"): "local_business",
    ("jobs", "detail"): "job_posting", ("jobs", "listing"): "job_search",
    ("news", "detail"): "news_article", ("news", "listing"): "news_index",
    ("reviews", "detail"): "local_business", ("saas", "detail"): "software_package",
    ("food", "detail"): "recipe", ("automotive", "detail"): "vehicle_listing", ("automotive", "listing"): "vehicle_listing",
    ("entertainment", "detail"): "media_title", ("events", "detail"): "event",
    ("finance", "detail"): "financial_quote", ("software", "detail"): "software_package",
    ("education", "detail"): "course", ("reference", "detail"): "reference_article", ("apps", "detail"): "media_title",
}
# listing pages of these industries are all "a list of many X"; accept any listing-ish answer
LISTING_OK = {"ecommerce_listing", "real_estate_search", "job_search", "news_index", "other"}


def norm(v):
    if isinstance(v, dict):
        v = v.get("value", json.dumps(v))
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"\s+", " ", str(v)).strip().lower()
    return s


MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def as_instant(s):
    """ISO timestamp with a time and an offset -> aware datetime (else None)."""
    from datetime import datetime
    m = re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})", str(s))
    if not m:
        return None
    v = m.group(0).replace(" ", "T").replace("Z", "+00:00")
    v = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", v)
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def as_day(s):
    """(y, m, d) from any date string we see on pages (ISO, numeric day-first, month names in 10 languages)."""
    from dates import day_of
    return day_of(s)


def _day_close(a, b, da, db):
    """Same day, or one day apart when only one side carries a time (a UTC timestamp vs the local date shown)."""
    if da == db:
        return True
    from dates import has_time
    from datetime import date
    if has_time(a) == has_time(b):
        return False
    try:
        return abs((date(*map(int, da)) - date(*map(int, db))).days) <= 1
    except ValueError:
        return False


def visible(truth, text):
    """Is the true value shown on the page at all (a human could read it)?"""
    t = text.lower()
    if isinstance(truth, (int, float)) or re.fullmatch(r"-?\d+(\.\d+)?", str(truth)):
        x = float(truth)
        forms = {f"{x:,.2f}", f"{x:.2f}", f"{x:,.1f}", f"{x:.1f}", str(truth)}
        if x.is_integer():
            forms |= {f"{x:,.0f}", f"{x:.0f}", f"{int(x):,}", str(int(x))}
        elif abs(x) >= 100:
            forms |= {f"{x:,.0f}", f"{x:.0f}"}  # 1299.99 shown as 1,300; but 4.84 is not "shown" by a stray "5"
        # decimal-comma and space-grouped prices: 14,95 / 1.299,00 / 1 299,00 / 1 290 (25 Oct: 15.8% of priced training
        # pages lost their price label because only the English forms were tried)
        two = f"{x:,.2f}"
        forms |= {two.replace(",", "X").replace(".", ",").replace("X", "."), f"{x:.2f}".replace(".", ",")}
        for sp in (" ", " ", " "):
            forms.add(two.replace(",", sp).replace(".", ","))
            if x.is_integer():
                forms |= {f"{int(x):,}".replace(",", sp), f"{int(x):,}".replace(",", ".")}
        return any(re.search(r"(?<![\d.,])" + re.escape(f) + r"(?![\d])", t) for f in forms)
    d = as_day(truth)
    if d:
        from dates import find_all
        return any(_day_close(str(truth), iso, d, tuple(iso.split("-"))) for iso, _ in find_all(text))
    s = re.sub(r"\s+", " ", str(truth)).strip().lower().replace("’", "'")
    t = t.replace("’", "'")
    # SEO titles carry a " | Site" / " - Site" suffix the visible heading does not
    return any(part[:25] in t for part in {s, re.split(r"\s[|\-–—]\s", s)[0]} if len(part) > 3)


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):  # availability: True/False compare as booleans, never as 1.0/0.0
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, str) and isinstance(b, str) and a.startswith("http") and b.startswith("http"):
        import product_finders as pf  # photos: one form per image (no query, no size suffix)
        if bool(pf.norm_image(a)) and pf.norm_image(a) == pf.norm_image(b):
            return True
        ka, kb = pf.image_key(a), pf.image_key(b)  # the same file at another size, scheme or CDN folder (25 Oct)
        return bool(ka) and ka == kb
    ia, ib = (as_instant(a), as_instant(b)) if isinstance(a, str) and isinstance(b, str) else (None, None)
    if ia and ib:
        return abs((ia - ib).total_seconds()) <= 60  # the same moment written in two time zones
    da, db = as_day(a) if isinstance(a, str) else None, as_day(b) if isinstance(b, str) else None
    if da and db:
        return _day_close(a, b, da, db)
    a, b = norm(a), norm(b)
    if isinstance(a, str):
        a = a.strip(" ,.;:|-–—")
    if isinstance(b, str):
        b = b.strip(" ,.;:|-–—")
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= max(0.011, abs(b) * 0.01) or (abs(b) <= 10 and abs(a - b) < 0.051)
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(str(a).replace(",", "")) - float(str(b).replace(",", ""))) < 0.011
        except ValueError:
            return False
    if not a or not b:
        return False
    if a == b or (len(a) > 3 and a in b) or (len(b) > 3 and b in a):
        return True
    # punctuation-blind, whole words: "1 Main St, Springfield, IL 62704" vs the key's "1 Main St, Springfield, IL, 62704, US"
    pa, pb = re.sub(r"[\W_]+", " ", a).strip(), re.sub(r"[\W_]+", " ", b).strip()
    return bool(pa and pb) and (pa == pb or (len(pa) > 3 and f" {pa} " in f" {pb} ") or (len(pb) > 3 and f" {pb} " in f" {pa} "))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "eval-results.json"))
    args = ap.parse_args()
    manifest = [m for m in json.load(open(os.path.join(ROOT, "corpus", "manifest.json"), encoding="utf-8")) if m["ok"]]
    if args.limit:
        manifest = manifest[: args.limit]

    rows, fields_rows = [], []
    t_all = time.time()
    for m in manifest:
        path = os.path.join(ROOT, "corpus", m["industry"], m["host"], m["file"])
        raw = open(path, encoding="utf-8", errors="replace").read()
        page = Page(raw, m["url"])
        exp = EXPECTED.get((m["industry"], m["kind"]))
        t0 = time.time()
        got, conf = engine.classify(page, m["url"])
        ms = int((time.time() - t0) * 1000)
        ok = None if exp is None else (got == exp or (m["kind"] == "listing" and got in LISTING_OK and exp in LISTING_OK))
        rows.append({"url": m["url"], "industry": m["industry"], "kind": m["kind"], "expected": exp, "got": got, "confidence": conf, "ok": ok, "ms": ms})

        # field picking, judged against the hidden structured data, using the EXPECTED type's fields
        asks, truths = {}, {}
        for f in FIELDS.get(exp or got, []):
            if not f.get("question") or f["kind"] in ("bool", "items", "currency"):
                continue
            truth, loc = structured(page, f)
            if truth is None:
                continue
            cands = dom_candidates(page, f)
            recall = any(same(c["value"], truth) for c in cands)
            first = bool(cands) and same(cands[0]["value"], truth)
            truths[f["name"]] = (truth, loc, cands, recall, first)
            if cands:
                asks[f["name"]] = (f, cands)
        picks = engine.pick_many(page, m["url"], asks) if asks else {}
        for n, (truth, loc, cands, recall, first) in truths.items():
            c, cf = picks.get(n, (None, None))
            fields_rows.append({"url": m["url"], "industry": m["industry"], "field": n, "truth": truth, "truth_from": loc,
                                "n_candidates": len(cands), "recall": recall, "first_ok": first,
                                "laya_pick": c["value"] if c else None, "laya_conf": cf, "laya_ok": bool(c) and same(c["value"], truth)})
        print(f"{'OK ' if ok else 'XX ' if ok is False else '-- '}{m['industry']:13} {m['kind']:7} exp={exp} got={got} ({(conf or 0):.2f}) "
              f"fields={len(truths)} {m['host']}", flush=True)

    # ---- report ----
    judged = [r for r in rows if r["ok"] is not None]
    print(f"\nSITE TYPE  {sum(r['ok'] for r in judged)}/{len(judged)} = {pct(sum(r['ok'] for r in judged), len(judged))}"
          f"   avg {sum(r['ms'] for r in rows) / max(len(rows), 1):.0f} ms/page")
    by = defaultdict(list)
    for r in fields_rows:
        by[r["field"]].append(r)
    print(f"\nFIELDS (truth = site's own structured data, hidden from Laya)   n={len(fields_rows)}")
    print(f"{'field':16}{'n':>4}{'recall':>9}{'laya':>9}{'first':>9}")
    for n, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        print(f"{n:16}{len(rs):>4}{pct(sum(r['recall'] for r in rs), len(rs)):>9}{pct(sum(r['laya_ok'] for r in rs), len(rs)):>9}{pct(sum(r['first_ok'] for r in rs), len(rs)):>9}")
    tot = len(fields_rows)
    rec = [r for r in fields_rows if r["recall"]]
    print(f"{'ALL':16}{tot:>4}{pct(len(rec), tot):>9}{pct(sum(r['laya_ok'] for r in fields_rows), tot):>9}{pct(sum(r['first_ok'] for r in fields_rows), tot):>9}")
    print(f"Laya pick accuracy when the right value WAS a candidate: {pct(sum(r['laya_ok'] for r in rec), len(rec))} "
          f"(first-candidate baseline {pct(sum(r['first_ok'] for r in rec), len(rec))})")
    print(f"total {time.time() - t_all:.0f}s")
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    json.dump({"site": rows, "fields": fields_rows}, open(args.out, "w", encoding="utf-8"), indent=1, default=str)
    print("saved", args.out)


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "-"


if __name__ == "__main__":
    main()
