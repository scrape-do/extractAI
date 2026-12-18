"""Pick candidate product shops from the round-1 training crawl, stratified by platform, none in the demo/test sets.
  python flywheel/pick.py --per 6 --out flywheel/data/candidates.json
"""
import argparse
import collections
import gzip
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402

MAN = os.path.join(fwlib.RUN, "prod", "corpus", "manifest.jsonl")
EXCL = [os.path.join(fwlib.RUN, "data", n) for n in ("product_test.jsonl", "product_dev.jsonl", "product_wdc.jsonl",
                                                      "product_demo_v5.jsonl")]
MARKS = [("shopify", ("cdn.shopify.com", "shopify.theme")), ("woocommerce", ("woocommerce",)),
         ("magento", ("/static/version", "magento_", "/static/frontend/", "mage-init")), ("prestashop", ("prestashop",)),
         ("shopware", ("shopware",)), ("wix", ("wixstatic", "static.parastorage")), ("bigcommerce", ("bigcommerce",)),
         ("opencart", ("route=product", "catalog/view/theme")), ("squarespace", ("squarespace",)),
         ("wordpress", ("wp-content",))]


def platform(html):
    low = html.lower()
    for name, marks in MARKS:
        if any(m in low for m in marks):
            return name
    return "custom"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=6)
    ap.add_argument("--out", default=os.path.join(fwlib.OUT, "candidates.json"))
    a = ap.parse_args()
    ex = set()
    for p in EXCL:
        if os.path.exists(p):
            for l in open(p, encoding="utf-8"):
                ex.add(fwlib.host_of(json.loads(l)["url"]))
    demo_p = os.path.join(fwlib.ROOT, "autoparser", "demo_urls.json")   # not in the release: skipped when absent
    demo = json.load(open(demo_p, encoding="utf-8")) if os.path.isfile(demo_p) else {}
    for d in demo.values():
        ex |= {h.removeprefix("www.") for h in d}
    for p in (os.path.join(fwlib.RUN, "demo_urls_product.json"), os.path.join(fwlib.RUN, "demo_candidates_product.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
            if isinstance(d, dict):  # {page_type: {host: [urls]}}
                for v in d.values():
                    if isinstance(v, dict):
                        ex |= {h.removeprefix("www.") for h in v}
            else:  # [{"host", "url"}]
                ex |= {x.get("host", "").removeprefix("www.") for x in d if isinstance(x, dict)}
        except Exception:
            pass
    byh = collections.defaultdict(list)
    for l in open(MAN, encoding="utf-8"):
        r = json.loads(l)
        if r.get("ok") and r.get("has_ld"):
            h = r["host"].removeprefix("www.")
            if h not in ex:
                byh[h].append(r)
    hosts = sorted(byh)
    random.Random(25).shuffle(hosts)
    groups = collections.defaultdict(list)
    for h in hosts[:3000]:
        r = byh[h][0]
        try:
            html = gzip.open(os.path.join(fwlib.RUN, "prod", "corpus", "html", r["file"]), "rt", encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        pf = platform(html)
        if len(groups[pf]) < a.per * 2:
            groups[pf].append({"host": h, "url": r["url"], "platform": pf, "tld": r.get("tld"),
                               "lang": (__import__("re").search(r"<html[^>]*\blang=[\"']?([a-zA-Z-]+)", html) or [None, None])[1]})
    out = []
    for pf, g in groups.items():
        out += g[: a.per]
    print(collections.Counter(c["platform"] for c in out))
    print(f"excluded hosts: {len(ex)}")
    fwlib.jdump(out, a.out)
    print(f"{len(out)} candidates -> {a.out}")


if __name__ == "__main__":
    main()
