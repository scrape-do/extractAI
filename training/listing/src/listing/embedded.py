"""Lists the page carries as data (approach D, and the weak labels for training).

extract_lists(raw, url) -> [{"source", "records": [{"url","title","price","currency","image","rating","review_count",
                                                     "sponsored","id"}], "kind"}]
Sources: JSON-LD ItemList / repeated typed nodes, microdata itemscope groups, inline JSON (__NEXT_DATA__, __NUXT__,
application/json scripts, window.X = {...} assignments, Apollo-style normalized maps).
align(doc, records, url) -> item elements in page order with the record each one matched (anchors by URL, id, title).
"""
import json
import re
from collections import Counter

from common import canon_url, ws, text_of, lid, norm_text
from dom import lca, sig, children, img_src

TITLE_KEYS = ["name", "title", "headline", "productName", "product_name", "displayName", "display_name", "jobTitle",
              "job_title", "label", "heading", "itemName", "listingTitle", "propertyTitle", "shortTitle", "seoTitle"]
URL_KEYS = ["url", "href", "link", "canonicalUrl", "canonical_url", "permalink", "productUrl", "product_url", "detailUrl",
            "detail_url", "itemUrl", "pdpUrl", "seoUrl", "seo_url", "shareUrl", "webUrl", "uri", "path", "slug", "urlPath",
            "url_path", "propertyUrl", "listingUrl", "jobUrl", "viewJobLink", "applyUrl", "seoURL", "productURL", "linkUrl"]
PRICE_KEYS = ["price", "salePrice", "sale_price", "currentPrice", "current_price", "finalPrice", "final_price", "sellingPrice",
              "offerPrice", "displayPrice", "priceValue", "amount", "lowPrice", "minPrice", "formattedPrice", "priceText",
              "price_amount", "discountedPrice", "unitPrice", "rawPrice"]
IMG_KEYS = ["image", "imageUrl", "image_url", "img", "thumbnail", "thumbnailUrl", "picture", "mainImage", "primaryImage",
            "images", "imageURL", "photo", "photos", "media", "cover", "coverImage", "logo", "companyLogo"]
RATING_KEYS = ["ratingValue", "rating", "averageRating", "avgRating", "average_rating", "stars", "reviewRating", "score",
               "starRating"]
COUNT_KEYS = ["reviewCount", "ratingCount", "numReviews", "review_count", "reviewsCount", "totalReviews", "num_reviews",
              "ratingsCount", "reviews"]
AD_KEYS = re.compile(r"^(is_?)?(sponsored|ad|ads|advert|advertisement|promoted|isAd|is_ad|isSponsored|sponsoredProduct|"
                     r"isPromoted|adInfo|adData|ad_info|isAdvertisement|sponsoredInfo|isPaid)$", re.I)
ID_KEYS = ["id", "sku", "productId", "product_id", "itemId", "item_id", "listingId", "jobId", "jobkey", "asin", "offerId",
           "propertyId", "adId", "uuid", "code", "articleId"]
LD_ITEM_TYPES = {"Product", "JobPosting", "NewsArticle", "Article", "BlogPosting", "Residence", "Apartment", "House",
                 "SingleFamilyResidence", "RealEstateListing", "Offer", "Event", "LocalBusiness", "Car", "Vehicle", "Hotel",
                 "Recipe", "Course", "Book", "Movie", "SoftwareApplication", "Place", "Accommodation", "Restaurant",
                 "IndividualProduct", "ProductGroup", "Organization", "CreativeWork", "VideoObject", "TouristAttraction",
                 "LodgingBusiness", "Store", "Service"}
ASSIGN = re.compile(r"(?:window\.|self\.|var\s+|let\s+|const\s+)?([A-Za-z_$][\w$.]{2,60})\s*=\s*(?=[\[{])")


def _get(d, keys):
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    low = {k.lower(): v for k, v in d.items() if isinstance(k, str)}
    for k in keys:
        v = low.get(k.lower())
        if v not in (None, "", [], {}):
            return v
    return None


def _scalar(v, prefer=("url", "href", "src", "value", "amount", "text", "name", "contentUrl", "@id")):
    for _ in range(3):
        if isinstance(v, list):
            v = v[0] if v else None
        elif isinstance(v, dict):
            v = next((v[k] for k in prefer if k in v and v[k] not in (None, "")), None)
        else:
            break
    return v if isinstance(v, (str, int, float)) else None


def _flat(d, depth=2, pre=""):
    out = {}
    for k, v in d.items():
        if not isinstance(k, str):
            continue
        out[pre + k] = v
        if depth > 0 and isinstance(v, dict):
            for kk, vv in _flat(v, depth - 1, "").items():
                out.setdefault(kk, vv)
    return out


def record_of(d, base):
    f = _flat(d)
    title = _scalar(_get(f, TITLE_KEYS), ("text", "name", "value", "en"))
    u = _scalar(_get(f, URL_KEYS))
    url = canon_url(str(u), base) if u and isinstance(u, str) and (u.startswith(("http", "/")) or "/" in u) else None
    price = _get(f, PRICE_KEYS)
    if isinstance(price, dict):
        price = _scalar(price, ("value", "amount", "current", "price", "raw", "formatted", "text", "displayValue"))
    img = _scalar(_get(f, IMG_KEYS))
    rating = _scalar(_get(f, RATING_KEYS), ("ratingValue", "value", "average", "rating"))
    count = _scalar(_get(f, COUNT_KEYS), ("count", "total", "value"))
    rid = _scalar(_get(f, ID_KEYS))
    cur = _scalar(_get(f, ["priceCurrency", "currency", "currencyCode", "currency_code"]))
    sponsored = None
    for k, v in f.items():
        if AD_KEYS.match(k):
            # only an explicit flag counts (an "ads" object or list on a record is ad metadata, not a sponsored mark)
            sponsored = True if v is True or v == 1 or (isinstance(v, str) and v.lower() in ("true", "1", "yes")) else                 (False if v is False or v == 0 or (isinstance(v, str) and v.lower() in ("false", "0", "no")) else None)
            break
    rec = {"title": ws(str(title))[:300] if title else None, "url": url,
           "price": price if isinstance(price, (int, float, str)) else None, "currency": cur,
           "image": canon_url(str(img), base) if isinstance(img, str) and len(img) > 4 else None,
           "rating": rating, "review_count": count, "id": str(rid) if rid not in (None, "") else None, "sponsored": sponsored}
    return rec


def _ld_nodes(raw):
    out = []
    for m in re.finditer(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", raw, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip().rstrip(";"))
        except Exception:
            continue
        stack = [data]
        while stack:
            n = stack.pop()
            if isinstance(n, list):
                stack.extend(reversed(n))
            elif isinstance(n, dict):
                if "@graph" in n:
                    stack.append(n["@graph"])
                out.append(n)
    return out


def _ld_type(n):
    t = n.get("@type")
    if isinstance(t, list):
        t = next((x for x in t if isinstance(x, str)), None)
    return t if isinstance(t, str) else None


def from_jsonld(raw, url):
    lists = []
    nodes = _ld_nodes(raw)
    for n in nodes:
        if _ld_type(n) in ("ItemList", "OfferCatalog", "SearchResultsPage", "CollectionPage") or "itemListElement" in n:
            els = n.get("itemListElement")
            if not isinstance(els, list) and isinstance(n.get("mainEntity"), dict):
                els = n["mainEntity"].get("itemListElement")
            if not isinstance(els, list):
                continue
            recs = []
            for e in els:
                if not isinstance(e, dict):
                    continue
                item = e.get("item") if isinstance(e.get("item"), dict) else e
                r = record_of(item, url)
                if not r["url"] and isinstance(e.get("url"), str):
                    r["url"] = canon_url(e["url"], url)
                if not r["url"] and isinstance(e.get("item"), str):
                    r["url"] = canon_url(e["item"], url)
                if r["title"] or r["url"]:
                    recs.append(r)
            if len(recs) >= 2:
                lists.append({"source": "jsonld:ItemList", "records": recs})
    by_type = {}
    for n in nodes:
        t = _ld_type(n)
        if t in LD_ITEM_TYPES:
            by_type.setdefault(t, []).append(n)
    for t, ns in by_type.items():
        if len(ns) >= 3:
            recs = [record_of(n, url) for n in ns]
            recs = [r for r in recs if r["title"] or r["url"]]
            if len(recs) >= 3:
                lists.append({"source": f"jsonld:{t}", "records": recs})
    return lists


def from_microdata(doc, url):
    lists = []
    groups = {}
    for el in doc.xpath("//body//*[@itemscope][@itemtype]"):
        t = el.get("itemtype").rstrip("/").split("/")[-1]
        if t not in LD_ITEM_TYPES:
            continue
        # top-level items only (an Offer inside a Product is part of it)
        if any(a.get("itemscope") is not None and a.get("itemtype") for a in el.iterancestors()):
            if t in ("Offer", "Organization", "Place"):
                continue
        groups.setdefault(t, []).append(el)
    for t, els in groups.items():
        if len(els) < 3:
            continue
        recs = []
        for el in els:
            def prop(name):
                ps = [p for p in el.xpath(f".//*[@itemprop='{name}']")]
                if not ps:
                    return None
                p = ps[0]
                return p.get("content") or p.get("href") or p.get("src") or text_of(p, 300)
            recs.append({"title": prop("name") or prop("headline") or prop("title"), "url": canon_url(prop("url"), url),
                         "price": prop("price") or prop("lowPrice"), "currency": prop("priceCurrency"),
                         "image": canon_url(prop("image"), url), "rating": prop("ratingValue"),
                         "review_count": prop("reviewCount") or prop("ratingCount"), "id": prop("sku") or prop("productID"),
                         "sponsored": None, "_lid": lid(el)})
        lists.append({"source": f"microdata:{t}", "records": recs})
    return lists


def _json_blobs(raw):
    """Parsed JSON objects from inline scripts (not ld+json)."""
    out = []
    for m in re.finditer(r"<script([^>]*)>(.*?)</script>", raw, re.S | re.I):
        attrs, body = m.group(1), m.group(2).strip()
        if len(body) < 200 or "ld+json" in attrs:
            continue
        name = (re.search(r"id=[\"']([^\"']+)", attrs) or [None, None])[1] or ""
        if "application/json" in attrs or body[:1] in "{[":
            try:
                out.append((name or "json", json.loads(body)))
                continue
            except Exception:
                pass
        dec = json.JSONDecoder()
        for am in ASSIGN.finditer(body[:2_000_000]):
            try:
                obj, _ = dec.raw_decode(body, am.end())
            except Exception:
                continue
            if isinstance(obj, (dict, list)):
                out.append((am.group(1), obj))
        # JSON.parse("...") payloads
        for pm in re.finditer(r"JSON\.parse\((['\"])(.{200,}?)\1\)", body[:3_000_000], re.S):
            try:
                s = pm.group(2).encode().decode("unicode_escape")
                out.append(("JSON.parse", json.loads(s)))
            except Exception:
                pass
    return out


def _arrays(obj, path="", depth=0, out=None):
    if out is None:
        out = []
    if depth > 14:
        return out
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if len(dicts) >= 3 and len(dicts) >= 0.7 * len(obj):
            out.append((path, dicts))
        for i, x in enumerate(obj[:300]):
            _arrays(x, f"{path}[{i}]" if i < 1 else f"{path}[*]", depth + 1, out)
    elif isinstance(obj, dict):
        vals = [v for v in obj.values() if isinstance(v, dict)]
        # Apollo / normalized maps: {"Product:1": {...}, "Product:2": {...}}
        typed = Counter(v.get("__typename") for v in vals if v.get("__typename"))
        for t, c in typed.items():
            if c >= 3:
                out.append((f"{path}{{{t}}}", [v for v in vals if v.get("__typename") == t]))
        for k, v in list(obj.items())[:400]:
            if isinstance(v, (dict, list)):
                _arrays(v, f"{path}.{k}", depth + 1, out)
    return out


def from_inline_json(raw, url):
    lists = []
    for name, obj in _json_blobs(raw):
        for path, dicts in _arrays(obj):
            recs = [record_of(d, url) for d in dicts[:400]]
            good = [r for r in recs if r["title"] and (r["url"] or r["price"] is not None or r["image"])]
            if len(good) >= 3 and len(good) >= 0.6 * len(recs):
                lists.append({"source": f"json:{name}{path}"[:160], "records": good})
    # keep the richest arrays; drop exact duplicates
    seen, uniq = set(), []
    for L in sorted(lists, key=lambda l: -len(l["records"])):
        key = tuple((r["title"], r["url"]) for r in L["records"][:20])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(L)
    return uniq[:12]


def extract_lists(raw, url, doc=None):
    out = from_jsonld(raw, url)
    if doc is not None:
        out += from_microdata(doc, url)
    out += from_inline_json(raw, url)
    return out


# ---------- alignment to the DOM ----------

def _href_index(doc, url):
    idx = {}
    for a in doc.xpath("//body//a[@href]"):
        c = canon_url(a.get("href"), url)
        if c:
            idx.setdefault(c, []).append(a)
            idx.setdefault(c.split("?")[0], []).append(a)
    return idx


def _text_index(doc):
    idx = {}
    for el in doc.xpath("//body//*[not(self::script) and not(self::style)]"):
        own = ws(el.text or "")
        if 4 <= len(own) <= 300:
            idx.setdefault(own.casefold(), []).append(el)
        for at in ("title", "alt", "aria-label"):
            v = ws(el.get(at) or "")
            if 4 <= len(v) <= 300:
                idx.setdefault(v.casefold(), []).append(el)
    return idx


def _value_index(doc):
    """Attribute value -> the elements that carry it, in page order; class and style left out."""
    idx = {}
    for el in doc.xpath("//body//*"):
        for v in {v for k, v in el.attrib.items() if k.rsplit("}", 1)[-1] not in ("class", "style")}:
            idx.setdefault(v, []).append(el)
    return idx


class Index:
    """What align() looks records up in. Built once per page and shared by all of its lists."""

    def __init__(self, doc, url):
        self.doc, self.hrefs, self.texts, self._values = doc, _href_index(doc, url), _text_index(doc), None

    def values(self):
        if self._values is None:
            self._values = _value_index(self.doc)
        return self._values


def _anchors(rec, index):
    a = []
    if rec.get("_lid") is not None:
        return None
    if rec.get("url"):
        a += index.hrefs.get(rec["url"], []) or index.hrefs.get(rec["url"].split("?")[0], [])
    if not a and rec.get("title"):
        a += index.texts.get(norm_text(rec["title"]), [])
    if not a and rec.get("id") and len(rec["id"]) >= 4:
        a += index.values().get(rec["id"], []) if "'" not in rec["id"] else []
    return a


def align(doc, records, url, min_items=3, index=None):
    """Records -> [(item element, record)] in page order. Each record's item = the highest ancestor of its anchors that
    holds no other record's anchors; then items are normalised to the dominant card signature."""
    from common import by_lid
    lm = None
    index = index or Index(doc, url)
    anchors = []
    for r in records:
        if r.get("_lid") is not None:
            lm = lm or by_lid(doc)
            el = lm.get(r["_lid"])
            anchors.append([el] if el is not None else [])
        else:
            anchors.append(_anchors(r, index) or [])
    # ancestor (by lid: lxml proxies are re-created, so id() is not stable) -> records whose anchors it contains
    contains = {}
    for i, an in enumerate(anchors):
        for a in an:
            for e in [a] + list(a.iterancestors()):
                contains.setdefault(lid(e), set()).add(i)
    roots = []
    for i, an in enumerate(anchors):
        if not an:
            roots.append(None)
            continue
        best = None
        for a in an:
            e = a
            while e.getparent() is not None and contains.get(lid(e.getparent()), set()) <= {i} and e.getparent().tag not in ("body", "html"):
                e = e.getparent()
            # prefer the anchor whose exclusive root is the biggest card (image link and title link share one root)
            if best is None or len(text_of(e, 400)) > len(text_of(best, 400)):
                best = e
        roots.append(best)
    found = [(r, records[i]) for i, r in enumerate(roots) if r is not None]
    if len(found) < min_items:
        return [], {"matched": len(found), "records": len(records)}
    # normalise to the dominant signature: a root above a lone card (last row of a grid) goes down to the card
    sigs = Counter(sig(r) for r, _ in found)
    dom_sig, dom_n = sigs.most_common(1)[0]
    fixed = []
    for r, rec in found:
        if sig(r) != dom_sig and dom_n >= 0.5 * len(found):
            cand = [d for d in r.iter() if isinstance(d.tag, str) and sig(d) == dom_sig]
            if len(cand) == 1:
                r = cand[0]
        fixed.append((r, rec))
    # dedupe (two records on one card) and order by document position
    seen, out = set(), []
    for r, rec in sorted(fixed, key=lambda x: lid(x[0])):
        if id(r) in seen:
            continue
        seen.add(id(r))
        out.append((r, rec))
    # drop nested roots (a record whose root contains another root)
    ids = {id(r) for r, _ in out}
    out = [(r, rec) for r, rec in out if not any(id(d) in ids for d in r.iterdescendants())]
    return out, {"matched": len(out), "records": len(records), "sig": dom_sig}
