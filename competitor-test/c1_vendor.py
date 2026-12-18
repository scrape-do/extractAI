"""Part C1: re-score the first run under each vendor's own documented field definitions, next to ours.

python c1_vendor.py  -> data/c1_vendor.json + printed table
Vendor definitions (quoted from each vendor's docs, saved under data/docs/):
  Zyte product (docs.zyte.com/zyte-api/usage/reference.html, Product schema):
    sku   "The Stock Keeping Unit (SKU), i.e. a merchant-specific identifier for the product - identifier assigned by
           the seller."  -> any identifier the page's own data assigns to this product counts (a Shopify product or
           variant id, an internal item id), when it appears in the saved page as the value of an id-like key or attr.
    brand "Brand or manufacturer of the product."       -> unchanged (a shop name is still not a brand).
    availability InStock "includes limited availability, presale, preorder, and in-store only"; OutOfStock "includes
           discontinued and sold out"                    -> unchanged (same as ours).
    regularPrice "The price before any discount or special offer" -> unchanged.
  ZenRows extract=auto (docs.zenrows.com/extract/setup.md): "Field names ... reflect the data each website actually
           exposes" -> a value the site exposes under an id-like key counts as its sku (same id rule as Zyte).
  Scrapfly real_estate_property (scrapfly.io/docs/extraction-api/automatic-ai/models/real_estate_property):
    area  "The area details of the property" (value, unit_code 'm2' or 'sq2') -> a lot area shown on the page counts.
    product model sku "often preceded by labels like 'SKU:', 'Item Number:', or 'Product Code:' ... not a URL" -> unchanged.
  LLM extractors (Firecrawl, ScrapeGraphAI, ScrapingBee, Apify, ScrapingAnt) and Zyte custom attributes were given our
  schema and field descriptions, so their vendor definition is ours: unchanged.
"""
import os
import re

import analyze as A
import ctlib
import evidence
import normalize as N
import schemas

ID_KEYS = (r"id|product_?id|productId|productID|variant_?id|variantId|sku|item_?id|itemId|offer_?id|product-id|"
           r"data-product-id|data-id|data-sku|mpn|gtin\d*|ean|articleNumber|article_?id|reference|ref")


def raw(path):
    try:
        return ctlib.read_text(path) if path and os.path.exists(path) else ""
    except OSError:
        return ""


def page_id_ok(uid, provider, v):
    """v is an identifier the saved page assigns (as the value of an id-like key or attribute)."""
    v = str(v).strip()
    if len(v) < 3:
        return False
    rx = re.compile(r"[\"']?(?:" + ID_KEYS + r")[\"']?\s*[:=]\s*[\"']?" + re.escape(v) + r"(?![\w-])", re.I)
    for p in (ctlib.html_path(uid), evidence.provider_html(provider, uid)):
        h = raw(p)
        if h and rx.search(h):
            return True
    return False


def lot_area_ok(uid, provider, v):
    pats = [f"{v:g}", f"{v:,.2f}".rstrip("0").rstrip("."), f"{v:.2f}"]
    for p in (ctlib.html_path(uid), evidence.provider_html(provider, uid)):
        parts = evidence.page_parts(p) if p else None
        if not parts:
            continue
        for s in pats:
            if re.search(re.escape(s) + r"\s*(acres?|acreage|ac\b|lot|sq|m²|m2|ft)", parts[0], re.I):
                return True
    return False


def vendor_ok(provider, uid, f, v):
    if v is None:
        return False
    if provider in ("zyte", "zyte_http", "zenrows") and f == "sku":
        return page_id_ok(uid, provider, v)
    if provider == "scrapfly" and f == "area":
        return lot_area_ok(uid, provider, v)
    return False


def main():
    table = A.build()
    tr = A.truths(table)
    out = {}
    for p in A.SOURCES:
        res = {}
        for mode in ("ours", "vendor"):
            agg = {"ecommerce_product": [0, 0], "real_estate_listing": [0, 0]}
            for uid, t in table.items():
                r = t["row"].get(p)
                if not r or not r["ok"]:
                    continue
                pt = t["item"]["page_type"]
                for f in schemas.SCORED[pt]:
                    tv = tr[A.key(uid, f)][0]
                    v, alts = r["norm"].get(f), r["norm"].get("_sku_alts")
                    if tv == A.ABSENT:
                        if v is None:
                            continue
                        c = mode == "vendor" and vendor_ok(p, uid, f, v)
                    elif v is None:
                        if A.ABSENT in tv:
                            continue
                        c = False
                    else:
                        c = any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != A.ABSENT)
                        if not c and mode == "vendor":
                            c = vendor_ok(p, uid, f, v)
                    agg[pt][1] += 1
                    agg[pt][0] += int(bool(c))
            res[mode] = {k: (round(100 * a / b, 1) if b else None) for k, (a, b) in agg.items()}
        out[p] = res
    ctlib.save_json(os.path.join(ctlib.DATA, "c1_vendor.json"), out)
    print(f"{'source':<14}{'ours defs: prod / re':>24}{'vendor defs: prod / re':>26}")
    for p, r in out.items():
        print(f"{p:<14}{str(r['ours']['ecommerce_product']) + ' / ' + str(r['ours']['real_estate_listing']):>24}"
              f"{str(r['vendor']['ecommerce_product']) + ' / ' + str(r['vendor']['real_estate_listing']):>26}")


if __name__ == "__main__":
    main()
