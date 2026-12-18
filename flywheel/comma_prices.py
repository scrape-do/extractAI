"""How many round-1 training pages lose their price label because eval.visible() does not read decimal-comma prices
("14,95 EUR", "1.299,00", "1 290 Kc"). Sample of the crawl; structured price from the page's own markup.
  python flywheel/comma_prices.py --n 4000
"""
import argparse, collections, gzip, json, os, random, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
from concurrent.futures import ProcessPoolExecutor

CORPUS = os.path.join(fwlib.RUN, "prod", "corpus")


def comma_forms(x):
    x = float(x)
    two = f"{x:,.2f}"                       # 1,299.00
    eu = two.replace(",", "X").replace(".", ",").replace("X", ".")   # 1.299,00
    sp = two.replace(",", " ").replace(".", ",")                      # 1 299,00
    nb = two.replace(",", "\u00a0").replace(".", ",")
    forms = {eu, sp, nb, f"{x:.2f}".replace(".", ",")}
    if x.is_integer():
        i = int(x)
        forms |= {f"{i:,}".replace(",", "."), f"{i:,}".replace(",", " "), f"{i:,}".replace(",", "\u00a0")}
    return [f for f in forms if f]


def one(r):
    import common
    from candidates import Page, structured
    from eval import visible
    from fields import FIELDS
    try:
        raw = gzip.open(os.path.join(CORPUS, "html", r["file"]), "rt", encoding="utf-8", errors="replace").read()
        page = Page(raw, r["url"])
        f = {x["name"]: x for x in FIELDS["ecommerce_product"]}["price"]
        v, _ = structured(page, f)
        if not isinstance(v, (int, float)) or v <= 0:
            return r["host"], "no-structured-price"
        text = Page(common.hide(raw), r["url"]).text(10 ** 7).lower()
        if visible(v, text):
            return r["host"], "visible"
        if any(re.search(r"(?<![\d.,])" + re.escape(fm) + r"(?![\d])", text) for fm in comma_forms(v)):
            return r["host"], "comma-only"
        return r["host"], "not-shown"
    except Exception as e:
        return r.get("host"), "error"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=4000)
    a = ap.parse_args()
    rows = [json.loads(l) for l in open(os.path.join(CORPUS, "manifest.jsonl"), encoding="utf-8")]
    rows = [r for r in rows if r.get("ok") and r.get("file")]
    random.Random(5).shuffle(rows)
    rows = rows[: a.n]
    c, hosts = collections.Counter(), collections.defaultdict(set)
    with ProcessPoolExecutor(8) as ex:
        for h, s in ex.map(one, rows, chunksize=16):
            c[s] += 1
            hosts[s].add(h)
    tot = sum(v for k, v in c.items() if k in ("visible", "comma-only", "not-shown"))
    print(f"pages sampled {len(rows)}; with a structured price {tot}")
    for k in ("visible", "comma-only", "not-shown", "no-structured-price", "error"):
        print(f"  {k:20} {c[k]:>5}  ({c[k] / max(1, tot):.1%} of priced pages)  hosts {len(hosts[k])}")
    fwlib.jdump({"counts": dict(c), "hosts": {k: len(v) for k, v in hosts.items()}}, os.path.join(fwlib.OUT, "comma_prices.json"))


if __name__ == "__main__":
    main()
