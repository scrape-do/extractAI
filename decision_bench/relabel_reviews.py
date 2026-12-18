"""A label-policy variant of existing training rows for the product's rating and review count.

  python decision_bench/relabel_reviews.py --rows-in train_25_pd.jsonl --rows-out train_25_pd_rv.jsonl [--rules badge,data] [--report relabel_reviews.json]
  python decision_bench/relabel_reviews.py --rows-in train_all_pd_rv.jsonl --rows-out train_all_pd_rv2.jsonl --rules repeat,counter

Why: the rows of round v10 take these two labels from a vision model reading a screenshot. Where a page prints a
shop-wide review badge ("4.8 on Trustpilot", "Customers rate us 4.9/5 based on 1,436 reviews", "104 reviews on Google"),
that badge was taught as the product's own rating in two of three such questions (149 of 226 with a named service in
the full rows), and where a printed number disagrees with the product's own data the printed number was taught every
time. The model then does the same on new shops. Two rules, each only for questions that taught a real option (a
"none" lesson is never changed, no option is added or removed, nothing else in the row changes):

  badge   the taught option is a shop-wide review badge (its text names a review service for shops, or says the
          reviews are about the shop) and it is not the page's own data: teach the page's own data when exactly one
          option carries it, otherwise "none".
  data    the taught option is not the page's own data, exactly one other option is, and the two values differ:
          teach the page's own data. For the rating: whenever that data is on the five-star scale (0 to 5.5), printed
          or not. For the review count: only when the page prints that figure as well (the "[page data too]" mark);
          an unprinted count in the rows is a mix of the product's own figure and shop-wide figures, which only a
          labeller looking at the page can tell apart. Never when the taught value is 0 ("Reviews (0)" stays).

The cue list is written by hand from what such badges say, in the languages the rows hold; it is a lower bound (a
badge that names no service and no shop is not caught). It is used here only, to correct labels before training:
nothing at serving time reads it.

Two more rules (15 Dec 2026) for what the first two cannot see. Off unless named in --rules:

  repeat  the taught figure is the shop's because the shop's other product pages carry it too. Either the taught
          option reads the same, word for word, on two or more of the shop's product pages with different titles and
          different prices (one product in two languages is one product) and carries a count of 10 or more ("4.96 (225) Verified", "3,137 reviews"); or the same figure is taught on
          three or more of them (a review count of 10 or more; a decimal rating taught on every such page of the
          shop). Teach the page's own data when exactly one option carries it, otherwise "none". The rows hold at
          most five pages of a shop, so this too is a lower bound.
  counter review count only: the taught option is a 0 on a counter that is no review counter (cart, wishlist,
          compare) and its text names no review: teach "none". A 0 that the page says about its reviews
          ("Reviews (0)", "the page says: no reviews") stays.

Both read the training rows only: which figures repeat is counted over the rows given in --rows-in.
"""
import argparse
import collections
import json
import re

MARK = re.compile(r"\[page data[^\]]*\]")
FLAG = re.compile(r"\[[^\]]*\]")
BADGE = re.compile(
    r"trust\s?pilot|trusted\s?shops|trustedshops|pricerunner|e-?komi|feefo|shopvote|kiyoh|webwinkelkeur|trustprofile|trustmark|"
    r"idealo|google[^|]{0,25}(review|rating|bewertung|avis|rese|opini|recens|yorum)|(review|rating|bewertung|avis|rese|opini|recens)[^|]{0,25}google|"
    r"rate us|rated us|customers? rate|our (store|shop|customers|clients)|(store|shop|seller|merchant|company|site|website)\W{0,3}(review|rating|score)|"
    r"(review|rating|score)s? (of|for) (the|our) (store|shop|site)|happy customers|satisfied customers|zufriedene kunden|clients? satisfaits|clientes satisfechos|"
    r"shop\W?bewertung|h[aä]ndler\W?bewertung|avis (du|sur le|de la) (site|magasin|boutique)|opiniones de (la )?tienda|across our (collection|store|range)",
    re.I)
TOL = {"rating": 0.051, "review_count": 0.5}
# words that say an option is about reviews, in the languages the rows hold (the counter rule never touches these)
REVIEW = re.compile(
    r"review|rating|rated|bewertung|rezension|avis|opini|valoraci|recens|rese[nñ]|hodnocen|recenz|anmeldelse|omd[oö]me|beoordeling|yorum|de[gğ]erlendirme|"
    r"отзыв|оцен|відгук|نظر|دیدگاه|đánh giá|nhận xét|評價|评价|评论|レビュー|口コミ|리뷰|후기|comentario|coment[aá]rio|avalia|star|stern|estrella|[eé]toile|★|☆|vurdering|"
    r"arvostelu|opinie|ocen|the page says: no reviews|κριτικ|αξιολ|ביקורת|חוות|รีวิว|ulasan|testimon|feedback|vot|értékel|vélemény|atsiliepim|arvustus|mnenj|recenzij", re.I)
COUNTER = re.compile(
    r"cart|basket|\bbag\b|wish|compare|comparar|comparer|vergleich|minicart|warenkorb|panier|carrito|cesta|carrinho|sepet|koszyk|ko[sš][ií]k|winkelwagen|"
    r"winkelmand|kurv|varukorg|favori|favou?rit|count_goods|korpa|kos[aá]r|кошик|корзин|сравн|порівн|عربة|سبد|giỏ hàng|購物車|购物车|カート|장바구니|handlekurv|ostoskori", re.I)
TOKEN = re.compile(r"\d+(?:[.,]\d+)*(\s?%)?")


def value_of(text):
    """The value an option stands for: the part before " | ", without the bracketed marks."""
    return FLAG.sub("", str(text).split(" | ", 1)[0]).strip()


def number(v):
    try:
        return float(v.replace(",", "."))
    except ValueError:
        return None


def context_of(text):
    t = str(text)
    return t.split(" | ", 1)[1] if " | " in t else ""


def text_key(text):
    """An option as it reads, without the bracketed marks: the same on two pages only when the pages print the same."""
    return re.sub(r"\s+", " ", FLAG.sub("", str(text))).strip().lower()


def has_count(ctx):
    """True when the text prints a whole number of 10 or more that is no percentage and no decimal (a review count)."""
    for m in TOKEN.finditer(ctx):
        if m.group(1):
            continue
        tok = m.group(0).strip()
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", tok):
            return True
        if tok.isdigit() and 10 <= int(tok) < 10 ** 8:
            return True
    return False


def host_of(r):
    url = (r.get("state") or {}).get("url") or ""
    return re.sub(r"^https?://(www\.)?", "", url).split("/")[0].lower()


def product_key(r):
    """What tells two pages of a shop apart as two products: (taught title, taught price). One product in two
    languages has two titles and one price, so both must differ (distinct() below)."""
    url = (r.get("state") or {}).get("url") or ""
    out = []
    for f in ("title", "price"):
        q = (r.get("questions") or {}).get(f)
        e = (r.get("expected") or {}).get(f)
        out.append(value_of(q["criteria"][e]).lower()[:80] if q and e in (q.get("criteria") or {}) else url)
    return tuple(out)


def distinct(products):
    """How many different products a set of (title, price) pairs holds for sure: different titles and different prices."""
    return min(len({t for t, _ in products}), len({p for _, p in products}))


def taught_real(r, f):
    """The taught option's text when the question teaches a real option that is not the page's own data, else None."""
    q = (r.get("questions") or {}).get(f)
    if not q or q.get("type") != "choice":
        return None
    exp = (r.get("expected") or {}).get(f)
    crit = q.get("criteria") or {}
    if exp in (None, "none") or exp not in crit or MARK.search(str(crit[exp])):
        return None
    return str(crit[exp])


def shop_figures(path):
    """First pass for the repeat rule: per shop and field, on which products each taught text and each taught value sits."""
    texts = collections.defaultdict(set)    # (field, host, text) -> products
    values = collections.defaultdict(set)   # (field, host, value) -> products
    pages = collections.defaultdict(set)    # (field, host) -> products with a taught figure
    with open(path, encoding="utf-8") as fi:
        for line in fi:
            r = json.loads(line)
            host, prod = host_of(r), product_key(r)
            for f in ("rating", "review_count"):
                taught = taught_real(r, f)
                v = number(value_of(taught)) if taught else None
                if v is None:
                    continue
                pages[(f, host)].add(prod)
                texts[(f, host, text_key(taught))].add(prod)
                values[(f, host, v)].add(prod)
    return texts, values, pages


def repeats(f, host, taught, figures):
    """True when the taught figure is the shop's by the repeat rule."""
    texts, values, pages = figures
    v = number(value_of(taught))
    if v is None or not host:
        return False
    strong = v >= 10 if f == "review_count" else has_count(context_of(taught))
    if strong and distinct(texts[(f, host, text_key(taught))]) >= 2:
        return True
    n = distinct(values[(f, host, v)])
    if f == "review_count":
        return v >= 10 and n >= 3
    return v != int(v) and n >= 3 and len(values[(f, host, v)]) == len(pages[(f, host)])


def differ(f, a, b):
    x, y = number(a), number(b)
    if x is None or y is None:
        return a.strip().lower() != b.strip().lower()
    return abs(x - y) > TOL[f]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows-in", required=True)
    ap.add_argument("--rows-out", required=True)
    ap.add_argument("--rules", default="badge,data")
    ap.add_argument("--report", default="")
    a = ap.parse_args()
    rules = set(a.rules.split(","))
    figures = shop_figures(a.rows_in) if "repeat" in rules else None
    seen, real = collections.Counter(), collections.Counter()
    changed = collections.Counter()
    examples = collections.defaultdict(list)
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            for f in ("rating", "review_count"):
                q = r["questions"].get(f)
                if not q or q.get("type") != "choice":
                    continue
                seen[f] += 1
                exp = r["expected"].get(f)
                crit = q["criteria"]
                if exp in (None, "none") or exp not in crit:
                    continue
                real[f] += 1
                taught = str(crit[exp])
                if MARK.search(taught):
                    continue   # the taught option is the page's own data already
                pd = [k for k, v in crit.items() if k != "none" and MARK.search(str(v))]
                new = why = None
                if "badge" in rules and BADGE.search(taught):
                    new, why = (pd[0] if len(pd) == 1 else "none"), "badge"
                elif "data" in rules and len(pd) == 1 and number(value_of(taught)) != 0 \
                        and differ(f, value_of(taught), value_of(crit[pd[0]])):
                    d = str(crit[pd[0]])
                    dv = number(value_of(d))
                    if (f == "rating" and dv is not None and 0 < dv <= 5.5) or (f == "review_count" and "[page data too]" in d):
                        new, why = pd[0], "data"
                if new is None and "repeat" in rules and repeats(f, host_of(r), taught, figures):
                    new, why = (pd[0] if len(pd) == 1 else "none"), "repeat"
                if new is None and "counter" in rules and f == "review_count" and number(value_of(taught)) == 0:
                    ctx = context_of(taught)
                    if "the page says: no reviews" not in ctx and COUNTER.search(ctx) and not REVIEW.search(ctx):
                        new, why = "none", "counter"
                if new is None:
                    continue
                r["expected"][f] = new
                changed[(f, why, "to the page's own data" if new != "none" else "to none")] += 1
                if len(examples[f"{f}/{why}"]) < 40:
                    examples[f"{f}/{why}"].append({"url": (r.get("state") or {}).get("url"), "was": taught[:200],
                                                   "now": str(crit[new])[:200]})
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
    out = {"rows_in": a.rows_in, "rows_out": a.rows_out, "rules": sorted(rules),
           "questions": dict(seen), "taught_a_real_option": dict(real),
           "changed": {" / ".join(k): v for k, v in sorted(changed.items())}, "examples": examples}
    if a.report:
        json.dump(out, open(a.report, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("RELABEL-OK " + "; ".join(f"{' / '.join(k)}: {v}" for k, v in sorted(changed.items()))
          + f" | lessons with a real option: {dict(real)} -> {a.rows_out}")


if __name__ == "__main__":
    main()
