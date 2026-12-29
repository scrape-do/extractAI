"""Multi-source labels for one page, from open-source, releasable sources only.

Sources (all permissively licensed):
  structured   the site's own JSON-LD / microdata / meta (our reader in candidates.py)
  recipe       recipe-scrapers (MIT)                        recipes
  trafilatura  trafilatura >= 1.8 (Apache-2.0)              articles: title, author, date
  htmldate     htmldate (Apache-2.0)                        publication date
  newspaper    newspaper4k (MIT)                            articles: title, authors, date
  scrapers     Scrape.do's own scrapers (BSD-2 / MIT), via scrape-ai/labelers (when present)

consensus(): a field is a CONFIDENT label when >= 2 sources agree, or when the only source is the
site's own structured data and the value is visible on the page. Every label keeps its sources.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
from candidates import Page, structured, iso_duration  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same, visible  # noqa: E402


def _safe(fn):
    try:
        v = fn()
        return v if v not in (None, "", [], {}) else None
    except Exception:
        return None


def from_structured(page, site_type):
    out = {}
    for f in FIELDS.get(site_type, []):
        v, loc = structured(page, f)
        if v is not None:
            out[f["name"]] = v
    return out


def from_recipe(html, url):
    from recipe_scrapers import scrape_html
    try:
        s = scrape_html(html, url, online=False, supported_only=False)
    except Exception:
        return {}
    out = {
        "title": _safe(s.title), "ingredients": _safe(s.ingredients), "instructions": _safe(s.instructions_list),
        "author": _safe(s.author), "cuisine": _safe(s.cuisine), "category": _safe(s.category), "image": _safe(s.image),
        "rating": _safe(s.ratings), "review_count": _safe(s.ratings_count),
    }
    tt = _safe(s.total_time)
    if isinstance(tt, (int, float)) and tt > 0:
        out["total_time"] = iso_duration(f"PT{int(tt)}M")
    y = _safe(s.yields)
    if isinstance(y, str):
        import re
        m = re.search(r"\d+", y)
        out["servings"] = int(m.group()) if m else None
    cal = _safe(lambda: s.nutrients().get("calories"))
    if cal:
        import re
        m = re.search(r"\d+", str(cal))
        out["calories"] = int(m.group()) if m else None
    return {k: v for k, v in out.items() if v is not None}


def from_trafilatura(html, url):
    import trafilatura
    try:
        j = trafilatura.extract(html, url=url, output_format="json", with_metadata=True, include_comments=False)
    except Exception:
        return {}
    if not j:
        return {}
    d = json.loads(j)
    return {k: v for k, v in {"title": d.get("title"), "author": d.get("author"), "published": d.get("date"),
                              "section": d.get("categories") or None}.items() if v}


def from_htmldate(html):
    from htmldate import find_date
    v = _safe(lambda: find_date(html, original_date=True))
    return {"published": v} if v else {}


def from_newspaper(html, url):
    try:
        from newspaper import Article
        a = Article(url, fetch_images=False, memorize_articles=False)  # labels never touch the network
        a.download(input_html=html)
        a.parse()
    except Exception:
        return {}
    out = {"title": a.title or None, "author": ", ".join(a.authors) if a.authors else None,
           "published": a.publish_date.isoformat() if a.publish_date else None}
    return {k: v for k, v in out.items() if v}


def from_scrapers(html, url):
    try:
        from labelers import label  # scrape-ai/labelers (Scrape.do's open-source scrapers)
    except Exception:
        return {}, None
    r = label(html, url)
    return (r.get("fields") or {}, r.get("site_type")) if r else ({}, None)


ARTICLE_TYPES = {"news_article", "reference_article"}


def all_sources(html, url, site_type, page=None):
    page = page or Page(html, url)
    src = {"structured": from_structured(page, site_type)}
    if site_type == "recipe":
        src["recipe"] = from_recipe(html, url)
    if site_type in ARTICLE_TYPES:
        src["trafilatura"] = from_trafilatura(html, url)
        src["htmldate"] = from_htmldate(html)
        src["newspaper"] = from_newspaper(html, url)
    sf, st = from_scrapers(html, url)
    if sf:
        src["scrapers"] = sf
    return {k: v for k, v in src.items() if v}


def consensus(html, url, site_type, page=None):
    """{field: {"value", "sources", "confident"}} from every source that labelled the page."""
    page = page or Page(html, url)
    text = page.text(200000)
    src = all_sources(html, url, site_type, page)
    names = {n for s in src.values() for n in s}
    out = {}
    for n in names:
        vals = [(s, d[n]) for s, d in src.items() if n in d]
        best, agree = None, []
        for s, v in vals:
            group = [s2 for s2, v2 in vals if v2 == v or (not isinstance(v, (list, dict)) and not isinstance(v2, (list, dict)) and same(v2, v))]
            if len(group) > len(agree):
                best, agree = v, group
        is_scalar = not isinstance(best, (list, dict))
        confident = len(agree) >= 2 or (agree == ["structured"] and (not is_scalar or (visible(best, text) and anchored(n, best, text))))
        out[n] = {"value": best, "sources": agree, "all_sources": [s for s, _ in vals], "confident": confident}
    return out


# Words that must sit near a SHORT single-source value (e.g. rating "5", price "0") before we trust it:
# a lone digit is "visible" on almost any page, so visibility alone proves nothing.
HINTS = {
    "rating": r"rating|rated|stars?|★|/\s?5|/\s?10|out of|puan|note|bewertung|valoraci|avalia|recensi|оценк|score",
    "review_count": r"reviews?|ratings?|votes?|değerlendirme|yorum|avis|reseñas|bewertungen|recensioni|отзыв",
    "price": r"[$€£¥₺₹₽₩฿]|usd|eur|gbp|try|tl\b|price|preis|prix|precio|fiyat|цена|free",
    "servings": r"serv|portion|porcion|person|kişi|osób|yield|makes",
    "bedrooms": r"bed|bd|room|oda|hab|zimmer|chambre", "bathrooms": r"bath|ba\b|banyo|baño|bad\b",
    "year": r"year|model|yıl|año|jahr|année",
}


def anchored(name, value, text, window=60):
    s = str(value)
    if len(s) > 2 or name not in HINTS:
        return True
    rx = re.compile(HINTS[name], re.I)
    low = text.lower()
    for m in re.finditer(r"(?<![\d.,])" + re.escape(s) + r"(?![\d])", low):
        if rx.search(low[max(0, m.start() - window): m.end() + window]):
            return True
    return False
