"""How many labels of each source become Laya training rows, with v5's settings (runpod/prod_v5.sh: CAND_MODE=elements
CAND_K=10 SPANS=0 DROP_NONE_MISS=1). As in ai/make_train.rows_for: candidates come from the page with its structured
data hidden; a label equal to a candidate -> a pick row; a required field whose label matches no candidate -> dropped;
an optional field -> a "none" row. in_stock is a yes/no question (always usable); currency is not asked.
  python flywheel/usable.py   -> data/usable.json + table
"""
import collections
import json
import os
import sys

os.environ.update(SPANS="0", CAND_MODE="elements", CAND_K="10", PRODUCT_EXTRA_LABELS="1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
import compare as C  # noqa: E402
from concurrent.futures import ProcessPoolExecutor  # noqa: E402

PICK = ["title", "price", "original_price", "brand", "sku", "image", "description"]


def image_ident(u):
    """One photo, any size/scheme/CDN cache folder: host (no www) + the file's stem with size suffixes and CDN
    transforms removed (Wix /v1/fit|fill/..., Cloudflare /cdn-cgi/image/..., WordPress -300x300/-scaled/-rotated,
    OpenCart -480x720w, Shopware _600x600 and hashed media folders, Magento cache/<hash>/, PrestaShop
    <id>-large_default/). A long stem stands for the photo; a short one keeps its (hash-free) folder."""
    import re
    from urllib.parse import urlparse, unquote
    import product_finders as pf
    a = pf.norm_image(u) if isinstance(u, str) else None
    if not a:
        return None
    p = urlparse(a)
    path = unquote(re.split(r"/v1/(?:fit|fill|crop)/", p.path)[0])
    path = re.sub(r"/cdn-cgi/image/[^/]+", "", path)
    path = re.sub(r":(?:huge|large|md|sm|small|thumb)$", "", path)
    path = re.sub(r"/cache/[0-9a-f]{32}/", "/cache/", path)
    path = re.sub(r"/media/image/(?:[0-9a-f]{2}/){3}", "/media/image/", path)
    path = re.sub(r"/(\d+)-[a-z_]+_default/", r"/\1/", path)
    d, _, base = path.rpartition("/")
    stem = base.rsplit(".", 1)[0]
    stem = re.sub(r"(?:[-_](?:\d{2,4}x\d{2,4}w?|\d{2,4}x|x\d{2,4}|w\d{2,4}|scaled|rotated|e\d{10,})|@\dx)+$", "", stem, flags=re.I)
    host = p.netloc.removeprefix("www.")
    if len(stem) >= 8 and stem.lower() not in ("default", "placeholder", "no_image", "noimage"):
        return host + "/" + stem.lower()
    return host + d + "/" + stem.lower()


def one(args):
    url, file, cur, par = args
    import common
    import engine
    from candidates import Page
    from eval import same
    html = fwlib.load_html(os.path.join(fwlib.HTML_DIR, file))
    page = Page(common.hide(html), url)
    fields = {f["name"]: f for f in common.FIELDS["ecommerce_product"]}
    cache = {}
    out = {}
    for name in PICK:
        f = fields[name]
        cands = engine.field_candidates(page, f, list(fields.values()), cache)
        res = {}
        for src, lab in (("cur", cur), ("par", par)):
            v = lab.get(name)
            if v is None:
                res[src] = "no-label"
                continue
            hit = any(same(c["value"], v) for c in cands)
            if not hit and name == "image":
                iv = image_ident(v)
                if iv and any(image_ident(c["value"]) == iv for c in cands):
                    res[src + "_ident"] = "row"
            res[src] = "row" if hit else ("dropped" if f.get("required") else "none-row")
        out[name] = res
    return url, out


def main():
    rows, _ = C.load()
    pages = {json.loads(l)["url"]: json.loads(l) for l in open(os.path.join(fwlib.OUT, "pages.jsonl"), encoding="utf-8")}
    jobs = [(r["url"], pages[r["url"]]["file"], r["cur"], r["par"]) for r in rows]
    res = {}
    with ProcessPoolExecutor(8) as ex:
        for url, out in ex.map(one, jobs, chunksize=4):
            res[url] = out
    fwlib.jdump(res, os.path.join(fwlib.OUT, "usable.json"))
    n = len(res)
    print(f"pages {n}")
    print(f"{'field':15} {'cur labels':>10} {'cur rows':>8} {'cur drop':>8} {'par labels':>10} {'par rows':>8} {'par drop':>8}")
    for name in PICK:
        c = collections.Counter(o[name]["cur"] for o in res.values())
        p = collections.Counter(o[name]["par"] for o in res.values())
        print(f"{name:15} {n - c['no-label']:>10} {c['row']:>8} {c['dropped'] + c['none-row']:>8} "
              f"{n - p['no-label']:>10} {p['row']:>8} {p['dropped'] + p['none-row']:>8}")
    ci = sum(1 for o in res.values() if o["image"].get("cur_ident"))
    pi = sum(1 for o in res.values() if o["image"].get("par_ident"))
    print(f"image rows recovered by a scheme/CDN-blind photo identity: current +{ci}, parser +{pi}")


if __name__ == "__main__":
    main()
