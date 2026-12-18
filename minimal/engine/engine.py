"""Laya-based page parser.

parse(html, url, memory) ->
  1. site type: memory, else Laya choice over SITE_TYPES
  2. per field: memory locator replay -> structured data (JSON-LD/meta/itemprop) -> DOM candidates
     -> one candidate: take it; several: Laya choice (one batched call for all fields)
  3. yes/no fields: structured data, else Laya noul over the page text
  4. optional user question (noul / choice / score) over the page text
Returns values, where each came from, and the locators to remember for this URL pattern.
"""
import json
import os
import re
import time
import urllib.parse
from urllib.parse import urlparse

from candidates import (Page, structured, dom_candidates, replay, items, clean_ws, breadcrumbs, ld_type,
                        section_list, recipe_times, recipe_servings, ING_WORDS, STEP_WORDS, set_page_type)
from fields import SITE_TYPES, FIELDS

_router = None
MODEL = os.environ.get("LAYA_CHECKPOINT", "auto")  # auto (Laya routes by language) | english | multilingual
MAX_LEN = int(os.environ.get("LAYA_MAX_LEN", "512"))
REMEMBER_AT = float(os.environ.get("LAYA_REMEMBER_AT", "0.6"))
VERIFY_MIN = float(os.environ.get("LAYA_VERIFY_MIN", "0.35"))  # context check: below this a value is rejected
DETAIL_URL = re.compile(r"/dp/|/gp/product/|/product/|/products/[^/?]+/?$|/p/\d|/itm/|/ip/|/listing/\d|/item/|/pd/|-p-\d|/urun/", re.I)
OPTIONAL_MIN = float(os.environ.get("LAYA_OPTIONAL_MIN", "0.3"))
# fields left empty below this confidence: a SKU under 0.7 was invented on 2 of 3 pages without a visible code and kept
# only 1% of the right ones (screenshot answer key, 25 Oct); the page's markup fills it in the both-readers mode
FIELD_MIN = {k: float(v) for k, v in (x.split("=") for x in os.environ.get("LAYA_FIELD_MIN", "sku=0.7").split(",") if "=" in x)}
# LAYA_TAKE_MIN (27 Nov 2026, empty by default): per field, the probability at which the model's best real option is
# returned although "none of these" scored higher: "original_price=0.25,rating=0.3". A model trained with "none" lessons
# for fields a page often does not show (round product-v10, step 6 on) leans to "none"; this is the dial between values
# it leaves out and values it invents, set per model from the design sets. It never changes which option is best.
TAKE_MIN = {k: float(v) for k, v in (x.split("=") for x in os.environ.get("LAYA_TAKE_MIN", "").split(",") if "=" in x)}
# LAYA_DATA_STANDS (27 Nov 2026, empty by default; for a model served with MARKUP_OPTS): per field, the confidence
# under which an answer of the model that differs from the page's own data gives way to that data:
# "price=0.7,in_stock=0.85,brand=0.7". A small fixed table, measured per model on the design sets (work/override_card.py):
# below these marks the page's data was right more often than the model's override.
DATA_STANDS = {k: float(v) for k, v in (x.split("=") for x in os.environ.get("LAYA_DATA_STANDS", "").split(",") if "=" in x)}


class _Local:
    """A fine-tuned checkpoint directory (LAYA_MODEL_DIR) behind the Router's predict signature."""
    def __init__(self, path):
        import laya
        self.agent = laya.load(path)

    def predict(self, state, questions, model=None, max_len=None, **kw):
        if _speed_on():   # SPEED=1 (off by default): ai/speed.py
            import speed
            return speed.predict(self.agent, state, questions, max_len)
        return self.agent.predict(state, questions, **({"max_len": max_len} if max_len else {}))


def _speed_on():
    """SPEED=1 (17 Dec 2026, off by default): on a CPU one encoder pass per question, no padded rows (ai/speed.py).
    Read at every call."""
    return os.environ.get("SPEED", "0").strip() not in ("", "0")


# One specialist per page type: LAYA_MODEL_DIRS="ecommerce_product=/path/a,real_estate_listing=/path/b". parse() sets the
# page type before it asks, so every question about a page goes to that type's specialist; other types use LAYA_MODEL_DIR.
_SPECIALISTS = dict(x.split("=", 1) for x in os.environ.get("LAYA_MODEL_DIRS", "").split(",") if "=" in x)
_by_type = {}
_current_type = None


def router():
    global _router
    if _current_type in _SPECIALISTS:
        if _current_type not in _by_type:
            _by_type[_current_type] = _Local(_SPECIALISTS[_current_type])
        return _by_type[_current_type]
    if _router is None and os.environ.get("LAYA_MODEL_DIR"):
        _router = _Local(os.environ["LAYA_MODEL_DIR"])
    if _router is None:
        from laya import Router
        _router = Router(preload=True)  # both checkpoints in GPU memory: no first-use stall
    return _router


def preload_specialists():
    """Load every specialist up front (a cold load takes seconds): call once when a server starts."""
    global _current_type
    for t in _SPECIALISTS:
        _current_type = t
        router()
    _current_type = None
    if ROUTER_MODEL:   # the page-type router (off by default)
        load_page_router()


def ask(state, questions, model=None, max_len=None):
    if not questions:
        return {}
    m = model or MODEL
    r = router().predict(state, questions, model=None if m == "auto" else m, max_len=max_len or MAX_LEN)
    return r.get("answers", r)


def summary_state(page, url, chars=900):
    desc = page.meta.get("description") or page.meta.get("og:description") or ""
    h1 = " / ".join(clean_ws(h.text_content())[:120] for h in page.doc.xpath("//h1")[:2])
    st = {"url": url, "title": page.title_tag[:200], "h1": h1, "description": desc[:300], "text": page.text(chars)}
    if os.environ.get("RE_KIND") == "1" and _current_type in (None, "real_estate_listing"):
        import re_finders   # RE_KIND=1 (16 Dec 2026, round 4, off by default): what kind of page this is
        st["page"] = re_finders.page_kind(page)
    return st


LD_TYPE_PRIOR = [
    (("Recipe",), "recipe"), (("JobPosting",), "job_posting"),
    (("Product", "ProductGroup", "IndividualProduct"), "ecommerce_product"),
    (("Car", "Vehicle", "Motorcycle"), "vehicle_listing"),
    (("SingleFamilyResidence", "House", "Apartment", "Residence", "RealEstateListing", "Accommodation"), "real_estate_listing"),
    (("Hotel", "LodgingBusiness", "Resort", "VacationRental", "Trip", "TouristAttraction"), "hotel_or_travel"),
    (("Movie", "TVSeries", "Book", "VideoGame", "MobileApplication", "SoftwareApplication", "MusicAlbum", "MusicRecording", "Game"), "media_title"),
    (("Course",), "course"),
    (("NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle", "BlogPosting", "LiveBlogPosting", "OpinionNewsArticle"), "news_article"),
    (("Restaurant", "LocalBusiness", "Store", "FoodEstablishment", "AutoDealer", "MedicalBusiness"), "local_business"),
    (("SoftwareSourceCode",), "software_package"),
    (("ExchangeRateSpecification", "FinancialProduct", "Corporation"), None),
]
# category words in other languages also prefix item pages (/categorie/<job>/1974-nanny, /kategorie/<article>.html),
# so only the unambiguous WooCommerce category path and whole /tag/ segments are added to the original list
LISTING_URL = re.compile(r"[/?&](s|search|results?|category|categories|catalog|c|w|browse|shop|collections?|list|jobs|homes|for[-_]sale|hotels?|q"
                         r"|product[-_]categor(?:y|ies))([/?=&_-]|$)|/tags?/", re.I)
LISTING_OF = {"ecommerce_product": "ecommerce_listing", "real_estate_listing": "real_estate_search", "job_posting": "job_search",
              "news_article": "news_index", "vehicle_listing": "vehicle_listing", "hotel_or_travel": "hotel_or_travel",
              "local_business": "local_business", "recipe": "recipe", "event": "event", "course": "course", "media_title": "media_title"}


REAL_ESTATE_URL = re.compile(r"homedetails|realestate|property|properties|/homes?/|for-sale|for_rent|apartments?/|/rent/", re.I)
DEV_HOSTS = re.compile(r"github\.com|gitlab\.com|pypi\.org|npmjs\.com|crates\.io|packagist|rubygems|nuget|pkg\.go\.dev|capterra|g2\.com|getapp|producthunt|sourceforge", re.I)
PRICED_LISTINGS = ["ecommerce_listing", "real_estate_search", "hotel_or_travel", "vehicle_listing", "job_search", "event"]
LISTING_TYPES = ["ecommerce_listing", "real_estate_search", "job_search", "news_index", "hotel_or_travel", "local_business", "vehicle_listing", "event", "recipe", "course", "media_title", "other"]


def _norm_head(s):
    return re.sub(r"[\W_]+", " ", str(s or "")).strip().lower()


def _main_entity(page, hit):
    """One declared node of these types names the page's own heading (h1 or <title> before its ' | Site' suffix)."""
    h1 = page.doc.xpath("//h1")
    heads = [_norm_head(h1[0].text_content()) if h1 else "", _norm_head(re.split(r"\s[|\-–—:]\s", page.title_tag or "")[0])]
    heads = [h for h in heads if len(h) >= 6]
    if not heads:
        return False
    for n in page.ld:
        if isinstance(n, dict) and ld_type(n) in hit:
            nm = _norm_head(n.get("name") or n.get("headline"))
            if len(nm) >= 6 and any((nm in h or h in nm) and min(len(nm), len(h)) / max(len(nm), len(h)) >= 0.6 for h in heads):
                return True
    return False


def structured_type(page, url):
    """The page's own schema.org type, when it declares a main entity. Returns (site_type, why) or (None, None)."""
    types = []
    for n in page.ld:
        if isinstance(n, dict):
            t = n.get("@type")
            types += t if isinstance(t, list) else [t]
    types = [t for t in types if isinstance(t, str)] + [t for t in page.itemtypes if t not in ("WebPage", "WPHeader", "WPFooter", "SiteNavigationElement", "Person", "ImageObject", "Organization", "Rating", "AggregateRating", "Offer")]
    counts = {t: types.count(t) for t in set(types)}
    is_list = "ItemList" in counts or bool(LISTING_URL.search(url))
    for names, st in LD_TYPE_PRIOR:
        hit = [t for t in names if t in counts]
        if not hit or st is None:
            continue
        if st == "media_title" and DEV_HOSTS.search(url):
            st = "software_package"
        if st == "ecommerce_product" and REAL_ESTATE_URL.search(url):
            st = "real_estate_listing"
        many = sum(counts[t] for t in hit) >= 3
        if is_list or many:
            # related-product strips and "more stories" blocks also declare ItemList / extra nodes: the page is still about
            # one thing when that thing's name is the page's own visible heading. Not on a home page, a category URL, a
            # declared CollectionPage, or among 3+ differently named items (a dealer's 40 cars, 12 gift cards).
            names = {_norm_head(n.get("name") or n.get("headline")) for n in page.ld if isinstance(n, dict) and ld_type(n) in hit} - {""}
            if (urlparse(url).path.strip("/") and not LISTING_URL.search(url) and len(names) < 3
                    and not ({"CollectionPage", "SearchResultsPage"} & set(counts)) and _main_entity(page, hit)):
                return st, f"ld:{hit[0]}+main"
            return LISTING_OF.get(st, st), f"ld:{hit[0]}+list"
        return st, f"ld:{hit[0]}"
    if not is_list and sum(c for t, c in counts.items() if t.endswith("Event")) == 1:
        return "event", "ld:Event"
    # no main entity declared: look at the page itself
    text = page.text_low()[:40000]
    if any(w in text for w in ING_WORDS) and any(w in text for w in STEP_WORDS) and section_list(page, ING_WORDS):
        return "recipe", "text:ingredients+steps"
    its, src = items(page)
    priced = sum(1 for i in its if i.get("price") is not None)
    if "ItemList" in counts and len(its) >= 5:
        return ("ecommerce_listing" if priced >= len(its) * 0.5 else "listing?"), "ld:ItemList"
    if (priced >= 12 or (priced >= 6 and is_list)) and DETAIL_URL.search(url) and not LISTING_URL.search(url):
        return "ecommerce_product", "url:product+recommendation strips"
    if priced >= 12 or (priced >= 6 and is_list):
        buy = len(re.findall(r"add to (?:cart|basket|bag)|buy now|sepete ekle|hemen al|in den warenkorb|ajouter au panier|añadir al carrito", text))
        if buy <= 2 and page.doc.xpath("//h1") and not is_list:
            return None, None  # one buy box + a heading: a product page with recommendation strips
        return "listing?priced", f"dom:{priced} priced cards"
    return None, None


def classify(page, url):
    st, why = structured_type(page, url)
    if st and not st.startswith("listing?"):
        return st, 1.0
    state = summary_state(page, url)
    state["structured_types"] = ", ".join(sorted({ld_type(n) for n in page.ld if isinstance(n, dict) and ld_type(n)}))[:200]
    choices = dict(SITE_TYPES)
    if LISTING_URL.search(url) or st == "listing?":
        choices = {k: v for k, v in SITE_TYPES.items() if k in LISTING_TYPES}
    if st == "listing?priced":
        choices = {k: v for k, v in SITE_TYPES.items() if k in PRICED_LISTINGS}
    if not DEV_HOSTS.search(url):
        choices.pop("software_package", None)  # untuned Laya over-picks it on ordinary sites
    a = ask(state, {"site_type": {"type": "choice", "instructions": "What kind of web page is this? Think about what a visitor came here to see.", "criteria": choices}})
    st = a.get("site_type", {})
    return st.get("choice", "other"), st.get("confidence")


# OPT_FMT (27 Nov 2026; "2" needs a model trained with it): how an option is written for the model. Laya gives the whole
# question 256 tokens (build_head), so with ten or more options it reads only the first 16 to 21 tokens of each. "1"
# spends 14 of them on a price written as JSON and puts the element's class names last, where they are cut off. "2": a
# price as "433 EUR", the marks right behind the value in a short form, then the element's class names, then its text.
OPT_FMT = os.environ.get("OPT_FMT", "1")
_CTX_CLASS = re.compile(r"^(.*?)\s*\[class: ([^\]]*)\](.*)$", re.S)
_SHORT = (("[struck-through]", "[struck]"), ("[labelled code]", "[labelled]"), ("[related products]", "[related]"),
          ("[also the page's own data]", "[page data too]"), ("[the page's own data, printed nowhere]", "[page data, NOT printed]"),
          ("[the page's own data]", "[page data]"), ("product data, printed nowhere]", "product data, NOT printed]"),
          ("in the product title, and a ", "in the title, also a "), (" of the page", ""),
          ("start of the product title", "title start"), ("before the dash in the product title", "title, before the dash"),
          ("in capitals in the product title", "capitals in the title"), ("the shop's name", "shop name"),
          ("the shop's web address", "shop address"), ("a part of the browser title", "browser title"),
          ("start of the browser title", "browser title start"),
          ("not among the page's short elements", "in no short element"))


def _num_text(x):
    if isinstance(x, float):
        return ("%.2f" % x).rstrip("0").rstrip(".")
    return str(x)


def label(c):
    v = c["value"]
    flags = f" {c['flags']}" if c.get("flags") else ""  # OPTION_FLAGS layer (cand_modes.py), MARKUP_OPTS mark
    if OPT_FMT != "2":
        v = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        return f"{v[:80]}{flags} | {c.get('context', '')[:100]}"
    if isinstance(v, dict) and "value" in v and not isinstance(v["value"], (dict, list)):
        v = f"{_num_text(v['value'])} {v.get('currency') or ''}".strip()
    else:
        v = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
    ctx = c.get("context", "") or ""
    m = _CTX_CLASS.match(ctx)
    if m:   # "<text> [class: a b] <mark>" -> "<mark> a b · <text>"
        ctx = " ".join(x for x in (m.group(3).strip(), m.group(2)[:48] + " ·", m.group(1)) if x)
    out = f"{v[:60]}{flags} | {ctx[:110]}"
    for long, short in _SHORT:
        out = out.replace(long, short)
    return out


def pick_questions(asks):
    """The choice questions pick_many asks (shared with the training-data generator)."""
    qs = {name: {"type": "choice", "instructions": field["question"] or f"Which is the {name}?",
                 "criteria": {**{f"c{i}": label(c) for i, c in enumerate(cands)}, "none": "none of these"}}
          for name, (field, cands) in asks.items()}
    return v17_marks(qs) if ("oldmain" in LIVE_OPTS or "brandsrc" in LIVE_OPTS) else qs


# LIVE_OPTS oldmain and brandsrc (16 Dec 2026, product round v17, both off by default). Marks read from the question
# texts alone, after label(), so a stored training row gets them from its own texts exactly as a served page does
# (training/2026-12-product-v17/v17_rows.py calls v17_marks). Nothing else of a question changes.
#   oldmain   every old-price option says whether it stands beside this product's own price (the price question's
#             first option from the page's own data, else its first option; fix_price.old_in_block paired the old
#             price with that amount: "[beside the price X]") or not.
#             On three gates the old prices invented or picked wrong were mostly another product's struck price.
#   brandsrc  a brand option whose element sits in a menu, breadcrumb, header or footer, that is a social network's
#             name, or that is template code, says so.
OLD_MINE, OLD_OTHER = "[beside this product's price]", "[not beside this product's price]"
_BESIDE = re.compile(r"\[beside the price (-?\d+(?:\.\d+)?)\]")
_NAV_TOKENS = {"breadcrumb", "breadcrumbs", "crumb", "crumbs", "menu", "menus", "submenu", "megamenu", "nav", "navbar",
               "navigation", "footer", "social", "share", "sharing", "follow", "sidebar", "topbar"}   # not "header": product headers
_SOCIAL = {"facebook", "instagram", "twitter", "x", "youtube", "tiktok", "pinterest", "linkedin", "whatsapp", "telegram",
           "vk", "vkontakte", "snapchat", "threads", "tumblr"}


def _opt_parts(text):
    """'<value>[ flags] | <context>' -> (head, context); head is the value with its flags."""
    head, _sep, ctx = text.partition(" | ")
    return head, ctx


def _text_amount(text):
    head, _ctx = _opt_parts(text or "")
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", re.sub(r"\[[^\[\]]*\]", "", head))
    return float(m.group(1)) if m else None


def _with_mark(text, mark):
    head, sep, ctx = text.partition(" | ")
    return f"{head} {mark}{sep}{ctx}"


def _brand_marks(text):
    head, ctx = _opt_parts(text)
    value = re.sub(r"(?:\s*\[[^\[\]]*\])+\s*$", "", head).strip()
    cls = ctx.split(" · ", 1)[0] if " · " in ctx else ""
    marks = []
    if any(t in _NAV_TOKENS for t in re.split(r"[\s_\-]+", cls.lower()) if t):
        marks.append("[in a menu, breadcrumb, header or footer]")
    if value.lower() in _SOCIAL:
        marks.append("[a social network's name]")
    if "{{" in value or "{%" in value:
        marks.append("[template code]")
    return " ".join(marks)


def _own_price(price_crit):
    """This product's own price as the price question offers it: the first option from the page's own data (the
    markup's price; the first option is often the struck price itself), else the first option."""
    keys = [k for k in price_crit if k != "none"]
    data = [k for k in keys if "[page data" in _opt_parts(price_crit[k])[0]]
    return _text_amount(price_crit[data[0]] if data else price_crit.get("c0"))


def v17_marks(qs):
    if "oldmain" in LIVE_OPTS and "original_price" in qs and "price" in qs:
        a = _own_price(qs["price"]["criteria"])
        crit = qs["original_price"]["criteria"]
        for k in [k for k in crit if k != "none"]:
            beside = a is not None and any(abs(float(x) - a) <= max(0.011, a * 0.002) for x in _BESIDE.findall(_opt_parts(crit[k])[0]))
            crit[k] = _with_mark(crit[k], OLD_MINE if beside else OLD_OTHER)
    if "brandsrc" in LIVE_OPTS and "brand" in qs:
        crit = qs["brand"]["criteria"]
        for k in [k for k in crit if k != "none"]:
            m = _brand_marks(crit[k])
            if m:
                crit[k] = _with_mark(crit[k], m)
    return qs


def classify_question(page, url):
    """(state, question) for the site-type decision, as classify() asks it (training-data generator uses it too)."""
    state = summary_state(page, url)
    state["structured_types"] = ", ".join(sorted({ld_type(n) for n in page.ld if isinstance(n, dict) and ld_type(n)}))[:200]
    return state, {"type": "choice", "instructions": "What kind of web page is this? Think about what a visitor came here to see.", "criteria": dict(SITE_TYPES)}


# ROUTER_MODEL (16 Dec 2026, off by default): the folder of the page-type router's checkpoint (a Laya checkpoint; its
# card: CARD.md in the router's pack). Set, parse() takes the page type from the router instead of
# classify() (a page type from memory or FORCE_TYPE still comes first): one decision among ROUTER_CLASSES on the page
# with its markup hidden, from the state summary_state builds at 900 characters, as the router's rows were built
# (training/2026-12-router, b_router.one). A class is the engine's page type of the same name, except "none" (other)
# and "list_page" (the listing type the page's own markup and address name, by structured_type, else other: every
# listing type has the same fields). The router's own class is in the trace.
ROUTER_MODEL = os.environ.get("ROUTER_MODEL", "").strip()
ROUTER_QUESTION = "What kind of web page is this? Think about what a visitor came here to see."
ROUTER_CLASSES = {  # exactly as trained (training/2026-12-types-b/_tools/b_router.py)
    "ecommerce_product": "a single product for sale: price, add to cart, reviews",
    "real_estate_listing": "one home or property for sale or rent: beds, baths, area, address",
    "list_page": "a list of many items: search results, a category grid, a section front, a directory",
    "news_article": "one news story or blog post with headline, author, date",
    "job_posting": "one job ad: title, company, location, salary, apply",
    "vehicle_listing": "one car or vehicle for sale: price, mileage, year, make, model",
    "hotel_or_travel": "one hotel or place to stay: price per night, location, rating",
    "local_business": "one restaurant, shop or service: address, hours, phone, reviews",
    "reviews": "a page of customer reviews of one item or business",
    "event": "one event: date, venue, tickets",
    "discussion": "one forum thread or question with its replies",
    "none": "anything else: a home page, an about or contact page, a tool, a login",
}
# the markup hidden as bench/common.hide hides it (the router's rows were built with that); a copy, so a service that
# has only ai/ can serve the router. autoparser/tests/test_page_router.py keeps the two equal.
ROUTER_HIDE = [
    (re.compile(r"<script[^>]*application/ld\+json[^>]*>.*?</script>", re.I | re.S), ""),
    (re.compile(r"<meta\b(?![^>]*(?:charset|viewport))[^>]*>", re.I), ""),
    (re.compile(r'\s(?:itemprop|itemscope|itemtype|itemid|property|typeof|vocab|resource)(?:="[^"]*"|=\'[^\']*\'|(?=[\s>]))', re.I), ""),
]
ROUTER_LISTS = ("ecommerce_listing", "real_estate_search", "job_search", "news_index")
_page_router = None


def load_page_router():
    """The router's checkpoint (ROUTER_MODEL), loaded once; a server can call this before it takes traffic."""
    global _page_router
    if _page_router is None:
        if not ROUTER_MODEL:
            raise RuntimeError("the page-type router needs ROUTER_MODEL: the folder of its checkpoint")
        import laya
        _page_router = laya.load(ROUTER_MODEL)
    return _page_router


# ROUTER_STATE (17 Dec 2026, off by default): "cueL" gives the router a list-cue line on top of 2,400 characters of
# text, the state the phase-6/7 routers (p1-cueL-s1, w2b-all-new-s5, q-mixC-2p-s4) were trained on; unset keeps the
# 900-character state of the 17:08 model. Code from the router card (final/router.md), checked there byte for byte.
ROUTER_STATE = os.environ.get("ROUTER_STATE", "").strip()
_R_HREF = re.compile(r"""<a\s[^>]*?href\s*=\s*["']([^"'#][^"']*)["']""", re.I)
_R_EXT = re.compile(r"\.(?:html?|php|aspx?|jsp|cfm)$", re.I)


def _r_slug_like(seg):
    s = _R_EXT.sub("", urllib.parse.unquote(seg).lower().strip())
    return s.count("-") >= 2 or len(re.findall(r"\d", s)) >= 3 or (len(s) >= 12 and ("-" in s or "_" in s))


def router_list_cue(raw_html, url):
    """Largest group of same-site links sharing depth, first path segment and extension that end in a slug or id, in bands."""
    host, groups = urllib.parse.urlsplit(url).netloc.lower(), {}
    for m in _R_HREF.finditer(raw_html):
        try:
            p = urllib.parse.urlsplit(urllib.parse.urljoin(url, m.group(1).strip()))
        except ValueError:
            continue
        segs = [x for x in p.path.split("/") if x]
        if p.netloc.lower() != host or not segs or not _r_slug_like(segs[-1]):
            continue
        key = (len(segs), segs[0].lower() if len(segs) > 1 else "", os.path.splitext(segs[-1])[1].lower())
        groups.setdefault(key, set()).add(p.path.rstrip("/"))
    n = max((len(v) for v in groups.values()), default=0)
    for lo, name in ((50, "50 or more"), (20, "20 to 49"), (10, "10 to 19"), (5, "5 to 9"), (1, "1 to 4")):
        if n >= lo:
            return f"[list cue: {name} same-shaped item links]\n"
    return "[list cue: none same-shaped item links]\n"


def router_state(raw_html, url):
    """What the router reads: the page with its markup hidden, summarised as the engine's type question shows a page."""
    html = raw_html or ""
    for rx, rep in ROUTER_HIDE:
        html = rx.sub(rep, html)
    st = summary_state(Page(html, url), url, chars=2400 if ROUTER_STATE == "cueL" else 900)
    st.pop("page", None)   # the line RE_KIND=1 adds: the router never saw it
    if ROUTER_STATE == "cueL":
        st["text"] = router_list_cue(raw_html or "", url) + (st.get("text") or "")   # cue from the raw page, on top
    return st


def router_question():
    return {"page_type": {"type": "choice", "instructions": ROUTER_QUESTION, "criteria": dict(ROUTER_CLASSES)}}


def router_page_type(raw_html, url):
    """(class, confidence): the router's answer for a page, one of ROUTER_CLASSES."""
    a = load_page_router().predict(router_state(raw_html, url), router_question(), max_len=1024)
    a = a.get("answers", a).get("page_type") or {}
    return a.get("choice"), a.get("confidence")


def router_site_type(cls, page, url):
    """The engine's page type for a router class (page: the page with its markup, as parse() reads it)."""
    if cls in (None, "", "none"):
        return "other"
    if cls != "list_page":
        return cls
    st, _why = structured_type(page, url)
    st = "ecommerce_listing" if st == "listing?priced" else LISTING_OF.get(st, st)
    return st if st in ROUTER_LISTS else "other"


def pick_many(page, url, asks):
    """asks: {field_name: (field, candidates)} -> {field_name: (candidate, confidence)} in one Laya call."""
    questions = pick_questions(asks)
    if LIVE_OPTS & {"oldmain2", "ratescope", "shopname"}:   # 17 Dec 2026, product round v21, all off by default: ai/v21_marks.py
        import v21_marks
        questions = v21_marks.apply(questions, url, LIVE_OPTS)
    if "shopdata" in LIVE_OPTS:   # 17 Dec 2026, product round v21 brand arms, off by default: ai/brand_v22.py
        import brand_v22
        questions = brand_v22.apply(questions, url, LIVE_OPTS)
    ans = ask(summary_state(page, url, chars=400), questions)
    out = {}
    for name, (field, cands) in asks.items():
        a = ans.get(name, {})
        ch = a.get("choice")
        if ch and ch.startswith("c") and ch[1:].isdigit() and int(ch[1:]) < len(cands):
            out[name] = (cands[int(ch[1:])], a.get("confidence"))
        elif field.get("required") and REQUIRED_FILL and isinstance(a.get("probabilities"), dict) and not _re_none_keep(a, name):
            # a field every page of this type has: Laya's best real option instead of "none", marked as a fill
            probs = {k: v for k, v in a["probabilities"].items() if k.startswith("c") and k[1:].isdigit() and int(k[1:]) < len(cands)}
            if probs:
                best = max(probs, key=probs.get)
                out[name] = ({**cands[int(best[1:])], "_filled": True}, probs[best])
            else:
                out[name] = (None, a.get("confidence"))
        elif name in TAKE_MIN and isinstance(a.get("probabilities"), dict):
            probs = {k: v for k, v in a["probabilities"].items() if k.startswith("c") and k[1:].isdigit() and int(k[1:]) < len(cands)}
            best = max(probs, key=probs.get) if probs else None
            if best is not None and probs[best] >= TAKE_MIN[name]:
                out[name] = ({**cands[int(best[1:])], "_taken": True}, probs[best])
            else:
                out[name] = (None, a.get("confidence"))
        else:
            out[name] = (None, a.get("confidence"))
    return out


REQUIRED_FILL = os.environ.get("REQUIRED_FILL", "1") != "0"
RE_NONE_KEEP = os.environ.get("RE_NONE_KEEP", "")   # 17 Dec 2026, phase 7, off by default (empty): on real-estate pages a
# required field keeps the model's "none" (no fill) when p(none) >= this threshold, as REQUIRED_FILL=0 would for that field


def _re_none_keep(a, name=None):
    if _current_type not in (None, "real_estate_listing"):
        return False
    if RE_NONE_KEEP and (a.get("probabilities") or {}).get("none", 0.0) >= float(RE_NONE_KEEP):
        return True
    if name and name in RE_FILL_MIN:   # RE_FILL_MIN="price:0.05" (17 Dec 2026, off by default): no fill below that p
        probs = [v for k, v in (a.get("probabilities") or {}).items() if k.startswith("c") and k[1:].isdigit()]
        return not probs or max(probs) < RE_FILL_MIN[name]
    return False


RE_FILL_MIN = {k: float(v) for k, v in (x.split(":") for x in os.environ.get("RE_FILL_MIN", "").split(",") if ":" in x)}

TLD_CURRENCY = {"de": "EUR", "fr": "EUR", "es": "EUR", "it": "EUR", "nl": "EUR", "pt": "EUR", "gr": "EUR", "at": "EUR", "be": "EUR",
                "ie": "EUR", "fi": "EUR", "sk": "EUR", "si": "EUR", "lt": "EUR", "lv": "EUR", "ee": "EUR", "eu": "EUR", "uk": "GBP",
                "pl": "PLN", "cz": "CZK", "ro": "RON", "hu": "HUF", "se": "SEK", "dk": "DKK", "no": "NOK", "ch": "CHF", "tr": "TRY",
                "ru": "RUB", "ua": "UAH", "in": "INR", "jp": "JPY", "au": "AUD", "ca": "CAD", "nz": "NZD", "br": "BRL", "ar": "ARS",
                "mx": "MXN", "ph": "PHP", "za": "ZAR", "il": "ILS", "ae": "AED", "sa": "SAR", "id": "IDR", "my": "MYR", "sg": "SGD",
                "th": "THB", "vn": "VND", "kr": "KRW", "cn": "CNY", "us": "USD", "bg": "BGN", "hr": "EUR", "rs": "RSD", "cl": "CLP",
                "co": "COP", "pe": "PEN"}


def infer_currency(page, url):
    """A product page's currency when its price carried none: the commonest currency among the page's price texts,
    else the site's country domain. Returns (code, how) or (None, None)."""
    from collections import Counter
    from candidates import parse_price
    seen = Counter()
    for _, txt in page.small(80)[:3000]:
        p = parse_price(txt)
        if p and p.get("currency") and len(str(p["currency"])) == 3:
            seen[p["currency"]] += 1
    if seen:
        return seen.most_common(1)[0][0], "page"
    from urllib.parse import urlparse
    tld = (urlparse(url).hostname or "").rsplit(".", 1)[-1].lower()
    return (TLD_CURRENCY[tld], "tld") if tld in TLD_CURRENCY else (None, None)


DOLLAR_TLDS = {"ar": "ARS", "mx": "MXN", "cl": "CLP", "co": "COP", "uy": "UYU", "au": "AUD", "ca": "CAD", "nz": "NZD",
               "sg": "SGD", "hk": "HKD", "tw": "TWD"}


def dollar_country(url, page):
    """The local dollar of a non-US country domain, unless the page itself says US$/USD."""
    from urllib.parse import urlparse
    tld = (urlparse(url).hostname or "").rsplit(".", 1)[-1].lower()
    if tld not in DOLLAR_TLDS or re.search(r"\bUS\$|\bUSD\b", page.text(20000)):
        return None
    return DOLLAR_TLDS[tld]


# BOTH_READERS (25 Oct 2026): keep the page's own markup AND Laya's reading of the visible page. When they agree the value
# is very likely right (screenshot answer key, 299 pages of 25 held-out shops: price right 97% on agreement); when they
# disagree, the reader that was right more often for that field wins and the confidence is capped, so it can be flagged.
BOTH_READERS = os.environ.get("BOTH_READERS", "0") == "1"
BOTH_TYPES = {"ecommerce_product"}
BOTH_FIELDS = {"title", "price", "in_stock", "brand", "sku", "rating", "review_count"}  # judged on screenshots; the rest: markup first
# the visible reading wins title, brand, sku, rating. The table can be set per model (PREFER_MARKUP="price" or "none"):
# a model trained on page-read labels (round product-v10, step 6) reads stock and review counts off the page itself
PREFER_MARKUP = ({x.strip() for x in os.environ["PREFER_MARKUP"].split(",")} - {"", "none"} if "PREFER_MARKUP" in os.environ
                 else {"price", "in_stock", "review_count"})
# confidence = measured precision on the screenshot answer key (25 Oct): both agree 97%, markup alone (Laya empty) ~95%,
# disagreement won by the markup 84%; a disagreement won by Laya keeps at most 0.5
AGREE_CONF, MARKUP_ONLY_CONF, MARKUP_WINS_CONF, DISAGREE_CONF = 0.97, 0.95, 0.84, 0.5


def _conf_of(src):
    m = re.search(r":(\d(?:\.\d+)?)$", str(src or ""))
    return float(m.group(1)) if m else None


def agree(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(0.011, abs(b) * 0.005)
    sa = re.sub(r"[\W_]+", " ", str(a)).strip().lower()
    sb = re.sub(r"[\W_]+", " ", str(b)).strip().lower()
    return bool(sa and sb) and (sa == sb or (len(sa) > 3 and f" {sa} " in f" {sb} ") or (len(sb) > 3 and f" {sb} " in f" {sa} "))


def reconcile(by_name, both, data, source, locators):
    for n, (sv, loc) in both.items():
        s_val = sv["value"] if isinstance(sv, dict) and "value" in sv else sv
        s_cur = sv.get("currency") if isinstance(sv, dict) else None
        l_val, l_src = data.get(n), str(source.get(n) or "")
        cf = _conf_of(l_src)
        if l_val not in (None, "", []) and agree(l_val, s_val):
            source[n] = f"agree:{max(cf or 0, AGREE_CONF):.2f}"
            continue
        if l_val in (None, "", []):
            use_markup = True
        elif n == "price" and isinstance(s_val, (int, float)) and isinstance(l_val, (int, float)) and abs(s_val * 1000 - l_val) < 1:
            use_markup = False  # the markup's "62.099" is the page's $62.099 (thousands dot)
        else:
            use_markup = n in PREFER_MARKUP or l_src.startswith("laya-fill")
        if use_markup:
            disagreed = l_val not in (None, "", [])
            data[n], locators[n] = s_val, loc
            source[n] = f"structured:{MARKUP_WINS_CONF if disagreed else MARKUP_ONLY_CONF:.2f}"
            if n == "price" and s_cur:
                data["_currency"] = s_cur
        else:
            source[n] = f"{l_src.split(':')[0]}:{min(cf if cf is not None else DISAGREE_CONF, DISAGREE_CONF):.2f}"


BRAND_LINE = re.compile(r"(?:^|\n)[ \t]*(?:brand|merk|marke|marque|marca|marka|značka|бренд|производитель|виробник|fabricante|"
                        r"hersteller|fabricant|producent|manufacturer|μάρκα|κατασκευαστής)(?:[ \t]*[:：]\s*|[ \t]*\n[ \t]*)([^\n]{2,40})", re.I)
SHOP_BRAND_CONF = 0.6
BRAND_CHECK = os.environ.get("BRAND_CHECK", "1") != "0"
CODE_CLEAN = os.environ.get("CODE_CLEAN", "1") != "0"

# READ_FIXES (26 Nov 2026, off by default): rules found on a second screenshot-keyed set of held-out shops (training
# round product-v10, "fresh2": 184 pages, both readers on), where brand and review count were 56% of the misses.
# "1" turns all of them on; a comma list turns on some:
#   brand    a shop-name pick never beats a brand the page's own data names; a pick that is a sentence, an amount or
#            contact details is not a brand
#   review0  the page prints a zero review count ("Reviews (0)", "0 értékelés") and no reader found a count: 0, not empty
#   sku      a code that still carries its label ("SKU: Skin Oil", "In stock SKU 15592", "Šifra: CL.P") loses it
#   Second set (26 Nov, late): found on the same two sets (fresh2, fresh3), where 246 of 2,017 values were still wrong.
#   "2" turns on the first three and these; each runs after everything else has answered (late_fixes):
#   price    the page's data gives the list price while the page shows a lower one, and other price repairs (fix_price.py)
#   codes    a product code with its label or other text still attached, the code a shopper would copy when two are
#            shown, and review counts the page does not show (fix_codes.py)
#   stock    the visible page overrules the data on availability; currency codes; a title that is the shop's name (fix_stock.py)
#   brand2   the brand read from every place a page names it (brand_read.py): a "Brand:" row, a brand element, a brand
#            meta tag, the shop's own name as printed (a known brand name in the title, read off a name list, until the
#            list was removed on 18 Dec 2026)
_RF = os.environ.get("READ_FIXES", "0").strip().lower()
_RF_FIRST, _RF_LATE = {"brand", "review0", "sku"}, ("price", "codes", "stock", "brand2")
_CURRENCY_RULES = {"currency_code", "currency_markup_more", "currency_printed", "currency_country_mark", "currency_country_fill",
                   "currency_country_fill_noprice"}   # READ_FIXES "currency": only these sub-rules of fix_stock.py
READ_FIXES = (set(_RF_FIRST) if _RF in ("1", "all") else _RF_FIRST | set(_RF_LATE) if _RF == "2"
              else {x.strip() for x in _RF.split(",")} - {"", "0"})


LATE_ERRORS = {}   # rule set -> times it failed on a page since the process started (the page kept its answers)


def _late_error(name, e):
    n = LATE_ERRORS[name] = LATE_ERRORS.get(name, 0) + 1
    if n <= 5:   # the kind of error only: never a page's content
        import sys
        print(f"READ_FIXES {name}: {type(e).__name__}, answers kept as they were", file=sys.stderr)


def late_fixes(page, url, data, source, alone, both):
    """READ_FIXES price / codes / stock / brand2 on a product page: rules that read the page again once every reader
    has answered. `alone`: the model's own picks, before the page's data was reconciled with them.
    A rule set that fails on an odd page never costs the page its answers: they stay as they were, and the failure is
    counted in LATE_ERRORS. A rule file that is missing still fails loudly (the import is outside the guard)."""
    import importlib
    for name, mod in (("price", "fix_price"), ("codes", "fix_codes"), ("stock", "fix_stock")):
        if name in READ_FIXES:
            apply = importlib.import_module(mod).apply
            try:
                fixed = dict(apply(page, url, data, source, alone))
            except Exception as e:
                _late_error(name, e)
                continue
            for f, (v, tag) in fixed.items():
                data[f], source[f] = v, tag
    if "tidy" in READ_FIXES and "codes" not in READ_FIXES:
        # 27 Nov 2026: a picked product code keeps a bracket, a label or a repeat ("197734)", "(1417000010)", "A1 A1").
        # Only the sub-rule of fix_codes.py that trims the value the model picked; it never picks another code.
        import fix_codes
        try:
            fixed = dict(fix_codes.apply(page, url, data, source, alone, only={"sku_tidy"}))
        except Exception as e:
            _late_error("tidy", e)
            fixed = {}
        if "sku" in fixed and fixed["sku"][0] not in (None, ""):
            data["sku"], source["sku"] = fixed["sku"]
    if "currency" in READ_FIXES and "stock" not in READ_FIXES:
        # 27 Nov 2026: the currency is not a question the model answers; it is read off the price the model picked.
        # These sub-rules of fix_stock.py do only that (the code printed beside the price, the page's own data, the
        # country's currency for a bare amount). They change no answer of the model.
        import fix_stock
        try:
            fixed = dict(fix_stock.apply(page, url, data, source, alone, only=_CURRENCY_RULES))
        except Exception as e:
            _late_error("currency", e)
            fixed = {}
        for f, (v, tag) in fixed.items():
            if f == "currency":
                data[f], source[f] = v, tag
    if "brand2" in READ_FIXES:
        import brand_read
        try:
            sv = (both or {}).get("brand", (None, None))[0]
            sv = sv["value"] if isinstance(sv, dict) and "value" in sv else sv
            res = brand_read.read(page, url, data.get("brand"), sv if isinstance(sv, str) else None, data.get("title") or page.title_tag)
        except Exception as e:
            _late_error("brand2", e)
            res = None
        if res:
            data["brand"], source["brand"] = res[0], f"{res[1]}:0.80"

_BRAND_JUNK = re.compile(r"[$€£¥₺₹₽₫₩₪]|@|https?:|www\.|[:：]\s")
# a "brand" in the page's own data that is a menu word, not a brand (seen on fresh2 and in round v9's brand audit)
_NOT_BRANDS = {"home", "homepage", "главная", "головна", "startseite", "inicio", "início", "accueil", "strona główna", "domů", "domov",
               "kezdőlap", "početna", "αρχική", "anasayfa", "ana sayfa", "hem", "forside", "etusivu", "beranda", "trang chủ", "首页",
               "ホーム", "홈", "الرئيسية", "خانه", "דף הבית", "shop", "store", "my store", "products", "categories", "other", "others",
               "generic", "no brand", "unbranded", "none", "n/a", "na", "unknown", "oem", "various"}


def brand_junk(v):
    """A sentence, an amount or contact details: not a brand."""
    v = str(v or "").strip()
    return not v or len(v) > 80 or len(v.split()) > 8 or bool(_BRAND_JUNK.search(v))


def brand_like(v, title):
    """A brand in the page's own data that may replace a shop-name pick: short, not a menu word, named in the product
    title, and not the product's own name (a product name sits inside the title as several words, or fills most of
    it; a brand leads the title or is one word of it).
    Named in the title is required since the product-v10 gate (26 Nov): on fresh2 + fresh3 (363 pages) the data's brand
    was right 16 times of 16 when the title names it, and 12 of 26 when it does not ("Gift", "Article", "Schlafen")."""
    if brand_junk(v) or len(v) > 40 or len(v.split()) > 4 or v.strip().lower() in _NOT_BRANDS:
        return False
    words = lambda x: re.sub(r"[\W_]+", " ", str(x or "")).lower().split()  # noqa: E731
    b, t = words(v), words(title)
    if not b:
        return False
    at = next((i for i in range(len(t) - len(b) + 1) if t[i:i + len(b)] == b), None)
    if at is None:
        return False
    if len(b) == len(t):
        return False
    return len(b) == 1 or (at == 0 and len(b) / len(t) <= 0.5)


# words for "review" that stand next to a count; the first list needs a word boundary, the second (no spaces between
# words in these scripts) does not
_REV_W = (r"reviews?|review\(s\)|ratings?|recenz\w*|mnenj\w*|opin\w+|rese[ñn]as?|valoraci\w+|avalia\w+|beoordeling\w*|"
          r"bewertung\w*|rezension\w*|kundenmeinung\w*|meinung\w*|avis|commentaires?|comments?|recension\w*|omdöme\w*|"
          r"anmeldelse\w*|arvostelu\w*|értékelés\w*|vélemény\w*|отзыв\w*|відгук\w*|оцен\w+|препорак\w*|đánh giá|nhận xét|"
          r"κριτικ\w*|αξιολογ\w*|yorum\w*|değerlendirme\w*|sharh\w*|atsiliepim\w*|atsauksm\w*|arvustus\w*|hodnocen\w*|"
          r"hodnoten\w*|ocen\w*|ulasan")
_REV_N = r"후기|리뷰|レビュー|口コミ|评价|評價|评论|評論|تقييم\w*|مراجع\w*|نظر\w*|ביקורות|חוות דעת|รีวิว"
_REV = rf"(?:(?<![^\W\d_])(?:{_REV_W})|(?:{_REV_N}))"
_REV_ZERO = re.compile(rf"{_REV}\s*[:：]?\s*[(（\[]?\s*0\s*[)）\]]?(?![\d.,%]|\s*(?:/|out of|von|van|de|di|из|z)\s*\d)"
                       rf"|(?<![\d.,/])0\s*{_REV}", re.I)
_REV_SOME = re.compile(rf"{_REV}\s*[:：]?\s*[(（\[]?\s*[1-9]|(?<![\d.,/])[1-9][\d.,  ]*\s*{_REV}", re.I)
_REV_NONE = re.compile(
    r"no reviews|be the first to (?:review|write a review|rate)|no customer reviews|not yet rated|keine bewertungen|"
    r"noch keine (?:bewertung|rezension)|aucun avis|pas encore d'avis|soyez le premier à (?:donner|laisser|rédiger)|"
    r"sin (?:reseñas|opiniones|valoraciones)|no hay (?:reseñas|opiniones|valoraciones)|sé el primero en (?:opinar|valorar)|"
    r"nessuna recensione|geen (?:beoordelingen|reviews|recensies)|нет отзывов|отзывов (?:пока )?нет|brak opinii|brak recenzji|"
    r"sem avaliações|ainda não há avaliações|nenhuma avaliação|seja o primeiro a avaliar|henüz yorum (?:yok|yapılmamış)|"
    r"žádné (?:recenze|hodnocení)|nincs (?:vélemény|értékelés)|немає відгуків|відгуків (?:поки )?немає", re.I)


def zero_reviews(page):
    """True when the page says the product has no reviews: a printed zero next to a review word, or a plain
    "no reviews yet" line, and no review word with another count anywhere on the page."""
    t = page.text(60000)
    if _REV_SOME.search(t):
        return False
    return bool(_REV_ZERO.search(t) or _REV_NONE.search(t))


_CODE_LABEL_MORE = (r"sku|mpn|ean|gtin|upc|isbn|art(?:ikel)?\.?-?\s?(?:nr|no|nummer)\.?|artikelnummer|bestellnr\.?|item\s?(?:#|no\.?|number)|"
                    r"product\s?code|part\s?(?:no\.?|number)|model(?:\s?(?:no\.?|number|nr))?|ref(?:erence|erencia|erenca|erência)?\.?|"
                    r"réf(?:érence)?\.?|c[oó]digo|codice|kod(?:\s?produktu)?|kód(?:\s?produktu)?|šifra|sifra|cikkszám|tuotekoodi|"
                    r"varenr\.?|varenummer|tootekood|prekės\s?kodas|kodas|κωδικός|артикул|код(?:\s?товара|\s?товару)?|шифра|"
                    r"stok\s?kodu|ürün\s?kodu|mã(?:\s?sản\s?phẩm)?|รหัสสินค้า|商品コード|品番|型番")
_CODE_TAIL = re.compile(rf"(?:^|\s)(?:{_CODE_LABEL_MORE})(?:\s*[:#：]\s*|\s+)(\S[^\n]*)$", re.I)


def code_tail(v):
    """'In stock SKU 15592' -> '15592', 'SKU: Skin Oil' -> 'Skin Oil', 'Šifra: CL.P' -> 'CL.P'. Unchanged without a label."""
    if not isinstance(v, str):
        return v
    m = _CODE_TAIL.search(v.strip())
    tail = m.group(1).strip(" :#.-") if m else ""
    return tail if tail and len(tail.split()) <= 4 else v


def _alnum(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def site_names(page, url):
    from urllib.parse import urlparse
    names = {page.meta.get("og:site_name", "")}
    names |= {p for p in re.split(r"\s[|\-–—:]\s", page.title_tag or "")[1:]}
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    names.add(host.split(".")[0])
    return {_alnum(x) for x in names if len(_alnum(x)) > 3}


def brand_check(page, url, data, source, both=None, locators=None):
    """The shop's own name returned as the brand (a reseller's markup often says so, and Laya then agrees): take a
    "Brand: X" line from the page instead, else keep it but never as a sure value (25 Oct screenshot check).
    READ_FIXES brand (26 Nov): before that, a brand the page's own data names that is not the shop's name wins over a
    shop-name pick, and a pick that is no brand at all (a sentence, an amount, contact details) is dropped."""
    shops = site_names(page, url)

    def shoplike(v):
        nv = _alnum(v)
        return bool(nv) and any(s == nv or (len(nv) > 4 and (nv in s or s in nv)) for s in shops)
    mk = None
    if "brand" in READ_FIXES:
        import html as _html
        sv = (both or {}).get("brand", (None, None))[0]
        sv = sv["value"] if isinstance(sv, dict) and "value" in sv else sv
        sv = _html.unescape(_html.unescape(sv)).strip() if isinstance(sv, str) else None
        if sv and brand_like(sv, data.get("title") or page.title_tag) and not shoplike(sv):
            mk = sv
        if mk and isinstance(data.get("brand"), str) and brand_junk(data["brand"]) and not agree(data["brand"], mk):
            data["brand"], source["brand"] = mk, f"structured:{MARKUP_WINS_CONF:.2f}"
            if locators is not None:
                locators["brand"] = both["brand"][1]
            return
    b = data.get("brand")
    if not b:
        return
    if not shoplike(b):
        return
    if mk:
        data["brand"], source["brand"] = mk, f"structured:{MARKUP_WINS_CONF:.2f}"
        if locators is not None:
            locators["brand"] = both["brand"][1]
        return
    for m in BRAND_LINE.finditer(page.text(30000)):
        v = re.split(r"\s{2,}|\s[|/]\s", m.group(1).strip())[0].strip(" .,;")
        if "brand" in READ_FIXES and brand_junk(v):
            continue
        if v and _alnum(v) and not any(s == _alnum(v) or _alnum(v) in s for s in shops):
            data["brand"], source["brand"] = v, "brand-line:0.85"
            return
    cf = _conf_of(source.get("brand"))
    source["brand"] = f"{str(source.get('brand') or 'laya').split(':')[0]}-shopname:{min(cf if cf is not None else SHOP_BRAND_CONF, SHOP_BRAND_CONF):.2f}"


def page_snippets(page, words, width=160, limit=6):
    t = page.text(30000)
    low = page.text_low()[:30000]
    out = []
    for w in words:
        i = low.find(w)
        while i != -1 and len(out) < limit:
            out.append(t[max(0, i - width // 2): i + width // 2].replace("\n", " "))
            i = low.find(w, i + 1 + width)
    return " … ".join(out)


BOOL_HINTS = {"in_stock": ["in stock", "out of stock", "sold out", "add to cart", "add to basket", "unavailable", "available"],
              "remote": ["remote", "on-site", "onsite", "hybrid", "work from home"]}


# STOCK_EVIDENCE (27 Nov 2026, off by default; a model must be trained with it): the yes/no question on availability
# saw page text around eight English phrases, so on a page in another language it saw nothing. With the switch on, what
# ai/stock_read.py reads off the page comes first in the evidence: the buy button and whether it is disabled, sold-out,
# notify-me, pre-order and in-stock lines of the main product, in the page's own words. The model decides.
STOCK_EVIDENCE = os.environ.get("STOCK_EVIDENCE", "0") in ("1", "2")
# "2": the evidence also stands FIRST in what the model is shown for a yes/no question. Laya cuts the state from the
# right at LAYA_MAX_LEN; with the evidence last (as before) a long URL, title and description could push it out.
EVIDENCE_FIRST = os.environ.get("STOCK_EVIDENCE", "0") == "2"


def bool_state(page, url, names, markup=None):
    """What the model is shown for the yes/no questions (shared with the training-data generator)."""
    state = summary_state(page, url, chars=300)
    ev = bool_evidence(page, names, markup)
    return {"evidence": ev, **state} if EVIDENCE_FIRST else {**state, "evidence": ev}


def stock_signals_text(page):
    import stock_read
    try:
        sig = stock_read.signals(page)
    except Exception:  # an odd page: the question is asked without the signals
        return ""
    q = lambda vals: " / ".join(f'"{str(v)[:40]}"' for v in vals[:2])  # noqa: E731
    parts = []
    if sig.get("h1_oos"):
        parts.append("the heading says sold out")
    for key, name in (("gone", "no longer sold"), ("oos", "sold-out line"), ("zero", "zero in stock"), ("oos_btn", "sold-out button"),
                      ("notify_btn", "notify-me button"), ("notify", "notify-me line"), ("pre", "pre-order line"),
                      ("instock", "in-stock line")):
        if sig.get(key):
            parts.append(f"{name}: {q(sig[key])}")
    live = [t for t, dis in sig.get("buy", []) if not dis]
    dead = [t for t, dis in sig.get("buy", []) if dis]
    if live:
        parts.append(f"buy button: {q(live)}")
    if dead:
        parts.append(f"buy button, disabled: {q(dead)}")
    if sig.get("submit") and not live:
        parts.append("a cart form with a live button")
    return "stock signals: " + ("; ".join(parts) if parts else "none found")


def bool_evidence(page, names, markup=None):
    """The evidence text of the yes/no questions (shared with the training-data generator).
    markup: {field: value} from the page's own data, shown to the model when MARKUP_OPTS is on."""
    ev = page_snippets(page, sum((BOOL_HINTS.get(n, []) for n in names), []))
    if STOCK_EVIDENCE and "in_stock" in names:
        s = stock_signals_text(page)
        if s:
            ev = s + " … " + ev[:500]
    if markup and isinstance(markup.get("in_stock"), bool):
        ev = f"{MARKUP_NOTE} says: {'in stock' if markup['in_stock'] else 'not in stock'} … " + ev
    return ev


# MARKUP_OPTS (27 Nov 2026, off by default; a model must be trained with it): with BOTH_READERS the page's own data and
# the model's reading were two answers and a fixed table said which one wins (PREFER_MARKUP); rules then repaired the
# table's mistakes. With the switch on, the value the page's own data gives is one of the model's options, marked as
# such, and the availability question is told what that data says. The model answers once, with both in view, and its
# answer stands: reconcile() is not asked for those fields.
MARKUP_OPTS = os.environ.get("MARKUP_OPTS", "0") in ("1", "2")
# "2": the page's own value also says whether the visible page prints it. On the screenshot-keyed design pages a product
# code of the page's data that is printed nowhere was never the code the page shows (218 of 218), a price 21 times of 22.
MARKUP_PRINTED = os.environ.get("MARKUP_OPTS", "0") == "2"


def _flatten(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s))
    return re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)).casefold())


def printed(page, field, v):
    """Does the visible page print this value? A price as an amount, a count or rating as that number, anything else by
    its letters and digits. True when it cannot be told."""
    try:
        v = _plain(v)
        if field["kind"] == "price":
            import fix_price
            return bool(fix_price.on_page(page, float(v)))
        if isinstance(v, bool):
            return True
        if isinstance(v, (int, float)):
            s = _num_text(float(v)) if isinstance(v, float) else str(v)
            return re.search(r"(?<![\d.,])" + re.escape(s) + r"(?!\d)", page.text(200000)) is not None
        flat = getattr(page, "_flat_text", None)
        if flat is None:
            flat = page._flat_text = _flatten(page.text(10 ** 7))
        k = _flatten(v)
        return bool(k) and k in flat
    except Exception:
        return True
MARKUP_NOTE = "the page's own data"


def _plain(v):
    return v["value"] if isinstance(v, dict) and "value" in v else v


def with_markup_option(cands, sv, locator=None, page=None, field=None):
    """The options with the page's own value among them: an option that already holds it is marked, else it goes first.
    With MARKUP_OPTS=2 (and the page given) a value that no option holds says whether the page prints it at all.
    LIVE_OPTS datacodes: a code offered from the shop's product data (data_code_options) is not one of the page's own
    options. It never takes the mark, and one that is the page's own value itself gives way to this option: so every
    option a page has without that switch stays exactly as it is, and the switch only adds."""
    s, out, hit = _plain(sv), [], False
    for c in cands:
        if c.get("_data"):
            if re.sub(r"[\W_]+", "", str(c["value"])).casefold() != re.sub(r"[\W_]+", "", str(s)).casefold():
                out.append(c)
            continue
        if not hit and agree(_plain(c["value"]), s):
            c = {**c, "flags": (c.get("flags", "") + f" [also {MARKUP_NOTE}]").strip()}
            hit = True
        out.append(c)
    if not hit:
        first = {"value": sv, "context": "not among the page's short elements", "flags": f"[{MARKUP_NOTE}]", "_markup": True}
        if MARKUP_PRINTED and page is not None and field is not None:
            if printed(page, field, sv):
                first["context"] = "printed on the page"
            else:
                first["flags"], first["context"] = f"[{MARKUP_NOTE}, printed nowhere]", "the page does not show this value"
        if locator:
            first["locator"] = locator
        out = [first] + out
    return out


# LIVE_OPTS (27 Nov 2026, off by default; a model must be trained with it): two readings of the page that until now
# were rules behind the model become options the model may pick.
#   review0  a page that says "no reviews yet" or prints "Reviews (0)" offers 0 as its review count
#   codes    a code printed next to a code label ("Art. nr: 7702", "Kód produktu 733237") is offered as the product code
#   oldprice the old price that stands in the price block of one of the first three price options (struck through,
#            named old / was / RRP, or fitting a printed discount: fix_price.old_in_block) is offered as the old price
#            and says which price it stands beside; a price option that has such an old price beside it says so too
#   datacodes (15 Dec 2026) the product's code in the data a shop embeds for its own scripts (Shopify's variant list,
#            WooCommerce's variations attribute, a tag manager's item) is offered as the product code: the "sku" of the
#            variant the page marks as chosen, of all variants when they share one, or of the one record. Variants with
#            different codes and no sign of which one is chosen give nothing. At most two (fix_codes.data_codes); each
#            says whether the page prints it, and whether the data names the page's product ("[product data]") or no
#            product at all ("[unnamed product data]": then it is the only such data on the page). That data sits in
#            <script> blocks, which Page() drops from its tree, so the Page must carry the HTML it was built from:
#            page.raw_html (parse() sets it, make_train.rows_for too). Without it the option is refused, not silently
#            left out.
LIVE_OPTS = {x.strip() for x in re.split(r"[,+]", os.environ.get("LIVE_OPTS", "")) if x.strip()}   # "review0+codes"


def _amount(v):
    v = _plain(v)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def _old_block(page, a):
    """fix_price.old_in_block(page, a), read once per page and amount (the price question and the old-price question
    both ask about the first price options)."""
    import fix_price
    memo = getattr(page, "_old_block", None)
    if memo is None:
        memo = page._old_block = {}
    if a not in memo:
        memo[a] = fix_price.old_in_block(page, a)
    return memo[a]


def live_options(page, f, cands, fields=()):
    name = f["name"]
    if "oldprice" in LIVE_OPTS and name in ("price", "original_price"):
        try:
            if name == "price":
                out = []
                for i, c in enumerate(cands):
                    a = _amount(c["value"]) if i < 5 else None
                    hit = _old_block(page, a) if a else None
                    out.append({**c, "flags": (c.get("flags", "") + f" [old price {_num_text(float(hit[0]))} beside it]").strip()} if hit else c)
                return out
            pf = next((x for x in fields if x["name"] == "price"), None)
            cands, extra = list(cands), []
            for pc in (field_candidates(page, pf, fields, {})[:3] if pf else []):   # kept on the page: computed once
                a = _amount(pc["value"])
                hit = _old_block(page, a) if a else None
                if not hit:
                    continue
                old, mark = float(hit[0]), f"[beside the price {_num_text(a)}]"
                i = next((j for j, c in enumerate(cands) if _amount(c["value"]) is not None and abs(_amount(c["value"]) - old) <= max(0.011, old * 0.002)), None)
                if i is not None:
                    if mark not in cands[i].get("flags", ""):
                        cands[i] = {**cands[i], "flags": (cands[i].get("flags", "") + " " + mark).strip()}
                elif not any(abs(_amount(e["value"]) - old) <= max(0.011, old * 0.002) for e in extra):
                    cur = pc["value"].get("currency") if isinstance(pc["value"], dict) else None
                    extra.append({"value": {"value": old, "currency": cur} if cur else old, "context": "old price in the price block", "flags": mark})
            return extra[:2] + cands
        except Exception:   # an odd page: the options as they were
            return cands
    if name == "review_count" and "review0" in LIVE_OPTS:
        if not any(isinstance(c["value"], (int, float)) and not isinstance(c["value"], bool) and c["value"] == 0 for c in cands):
            says = zero_reviews(page)
            if not says:
                try:
                    import fix_codes
                    says = fix_codes.zero_evidence(page.text(60000)) == "strong"
                except Exception:
                    says = False
            if says:
                cands = [{"value": 0, "context": "the page says: no reviews"}] + list(cands)
    elif f["kind"] == "code" and "codes" in LIVE_OPTS:
        try:
            import fix_codes
            found = fix_codes.labelled_codes(page.text(120000))
        except Exception:
            found = []
        flat = lambda s: re.sub(r"[\W_]+", "", str(s)).casefold()  # noqa: E731
        have = {flat(c["value"]) for c in cands}
        extra = []
        for d in sorted(found, key=lambda d: bool(d.get("weak"))):
            k = flat(d.get("value"))
            if k and k not in have and len(extra) < 3:
                have.add(k)
                extra.append({"value": d["value"], "context": f"{d.get('label', '')}: {d['value']}"[:70], "flags": "[labelled code]"})
        cands = extra + list(cands)
    if f["kind"] == "code" and "datacodes" in LIVE_OPTS:
        cands = data_code_options(page, f, cands)
    return cands


def _data_context(d):
    """Where the shop's product data holds a code, the part that differs first: 'selected variant, 2 of 5, "sku" in the
    shop's product data' (with ten or more options the model reads only the start of each)."""
    n = d.get("of") or 1
    where = {"selected": f"selected variant, {d.get('at')} of {n}, ", "same": f"all {n} variants, ",
             "product": f"the product, above {n} variants, " if n > 1 else "the product, "}.get(d.get("how"), "")
    return where + '"sku" in the shop\'s product data'


def data_code_options(page, f, cands):
    """LIVE_OPTS datacodes: the options, with up to two codes from the shop's embedded product data among them
    (fix_codes.data_codes), behind the labelled codes and before the page's elements. A code that an option already
    holds is not offered again. Each new option says where the data holds it (its context), and in its flag whether
    that data names the page's product ("[product data]") or no product at all ("[unnamed product data]") and whether
    the page prints the code. Measured on two keyed sets (15 Dec 2026), new options from named data: the right code
    15, another code 2, no code on the page 15; from unnamed data: 4, 3, 5."""
    raw = getattr(page, "raw_html", None)
    if raw is None:
        raise RuntimeError("LIVE_OPTS datacodes: this Page does not carry its HTML. The shop's product data sits in <script> blocks, "
                           "which Page() drops: set page.raw_html = <the html> where the Page is built (engine.parse does).")
    try:
        import fix_codes
        h1 = page.doc.xpath("//h1")
        found = fix_codes.data_codes(raw, page.url, (clean_ws(h1[0].text_content())[:300] if h1 else "", page.title_tag or ""))
    except Exception:   # an odd page: the options as they were
        found = []
    flat = lambda s: re.sub(r"[\W_]+", "", str(s)).casefold()  # noqa: E731
    have = {flat(c["value"]) for c in cands}
    extra = []
    for d in found[:2]:
        k = flat(d.get("value"))
        if k and k not in have:
            have.add(k)
            src = "product data" if d.get("tie") else "unnamed product data"
            extra.append({"value": d["value"], "context": _data_context(d), "_data": True,
                          "flags": f"[{src}]" if printed(page, f, d["value"]) else f"[{src}, printed nowhere]"})
    if not extra:
        return cands
    lead = 0   # the labelled codes that the "codes" branch put first stay first
    while lead < len(cands) and cands[lead].get("flags") == "[labelled code]" and "locator" not in cands[lead]:
        lead += 1
    return list(cands[:lead]) + extra + list(cands[lead:])


def field_candidates(page, f, fields, span_cache):
    """Our finders + span-extractor candidates (one span pass per page, computed on first need); CAND_MODE
    (ai/cand_modes.py) swaps in element- or Markdown-based candidates for the product strategy test."""
    import cand_modes
    if cand_modes.MODE == "markdown":
        return cand_modes.apply(page, f, [])
    live = bool(LIVE_OPTS) and _current_type in (None, "ecommerce_product")
    keep = live and "oldprice" in LIVE_OPTS and f["name"] == "price"   # the old-price question reads the price options too
    if keep and getattr(page, "_price_opts", None) is not None:
        return list(page._price_opts)
    cands = cand_modes.apply(page, f, _finder_candidates(page, f, fields, span_cache))
    if live:
        cands = live_options(page, f, cands, fields)
    if keep:
        page._price_opts = cands
        return list(cands)
    return cands


def _finder_candidates(page, f, fields, span_cache):
    from candidates import dedupe
    cands = dom_candidates(page, f)
    # spans only where they add recall (measured): weak kinds, or no candidate at all
    if f.get("question") and (not cands or f["kind"] in SPAN_KINDS):
        if "_all" not in span_cache:
            from spans import span_candidates
            want = [x for x in fields if x.get("question") and (x["kind"] in SPAN_KINDS or x["name"] == f["name"])]
            span_cache["_all"] = span_candidates(page, want)
        cands = dedupe(cands + span_cache["_all"].get(f["name"], []))[:18]
    if READER_PLUS:   # off by default: the extra options three page-type models were trained with (r2_readers.py)
        import r2_readers
        cands = r2_readers.add_options(page, f, fields, cands, READER_PLUS)
    if DATE_READER:   # off by default: date options for the event, article and job-posting models (ai/date_reader.py)
        import date_reader
        cands = date_reader.add_options(page, f, fields, cands, DATE_READER)
    return cands


SPAN_KINDS = {"org", "address", "phone", "code", "count", "person"}
# READER_PLUS (16 Dec 2026, off by default): the reader additions the vehicle-ad (mileage), job-posting (location,
# salary, company) and hotel (street-line address) models were trained with, each page type exactly as its own model
# saw them (ai/r2_readers.py). "1" turns on the three page types, a list some of them: "job_posting,hotel_or_travel".
# Every other page type, product and real estate included, is untouched also with the switch on.
READER_PLUS = frozenset()
if os.environ.get("READER_PLUS", "").strip() not in ("", "0"):
    import r2_readers
    READER_PLUS = r2_readers.enabled()
# DATE_READER (17 Dec 2026, off by default): extra date options (ISO days read from <time>, date attributes and short
# elements, more month spellings and day ranges than ai/dates.py) for the start date / published / date posted questions
# of the event, article and job-posting models (ai/date_reader.py). "1" = the three page types, or a list of them.
# Every other page type, product and real estate included, is untouched also with the switch on.
DATE_READER = frozenset()
if os.environ.get("DATE_READER", "").strip() not in ("", "0"):
    import date_reader
    DATE_READER = date_reader.enabled()


def parse(raw_html, url, memory=None, question=None, hide_structured=False, verify=False):
    """memory: {"site_type": str, "locators": {field: locator}} for this URL pattern, or None."""
    t0 = time.time()
    page = Page(raw_html, url)
    if "datacodes" in LIVE_OPTS:
        page.raw_html = raw_html or ""   # the shop's product data sits in <script> blocks, which Page() drops (data_code_options)
    memory = memory or {}
    trace = {"laya_calls": 0}

    global _current_type
    _current_type = None  # the type question itself goes to the general model
    site_type, conf = memory.get("site_type") or os.environ.get("FORCE_TYPE"), None  # FORCE_TYPE: a specialist's page type
    if not site_type and ROUTER_MODEL:   # the page-type router (off by default)
        cls, conf = router_page_type(raw_html, url)
        site_type = router_site_type(cls, page, url)
        trace["router"] = cls
        trace["laya_calls"] += 1
    if not site_type:
        site_type, conf = classify(page, url)
        trace["laya_calls"] += 1
    _current_type = site_type  # field questions go to this type's specialist when one is configured
    set_page_type(site_type)   # the option switches (PRICE_CUR_EXT, BRAND_RANK) apply to product pages only
    fields = FIELDS.get(site_type, FIELDS["other"])

    data, source, locators, asks = {}, {}, {}, {}
    both = {}  # field -> (structured value, locator) when BOTH_READERS keeps both readings
    model_decides = set()  # MARKUP_OPTS: fields whose question showed the model the page's own value
    saved = memory.get("locators", {})
    span_cache = {}
    for f in fields:
        n, k = f["name"], f["kind"]
        if k == "items":
            data[n], loc = items(page)
            source[n] = loc
            continue
        if k == "breadcrumbs":
            data[n] = breadcrumbs(page)
            source[n] = "page" if data[n] else None
            continue
        if site_type == "recipe" and k in ("list", "steps", "duration_prep", "duration_cook", "servings", "duration") and not (n in saved):
            v, loc = structured(page, f)
            if v is None:
                if k == "list":
                    v, loc = section_list(page, ING_WORDS), "section:ingredients"
                elif k == "steps":
                    v, loc = section_list(page, STEP_WORDS), "section:steps"
                elif k in ("duration_prep", "duration_cook", "duration"):
                    t = recipe_times(page)
                    key = {"duration_prep": "prep", "duration_cook": "cook", "duration": "total"}[k]
                    mins = t.get(key) or (t.get("prep", 0) + t.get("cook", 0) if key == "total" and t else None)
                    v, loc = ({"minutes": mins, "text": (f"{mins // 60} h " if mins >= 60 else "") + (f"{mins % 60} min" if mins % 60 else "")}.copy() if mins else None), "text:times"
                elif k == "servings":
                    v, loc = recipe_servings(page), "text:servings"
            if v is not None:
                data[n], source[n] = v, ("structured" if not str(loc).startswith(("section", "text")) else "page")
                if not str(loc).startswith(("section", "text")):
                    locators[n] = loc
                continue
        if n in saved:
            v = replay(page, f, saved[n])
            if v is not None:
                data[n], source[n], locators[n] = unwrap(f, v, data), "memory", saved[n]
                continue
        if k == "currency":
            continue  # filled from the price below
        if not hide_structured:
            v, loc = structured(page, f)
            if v is not None and BOTH_READERS and site_type in BOTH_TYPES and n in BOTH_FIELDS:
                both[n] = (v, loc)  # keep it, and let Laya read the visible page too: reconciled below
            elif v is not None:
                data[n], source[n], locators[n] = unwrap(f, v, data), "structured", loc
                continue
        if k == "bool":
            continue
        cands = field_candidates(page, f, fields, span_cache)
        if MARKUP_OPTS and n in both and f.get("question"):
            cands = with_markup_option(cands, both[n][0], both[n][1], page, f)
            model_decides.add(n)
        if cands and f.get("question"):
            # a lone candidate is asked too (Laya can answer "none", as it was trained to): returned unchecked, single
            # candidates were 12% wrong and carried no confidence, the largest group of confident errors on dev
            asks[n] = (f, cands)
        elif len(cands) == 1 and not f.get("optional"):
            data[n], source[n] = unwrap(f, cands[0]["value"], data), "only-candidate"
            if cands[0].get("locator"):
                locators[n] = cands[0]["locator"]
        else:
            data[n] = None

    if asks:
        trace["laya_calls"] += 1
        for n, (c, cf) in pick_many(page, url, asks).items():
            if c and asks[n][0].get("optional") and (cf or 0) < OPTIONAL_MIN and not c.get("_taken"):
                c = None  # optional fields (old price, salary...) stay empty unless Laya is fairly sure
            if c and n in FIELD_MIN and (cf or 0) < FIELD_MIN[n]:
                data[n], source[n] = None, f"laya-unsure:{cf or 0:.2f}"
                continue
            if c:
                tag = "laya-fill" if c.get("_filled") else "laya-take" if c.get("_taken") else "laya"  # laya-fill: a required field Laya was unsure about
                data[n], source[n] = unwrap(asks[n][0], c["value"], data), f"{tag}:{cf:.2f}" if cf is not None else tag
                if cf is not None and cf >= REMEMBER_AT and c.get("locator"):
                    locators[n] = c["locator"]  # only confident picks become site memory
            else:
                data[n], source[n] = None, "laya:none"
        trace["candidates"] = {n: len(c) for n, (_, c) in asks.items()}

    # yes/no fields without structured values
    bools = {f["name"]: f for f in fields if f["kind"] == "bool" and data.get(f["name"]) is None}
    if bools:
        trace["laya_calls"] += 1
        qs = {n: {"type": "noul", "instructions": f["question"]} for n, f in bools.items()}
        shown = {n: both[n][0] for n in bools if n in both} if MARKUP_OPTS else None
        state = bool_state(page, url, list(bools), shown)
        for n, a in ask(state, qs).items():
            p = a.get("noul")
            data[n] = None if p is None else p >= 0.5
            source[n] = f"laya:{p:.2f}" if p is not None else "laya"
            if shown and n in shown and p is not None:
                model_decides.add(n)

    alone = {**data, "_source": dict(source)}  # the model's own picks and how sure it was, for late_fixes
    for n in (model_decides if DATA_STANDS else ()):
        if n not in DATA_STANDS or n not in both or data.get(n) in (None, "", []):
            continue
        s_val = _plain(both[n][0])
        cf = _conf_of(source.get(n))
        if cf is None or agree(data[n], s_val):
            continue
        if isinstance(data[n], bool):
            cf = max(cf, 1 - cf)   # a yes/no answer carries p(yes)
        if cf < DATA_STANDS[n]:
            data[n], source[n] = s_val, f"structured-stands:{cf:.2f}"
            if n == "price" and isinstance(both[n][0], dict) and both[n][0].get("currency"):
                data["_currency"] = both[n][0]["currency"]
    if both:
        open_fields = {n: v for n, v in both.items() if n not in model_decides}
        reconcile({f["name"]: f for f in fields}, open_fields, data, source, locators)
    if site_type == "ecommerce_product" and BRAND_CHECK:
        brand_check(page, url, data, source, both, locators)
    if CODE_CLEAN:
        from cand_modes import clean_code
        for f in fields:
            if f["kind"] == "code" and isinstance(data.get(f["name"]), str):
                data[f["name"]] = clean_code(data[f["name"]])  # "Kod towaru 100062" -> "100062"
                if "sku" in READ_FIXES and site_type == "ecommerce_product":
                    data[f["name"]] = code_tail(data[f["name"]])
    if ("review0" in READ_FIXES and site_type == "ecommerce_product" and data.get("review_count") in (None, "")
            and data.get("rating") in (None, "") and any(f["name"] == "review_count" for f in fields) and zero_reviews(page)):
        data["review_count"], source["review_count"] = 0, "page-zero:0.90"

    for f in fields:
        if f["kind"] == "currency" and data.get(f["name"]) is None:
            data[f["name"]] = data.pop("_currency", None)
            if data[f["name"]] is not None:
                source[f["name"]] = "price"
            if BOTH_READERS and not hide_structured and site_type in BOTH_TYPES:
                sv, sloc = structured(page, f)
                if sv is not None and data[f["name"]] is not None and str(sv).upper() == str(data[f["name"]]).upper():
                    source[f["name"]] = f"agree:{AGREE_CONF:.2f}"
                elif sv is not None:  # the markup's currency was right on every screenshot-checked page
                    data[f["name"]], source[f["name"]], locators[f["name"]] = sv, "structured", sloc
            if data[f["name"]] == "USD" and source.get(f["name"]) in ("price", "inferred:page"):
                alt = dollar_country(url, page)  # a bare "$" on an Argentine or Australian shop is not USD
                if alt:
                    data[f["name"]], source[f["name"]] = alt, "price+tld"
            if (os.environ.get("RE_CUR2") == "1" and site_type == "real_estate_listing"   # 17 Dec 2026, off by default:
                    and data[f["name"]] in ("USD", "INR") and source.get(f["name"]) in ("price", "inferred:page")):
                import re_price2   # ai/re_price2.py: "CI $1,500,000" / "CA$..." for the picked amount, else a bare "$" / "Rs"
                alt = (re_price2.prefixed_currency(page.text(400000), data.get("price")) if data[f["name"]] == "USD" else None)
                alt = alt if alt and alt != "USD" else re_price2.local_currency(page, url, data[f["name"]])   # on a page placed in a country with its own one
                if alt:
                    data[f["name"]], source[f["name"]] = alt, "price+country"
            if not hide_structured and data[f["name"]] is None:
                v, loc = structured(page, f)
                data[f["name"]] = v
                if v is not None:
                    source[f["name"]], locators[f["name"]] = "structured", loc
            if data[f["name"]] is None and f.get("required") and data.get("price") is not None:
                v, how = infer_currency(page, url)
                if v:
                    data[f["name"]], source[f["name"]] = v, f"inferred:{how}"
    data.pop("_currency", None)
    # an old/list price only makes sense above the current price
    op, pr = data.get("original_price"), data.get("price")
    if op is not None and (not isinstance(op, (int, float)) or not isinstance(pr, (int, float)) or op <= pr):
        data["original_price"] = None
        source["original_price"] = "dropped: not above price"
    elif op is not None and op > 10 * pr:  # a product id (800334204) or another product's price, not this one's old price
        data["original_price"] = None
        source["original_price"] = "dropped: over 10x the price"
        locators.pop("original_price", None)
    if site_type == "ecommerce_product" and any(n in READ_FIXES for n in _RF_LATE + ("currency", "tidy")):
        late_fixes(page, url, data, source, alone, both)

    confidence = None
    if verify:
        tv = time.time()
        confidence, rejected = verify_values(page, url, site_type, fields, data, source, locators)
        trace["laya_calls"] += 1 + (1 if data.get("items") else 0)
        trace["verify"] = {"ms": int((time.time() - tv) * 1000), "rejected": rejected}

    answer = None
    if question and question.get("text"):
        trace["laya_calls"] += 1
        answer = answer_question(page, url, question, data)

    trace["ms"] = int((time.time() - t0) * 1000)
    return {"site_type": site_type, "site_confidence": conf, "data": data, "source": source,
            "locators": locators, "answer": answer, "confidence": confidence, "trace": trace}


SKIP_VERIFY = ("description", "image", "items", "breadcrumbs", "ingredients", "instructions", "currency")


def _fmt(v):
    if isinstance(v, dict):
        v = v.get("text") or v.get("value") or json.dumps(v, ensure_ascii=False)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def _evidence(page, v, width=150):
    """Text around the first place the value appears on the page."""
    low = page.text_low()
    s = _fmt(v).lower()
    forms = [s]
    if isinstance(v, (int, float)):
        forms += [f"{v:,.2f}", f"{v:.2f}", f"{v:,}", f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")]
    for f in forms:
        i = low.find(f.lower())
        if i >= 0:
            t = page.text(10 ** 7)
            return t[max(0, i - width // 2): i + len(f) + width // 2].replace("\n", " ")
    return ""


def verify_values(page, url, site_type, fields, data, source, locators):
    """Context check: Laya confirms each value against the text around it. One batched call."""
    by_name = {f["name"]: f for f in fields}
    qs, evidence = {}, {}
    for n, v in data.items():
        if v is None or n in SKIP_VERIFY or isinstance(v, (list, bool)) or n.startswith("_"):
            continue
        f = by_name.get(n, {})
        what = (f.get("question") or f"the {n.replace('_', ' ')}").rstrip("?")
        what = what[0].lower() + what[1:] if what else n
        evidence[n] = _evidence(page, v) or "(value not found in visible text)"
        qs[n] = {"type": "noul", "instructions": f"For this {site_type.replace('_', ' ')} page: is '{_fmt(v)[:80]}' the answer to: {what}? Evidence: {evidence[n][:160]}"}
    conf, rejected = {}, []
    if qs:
        state = {"url": url, "title": page.title_tag[:150], "page_type": site_type}
        for n, a in ask(state, qs, max_len=1024).items():
            p = a.get("noul")
            if p is None:
                continue
            conf[n] = round(p, 3)
            if p < VERIFY_MIN and source.get(n) not in ("structured", "memory"):
                rejected.append(n)
                data[n] = None
                source[n] = f"rejected by context ({p:.2f})"
                locators.pop(n, None)
    # listing items: drop records that are not real entries of the main list
    its = data.get("items")
    if its:
        keep = []
        for start in range(0, len(its), 25):
            chunk = its[start:start + 25]
            q = {f"i{j}": {"type": "noul", "instructions": f"Is '{(it.get('name') or it.get('url') or '')[:90]}' one of the listed {site_type.replace('_', ' ').replace('listing', 'items').replace('search', 'results')} on this page (not a menu link, ad, filter or footer link)?"}
                 for j, it in enumerate(chunk)}
            ans = ask({"url": url, "title": page.title_tag[:150]}, q, max_len=1024)
            for j, it in enumerate(chunk):
                p = ans.get(f"i{j}", {}).get("noul")
                if p is None or p >= VERIFY_MIN:
                    keep.append(it)
        if len(keep) < len(its):
            rejected.append(f"items:{len(its) - len(keep)}")
        data["items"] = keep
    return conf, rejected


def unwrap(field, v, data):
    """Prices come back as {value, currency}: keep the number, stash the currency for the currency field."""
    if isinstance(v, dict) and "currency" in v and "value" in v:
        if field["name"] in ("price", "salary"):
            data.setdefault("_currency", v["currency"])
        return v["value"]
    return v


def answer_question(page, url, q, data=None):
    """q: {"text": str, "type": "noul"|"choice"|"score", "options": [str]}"""
    typ = q.get("type") or "noul"
    spec = {"type": typ, "instructions": q["text"]}
    if typ in ("choice", "score"):
        opts = [o for o in (q.get("options") or []) if o]
        if len(opts) < 2:
            return {"error": "choice and score questions need at least two options"}
        spec["criteria"] = {o: o for o in opts} if typ == "choice" else opts
    state = summary_state(page, url, chars=5000)
    if data:
        compact = {k: v for k, v in data.items() if v not in (None, [], "") and k not in ("description", "image", "items", "instructions", "ingredients")}
        state["extracted"] = json.dumps(compact, ensure_ascii=False, default=str)[:1500]
        if isinstance(data.get("price"), (int, float)) and isinstance(data.get("original_price"), (int, float)):
            state["price_note"] = f"current price {data['price']}, previous price {data['original_price']}"
    a = ask(state, {"q": spec}, model="multilingual", max_len=2048).get("q", {})
    if typ == "noul":
        p = a.get("noul")
        verdict = None if p is None else "yes" if p >= 0.65 else "no" if p <= 0.35 else "not sure"
        return {"type": typ, "answer": verdict, "probability": p}
    if typ == "choice":
        return {"type": typ, "answer": a.get("choice"), "confidence": a.get("confidence"), "probabilities": a.get("probabilities")}
    return {"type": typ, "answer": a.get("score"), "scale": opts}
