"""Quotas for a product gate set: choose the gate's 60 shops from a larger verified pool (gate_set.py output) so that
enough pages show a rating and enough show an old price. Our side only: the choice reads the stored pages' own HTML
with the two detectors below and nothing else. No model, no extraction service, no answer key.

  python competitor-test/gate_quota.py rates  --pool <gate_set folder>
  python competitor-test/gate_quota.py select --pool <gate_set folder> --out <gate folder> [--dry]

Detectors (per stored page, fixed before any page of the pool is fetched):
  rating      the page's markup declares an aggregate rating: a JSON-LD block with "aggregateRating" and "ratingValue",
              or microdata with itemprop="aggregateRating" and itemprop="ratingValue"
  old price   the HTML strikes a price: a <del>, <s> or <strike> element whose text holds a digit; an element styled
              text-decoration: line-through whose text holds a digit; or an element whose class names an old price
              (compare-at, was-price, old-price, list-price, original-price, strike, line-through, crossed, rrp, uvp)
              and whose text holds a digit
They are floors for the denominators, not the truth: the truth of a value is decided later by the gate's procedure.

The choice (shops in the pool's draw order; at most 8 per top-level domain and 20 per shop platform, as on 15 Dec):
  1 base   the first 15 shops
  2 sale   then, from the start of the order, shops with an old price on at least 2 of their 3 pages, until the set
           holds 80 pages with an old price or 25 such shops were added
  3 rated  and shops with a rating on at least 2 of their 3 pages, until the set holds 70 pages with a rating or
           20 such shops were added; 2 and 3 take turns (one sale shop, one rated shop), each from the start of the
           order, so neither uses up the platform slots of the other
  4 fill   then the next shops in order until 60
select writes into --out: shops.jsonl, pages.jsonl, html/ (copies), DOMAINS_HOLDOUT.txt (the 60 chosen and every other
shop of the pool: none of them may ever be trained on), quota.json (the counts and each shop's part).
"""
import argparse
import collections
import gzip
import json
import os
import re
import shutil
import sys

import lxml.html

LD = re.compile(r"<script[^>]+type\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script>", re.I | re.S)
OLD_CLASS = re.compile(r"compare[-_ ]?at|was[-_]?price|price[-_]?was|old[-_]?price|price[-_]?old|list[-_]?price|"
                       r"original[-_]?price|price[-_]?original|strike|line-through|crossed|\brrp\b|\buvp\b", re.I)
DIGIT = re.compile(r"\d")
LINE_THROUGH = re.compile(r"text-decoration[^;\"']*line-through", re.I)


def has_rating(html):
    for m in LD.finditer(html):
        b = m.group(1)
        if "aggregateRating" in b and "ratingValue" in b:
            return True
    return bool(re.search(r"itemprop\s*=\s*[\"']?aggregateRating", html, re.I) and re.search(r"itemprop\s*=\s*[\"']?ratingValue", html, re.I))


def has_old_price(html):
    try:
        doc = lxml.html.fromstring(html)
    except Exception:  # noqa: BLE001
        return False
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag in ("script", "style", "template", "noscript"):
            continue
        hit = tag in ("del", "s", "strike")
        if not hit:
            st = el.get("style")
            hit = bool(st and LINE_THROUGH.search(st))
        if not hit:
            cl = el.get("class")
            hit = bool(cl and OLD_CLASS.search(cl))
        if hit:
            try:
                txt = el.text_content()
            except Exception:  # noqa: BLE001
                continue
            if txt and len(txt) < 200 and DIGIT.search(txt):
                return True
    return False


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def load(pool):
    shops = [json.loads(l) for l in open(os.path.join(pool, "shops.jsonl"), encoding="utf-8")]
    pages = [json.loads(l) for l in open(os.path.join(pool, "pages.jsonl"), encoding="utf-8")]
    by = collections.defaultdict(list)
    for p in pages:
        by[p["gid"]].append(p)
    shops.sort(key=lambda s: s["draw"])
    for s in shops:
        s["_pages"] = sorted(by[s["gid"]], key=lambda p: p["uid"])
        s["_rating"], s["_old"] = [], []
        for p in s["_pages"]:
            html = read(os.path.join(pool, p["file"]))
            s["_rating"].append(has_rating(html))
            s["_old"].append(has_old_price(html))
    return shops


def rates(a):
    shops = load(a.pool)
    n = len(shops)
    pr = sum(sum(s["_rating"]) for s in shops)
    po = sum(sum(s["_old"]) for s in shops)
    print(f"pool {a.pool}: {n} shops, {sum(len(s['_pages']) for s in shops)} pages")
    print(f"pages with a rating in markup: {pr}; pages with a struck price: {po}")
    print(f"shops with a rating on >=2 of 3 pages: {sum(1 for s in shops if sum(s['_rating']) >= 2)}; on 3: {sum(1 for s in shops if sum(s['_rating']) == 3)}")
    print(f"shops with a struck price on >=2 of 3 pages: {sum(1 for s in shops if sum(s['_old']) >= 2)}; on 3: {sum(1 for s in shops if sum(s['_old']) == 3)}")


def select(a):
    shops = load(a.pool)
    chosen, part = [], {}
    tld_n, plat_n = collections.Counter(), collections.Counter()

    def fits(s):
        return tld_n[s["tld"]] < a.max_tld and plat_n[s["platform"]] < a.max_platform

    def take(s, why):
        chosen.append(s)
        part[s["gid"]] = why
        tld_n[s["tld"]] += 1
        plat_n[s["platform"]] += 1

    def count(key):
        return sum(sum(s[key]) for s in chosen)

    for s in shops:   # 1 base
        if len(chosen) >= a.base:
            break
        if fits(s):
            take(s, "base")
    # 2 sale and 3 rated, in turns (amended 16 Dec 01:10: one after the other let the sale shops take the platform
    # slots the rated shops need; in turns neither quota starves the other, and the caps stay as they are)
    quota = [{"key": "_old", "why": "sale", "want": a.sale_pages, "most": a.sale_shops, "added": 0, "at": 0, "open": True},
             {"key": "_rating", "why": "rated", "want": a.rated_pages, "most": a.rated_shops, "added": 0, "at": 0, "open": True}]
    while any(q["open"] for q in quota) and len(chosen) < a.target:
        for q in quota:
            if not q["open"]:
                continue
            if count(q["key"]) >= q["want"] or q["added"] >= q["most"] or len(chosen) >= a.target:
                q["open"] = False
                continue
            while q["at"] < len(shops):
                s = shops[q["at"]]
                q["at"] += 1
                if s["gid"] in part or sum(s[q["key"]]) < 2 or not fits(s):
                    continue
                take(s, q["why"])
                q["added"] += 1
                break
            else:
                q["open"] = False
    for s in shops:   # 4 fill
        if len(chosen) >= a.target:
            break
        if s["gid"] not in part and fits(s):
            take(s, "fill")
    rep = {"pool": a.pool, "pool_shops": len(shops), "chosen": len(chosen),
           "by_part": dict(collections.Counter(part.values())), "pages": sum(len(s["_pages"]) for s in chosen),
           "pages_with_rating_markup": count("_rating"), "pages_with_struck_price": count("_old"),
           "tlds": len(tld_n), "by_tld": dict(tld_n.most_common()), "by_platform": dict(plat_n.most_common()),
           "params": {"target": a.target, "base": a.base, "sale_shops": a.sale_shops, "sale_pages": a.sale_pages, "rated_shops": a.rated_shops,
                      "rated_pages": a.rated_pages, "max_tld": a.max_tld, "max_platform": a.max_platform},
           "shops": [{"gid": s["gid"], "domain": s["domain"], "draw": s["draw"], "part": part[s["gid"]],
                      "rating_pages": sum(s["_rating"]), "old_price_pages": sum(s["_old"])} for s in chosen]}
    print(json.dumps({k: v for k, v in rep.items() if k != "shops"}, indent=1, ensure_ascii=False))
    if a.dry:
        return
    if len(chosen) < a.target:
        sys.exit(f"STOP: the pool gives only {len(chosen)} shops under the caps; extend it (gate_set.py run --target) and select again")
    os.makedirs(os.path.join(a.out, "html"), exist_ok=True)
    for name in ("shops.jsonl", "pages.jsonl"):
        if os.path.exists(os.path.join(a.out, name)):
            sys.exit(f"STOP: {a.out} already holds {name}: one gate, one selection")
    with open(os.path.join(a.out, "shops.jsonl"), "w", encoding="utf-8", newline="\n") as fs, \
            open(os.path.join(a.out, "pages.jsonl"), "w", encoding="utf-8", newline="\n") as fp:
        for s in chosen:
            fs.write(json.dumps({k: v for k, v in s.items() if not k.startswith("_")} | {"quota_part": part[s["gid"]]}, ensure_ascii=False) + "\n")
            for p in s["_pages"]:
                shutil.copy2(os.path.join(a.pool, p["file"]), os.path.join(a.out, p["file"]))
                fp.write(json.dumps(p, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "DOMAINS_HOLDOUT.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# The 60 shops of the product gate set of 16 Dec 2026, then every other shop of its pool (verified, not chosen).\n"
                "# Never fetch these for training, never label them, never tune on them.\n")
        for s in chosen:
            f.write(s["domain"] + "\n")
        f.write("# pool, not chosen (kept clean as a reserve)\n")
        for s in shops:
            if s["gid"] not in part:
                f.write(s["domain"] + "\n")
    json.dump(rep, open(os.path.join(a.out, "quota.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"QUOTA-OK {len(chosen)} shops, {rep['pages']} pages -> {a.out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rates")
    r.add_argument("--pool", required=True)
    s = sub.add_parser("select")
    s.add_argument("--pool", required=True)
    s.add_argument("--out", default="")
    s.add_argument("--dry", action="store_true")
    s.add_argument("--target", type=int, default=60)
    s.add_argument("--base", type=int, default=15)
    s.add_argument("--sale-shops", type=int, default=25)
    s.add_argument("--sale-pages", type=int, default=80)
    s.add_argument("--rated-shops", type=int, default=20)
    s.add_argument("--rated-pages", type=int, default=70)
    s.add_argument("--max-tld", type=int, default=8)
    s.add_argument("--max-platform", type=int, default=20)
    a = ap.parse_args()
    {"rates": rates, "select": select}[a.cmd](a)


if __name__ == "__main__":
    main()
