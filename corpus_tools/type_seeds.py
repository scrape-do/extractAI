"""Seed pages for eight more page types, gathered the way product_seeds.py gathers product pages.

Page types: article, job_posting, vehicle_ad, hotel, business_place, review_page, event, discussion.

Output folder (OUT, env TYPE_SEEDS_OUT, default <run>/type_seeds_2026-12-15, where <run> is SCRAPE_AI_RUN from the
environment or the repo's .env, else <repo>/data/run):
  pages.jsonl    one row per kept page: type, url, host, tld, lang, level, markup, fields the markup provides, html
  checks.jsonl   one row per verdict (kept or not, with the reason and the fetch tries)
  ledger.jsonl   every Scrape.do call (written by product_seeds.sdo itself): url, level, purpose, status, cost
  html/<type>/   gzipped HTML of the kept pages (capped: TYPE_SEEDS_HTML_CAP bytes in total, an equal share per type)
  report.md, report.json   written by `report`
  work/          cands_<type>.jsonl (candidates), harvest_log.jsonl, harvest_stats.jsonl, run_log.jsonl, STOP

Subcommands (from the repo root: .venv\\Scripts\\python.exe -I corpus_tools/type_seeds.py <cmd>):
  harvest   candidate URLs per type from Web Data Commons (Oct 2024 extraction), streamed and never stored: the
            class-specific files where a class has them (JobPosting, Hotel, LocalBusiness, Restaurant, Organization,
            Event, QAPage) and the mixed JSON-LD dump for every type. Detail pages only (1-2 entities of the type and
            the type's minimum properties among the page's quads), at most --per-host URLs per registrable domain,
            spread over domains, top-level domains and source types. A second call adds to the candidate files.
  run       fetch each candidate through product_seeds.sdo (same ladder: plain, render for a thin shell, super for a
            block answer, super+render last; same concurrency gate) and keep the page only if check_type passes.
            Resumable: a URL with a verdict in checks.jsonl is never fetched again. Stops a type at --keep kept pages
            or --max-fetch verdicts. A STOP file in work/ ends the run after the calls in flight.
  status    one line per type
  report    per type: candidates, fetched, kept, hosts, pass rate, rejection reasons, fetch levels, markup fields,
            API calls and credits from the ledger; throughput and what a large harvest would need
  refilter  the current rules over the saved HTML of every kept page, no fetch (after a rule change)
  check     verdict for one URL (fetched through the same ladder); prints flags and field names only
  selftest  the type checks against small built-in pages

The check for one page (check_type): status 200 with HTML on the same registrable domain; not a home page, search
page, parked, error, login, age-gate or bot-check page; and the HTML itself declares one main entity of the type
(JSON-LD or microdata) with the type's minimum properties. Three or more distinct entities of the type make a list
page. A page behind a bot check is rejected once the ladder is used up: nothing here works around one.

The Scrape.do call, its token handling, the gate and the ledger are product_seeds' own (imported, not copied). The
token never appears here; errors are logged by type only. Page rows carry URLs and field names, never page text.
"""
import argparse
import collections
import concurrent.futures as cf
import contextlib
import gzip
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "autoparser"))
from core.secrets_env import secret  # noqa: E402  environment first, then the repo's .env
RUN = secret("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run")   # the run folder
OUT = os.environ.get("TYPE_SEEDS_OUT") or os.path.join(RUN, "type_seeds_2026-12-15")
os.environ["SEEDS_OUT"] = OUT          # product_seeds reads it at import: its ledger lands in this folder, not its own
sys.path.insert(0, HERE)
import harvest_wdc as hw  # noqa: E402
import product_seeds as ps  # noqa: E402
from lxml import etree, html as lhtml  # noqa: E402

WORK = os.path.join(OUT, "work")
HTML_DIR = os.path.join(OUT, "html")
CHECKS = os.path.join(OUT, "checks.jsonl")
PAGES = os.path.join(OUT, "pages.jsonl")
LEDGER = ps.LEDGER
STOP_FILE = os.path.join(WORK, "STOP")
HARVEST_LOG = os.path.join(WORK, "harvest_log.jsonl")
RUN_LOG = os.path.join(WORK, "run_log.jsonl")
HTML_CAP = float(os.environ.get("TYPE_SEEDS_HTML_CAP", 200e6))     # bytes of gzipped pages kept, all types together
OUT_CAP = float(os.environ.get("TYPE_SEEDS_OUT_CAP", 240e6))       # the whole folder
MIN_FREE_D = float(os.environ.get("TYPE_SEEDS_MIN_FREE", 3.3e9))   # stop everything under this much free on the drive
MAX_PAGE_GZ = 1.5e6
RULES = "2026-12-15c"      # bump when check_type changes; refilter re-runs the kept pages under the new rules
BATCH = 40                                                         # candidates between two free-space checks
TYPES = ["article", "job_posting", "vehicle_ad", "hotel", "business_place", "review_page", "event", "discussion"]

# ------------------------------------------------------------------------------------------------ schema.org types

ARTICLE_T = set("article newsarticle blogposting techarticle report scholarlyarticle analysisnewsarticle "
                "opinionnewsarticle reportagenewsarticle backgroundnewsarticle reviewnewsarticle "
                "askpublicnewsarticle advertisercontentarticle satiricalarticle liveblogposting".split())
POST_T = {"discussionforumposting", "socialmediaposting"}
JOB_T = {"jobposting"}
VEHICLE_T = {"car", "vehicle", "motorcycle", "busorcoach", "motorizedbicycle"}
VEHICLE_PROPS = {"mileagefromodometer", "vehicleidentificationnumber", "vehicletransmission", "vehicleengine",
                 "vehiclemodeldate", "datevehiclefirstregistered", "vehicleconfiguration", "drivewheelconfiguration",
                 "numberofpreviousowners", "vehicleinteriorcolor", "vehicleseatingcapacity"}
HOTEL_T = set("hotel lodgingbusiness hostel motel resort bedandbreakfast campground vacationrental skiresort".split())
EVENT_T = set("event musicevent theaterevent sportsevent businessevent childrensevent comedyevent danceevent "
              "educationevent exhibitionevent festival foodevent hackathon literaryevent saleevent screeningevent "
              "socialevent visualartsevent eventseries".split())
REVIEW_T = {"review", "userreview", "criticreview", "employerreview", "recommendation"}
ORG_T = set("organization corporation ngo educationalorganization school collegeoruniversity highschool "
            "elementaryschool middleschool preschool governmentorganization medicalorganization sportsorganization "
            "workersunion cooperative".split())
LOCALBIZ_T = set(
    "localbusiness animalshelter archiveorganization automotivebusiness autobodyshop autodealer autopartsstore "
    "autorental autorepair autowash gasstation motorcycledealer motorcyclerepair childcare dentist "
    "drycleaningorlaundry emergencyservice firestation hospital policestation employmentagency entertainmentbusiness "
    "adultentertainment amusementpark artgallery casino comedyclub movietheater nightclub financialservice "
    "accountingservice automatedteller bankorcreditunion insuranceagency foodestablishment bakery barorpub brewery "
    "cafeorcoffeeshop distillery fastfoodrestaurant icecreamshop restaurant winery governmentoffice postoffice "
    "healthandbeautybusiness beautysalon dayspa hairsalon healthclub nailsalon tattooparlor "
    "homeandconstructionbusiness electrician generalcontractor hvacbusiness housepainter locksmith movingcompany "
    "plumber roofingcontractor internetcafe legalservice attorney notary library medicalbusiness communityhealth "
    "dermatology dietnutrition emergency geriatric gynecologic medicalclinic covidtestingfacility midwifery nursing "
    "obstetric oncologic optician optometric otolaryngologic pediatric pharmacy physician physiciansoffice "
    "individualphysician physiotherapy plasticsurgery podiatric primarycare psychiatric publichealth "
    "professionalservice radiostation realestateagent recyclingcenter selfstorage shoppingcenter "
    "sportsactivitylocation bowlingalley exercisegym golfcourse publicswimmingpool sportsclub stadiumorarena "
    "tenniscomplex store bikestore bookstore clothingstore computerstore conveniencestore departmentstore "
    "electronicsstore florist furniturestore gardenstore grocerystore hardwarestore hobbyshop homegoodsstore "
    "jewelrystore liquorstore mensclothingstore mobilephonestore movierentalstore musicstore officeequipmentstore "
    "outletstore pawnshop petstore shoestore sportinggoodsstore tireshop toystore wholesalestore televisionstation "
    "touristinformationcenter travelagency veterinarycare diagnosticlab".split())
PAGE_T = set("webpage profilepage aboutpage contactpage itempage collectionpage medicalwebpage realestatelisting "
             "checkoutpage searchresultspage faqpage qapage".split())
FURNITURE_T = PAGE_T | set("website breadcrumblist listitem itemlist imageobject searchaction person rating "
                           "aggregaterating postaladdress geocoordinates offer aggregateoffer brand contactpoint "
                           "openinghoursspecification sitenavigationelement wpheader wpfooter wpsidebar videoobject "
                           "readaction entrypoint propertyvalue quantitativevalue comment answer question".split())
OTHER_MAIN_T = (ps.PRODUCT_T | ARTICLE_T | POST_T | JOB_T | VEHICLE_T | EVENT_T | HOTEL_T
                | set("recipe course book movie softwareapplication apartment house singlefamilyresidence "
                      "accommodation tvseries musicalbum podcastepisode".split()))
LIST_KEYS = {"itemlistelement", "blogpost", "blogposts", "haspart", "collection"}
OWNER_ROLES = set("publisher author creator provider seller brand manufacturer hiringorganization organizer performer "
                  "location sponsor funder parentorganization affiliation worksfor memberof copyrightholder "
                  "sourceorganization offeredby issuedby contributor editor producer productioncompany".split())

# property lists reported per kept page: label=path|alternative path (dotted paths follow nested nodes and @id links)
FIELDS = {
    "article": "headline=headline|name datePublished dateModified author=author.name|author|creator publisher "
               "image=image|thumbnailUrl description articleBody=articleBody|text articleSection keywords wordCount "
               "inLanguage mainEntityOfPage isAccessibleForFree commentCount",
    "job_posting": "title=title|name description datePosted validThrough "
                   "hiringOrganization=hiringOrganization.name|hiringOrganization jobLocation "
                   "jobLocation.address=jobLocation.address employmentType baseSalary=baseSalary|estimatedSalary "
                   "jobLocationType applicantLocationRequirements identifier directApply industry "
                   "occupationalCategory experienceRequirements educationRequirements qualifications "
                   "responsibilities skills workHours jobBenefits url",
    "vehicle_ad": "name brand=brand|manufacturer model "
                  "price=offers.price|offers.lowPrice|price|offers.priceSpecification.price "
                  "priceCurrency=offers.priceCurrency|priceCurrency mileageFromOdometer vehicleIdentificationNumber "
                  "modelDate=vehicleModelDate|modelDate|productionDate|dateVehicleFirstRegistered "
                  "fuelType=fuelType|vehicleEngine.fuelType vehicleTransmission bodyType color vehicleEngine "
                  "driveWheelConfiguration numberOfDoors seatingCapacity=vehicleSeatingCapacity|seatingCapacity "
                  "itemCondition=itemCondition|offers.itemCondition availability=offers.availability "
                  "seller=offers.seller|seller image description sku url",
    "hotel": "name address address.streetAddress address.addressLocality address.postalCode address.addressCountry "
             "telephone geo aggregateRating starRating priceRange image=image|photo description amenityFeature "
             "checkinTime checkoutTime review url email numberOfRooms petsAllowed makesOffer=makesOffer|containsPlace "
             "sameAs hasMap",
    "business_place": "name address address.streetAddress address.addressLocality address.postalCode "
                      "address.addressCountry telephone=telephone|contactPoint.telephone geo "
                      "openingHours=openingHoursSpecification|openingHours aggregateRating review priceRange "
                      "image=image|photo logo url sameAs email description servesCuisine areaServed hasMap "
                      "paymentAccepted menu=menu|hasMenu",
    "event": "name startDate endDate location location.name location.address location.geo offers offers.price "
             "offers.url offers.availability organizer performer image description eventStatus eventAttendanceMode "
             "doorTime isAccessibleForFree url duration inLanguage",
    "discussion": "headline=headline|name text=text|articleBody author=author.name|author "
                  "datePublished=datePublished|dateCreated dateModified url comment "
                  "commentCount=commentCount|answerCount interactionStatistic acceptedAnswer suggestedAnswer "
                  "upvoteCount image isPartOf mainEntityOfPage",
    "review_page": "item.name=name item.aggregateRating=aggregateRating "
                   "item.ratingValue=aggregateRating.ratingValue "
                   "item.reviewCount=aggregateRating.reviewCount|aggregateRating.ratingCount "
                   "item.bestRating=aggregateRating.bestRating item.image=image item.description=description "
                   "item.address=address item.offers=offers",
}
FIELDS = {t: [(s.split("=")[0], s.split("=")[-1].split("|")) for s in v.split()] for t, v in FIELDS.items()}
REVIEW_FIELDS = [("review.author", ["author.name", "author"]), ("review.datePublished", ["datePublished", "dateCreated"]),
                 ("review.reviewRating", ["reviewRating.ratingValue", "reviewRating"]),
                 ("review.reviewBody", ["reviewBody", "description", "text"]), ("review.name", ["name", "headline"])]

TITLE_SPLIT = re.compile(r"\s+[|\-–—·•:»/]\s+|\s*\|\s*")
STRICT_404 = re.compile(r"\b404\b|page not found|nicht gefunden|introuvable|no encontrada|non trovata|bulunamad|"
                        r"не найден", re.I)
ARTICLE_LIST_PATH = re.compile(r"/(?:tag|tags|category|categories|author|authors|archive|archives|page/\d+)(?:/|$)", re.I)
CONTACT_PATH = re.compile(
    r"/(?:contact|contacts|contact-us|kontakt|contacto|contato|contatti|iletisim|about|about-us|uber-uns|ueber-uns|"
    r"a-propos|chi-siamo|quienes-somos|hakkimizda|impressum|locations?|standorte?|filialen?|store-locator|branches?|"
    r"sucursal(?:es)?|find-us|anfahrt|directions|opening-hours|oeffnungszeiten)(?:[/._-]|$)", re.I)
REVIEW_URL = re.compile(r"review|rating|bewertung|rezension|erfahrung|avis|opinion|opinie|recensi|rese[nñ]a|valoraci|"
                        r"yorum|otzyv|testimonial", re.I)
REVIEW_CLASS = re.compile(r"review|testimonial|bewertung|rezension|\bavis\b|opinion|opinie|recensi|rese[nñ]a|"
                          r"valoraci|yorum|otzyv|отзыв|리뷰|レビュー|口コミ|评价|評價", re.I)
SPAM_URL = re.compile(r"porn|xxx|\bsex|casino|poker|\bslots?\b|judi|togel|escort|viagra|cialis|betting|sportsbook", re.I)
FILE_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|pdf|svg|mp4|mp3|xml|json|css|js|zip|docx?|xlsx?)$", re.I)
HOME_PATH = re.compile(r"/(?:[a-z]{2}(?:[-_][a-z]{2})?|index\.\w+|home|default\.\w+)?/?", re.I)


def norm(s):
    return re.sub(r"[\W_]+", " ", (s or "").lower(), flags=re.U).strip()


def text(v):
    return ps._str(v)


def filled(v):
    if v is None or isinstance(v, bool) and v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return any(filled(x) for x in v)
    if isinstance(v, dict):
        return any(k == "@id" or not str(k).startswith("@") for k in v)
    return True


def lowget(node, key):
    if not isinstance(node, dict):
        return None
    if key in node:
        return node[key]
    kl = key.lower()
    for k, v in node.items():
        if isinstance(k, str) and k.lower() == kl:
            return v
    return None


def aslist(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


# ------------------------------------------------------------------------------------------------ page markup

def md_items(doc):
    """Top-level microdata items as JSON-LD-like dicts (a nested item sits under its itemprop)."""
    urlish = {"url", "sameas", "image", "mainentityofpage", "hasmap", "menu", "logo", "photo", "thumbnailurl"}

    def value(el, name):
        tag = el.tag if isinstance(el.tag, str) else ""
        txt = re.sub(r"\s+", " ", el.text_content() or "").strip()[:2000]
        if el.get("content"):
            return el.get("content").strip()
        if tag in ("a", "link", "area"):
            return (el.get("href") or "").strip() if (name.lower() in urlish or not txt) else txt
        if tag in ("img", "audio", "video", "source", "iframe", "embed"):
            return (el.get("src") or el.get("alt") or "").strip()
        if tag == "time":
            return (el.get("datetime") or txt).strip()
        if tag in ("data", "meter"):
            return (el.get("value") or txt).strip()
        return txt

    def props(el, node, depth):
        for ch in el:
            if not isinstance(ch.tag, str):
                continue
            ip, scope = ch.get("itemprop"), ch.get("itemscope") is not None
            if ip:
                for name in ip.split():
                    val = item(ch, depth + 1) if scope else value(ch, name)
                    if name in node:
                        if not isinstance(node[name], list):
                            node[name] = [node[name]]
                        node[name].append(val)
                    else:
                        node[name] = val
            if not scope and depth < 60:
                props(ch, node, depth + 1)

    def item(el, depth):
        t = [x.rstrip("/").rsplit("/", 1)[-1] for x in (el.get("itemtype") or "").split()]
        node = {"@type": t} if t else {}
        if depth < 60:
            props(el, node, depth + 1)
        return node

    return [item(e, 0) for e in doc.xpath("//*[@itemscope and @itemtype and not(@itemprop)]")[:400]]


class Markup:
    """Every typed node of a page's JSON-LD and microdata with how it is reached: ctx 'main' (top level, @graph, the
    mainEntity of a page node, the item of a top-level review), 'list' (under itemListElement and its kin) or
    'nested' (under any other property; role = that property). refs = how @id links point at a node."""

    def __init__(self, ld_roots, md_roots):
        self.ids, self.refs, self.ents = {}, collections.defaultdict(set), []
        self.n_ld, self.n_md = len(ld_roots), len(md_roots)
        self._index(ld_roots, 0)
        for r in ld_roots:
            self._walk(r, "main", None, None, "jsonld", 0)
        for r in md_roots:
            self._walk(r, "main", None, None, "microdata", 0)

    def _index(self, n, d):
        if d > 30:
            return
        if isinstance(n, list):
            for x in n:
                self._index(x, d + 1)
        elif isinstance(n, dict):
            i = n.get("@id")
            if isinstance(i, str) and set(n) - {"@id", "@type", "@context"}:
                self.ids.setdefault(i, n)
            for v in n.values():
                if isinstance(v, (dict, list)):
                    self._index(v, d + 1)

    @staticmethod
    def _is_ref(n):
        return isinstance(n, dict) and isinstance(n.get("@id"), str) and not (set(n) - {"@id", "@type"})

    def _walk(self, n, ctx, role, parent, src, d):
        if d > 30:
            return
        if isinstance(n, list):
            for x in n:
                self._walk(x, ctx, role, parent, src, d + 1)
            return
        if not isinstance(n, dict):
            return
        if self._is_ref(n) and n["@id"] in self.ids and self.ids[n["@id"]] is not n:
            if role:    # "about" names the page's subject only when a page node says it; on an article it is a topic
                self.refs[n["@id"]].add("topic" if role == "about" and not (parent and parent["ts"] & PAGE_T) else role)
            return
        ts = ps._types(n)
        ent = None
        if ts:
            ent = {"n": n, "ts": ts, "ctx": ctx, "role": role, "parent": parent, "src": src}
            self.ents.append(ent)
        up = ent or parent
        for k, v in n.items():
            if not isinstance(k, str) or not isinstance(v, (dict, list)):
                continue
            kl = k.lower()
            if kl == "@graph":
                self._walk(v, ctx, role, parent, src, d + 1)
            elif kl in LIST_KEYS or (kl == "item" and ctx == "list"):
                self._walk(v, "list", kl, up, src, d + 1)
            elif ctx == "main" and (kl == "mainentity" or (kl == "about" and ts & PAGE_T)
                                    or (kl == "itemreviewed" and ts & REVIEW_T)):
                self._walk(v, "main", kl, up, src, d + 1)
            elif kl.startswith("@"):
                continue
            else:
                self._walk(v, "nested" if ctx == "main" else ctx, kl if ctx == "main" else role, up, src, d + 1)

    def res(self, v):
        if isinstance(v, list):
            return [self.res(x) for x in v]
        if self._is_ref(v):
            return self.ids.get(v["@id"], v)
        return v

    def get(self, node, path):
        cur = node
        for part in path.split("."):
            cur = self.res(cur)
            if isinstance(cur, list):
                cur = self.res(cur[0]) if cur else None
            if not isinstance(cur, dict):
                return None
            cur = lowget(cur, part)
        return self.res(cur)

    def of(self, tset, ctx="main"):
        return [e for e in self.ents if e["ts"] & tset and e["ctx"] == ctx]

    def roles(self, e):
        i = e["n"].get("@id")
        r = set(self.refs.get(i, ())) if isinstance(i, str) else set()
        if e["role"]:
            r.add(e["role"])
        return r


def distinct(mk, ents, keys):
    d = collections.OrderedDict()
    for e in ents:
        k = ""
        for key in keys:
            k = norm(text(mk.get(e["n"], key)))
            if k:
                break
        k = k or str(e["n"].get("@id") or e["n"].get("url") or f"#{len(d)}")
        d.setdefault(k, []).append(e)
    return d


def about(name, pg):
    """How a name matches the page's own heading: 'h1', 'title' (its leading part), 'h1-part' (weak) or ''."""
    n = norm(name)
    if len(n) < 3:
        return ""
    weak = ""
    for h in pg["h1s"][:2]:
        hn = norm(h)
        if not hn:
            continue
        if hn == n or (n in hn and len(n) >= 0.5 * len(hn)) or (hn in n and len(hn) >= 0.5 * len(n)):
            return "h1"
        if n in hn and len(n) >= 8 and " " in n:
            weak = "h1-part"
    lead = norm(TITLE_SPLIT.split(pg["title"] or "", 1)[0])
    if lead and (lead == n or (n in lead and len(n) >= 0.5 * len(lead)) or (lead in n and len(lead) >= 0.5 * len(n))):
        return "title"
    return weak


def best(mk, d, pg, keys):
    """The group of same-named entities the page's heading names, else the first one."""
    for k, grp in d.items():
        if about(k, pg):
            return grp
    return next(iter(d.values()))


def fields_of(mk, grp, specs):
    out = []
    for label, alts in specs:
        if any(filled(mk.get(e["n"] if isinstance(e, dict) and "n" in e else e, a)) for e in grp for a in alts):
            out.append(label)
    return out


def address_ok(mk, node, key="address"):
    a = mk.get(node, key)
    if isinstance(a, list):
        a = mk.res(a[0]) if a else None
    if isinstance(a, str):
        return len(a.strip()) >= 5
    if isinstance(a, dict):
        return any(filled(lowget(a, k)) for k in ("streetAddress", "addressLocality", "postalCode", "addressRegion",
                                                   "addressCountry", "name"))
    return False


def res_fail(reason, **kw):
    return {"ok": False, "reason": reason, **kw}


def res_ok(mk, grp, typ, **kw):
    ts = set().union(*(e["ts"] for e in grp))
    n = grp[0]["n"]
    name = text(mk.get(n, "name")) or text(mk.get(n, "headline")) or text(mk.get(n, "title"))
    return {"ok": True, "reason": "", "fields": fields_of(mk, grp, FIELDS[typ]), "main_type": sorted(ts),
            "markup": sorted({e["src"] for e in grp}), "_name": name, **kw}


def chk_article(mk, pg):
    main, listed = mk.of(ARTICLE_T), mk.of(ARTICLE_T, "list")
    if not main:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, main, ("headline", "name"))
    grp = best(mk, d, pg, ("headline", "name"))
    head = text(mk.get(grp[0]["n"], "headline")) or text(mk.get(grp[0]["n"], "name"))
    if len(d) >= 3 or (len(listed) >= 3 and not about(head, pg)):
        return res_fail("listing", n_main=len(d))
    if not head:
        return res_fail("no-headline", n_main=len(d))
    n = grp[0]["n"]
    if not (filled(mk.get(n, "datePublished")) or filled(mk.get(n, "author.name")) or isinstance(mk.get(n, "author"), str)
            and filled(mk.get(n, "author"))):
        return res_fail("no-date-or-author", n_main=len(d))
    if ARTICLE_LIST_PATH.search(pg["path"]) or ps.LISTING_QUERY.search("?" + pg["query"]):
        return res_fail("listing-url", n_main=len(d))
    return res_ok(mk, grp, "article", n_main=len(d))


def chk_job(mk, pg):
    main, listed = mk.of(JOB_T), mk.of(JOB_T, "list")
    if not main:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, main, ("title", "name"))
    if len(d) >= 3:
        return res_fail("listing", n_main=len(d))
    grp = best(mk, d, pg, ("title", "name"))
    n = grp[0]["n"]
    if not (text(mk.get(n, "title")) or text(mk.get(n, "name"))):
        return res_fail("no-title", n_main=len(d))
    if not (filled(mk.get(n, "hiringOrganization")) or filled(mk.get(n, "datePosted"))):
        return res_fail("no-org-or-date", n_main=len(d))
    return res_ok(mk, grp, "job_posting", n_main=len(d))


def is_vehicle(e):
    if e["ts"] & VEHICLE_T:
        return True
    return bool(e["ts"] & ps.PRODUCT_T) and any(isinstance(k, str) and k.lower() in VEHICLE_PROPS for k in e["n"])


def chk_vehicle(mk, pg):
    main = [e for e in mk.ents if e["ctx"] == "main" and is_vehicle(e)]
    listed = [e for e in mk.ents if e["ctx"] == "list" and is_vehicle(e)]
    if not main:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, main, ("name", "vehicleIdentificationNumber", "url"))
    if len(d) >= 3:
        return res_fail("listing", n_main=len(d))
    grp = best(mk, d, pg, ("name",))
    n = dict(grp[0]["n"])
    n["offers"] = mk.res(lowget(n, "offers"))
    if not text(mk.get(n, "name")):
        return res_fail("no-name", n_main=len(d))
    if not (ps.offer_of(n)[0] or filled(n["offers"]) or filled(mk.get(n, "price"))):
        return res_fail("no-price-or-offer", n_main=len(d))
    return res_ok(mk, grp, "vehicle_ad", n_main=len(d), priced=bool(ps.offer_of(n)[0] or ps.num(mk.get(n, "price"))))


def chk_hotel(mk, pg):
    main, listed = mk.of(HOTEL_T), mk.of(HOTEL_T, "list")
    main = [e for e in main if not (mk.roles(e) & OWNER_ROLES)] or main
    if not main:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, main, ("name",))
    if len(d) >= 3:
        return res_fail("listing", n_main=len(d))
    grp = best(mk, d, pg, ("name",))
    n = grp[0]["n"]
    name = text(mk.get(n, "name"))
    if not name:
        return res_fail("no-name", n_main=len(d))
    if not any(address_ok(mk, e["n"]) for e in grp):
        return res_fail("no-address", n_main=len(d))
    return res_ok(mk, grp, "hotel", n_main=len(d), about=about(name, pg), visible=visible_contact(mk, grp, pg))


def chk_event(mk, pg):
    main, listed = mk.of(EVENT_T), mk.of(EVENT_T, "list")
    if not main:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, main, ("name",))
    if len(d) >= 3:
        return res_fail("listing", n_main=len(d))
    grp = best(mk, d, pg, ("name",))
    n = grp[0]["n"]
    if not text(mk.get(n, "name")):
        return res_fail("no-name", n_main=len(d))
    if not filled(mk.get(n, "startDate")):
        return res_fail("no-start-date", n_main=len(d))
    if not filled(mk.get(n, "location")):
        return res_fail("no-location", n_main=len(d))
    return res_ok(mk, grp, "event", n_main=len(d), dates=len(grp))


def chk_discussion(mk, pg):
    posts = mk.of(POST_T)
    if posts:
        d = distinct(mk, posts, ("headline", "name", "url"))
        heads = {norm(text(mk.get(e["n"], "headline")) or text(mk.get(e["n"], "name"))) for e in posts} - {""}
        if len(heads) >= 3:
            return res_fail("listing", n_main=len(d))
        grp = best(mk, d, pg, ("headline", "name"))
        n = grp[0]["n"]
        if not (text(mk.get(n, "headline")) or text(mk.get(n, "name")) or filled(mk.get(n, "text"))
                or filled(mk.get(n, "articleBody"))):
            return res_fail("no-headline-or-text", n_main=len(d))
        if not filled(mk.get(n, "author")):
            return res_fail("no-author", n_main=len(d))
        return res_ok(mk, grp, "discussion", n_main=len(d), kind="post", posts=len(posts))
    qs = [e for e in mk.ents if "question" in e["ts"] and e["ctx"] == "main"]
    qa_q = [e for e in qs if e["parent"] is not None and "qapage" in e["parent"]["ts"]]
    if mk.of({"faqpage"}) and not qa_q:
        return res_fail("faq-page")
    if not (mk.of({"qapage"}) or qa_q):
        if len(mk.of(POST_T, "list")) >= 3:
            return res_fail("listing")
        return res_fail("no-entity")
    qs = qa_q or qs
    if not qs:
        return res_fail("no-question")
    d = distinct(mk, qs, ("name", "headline", "text"))
    if len(d) >= 3:
        return res_fail("listing", n_main=len(d))
    grp = best(mk, d, pg, ("name", "headline"))
    n = grp[0]["n"]
    if not (text(mk.get(n, "name")) or text(mk.get(n, "headline")) or filled(mk.get(n, "text"))):
        return res_fail("no-headline-or-text", n_main=len(d))
    answers = [a for k in ("acceptedAnswer", "suggestedAnswer") for a in aslist(mk.res(lowget(n, k))) if isinstance(a, dict)]
    who = "question" if filled(mk.get(n, "author")) else ("answer" if any(filled(lowget(a, "author")) for a in answers) else "")
    if not who:
        return res_fail("no-author", n_main=len(d))
    return res_ok(mk, grp, "discussion", n_main=len(d), kind="qa", author_on=who, answers=len(answers))


def review_blocks(pg):
    """(blocks, share of the page text): visible blocks whose class names them a review, the outermost of each."""
    if "_rb" in pg:
        return pg["_rb"]
    n, chars, counted = 0, 0, []
    for el in pg["doc"].iter():
        if not isinstance(el.tag, str):
            continue
        c = el.get("class") or ""
        ip = (el.get("itemprop") or "").lower()
        if not ((c and REVIEW_CLASS.search(c)) or ip in ("review", "reviews")):
            continue
        t = re.sub(r"\s+", " ", el.text_content() or "").strip()
        if not 40 <= len(t) <= 4000:
            continue
        if any(a in counted for a in el.iterancestors()):
            continue
        counted.append(el)
        n += 1
        chars += len(t)
    pg["_rb"] = (n, round(chars / max(len(pg["text"]), 1), 3))
    return pg["_rb"]


def chk_review(mk, pg):
    items, revs = collections.OrderedDict(), collections.defaultdict(list)
    rated, named = collections.OrderedDict(), {}
    for e in mk.ents:
        if e["ctx"] != "main" or e["ts"] & REVIEW_T or not (e["ts"] - FURNITURE_T):
            continue
        n = e["n"]
        named.setdefault(norm(text(mk.get(n, "name"))) or str(n.get("@id") or ""), []).append(e)
        rv = [r for k in ("review", "reviews") for r in aslist(mk.res(lowget(n, k))) if isinstance(r, dict)]
        agg = filled(mk.get(n, "aggregateRating.ratingValue")) or filled(mk.get(n, "aggregateRating.reviewCount")) \
            or filled(mk.get(n, "aggregateRating.ratingCount"))
        if e["role"] != "itemreviewed" and not (rv or agg):
            continue
        key = norm(text(mk.get(n, "name"))) or str(n.get("@id") or f"#{len(items)}")
        items.setdefault(key, []).append(e)
        revs[key] += rv
        if agg and not (mk.roles(e) & OWNER_ROLES):
            rated.setdefault(key, e)
    loose = []
    for e in mk.ents:
        if e["ctx"] == "main" and e["ts"] & REVIEW_T:
            it = mk.res(lowget(e["n"], "itemReviewed"))
            it = mk.res(it[0]) if isinstance(it, list) and it else it
            key = (norm(text(lowget(it, "name"))) or str(it.get("@id") or "")) if isinstance(it, dict) else ""
            if key:
                revs[key].append(e["n"])
            else:
                loose.append(e["n"])
    if loose:
        only = list(rated) if len(rated) == 1 else (list(items) if len(items) == 1 else [])
        revs[only[0] if only else ""] += loose
    counts = {k: len(v) for k, v in revs.items() if v}
    total = sum(counts.values())
    key = max(counts, key=counts.get) if counts else ""
    n_best = counts.get(key, 0)
    route = ""
    if n_best >= 3:
        if len(counts) >= 3 and n_best < 0.5 * total:
            return res_fail("reviews-of-many", n_main=len(counts))
        route = "markup-reviews"
    else:
        if len(rated) >= 3:
            return res_fail("listing", n_main=len(rated))
        if not rated:
            return res_fail("few-reviews" if total else "no-entity", n_main=len(counts))
        key = next((k for k in rated if about(k, pg)), next(iter(rated)))
        if review_blocks(pg)[0] < 3:
            return res_fail("few-reviews", n_main=len(rated))
        route = "rating+visible"
    grp = items.get(key) or (named.get(key) if key else None) or []     # the item may carry no review itself (linked by @id)
    ts = set().union(*(e["ts"] for e in grp)) if grp else set()
    item = grp[0]["n"] if grp else {}
    url_says = bool(REVIEW_URL.search(pg["path"]))
    priced = bool(grp) and bool(ts & ps.PRODUCT_T) and bool(ps.offer_of({**item, "offers": mk.res(lowget(item, "offers"))})[0])
    if priced and pg["cart"] and not url_says and not ALLOW_SHOP[0]:
        return res_fail("shop-product-page", n_main=len(counts))
    # the item must be the page's subject: 15 Dec 2026, a blind check of 50 pages kept without this found 19 pages about
    # something else carrying a site-wide review widget; the heading-or-URL test removed 18 of them and no review page
    subject = about(text(mk.get(item, "name")), pg) if grp else ""
    if not (subject or url_says):
        return res_fail("reviews-not-page-subject", n_main=len(counts))
    rnodes = revs.get(key, [])
    fields = fields_of(mk, grp, FIELDS["review_page"]) if grp else []
    fields += [lab for lab, alts in REVIEW_FIELDS if any(filled(mk.get(r, a)) for r in rnodes for a in alts)]
    blocks, share = review_blocks(pg)
    body_chars = sum(len(text(mk.get(r, "reviewBody")) or text(mk.get(r, "description"))) for r in rnodes)
    tshare = round(min(1.0, body_chars / max(len(pg["text"]), 1)), 3)
    return {"ok": True, "reason": "", "fields": fields, "main_type": sorted(ts), "n_main": max(len(counts), 1),
            "review_text_share": tshare, "heading": subject or "none",
            "review_kind": "reviews-page" if (url_says or max(share, tshare) >= 0.3) else "detail-with-reviews",
            "_name": text(mk.get(item, "name")) if grp else "",
            "markup": sorted({e["src"] for e in grp}) or ["jsonld"], "route": route, "reviews": n_best,
            "visible_blocks": blocks, "review_share": share, "url_says_review": url_says,
            "item_kind": item_kind(ts), "cart": pg["cart"]}


def item_kind(ts):
    for name, s in (("product", ps.PRODUCT_T), ("hotel", HOTEL_T), ("local-business", LOCALBIZ_T), ("organization", ORG_T),
                    ("recipe", {"recipe"}), ("book", {"book"}), ("movie", {"movie", "tvseries"}),
                    ("software", {"softwareapplication", "mobileapplication", "webapplication", "videogame"}),
                    ("course", {"course"}), ("vehicle", VEHICLE_T), ("event", EVENT_T), ("article", ARTICLE_T)):
        if ts & s:
            return name
    return "other" if ts else "unknown"


def visible_contact(mk, grp, pg):
    """Which of the markup's contact data the page also shows as text (an audit signal, not a gate)."""
    out = []
    if "_digits" not in pg:
        pg["_digits"], pg["_tnorm"] = re.sub(r"\D", "", pg["text"]), norm(pg["text"][:400000])
    for e in grp:
        n = e["n"]
        tel = re.sub(r"\D", "", text(mk.get(n, "telephone")) or text(mk.get(n, "contactPoint.telephone")))
        if len(tel) >= 7 and tel[-7:] in pg["_digits"] and "phone" not in out:
            out.append("phone")
        pc = text(mk.get(n, "address.postalCode"))
        if len(pc) >= 4 and norm(pc) in pg["_tnorm"] and "postal" not in out:
            out.append("postal")
        a = mk.get(n, "address")
        st = text(mk.get(n, "address.streetAddress")) or (a if isinstance(a, str) else "")
        if len(norm(st)) >= 6 and norm(st) in pg["_tnorm"] and "street" not in out:
            out.append("street")
    return out


def chk_business(mk, pg):
    """A page about one business. The entity must be the page's subject: its name is the page's heading (h1, or the
    leading part of the title), or the page links it as its main entity, or the path is a contact / about / location
    page. The site owner's organization embedded on a page about something else (a product, an article, a blog post,
    a service page ...) is rejected: embedded-org:<kind> when the page declares that other thing, site-owner-org when
    the entity is the site's own (its URL is the site root or the site names it as publisher), else not-about-business."""
    biz = [e for e in mk.ents if e["ctx"] == "main" and e["ts"] & (LOCALBIZ_T | ORG_T) and not e["ts"] & HOTEL_T]
    listed = [e for e in mk.ents if e["ctx"] == "list" and e["ts"] & LOCALBIZ_T]
    if not biz:
        return res_fail("listing" if len(listed) >= 3 else "no-entity")
    d = distinct(mk, biz, ("name",))
    n_local = sum(1 for g in d.values() if any(e["ts"] & LOCALBIZ_T for e in g))
    if n_local >= 3 or len(d) >= 5:
        return res_fail("listing", n_main=len(d))
    # what else the page declares as its content, and whether the heading names it
    other = ""
    for e in mk.ents:
        if e["ctx"] != "main" or not (e["ts"] & OTHER_MAIN_T):
            continue
        nm = text(mk.get(e["n"], "name")) or text(mk.get(e["n"], "headline")) or text(mk.get(e["n"], "title"))
        priced = bool(e["ts"] & ps.PRODUCT_T) and bool(ps.offer_of({**e["n"], "offers": mk.res(lowget(e["n"], "offers"))})[0])
        if priced or about(nm, pg) in ("h1", "title"):
            other = item_kind(e["ts"]) if not e["ts"] & JOB_T else "job"
            break
    cands = []
    for key, grp in d.items():
        name = text(mk.get(grp[0]["n"], "name"))
        if not name:
            continue
        has_contact = any(address_ok(mk, e["n"]) or address_ok(mk, e["n"], "location.address")
                          or filled(mk.get(e["n"], "telephone")) or filled(mk.get(e["n"], "contactPoint.telephone"))
                          for e in grp)
        roles = set().union(*(mk.roles(e) for e in grp))
        sig = []
        a = about(name, pg)
        if a:
            sig.append(a)
        if "mainentity" in roles or "about" in roles:
            sig.append("main-entity")
        owner = bool(roles & OWNER_ROLES)
        for e in grp:
            u = text(lowget(e["n"], "url")) or (e["n"].get("@id") if isinstance(e["n"].get("@id"), str) else "")
            if not u.startswith("http"):
                continue
            sp = urllib.parse.urlsplit(u)
            if ps.reg_domain(u) != pg["domain"]:
                if "ext-url" not in sig:
                    sig.append("ext-url")
            elif sp.path.rstrip("/") == pg["path"].rstrip("/") and pg["path"].rstrip("/"):
                if "self-url" not in sig:
                    sig.append("self-url")
            elif sp.path in ("", "/"):
                owner = True
        if CONTACT_PATH.search(pg["path"]):
            sig.append("contact-path")
        local = any(e["ts"] & LOCALBIZ_T for e in grp)
        strong = [s for s in sig if s in ("h1", "title", "main-entity")]
        # 15 Dec 2026, blind check of 45 kept pages: h1 27 of 29 right, title 6 of 9, contact-path 1 of 1, while the six
        # pages kept on self-url, ext-url or h1-part alone were all about something else: those three only describe now
        okay = has_contact and (("main-entity" in sig) or (not other and (strong or "contact-path" in sig)))
        cands.append((not okay, not has_contact, not strong, not local, key, grp, name, has_contact, sig, owner))
    if not cands:
        return res_fail("no-name", n_main=len(d))
    cands.sort(key=lambda c: c[:4])     # the reason of a rejected page speaks of its best entity (contact data first)
    bad, _, _, _, key, grp, name, has_contact, sig, owner = cands[0]
    extra = {"n_main": len(d), "signals": sig, "owner": owner, "visible": visible_contact(mk, grp, pg)}
    if bad:
        if not has_contact:
            return res_fail("no-address-or-phone", **extra)
        if other:
            return res_fail("embedded-org:" + other, **extra)
        return res_fail("site-owner-org" if owner else "not-about-business", **extra)
    kind = "directory-profile" if "ext-url" in sig else ("own-site" if owner or "contact-path" in sig else "profile")
    return res_ok(mk, grp, "business_place", kind=kind, local=any(e["ts"] & LOCALBIZ_T for e in grp), **extra)


CHECKERS = {"article": chk_article, "job_posting": chk_job, "vehicle_ad": chk_vehicle, "hotel": chk_hotel,
            "business_place": chk_business, "review_page": chk_review, "event": chk_event, "discussion": chk_discussion}
SAVE_REJECTS = {}         # type -> pages still to save under work/rejects/ (rule review without fetching again)
ALLOW_SHOP = [False]      # review_page: also keep shop product pages that carry 3+ reviews (off: they are product pages)
NO_LIST_URL = {"discussion", "review_page"}   # a thread or a review page keeps its type on ?page=2


def check_type(raw, url, final_url, typ, explain=False):
    """Verdict for one fetched page (status 200 already) against one page type. -> dict(ok, reason, thin, lang, ...).
    explain: also list the page's typed nodes (types, context, role, property names; never a value)."""
    v = {"ok": False, "reason": "", "thin": False, "lang": "", "markup": [], "fields": [], "main_type": [],
         "n_main": 0, "extra": {}, "also": []}
    head = raw[:3000].lower()
    if "<html" not in raw[:200000].lower() and "<body" not in raw[:400000].lower() and "<!doctype html" not in head:
        v["reason"] = "not-html"
        return v
    try:
        doc = lhtml.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", raw))
    except (etree.ParserError, ValueError):
        v["reason"] = "parse-error"
        return v
    title = text(" ".join(doc.xpath("//title//text()")))[:300]
    ld = []
    for s in doc.xpath("//script[contains(translate(@type,'LDJSON','ldjson'),'ld+json')]"):
        data = ps._load_json(s.text or "")
        if data is not None:
            ld.append(data)
    try:
        md = md_items(doc)
    except RecursionError:
        md = []
    mk = Markup(ld, md)
    if explain:
        v["entities"] = [{"types": sorted(e["ts"]), "ctx": e["ctx"], "role": e["role"], "src": e["src"],
                          "linked_as": sorted(mk.roles(e)), "props": sorted(str(k) for k in e["n"] if k != "@context")[:40]}
                         for e in sorted(mk.ents, key=lambda e: not (e["ts"] - FURNITURE_T))
                         if e["ctx"] != "nested" or e["role"] in ("review", "itemreviewed")][:60]
    low = raw[:2000000]
    for bad in doc.xpath("//script|//style|//noscript|//template"):
        bad.drop_tree() if bad.getparent() is not None else None
    body = doc.find("body")
    txt = re.sub(r"\s+", " ", (body.text_content() if body is not None else doc.text_content()) or "").strip()
    h1s = [re.sub(r"\s+", " ", h.text_content() or "").strip() for h in doc.xpath("//h1")]
    h1s = [h for h in h1s if 2 <= len(h) <= 300]
    n_links = len(doc.xpath("//a[@href]"))
    v["thin"] = len(txt) < 1200 or n_links < 15
    meta = ps.og_meta(doc)
    v["lang"] = ps.detect_lang(doc, " ".join([title, " ".join(h1s[:2]), meta.get("description", ""), txt[:10000]]))[0]
    sp = urllib.parse.urlsplit(final_url or url)
    path = sp.path or "/"
    pg = {"doc": doc, "title": title, "h1s": h1s, "text": txt, "path": path, "query": sp.query, "raw": raw,
          "domain": ps.reg_domain(final_url or url), "cart": bool(ps.ADD_RE.search(low))}
    if HOME_PATH.fullmatch(path):
        v["reason"] = "home"
        return v
    if ps.SEARCH_RE.search(path + "?" + sp.query):
        v["reason"] = "search"
        return v
    short = len(txt) < 3000
    if ps.PARKED_RE.search(title) or (short and ps.PARKED_RE.search(txt[:3000])):
        v["reason"] = "parked"
        return v
    if ps.BOT_RE.search(title) or (short and ps.BOT_RE.search(txt[:3000])) or (len(txt) < 600 and ps.BOT_RE.search(raw[:20000])):
        v["reason"] = "bot-check"
        return v
    try:
        r = CHECKERS[typ](mk, pg)
    except Exception as e:      # an odd page must not end a worker; the reason names the error type only
        r = res_fail("check-error-" + type(e).__name__)
    if r["ok"] and "heading" not in r:
        r["heading"] = about(r.pop("_name", ""), pg) or "none"
    v["n_main"] = r.get("n_main", 0)
    v["extra"] = {k: x for k, x in r.items() if k not in ("ok", "reason", "fields", "main_type", "markup", "n_main", "_name")}
    if r["ok"]:
        if STRICT_404.search(title):
            v["reason"] = "error-page"
            return v
        if typ not in NO_LIST_URL and ps.LISTING_QUERY.search("?" + sp.query):
            v["reason"] = "listing-url"
            return v
        v.update(ok=True, fields=r["fields"], main_type=r["main_type"], markup=r["markup"])
        for t in TYPES:
            if t != typ:
                try:
                    if CHECKERS[t](mk, pg)["ok"]:
                        v["also"].append(t)
                except Exception:
                    pass
        return v
    v["reason"] = r["reason"]
    if r["reason"] != "no-entity":
        return v
    if ps.ERROR_RE.search(title) or (short and ps.ERROR_RE.search(txt[:400])):
        v["reason"] = "error-page"
    elif ps.AGE_RE.search(txt[:5000]) and short:
        v["reason"] = "age-gate"
    elif ps.LOGIN_RE.search(title) and doc.xpath("//input[@type='password']") and short:
        v["reason"] = "login"
    elif v["thin"]:
        v["reason"] = "thin"
    else:
        v["reason"] = "type-absent" if mk.ents else "no-structured-data"
    return v


# ------------------------------------------------------------------------------------------------ harvest (WDC)

CLASS_FILES = [("JobPosting", "job_posting", ""), ("Hotel", "hotel", ""), ("LocalBusiness", "business_place", "LocalBusiness"),
               ("Restaurant", "business_place", "LocalBusiness-subtype"), ("Organization", "business_place", "Organization"),
               ("Event", "event", ""), ("QAPage", "discussion", "QAPage")]
KNOWN_PARTS = {"JobPosting": 13, "Hotel": 17, "LocalBusiness": 33, "Event": 9}     # counted 15 Dec 2026
WATCH = {"headline", "datePublished", "author", "title", "hiringOrganization", "datePosted", "offers", "price",
         "mileageFromOdometer", "vehicleIdentificationNumber", "address", "telephone", "reviewBody", "reviewRating",
         "startDate", "location", "text", "articleBody", "name"}
# share of a type's domain target one source type may take (so no single source type fills a page type)
BUCKET_CAP = {"article": {"NewsArticle": .4, "BlogPosting": .35, "Article": .4, "TechArticle": .1, "other": .1},
              "discussion": {"QAPage": .45, "DiscussionForumPosting": .45, "SocialMediaPosting": .3},
              "business_place": {"LocalBusiness": .5, "LocalBusiness-subtype": .5, "Organization": .15},
              "review_page": {"Review": .8, "Review+Offer": .2, "AggregateRating": .2},
              "vehicle_ad": {"Car": .7, "Vehicle": .5, "Motorcycle": .3, "Product+vehicle": .3},
              "hotel": {"Hotel": .7, "Lodging-other": .5}, "event": {"Event": .7, "Event-subtype": .5}}
OTHER_MAIN_W = ps.PRODUCT_T | ARTICLE_T | POST_T | JOB_T | VEHICLE_T | EVENT_T | {"recipe", "course", "book", "movie",
                                                                                  "softwareapplication", "qapage"}


def profile_types(tc, preds):
    """Page types one WDC page is a candidate for, from its type counts and the properties among its quads.
    -> [(page type, source bucket, order weight, entities)]. Detail pages only: 1-2 entities of the type."""
    def cnt(s):
        return sum(n for k, n in tc.items() if k in s)

    out = []
    n_post, n_prod = cnt(POST_T), cnt(ps.PRODUCT_T)
    n = cnt(ARTICLE_T)
    if 1 <= n <= 2 and not n_post and not tc.get("qapage") and "headline" in preds and ("datePublished" in preds or "author" in preds):
        b = next((x for x, k in (("NewsArticle", "newsarticle"), ("BlogPosting", "blogposting"), ("TechArticle", "techarticle"),
                                 ("Article", "article")) if tc.get(k)), "other")
        out.append(("article", b, 1, n))
    n = tc.get("jobposting", 0)
    if 1 <= n <= 2 and "title" in preds and ("hiringOrganization" in preds or "datePosted" in preds):
        out.append(("job_posting", "JobPosting", 1, n))
    n = cnt(VEHICLE_T)
    if 1 <= n <= 2 and ("offers" in preds or "price" in preds):
        out.append(("vehicle_ad", "Car" if tc.get("car") else ("Motorcycle" if tc.get("motorcycle") else "Vehicle"), 1, n))
    elif not n and 1 <= n_prod <= 2 and "offers" in preds and ("mileageFromOdometer" in preds or "vehicleIdentificationNumber" in preds):
        out.append(("vehicle_ad", "Product+vehicle", 1, n_prod))
    n_hot = cnt(HOTEL_T)
    if 1 <= n_hot <= 2 and "address" in preds:
        out.append(("hotel", "Hotel" if tc.get("hotel") else "Lodging-other", 1, n_hot))
    n = cnt(LOCALBIZ_T)
    if not n_hot and not cnt(OTHER_MAIN_W):
        if 1 <= n <= 2 and ("address" in preds or "telephone" in preds):
            out.append(("business_place", "LocalBusiness" if tc.get("localbusiness") else "LocalBusiness-subtype", 1, n))
        elif not n and cnt(ORG_T) == 1 and "address" in preds and "telephone" in preds:
            out.append(("business_place", "Organization", 3, 1))
    n = cnt(REVIEW_T)
    shop = bool(n_prod and (tc.get("offer") or tc.get("aggregateoffer")))
    if n >= 3 and ("reviewBody" in preds or "reviewRating" in preds):
        out.append(("review_page", "Review+Offer" if shop else "Review", 5 if shop else 1, n))
    elif 1 <= n <= 2 and tc.get("aggregaterating") == 1 and not shop:
        out.append(("review_page", "AggregateRating", 4, n))
    n = cnt(EVENT_T)
    if 1 <= n <= 2 and "startDate" in preds and "location" in preds:
        out.append(("event", "Event" if tc.get("event") else "Event-subtype", 1, n))
    if not tc.get("faqpage"):
        if 1 <= tc.get("discussionforumposting", 0) <= 2 and "author" in preds:
            out.append(("discussion", "DiscussionForumPosting", 1, tc["discussionforumposting"]))
        elif 1 <= tc.get("socialmediaposting", 0) <= 2 and "author" in preds:
            out.append(("discussion", "SocialMediaPosting", 1, tc["socialmediaposting"]))
        elif tc.get("qapage") and 1 <= tc.get("question", 0) <= 2:
            out.append(("discussion", "QAPage", 1, tc["question"]))
    return out


INTERESTING = (ARTICLE_T | POST_T | JOB_T | VEHICLE_T | HOTEL_T | LOCALBIZ_T | ORG_T | REVIEW_T | EVENT_T
               | ps.PRODUCT_T | {"qapage", "aggregaterating"})


def load_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def cands_file(t):
    return os.path.join(WORK, f"cands_{t}.jsonl")


def load_checks():
    """One verdict per (type, url): the last row written."""
    last = collections.OrderedDict()
    for r in load_jsonl(CHECKS):
        last[(r.get("type"), r.get("url"))] = r
    return list(last.values())


class Harvest:
    def __init__(self, types, per_type, per_host, host_target):
        self.lock = threading.Lock()
        self.types, self.per_type, self.per_host, self.host_target = set(types), per_type, per_host, host_target
        self.by = {t: {} for t in TYPES}
        self.urls = {t: set() for t in TYPES}
        self.n = collections.Counter()
        self.tld = {t: collections.Counter() for t in TYPES}
        self.bucket = {t: collections.Counter() for t in TYPES}
        self.stat = collections.Counter()
        self.new = {t: [] for t in TYPES}
        self.measure = False                      # count the supply only, add no candidate
        self.usable = collections.defaultdict(set)   # (type, source file) -> domains with a usable detail page
        for t in TYPES:
            for c in load_jsonl(cands_file(t)):
                self._add(c, new=False)

    def _add(self, c, new=True):
        t, d = c["type"], c["domain"]
        lst = self.by[t].setdefault(d, [])
        if not lst:
            self.tld[t][c["tld"]] += 1
            self.bucket[t][c["wdc_type"]] += 1
        lst.append(c)
        self.urls[t].add(c["url"])
        self.n[t] += 1
        if new:
            self.new[t].append(c)

    def full(self, t, bucket=""):
        if self.n[t] >= self.per_type or len(self.by[t]) >= self.host_target:
            return True
        cap = BUCKET_CAP.get(t, {}).get(bucket) if bucket else None
        return cap is not None and self.bucket[t][bucket] >= cap * self.host_target

    def all_full(self):
        return all(self.full(t) for t in self.types)

    def offer(self, page, tc, preds, src):
        hits = [h for h in profile_types(tc, preds) if h[0] in self.types]
        if not hits:
            return
        try:
            sp = urllib.parse.urlsplit(page)
        except ValueError:
            return
        host = ps.host_of(page)
        why = ""
        if sp.scheme not in ("http", "https") or not host or "." not in host or re.fullmatch(r"[\d.]+", host) or ":" in host:
            why = "bad-host"
        elif len(page) > 400 or FILE_EXT.search(sp.path) or SPAM_URL.search(host + sp.path):
            why = "bad-url"
        elif HOME_PATH.fullmatch(sp.path or "/"):
            why = "home"
        elif ps.SEARCH_RE.search(sp.path + "?" + sp.query):
            why = "search"
        dom = ps.reg_domain(host) if not why else ""
        tld = ps.tld_of(dom) if dom else ""
        if not why and not re.fullmatch(r"[a-z]{2,}", tld):
            why = "bad-host"
        url = page.split("#", 1)[0]
        with self.lock:
            for t, b, w, n in hits:
                self.stat[f"{t}|seen"] += 1
                if why:
                    self.stat[f"{t}|drop-{why}"] += 1
                    continue
                self.stat[f"{t}|usable"] += 1
                self.usable[(t, src)].add(dom)
                if self.measure or url in self.urls[t]:
                    continue
                lst = self.by[t].get(dom)
                if lst is None:
                    if self.full(t, b):
                        self.stat[f"{t}|drop-full"] += 1
                        continue
                    if self.tld[t][tld] >= (0.4 if tld == "com" else 0.15) * self.host_target:
                        self.stat[f"{t}|drop-tld-cap"] += 1
                        continue
                elif len(lst) >= self.per_host:
                    self.stat[f"{t}|drop-host-cap"] += 1
                    continue
                self._add({"type": t, "url": url, "host": host, "domain": dom, "tld": tld, "wdc_type": b, "entities": n,
                           "w": w, "src": src})
                self.stat[f"{t}|added"] += 1

    def flush(self):
        for t in TYPES:
            if self.new[t]:
                with open(cands_file(t), "a", encoding="utf-8") as f:
                    for c in self.new[t]:
                        f.write(json.dumps(c, ensure_ascii=False) + "\n")
                self.new[t] = []


def scan(url, src, hv, done_when, deadline):
    """Stream one WDC file (never stored); hand each page's type counts and watched properties to the harvest.
    Stops early when done_when() says the wanted types are full or the deadline passes."""
    t0, n, pages, early, err = time.time(), 0, 0, False, ""
    cur, tc, preds = None, {}, set()
    for attempt in range(8):
        try:
            with contextlib.closing(hw.stream_lines(url)) as lines:
                for line in lines:
                    n += 1
                    if "22-rdf-syntax-ns#type>" in line:
                        m = hw.TYPE_RE.match(line)
                        if not m:
                            continue
                        page, key = m.group(2), m.group(1).lower()
                    else:
                        i = line.find("schema.org/")
                        if i < 0:
                            continue
                        key = line[i + 11: line.find(">", i)]
                        if key not in WATCH:
                            continue
                        j = line.rfind(">")
                        page = line[line.rfind(" <", 0, j) + 2: j]
                        key = "=" + key
                    if page != cur:
                        if cur and not INTERESTING.isdisjoint(tc):
                            hv.offer(cur, tc, preds, src)
                        pages += cur is not None
                        cur, tc, preds = page, {}, set()
                    if key[0] == "=":
                        preds.add(key[1:])
                    else:
                        tc[key] = tc.get(key, 0) + 1
                    if n % 200000 == 0 and (done_when() or time.time() > deadline or os.path.exists(STOP_FILE)):
                        early = True
                        break
                else:
                    if cur and not INTERESTING.isdisjoint(tc):
                        hv.offer(cur, tc, preds, src)
            err = ""
            break
        except Exception as e:      # by type, no message. 429 = too many streams for this client: wait, try again
            err = type(e).__name__ + str(getattr(e, "code", "") or "")
            busy = getattr(e, "code", 0) in (429, 503)
            if n > 2000000 or time.time() > deadline or done_when() or (attempt >= 1 and not busy):
                break               # most of the file was read (keep what it gave), or no time, or a second real error
            time.sleep(min(15 * (attempt + 1), max(1, deadline - time.time())) if busy else 20)
            n, pages, cur, tc, preds = 0, 0, None, {}, set()
    rec = {"ts": ps.now(), "src": src, "lines": n, "pages": pages, "secs": round(time.time() - t0, 1), "early": early, "err": err}
    ps.append(HARVEST_LOG, rec)
    print(f"  {src}: {n:,} lines, {pages:,} pages, {rec['secs']} s{' (stopped early)' if early else ''}"
          f"{' error ' + err if err else ''}", flush=True)
    return rec


def _exists(u):
    try:
        urllib.request.urlopen(urllib.request.Request(u, method="HEAD", headers={"User-Agent": "scrape-ai-corpus/1.0"}), timeout=30)
        return True
    except Exception:
        return False


def parts_of(cls):
    """Number of part files of a class (cached; the WDC server answers 429 to bursts, so the probes go one by one)."""
    cache_f = os.path.join(WORK, "wdc_parts.json")
    cache = json.load(open(cache_f)) if os.path.exists(cache_f) else {}
    if cls not in cache:
        if cls in KNOWN_PARTS:
            cache[cls] = KNOWN_PARTS[cls]
        else:
            lo, hi = 0, 1
            while _exists(f"{hw.BASE}/{cls}/part_{hi}.gz") and hi < 4096:
                lo, hi = hi, hi * 2
                time.sleep(0.4)
            while hi - lo > 1:
                mid = (lo + hi) // 2
                lo, hi = (mid, hi) if _exists(f"{hw.BASE}/{cls}/part_{mid}.gz") else (lo, mid)
                time.sleep(0.4)
            cache[cls] = hi
        with open(cache_f, "w") as f:
            json.dump(cache, f)
    return cache[cls]


def space_ok():
    try:
        return shutil.disk_usage(os.path.splitdrive(OUT)[0] + "\\").free >= MIN_FREE_D
    except OSError:
        return False


def free_gb():
    try:
        return shutil.disk_usage(os.path.splitdrive(OUT)[0] + "\\").free / 1e9
    except OSError:
        return 0.0


def pick_types(spec):
    ts = TYPES if spec in ("", "all") else [t.strip() for t in spec.split(",")]
    bad = [t for t in ts if t not in TYPES]
    if bad:
        sys.exit(f"unknown type(s) {bad}; known: {', '.join(TYPES)}")
    return ts


def cmd_harvest(a):
    if not space_ok():
        sys.exit(f"[guard] {free_gb():.2f} GB free on the output drive, under the {MIN_FREE_D / 1e9:.1f} GB floor: nothing started")
    types = pick_types(a.types)
    hv = Harvest(types, a.per_type, a.per_host, a.hosts)
    hv.measure = a.measure
    never = (lambda: False)
    rnd = random.Random(a.seed + (7 if a.measure else 0))
    done_f = os.path.join(WORK, "harvest_files_done.txt")
    done = set(open(done_f).read().split()) if os.path.exists(done_f) else set()
    deadline = time.time() + a.max_minutes * 60
    tasks = []
    for cls, t, bucket in CLASS_FILES:
        if t not in types or (hv.full(t, bucket) and not a.measure) or a.class_parts <= 0:
            continue
        total = parts_of(cls)
        picks = [k for k in rnd.sample(range(total), total) if f"class:{cls}/part_{k}" not in done][: a.class_parts]
        for k in picks:
            tasks.append((f"{hw.BASE}/{cls}/part_{k}.gz", f"class:{cls}/part_{k}",
                          never if a.measure else (lambda t=t, b=bucket: hv.full(t, b))))
    mixed = []
    if a.mixed_files > 0:
        files = urllib.request.urlopen(hw.JSONLD_LIST, timeout=60).read().decode().split()
        for u in rnd.sample(files, len(files)):
            name = "mixed:" + u.rsplit(".nq-", 1)[-1].replace(".gz", "")
            if name not in done:
                mixed.append((u, name, never if a.measure else hv.all_full))
            if len(mixed) >= a.mixed_files:
                break
    # one mixed stream starts first, then class files and mixed files take turns
    order = []
    while tasks or mixed:
        if mixed:
            order.append(mixed.pop(0))
        if tasks:
            order.append(tasks.pop(0))
    print(f"harvest: {len(order)} files to stream with {a.threads} threads, up to {a.max_minutes} min; "
          f"target {a.per_type} URLs or {a.hosts} domains per type", flush=True)
    t0 = time.time()

    def one(task):
        u, name, done_when = task
        if done_when() or time.time() > deadline or os.path.exists(STOP_FILE):
            return None
        rec = scan(u, name, hv, done_when, deadline)
        with hv.lock:
            hv.flush()
            if not rec["err"] and not a.measure:
                with open(done_f, "a") as f:
                    f.write(name + "\n")
        return rec

    recs = []
    with cf.ThreadPoolExecutor(a.threads) as ex:
        for r in ex.map(one, order):
            if r:
                recs.append(r)
    hv.flush()
    mins = (time.time() - t0) / 60
    stats = {"minutes": round(mins, 2), "lines": sum(r["lines"] for r in recs), "pages": sum(r["pages"] for r in recs),
             "files": len(recs), "per_type": {}}
    for t in types:
        st = {k.split("|", 1)[1]: n for k, n in hv.stat.items() if k.startswith(t + "|")}
        st.update(candidates=hv.n[t], domains=len(hv.by[t]), tlds=len(hv.tld[t]), buckets=dict(hv.bucket[t]))
        per_src = {src: len(d) for (tt, src), d in hv.usable.items() if tt == t}
        mixed_sets = [d for (tt, src), d in hv.usable.items() if tt == t and src.startswith("mixed:")]
        st.update(usable_domains_by_file=per_src, usable_domains_mixed_union=len(set().union(*mixed_sets)) if mixed_sets else 0,
                  usable_domains_mixed_sum=sum(len(d) for d in mixed_sets), mixed_files=len(mixed_sets))
        stats["per_type"][t] = st
        if a.measure:
            print(f"{t:15s} usable detail pages {st.get('usable', 0):6d} (home pages dropped {st.get('drop-home', 0)}); domains per "
                  f"mixed file {sorted(len(d) for d in mixed_sets)}; union over {len(mixed_sets)} files {st['usable_domains_mixed_union']}",
                  flush=True)
            continue
        print(f"{t:15s} {hv.n[t]:6d} URLs, {len(hv.by[t]):5d} domains, {len(hv.tld[t]):3d} TLDs | seen {st.get('seen', 0)} "
              f"home {st.get('drop-home', 0)} host-cap {st.get('drop-host-cap', 0)} | {dict(hv.bucket[t])}", flush=True)
    stats_f = os.path.join(WORK, "supply.jsonl" if a.measure else "harvest_stats.jsonl")
    ps.append(stats_f, {"ts": ps.now(), "call": len(load_jsonl(stats_f)) + 1, **stats})
    print(f"harvest done in {mins:.1f} min: {stats['lines']:,} lines, {stats['pages']:,} pages from {len(recs)} files"
          f"{' (time box reached)' if time.time() > deadline else ''}", flush=True)


# ------------------------------------------------------------------------------------------------ run

def ordered(cands, seed):
    """Candidates in fetch order: one URL per domain first, domains interleaved so that a top-level domain's share
    grows with the square root of its size (no ending dominates), source buckets with a weight above 1 later."""
    rnd = random.Random(seed)
    by_dom = collections.OrderedDict()
    for c in cands:
        by_dom.setdefault(c["domain"], []).append(c)
    by_tld = collections.defaultdict(list)
    for d, lst in by_dom.items():
        by_tld[lst[0]["tld"]].append(d)
    keyed = []
    for tld in sorted(by_tld):
        doms = by_tld[tld]
        rnd.shuffle(doms)
        s = math.sqrt(len(doms))
        for i, d in enumerate(doms):
            keyed.append(((i + rnd.random()) / s * min(c.get("w", 1) for c in by_dom[d]), d))
    keyed.sort()
    out = []
    for r in range(max((len(v) for v in by_dom.values()), default=0)):
        out += [by_dom[d][r] for _, d in keyed if len(by_dom[d]) > r]
    return out


def fetch_typed(url, typ, purpose=""):
    """product_seeds.fetch_page's ladder with the type check in place of the product check.
    -> (resp, verdict or None, level, tries, credits)."""
    level, tries, cost = "plain", [], 0
    resp = verdict = None
    while level:
        resp = ps.sdo(url, level, purpose or "type:" + typ)
        cost += resp["cost"]
        st = resp["status"]
        verdict = None
        if st == 200 and resp["body"]:
            verdict = check_type(ps.decode(resp["body"], resp["ctype"]), url, resp["final"], typ)
        tries.append([level, st, verdict["reason"] if verdict else (resp["err"] or "")])
        if (verdict and verdict["ok"]) or st in (429, 404, 410):
            break
        nxt = None
        if st in (401, 403, 405, 406, 407, 409, 451, 503, 520, 521, 522, 523, 524, 525, 526, 529) or \
                (verdict and verdict["reason"] == "bot-check"):
            nxt = ps.NEXT_BLOCK[level]
        elif st == 0 or st >= 500:
            nxt = "super" if level == "plain" else None
        elif verdict and verdict["reason"] in ("thin", "not-html") and verdict["thin"]:
            nxt = ps.NEXT_THIN[level]
        if nxt is None:
            break
        level = nxt
    return resp, verdict, level, tries, cost


def html_path(typ, domain, url):
    h = hashlib.md5(domain.encode()).hexdigest()[:2]
    return os.path.join("html", typ, h, f"{domain}__{hashlib.md5(url.encode()).hexdigest()[:12]}.html.gz")


class Sched:
    """Hands out candidates so that every type moves toward its target and none passes it: a type never has more
    calls in flight than pages it still needs."""

    def __init__(self, a, types):
        self.a, self.types, self.lock = a, types, threading.Lock()
        self.kept, self.fetched, self.inflight = collections.Counter(), collections.Counter(), collections.Counter()
        self.bytes = collections.Counter()
        self.dom_kept = {t: collections.Counter() for t in TYPES}
        self.dom_busy = {t: collections.Counter() for t in TYPES}
        self.taken, self.stop, self.limited = 0, "", collections.Counter()
        seen = {t: set() for t in TYPES}
        for r in load_checks():
            t = r.get("type")
            if t not in seen:
                continue
            seen[t].add(r["url"])
            self.fetched[t] += 1
            if r.get("ok"):
                self.kept[t] += 1
                self.dom_kept[t][r["domain"]] += 1
                self.bytes[t] += r.get("gz_bytes") or 0
        self.q = {}
        for t in types:
            cs = [c for c in ordered(load_jsonl(cands_file(t)), a.seed) if c["url"] not in seen[t]]
            self.q[t] = collections.deque(cs)
        self.before = {t: (self.fetched[t], self.kept[t]) for t in types}

    def out_bytes(self):
        return sum(self.bytes.values()) + sum(os.path.getsize(p) for p in (CHECKS, PAGES, LEDGER) if os.path.exists(p))

    def open(self, t):
        return (self.kept[t] < self.a.keep and self.fetched[t] < self.a.max_fetch and self.q[t]
                and self.bytes[t] < HTML_CAP / len(TYPES))

    def next(self):
        """A candidate, 'wait' (calls in flight may still free a slot) or None (finished or stopped)."""
        with self.lock:
            if self.stop or ps.ABORT.is_set():
                return None
            if self.taken % BATCH == 0:          # before each batch: free space, folder size, STOP file
                if not space_ok():
                    self.stop = f"free space under {MIN_FREE_D / 1e9:.1f} GB ({free_gb():.2f} GB)"
                elif self.out_bytes() >= OUT_CAP:
                    self.stop = "output folder cap reached"
                elif os.path.exists(STOP_FILE):
                    self.stop = "STOP file"
                if self.stop:
                    return None
            live = [t for t in self.types if self.open(t)]
            for t in sorted(live, key=lambda t: (self.kept[t] + self.inflight[t]) / self.a.keep):
                if self.kept[t] + self.inflight[t] >= self.a.keep or self.fetched[t] + self.inflight[t] >= self.a.max_fetch:
                    continue
                q = self.q[t]
                for _ in range(len(q)):
                    c = q.popleft()
                    d = c["domain"]
                    if self.dom_kept[t][d] >= self.a.per_host_keep:
                        continue                     # this domain gave its share: its other URLs are dropped
                    if self.dom_busy[t][d]:
                        q.append(c)                  # one call per domain at a time
                        continue
                    self.inflight[t] += 1
                    self.dom_busy[t][d] += 1
                    self.taken += 1
                    return c
            return "wait" if sum(self.inflight.values()) else None

    def done(self, c, verdict, ok, gz):
        t = c["type"]
        with self.lock:
            self.inflight[t] -= 1
            self.dom_busy[t][c["domain"]] -= 1
            if verdict:
                self.fetched[t] += 1
            else:
                self.limited[t] += 1
            if ok:
                self.kept[t] += 1
                self.dom_kept[t][c["domain"]] += 1
                self.bytes[t] += gz


_rej_lock = threading.Lock()


def process(c):
    """One candidate: fetch, check, write its rows. -> (has a verdict, kept, gzipped bytes)."""
    t, url = c["type"], c["url"]
    try:
        resp, v, level, tries, cost = fetch_typed(url, t)
    except Exception as e:            # by type only: a message could carry the request
        resp, v, level, tries, cost = {"status": 0, "final": url, "err": type(e).__name__, "body": b""}, None, "plain", [], 0
    if resp["status"] == 429 or resp.get("err") == "aborted":      # no verdict: the URL is tried again on a restart
        return False, False, 0
    final = resp.get("final") or url
    rec = {"type": t, "url": url, "final_url": final, "host": c["host"], "domain": c["domain"], "tld": c["tld"],
           "wdc_type": c["wdc_type"], "src": c["src"], "ok": False, "level": level, "status": resp["status"],
           "tries": tries, "cost": cost, "checked_at": ps.now(), "rules": RULES}
    gz = 0
    if v:
        rec.update(reason=v["reason"], thin=v["thin"], lang=v["lang"], n_main=v["n_main"], extra=v["extra"], ok=v["ok"])
        if v["ok"] and ps.reg_domain(final) != c["domain"]:
            rec["ok"], rec["reason"] = False, "moved-domain"
        if rec["ok"]:
            data = gzip.compress(resp["body"], 6)
            if len(data) > MAX_PAGE_GZ:
                rec["ok"], rec["reason"] = False, "page-too-big"
            else:
                rel = html_path(t, c["domain"], final)
                path = os.path.join(OUT, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
                gz = len(data)
                rec.update(html=rel.replace("\\", "/"), gz_bytes=gz, raw_bytes=len(resp["body"]), ctype=resp.get("ctype", ""))
        if not rec["ok"] and SAVE_REJECTS.get(t, 0) > 0 and len(resp["body"]) < 3e6:
            with _rej_lock:
                SAVE_REJECTS[t] -= 1
            rel = os.path.join("work", "rejects", t, hashlib.md5(url.encode()).hexdigest()[:12] + ".html.gz")
            os.makedirs(os.path.dirname(os.path.join(OUT, rel)), exist_ok=True)
            with open(os.path.join(OUT, rel), "wb") as f:
                f.write(gzip.compress(resp["body"], 6))
            rec["reject_html"] = rel.replace("\\", "/")
    else:
        rec["reason"] = f"status-{resp['status']}" if resp["status"] else f"error-{resp.get('err')}"
    ps.append(CHECKS, rec)
    if rec["ok"]:
        ps.append(PAGES, {"type": t, "url": url, "final_url": final, "host": ps.host_of(final), "domain": c["domain"],
                          "tld": c["tld"], "lang": v["lang"], "level": level, "markup": v["markup"],
                          "main_type": v["main_type"], "fields": v["fields"], "also": v["also"], "extra": v["extra"],
                          "wdc_type": c["wdc_type"], "html": rec["html"], "gz_bytes": gz, "raw_bytes": rec["raw_bytes"],
                          "ctype": rec["ctype"], "checked_at": rec["checked_at"]})
    return True, rec["ok"], gz


def cmd_run(a):
    os.makedirs(WORK, exist_ok=True)
    if os.path.normcase(os.path.dirname(LEDGER)) != os.path.normcase(OUT):
        sys.exit("the ledger path is not inside this run's folder")
    if not ps.secret("SCRAPE_DO_TOKEN"):
        sys.exit("SCRAPE_DO_TOKEN not found")
    if not space_ok():
        sys.exit(f"[guard] {free_gb():.2f} GB free on the output drive, under the {MIN_FREE_D / 1e9:.1f} GB floor: nothing started")
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    ALLOW_SHOP[0] = a.reviews_allow_shop
    for t in [x for x in a.save_rejects.split(",") if x]:
        SAVE_REJECTS[t] = a.rejects_cap
    types = pick_types(a.types)
    sch = Sched(a, types)
    ps.GATE.set(a.workers)
    print(f"run: {a.workers} Scrape.do calls in flight at most; per type keep {a.keep} or stop at {a.max_fetch} verdicts; "
          f"{free_gb():.2f} GB free", flush=True)
    for t in types:
        print(f"  {t:15s} kept {sch.kept[t]:4d} fetched {sch.fetched[t]:4d} candidates left {len(sch.q[t])}", flush=True)
    t0 = time.time()
    stop_mon = threading.Event()

    def monitor():
        while not stop_mon.wait(30):
            line = " ".join(f"{t[:4]} {sch.kept[t]}/{sch.fetched[t]}" for t in types)
            print(f"[{(time.time() - t0) / 60:4.1f} min] {line} | calls {ps.STATS.get('req', 0)} credits "
                  f"{ps.STATS.get('credits', 0)} 429 {ps.STATS.get('s429', 0)} | in flight {ps.GATE.active} | "
                  f"{free_gb():.2f} GB free", flush=True)

    threading.Thread(target=monitor, daemon=True).start()

    def worker():
        while True:
            c = sch.next()
            if c is None:
                return
            if c == "wait":
                time.sleep(0.3)
                continue
            res = (False, False, 0)
            try:
                res = process(c)
            except Exception as e:      # the slot is always given back; by type only
                print(f"[worker] {type(e).__name__} on one candidate", flush=True)
            sch.done(c, *res)

    n_threads = a.threads or a.workers + a.workers // 2      # more threads than slots: a thread parsing a page holds none
    with cf.ThreadPoolExecutor(n_threads) as ex:
        futs = [ex.submit(worker) for _ in range(n_threads)]
        for f in futs:
            f.result()
    stop_mon.set()
    secs = time.time() - t0
    rec = {"ts": ps.now(), "secs": round(secs, 1), "workers": a.workers, "threads": n_threads, "calls": ps.STATS.get("req", 0),
           "credits": ps.STATS.get("credits", 0), "s429": ps.STATS.get("s429", 0), "stop": sch.stop,
           "fetched": {t: sch.fetched[t] - sch.before[t][0] for t in types},
           "kept": {t: sch.kept[t] - sch.before[t][1] for t in types}, "no_verdict_429": dict(sch.limited)}
    ps.append(RUN_LOG, rec)
    print(f"run finished in {secs / 60:.1f} min: {sum(rec['fetched'].values())} verdicts, {sum(rec['kept'].values())} kept, "
          f"{rec['calls']} calls, {rec['credits']} credits{' | stopped: ' + sch.stop if sch.stop else ''}", flush=True)
    for t in types:
        why = "kept target" if sch.kept[t] >= a.keep else ("fetch limit" if sch.fetched[t] >= a.max_fetch else
                                                           ("out of candidates" if not sch.q[t] else "stopped"))
        print(f"  {t:15s} kept {sch.kept[t]:4d} of {sch.fetched[t]:4d} verdicts ({why})", flush=True)


# ------------------------------------------------------------------------------------------------ status, report

def gather():
    checks, pages, ledger = load_checks(), load_jsonl(PAGES), load_jsonl(LEDGER)
    out = {}
    for t in TYPES:
        cs = [c for c in checks if c.get("type") == t]
        ps_ = [p for p in pages if p.get("type") == t]
        lg = [r for r in ledger if r.get("purpose") == "type:" + t]
        cands = load_jsonl(cands_file(t))
        src_of = {c["url"]: c["src"] for c in cands}
        for c in cs:            # a refilter row keeps the candidate's source; its reason loses the prefix
            c["src"] = src_of.get(c["url"], c.get("src") or "")
            if (c.get("reason") or "").startswith("refilter:"):
                c["reason"] = c["reason"][9:]
        kept = [c for c in cs if c.get("ok")]
        n = len(ps_) or 1
        fields = collections.Counter(f for p in ps_ for f in p.get("fields", []))
        out[t] = {
            "sources": dict(collections.Counter(c["src"].split("/")[0].replace("class:", "class file ")
                                                if c["src"].startswith("class:") else "mixed JSON-LD dump" for c in cands)),
            "candidates": len(cands), "candidate_domains": len({c["domain"] for c in cands}),
            "candidate_tlds": len({c["tld"] for c in cands}),
            "fetched": len(cs), "kept": len(kept), "hosts": len({p["host"] for p in ps_}),
            "domains": len({p["domain"] for p in ps_}), "tlds": len({p["tld"] for p in ps_}),
            "langs": len({p.get("lang") for p in ps_ if p.get("lang")}),
            "pass_rate": round(len(kept) / len(cs), 3) if cs else 0,
            "calls": len(lg), "credits": sum(r.get("cost") or 0 for r in lg),
            "calls_by_level": dict(collections.Counter(r.get("level") for r in lg)),
            "credits_by_level": dict(sum((collections.Counter({r.get("level"): r.get("cost") or 0}) for r in lg),
                                         collections.Counter())),
            "secs_per_call": round(sum(r.get("secs") or 0 for r in lg) / len(lg), 2) if lg else 0,
            "reasons": dict(collections.Counter((c.get("reason") or "?") for c in cs if not c.get("ok")).most_common()),
            "kept_levels": dict(collections.Counter(p["level"] for p in ps_)),
            "markup": dict(collections.Counter("+".join(p.get("markup", [])) for p in ps_)),
            "main_types": dict(collections.Counter(x for p in ps_ for x in p.get("main_type", [])).most_common(12)),
            "also": dict(collections.Counter(x for p in ps_ for x in p.get("also", []))),
            "fields": {f: round(k / n, 3) for f, k in fields.most_common()},
            "gz_bytes_per_page": int(sum(p.get("gz_bytes") or 0 for p in ps_) / n) if ps_ else 0,
            "raw_bytes_per_page": int(sum(p.get("raw_bytes") or 0 for p in ps_) / n) if ps_ else 0,
            "by_source_type": {b: {"fetched": sum(1 for c in cs if c["wdc_type"] == b),
                                   "kept": sum(1 for c in kept if c["wdc_type"] == b)}
                               for b in sorted({c["wdc_type"] for c in cs})},
            "by_source_file": {b: {"fetched": sum(1 for c in cs if (c["src"].split(":")[0]) == b),
                                   "kept": sum(1 for c in kept if (c["src"].split(":")[0]) == b)}
                               for b in ("class", "mixed")},
            "extra": extra_stats(t, ps_, cs),
        }
    return out, ledger


def extra_stats(t, pages, checks):
    n = len(pages) or 1
    ex = [p.get("extra") or {} for p in pages]
    out = {"heading_names_entity": round(sum(1 for e in ex if e.get("heading") in ("h1", "title", "h1-part")) / n, 3)}
    if t == "business_place":
        out["signals"] = dict(collections.Counter(s for e in ex for s in e.get("signals", [])))
        out["kind"] = dict(collections.Counter(e.get("kind") for e in ex))
        out["local_business_typed"] = sum(1 for e in ex if e.get("local"))
        out["kept_showing_contact"] = round(sum(1 for e in ex if e.get("visible")) / n, 3)
        rej = [c.get("extra") or {} for c in checks if not c.get("ok") and (c.get("reason") or "").split(":")[0] in
               ("site-owner-org", "not-about-business", "embedded-org")]
        out["rejected_as_embedded"] = len(rej)
        out["rejected_showing_contact"] = round(sum(1 for e in rej if e.get("visible")) / len(rej), 3) if rej else None
    if t == "hotel":
        out["about"] = dict(collections.Counter(e.get("about") or "none" for e in ex))
        out["kept_showing_contact"] = round(sum(1 for e in ex if e.get("visible")) / n, 3)
    if t == "review_page":
        out["route"] = dict(collections.Counter(e.get("route") for e in ex))
        out["review_kind"] = dict(collections.Counter(e.get("review_kind") for e in ex))
        out["item_kind"] = dict(collections.Counter(e.get("item_kind") for e in ex))
        out["url_says_review"] = sum(1 for e in ex if e.get("url_says_review"))
        out["with_cart_control"] = sum(1 for e in ex if e.get("cart"))
        out["review_share_ge_30pct"] = sum(1 for e in ex if max(e.get("review_share") or 0, e.get("review_text_share") or 0) >= 0.3)
        out["review_share_ge_15pct"] = sum(1 for e in ex if max(e.get("review_share") or 0, e.get("review_text_share") or 0) >= 0.15)
        out["median_reviews_in_markup"] = sorted(e.get("reviews") or 0 for e in ex)[len(ex) // 2] if ex else 0
    if t == "discussion":
        out["kind"] = dict(collections.Counter(e.get("kind") for e in ex))
        out["author_on"] = dict(collections.Counter(e.get("author_on") for e in ex if e.get("kind") == "qa"))
    if t == "vehicle_ad":
        out["priced"] = sum(1 for e in ex if e.get("priced"))
    return out


def cmd_status(a):
    g, ledger = gather()
    for t in TYPES:
        r = g[t]
        print(f"{t:15s} candidates {r['candidates']:5d} fetched {r['fetched']:4d} kept {r['kept']:4d} hosts {r['hosts']:4d} "
              f"pass {r['pass_rate']:.0%} calls {r['calls']:5d} credits {r['credits']:6d}")
    print(f"ledger: {len(ledger)} calls, {sum(r.get('cost') or 0 for r in ledger)} credits; {free_gb():.2f} GB free")


def cmd_report(a):
    g, ledger = gather()
    hlog, hstats, rlog = load_jsonl(HARVEST_LOG), load_jsonl(os.path.join(WORK, "harvest_stats.jsonl")), load_jsonl(RUN_LOG)
    L = ["# Type seeds pilot", "", f"Folder: `{OUT}`", "",
         "| type | WDC source | candidates (domains) | fetched | kept | hosts | pass | calls | credits | top rejections |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for t in TYPES:
        r = g[t]
        src = ", ".join(f"{k} {n}" for k, n in sorted(r["sources"].items(), key=lambda kv: -kv[1]))
        top = ", ".join(f"{k} {n}" for k, n in list(r["reasons"].items())[:4])
        L.append(f"| {t} | {src} | {r['candidates']} ({r['candidate_domains']}) | {r['fetched']} | {r['kept']} | {r['hosts']} | "
                 f"{r['pass_rate']:.0%} | {r['calls']} | {r['credits']} | {top} |")
    L += ["", "## Fields the page markup provides (share of kept pages)", ""]
    for t in TYPES:
        r = g[t]
        L.append(f"- **{t}** ({r['kept']} pages; markup {r['markup']}; levels {r['kept_levels']}): "
                 + ", ".join(f"{f} {s:.0%}" for f, s in r["fields"].items()))
    L += ["", "## Per type detail", ""]
    for t in TYPES:
        r = g[t]
        L.append(f"- **{t}**: by source type {r['by_source_type']}; by source file {r['by_source_file']}; TLDs {r['tlds']}, "
                 f"languages {r['langs']}; also passes as {r['also']}; {r['extra']}")
    # throughput
    h_min = sum(x.get("minutes", 0) for x in hstats)
    h_lines, h_pages = sum(x.get("lines", 0) for x in hstats), sum(x.get("pages", 0) for x in hstats)
    h_cands = sum(g[t]["candidates"] for t in TYPES)
    r_secs = sum(x["secs"] for x in rlog)
    r_fetched = sum(sum(x["fetched"].values()) for x in rlog)
    calls, credits = len(ledger), sum(r.get("cost") or 0 for r in ledger)
    workers = max((x["workers"] for x in rlog), default=20)
    # calls per minute and slot, from the calls whose threads outnumbered the slots (the gate stayed full)
    sat = [x for x in rlog if x.get("threads", x["workers"]) > x["workers"] and x["secs"] > 60] or rlog
    slot_rate = sum(x["calls"] for x in sat) / (sum(x["secs"] for x in sat) / 60) / workers if sat and r_secs else 0
    tot_kept = sum(g[t]["kept"] for t in TYPES)
    tot_fetched = sum(g[t]["fetched"] for t in TYPES)
    gz = sum(g[t]["gz_bytes_per_page"] * g[t]["kept"] for t in TYPES)
    ok_streams = [x for x in hlog if not x.get("err")]
    thr = {"harvest_minutes": round(h_min, 2), "harvest_lines": h_lines, "harvest_pages": h_pages, "candidates": h_cands,
           "candidates_per_min": round(h_cands / h_min, 1) if h_min else 0,
           "wdc_streams_ok": len(ok_streams), "wdc_streams_refused": len(hlog) - len(ok_streams),
           "run_minutes": round(r_secs / 60, 2), "verdicts_per_min": round(r_fetched / (r_secs / 60), 1) if r_secs else 0,
           "kept_per_min": round(tot_kept / (r_secs / 60), 1) if r_secs else 0, "workers": workers,
           "calls": calls, "credits": credits, "calls_per_min_per_slot": round(slot_rate, 2),
           "calls_per_verdict": round(calls / tot_fetched, 2) if tot_fetched else 0,
           "html_bytes": gz, "gz_bytes_per_kept_page": int(gz / tot_kept) if tot_kept else 0}
    L += ["", "## Throughput", "", f"- harvest: {h_pages:,} WDC pages ({h_lines:,} quads) read in "
          f"{thr['harvest_minutes']} min -> {h_cands} candidates = {thr['candidates_per_min']}/min (capped per type, domain "
          f"and ending); WDC streams that worked {len(ok_streams)}, refused {len(hlog) - len(ok_streams)}",
          f"- run: {r_fetched} verdicts in {thr['run_minutes']} min at {workers} in flight = {thr['verdicts_per_min']} "
          f"verdicts/min, {thr['kept_per_min']} kept/min; {calls} calls ({thr['calls_per_verdict']} per verdict), "
          f"{credits} credits; {thr['calls_per_min_per_slot']} calls per minute and slot with the gate full",
          f"- kept HTML: {gz / 1e6:.1f} MB gzipped, {thr['gz_bytes_per_kept_page'] / 1e3:.0f} KB per page"]
    supply = load_jsonl(os.path.join(WORK, "supply.jsonl"))
    if supply:
        L += ["", "## Supply measured (whole files, no caps): domains with a usable detail page, per file", ""]
        for t in TYPES:
            per = {}
            for x in supply:
                per.update(x["per_type"].get(t, {}).get("usable_domains_by_file", {}))
            mixed = [n for k, n in per.items() if k.startswith("mixed:")]
            union = max((x["per_type"].get(t, {}).get("usable_domains_mixed_union", 0) for x in supply), default=0)
            cls = {k: n for k, n in per.items() if k.startswith("class:") and n >= 100}
            L.append(f"- **{t}**: mixed file {int(sum(mixed) / len(mixed)) if mixed else 0} (union of {len(mixed)} files {union}); "
                     f"class parts {cls or 'none measured'}")
    L += ["", "## 30,000 kept pages per type at 100 in flight (from the rates above)", "",
          "| type | candidates needed | calls | credits | hours at 100 in flight | disk (gz) |", "|---|---|---|---|---|---|"]
    proj = {}
    for t in TYPES:
        r = g[t]
        if not r["kept"]:
            L.append(f"| {t} | no kept page in the pilot | | | | |")
            continue
        need = 30000 / r["pass_rate"]
        c_calls = need * r["calls"] / r["fetched"]
        c_cred = need * r["credits"] / r["fetched"]
        hours = c_calls / (slot_rate * 100) / 60 if slot_rate else 0
        disk = 30000 * r["gz_bytes_per_page"]
        proj[t] = {"candidates": int(need), "calls": int(c_calls), "credits": int(c_cred), "hours": round(hours, 1),
                   "disk_gb": round(disk / 1e9, 2)}
        L.append(f"| {t} | {need:,.0f} | {c_calls:,.0f} | {c_cred:,.0f} | {hours:.1f} | {disk / 1e9:.1f} GB |")
    md = "\n".join(L) + "\n"
    with open(os.path.join(OUT, "report.md"), "w", encoding="utf-8") as f:
        f.write(md)
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"types": g, "throughput": thr, "projection_30k": proj, "harvest_stats": hstats, "run_log": rlog}, f, indent=1)
    print(md)


def cmd_refilter(a):
    """The current rules over the saved HTML of every kept page, without a fetch. A page that no longer passes leaves
    pages.jsonl (and html/) and gets a new checks row; the others get their fields and flags written again."""
    pages, keep, dropped, changed = load_jsonl(PAGES), [], collections.Counter(), 0
    for p in pages:
        path = os.path.join(OUT, p["html"])
        try:
            raw = ps.decode(gzip.decompress(open(path, "rb").read()), p.get("ctype", ""))
        except OSError:
            dropped[(p["type"], "html-missing")] += 1
            continue
        v = check_type(raw, p["url"], p["final_url"], p["type"])
        if v["ok"]:
            changed += (p.get("fields") != v["fields"]) or (p.get("extra") != v["extra"])
            p.update(lang=v["lang"], markup=v["markup"], main_type=v["main_type"], fields=v["fields"], also=v["also"], extra=v["extra"])
            keep.append(p)
            continue
        dropped[(p["type"], v["reason"])] += 1
        if not a.dry:
            ps.append(CHECKS, {"type": p["type"], "url": p["url"], "final_url": p["final_url"], "host": p["host"],
                               "domain": p["domain"], "tld": p["tld"], "wdc_type": p.get("wdc_type", ""), "src": "refilter",
                               "ok": False, "level": p["level"], "status": 200, "tries": [], "cost": 0,
                               "reason": "refilter:" + v["reason"], "extra": v["extra"], "checked_at": ps.now(),
                               "rules": RULES})
            os.remove(path)
    if not a.dry:
        with open(PAGES + ".tmp", "w", encoding="utf-8") as f:
            for p in keep:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
        os.replace(PAGES + ".tmp", PAGES)
    print(f"refilter{' (dry)' if a.dry else ''}: {len(pages)} kept pages checked again, {len(keep)} still pass, "
          f"{changed} with changed fields or flags; dropped {dict(dropped)}")


def cmd_check(a):
    """One URL through the ladder; prints the verdict's flags and field names (no page text)."""
    ps.GATE.set(2)
    if not ps.secret("SCRAPE_DO_TOKEN"):
        sys.exit("SCRAPE_DO_TOKEN not found")
    resp, v, level, tries, cost = fetch_typed(a.url, a.type, "check:" + a.type)
    out = {"status": resp["status"], "level": level, "tries": tries, "credits": cost,
           "verdict": {k: v[k] for k in ("ok", "reason", "thin", "lang", "markup", "main_type", "fields", "n_main", "also",
                                         "extra")} if v else None}
    if a.explain and v:
        out["entities"] = check_type(ps.decode(resp["body"], resp["ctype"]), a.url, resp["final"], a.type, True).get("entities")
    print(json.dumps(out, indent=None if a.explain else 1))


# ------------------------------------------------------------------------------------------------ selftest

def _page(ld="", body="", title="T", h1=""):
    filler = " ".join(f'<a href="/x{i}">link {i}</a> lorem ipsum dolor sit amet consectetur' for i in range(40))
    return (f"<!doctype html><html lang='en'><head><title>{title}</title>"
            f"<script type='application/ld+json'>{ld}</script></head><body><h1>{h1}</h1>{body}<p>{filler}</p></body></html>")


def cmd_selftest(a):
    org = '{"@type":"Organization","@id":"https://s.com/#org","name":"Acme Tools","url":"https://s.com/","telephone":"+1 555 010 9999","address":{"@type":"PostalAddress","streetAddress":"1 Main St","postalCode":"90210"}}'
    rv = ",".join('{"@type":"Review","author":{"@type":"Person","name":"A%d"},"reviewBody":"good %d","reviewRating":{"@type":"Rating","ratingValue":5}}' % (i, i) for i in range(4))
    blocks = "".join(f'<div class="review-item">{"very nice place would come again " * 3}{i}</div>' for i in range(4))
    cases = [
        ("article", "https://s.com/news/a-story", _page('{"@context":"https://schema.org","@graph":[{"@type":"NewsArticle","headline":"A story","datePublished":"2026-01-01","author":{"@id":"#p"},"publisher":{"@id":"https://s.com/#org"}},{"@type":"Person","@id":"#p","name":"X"},%s]}' % org, h1="A story"), True, ""),
        ("article", "https://s.com/news/", _page('[%s]' % ",".join('{"@type":"BlogPosting","headline":"Post %d","datePublished":"2026-01-0%d"}' % (i, i) for i in range(1, 5)), h1="News"), False, "listing"),
        ("article", "https://s.com/", _page('{"@type":"Article","headline":"A","datePublished":"2026"}', h1="A"), False, "home"),
        ("job_posting", "https://s.com/jobs/123", _page('{"@type":"JobPosting","title":"Welder","datePosted":"2026-01-01","hiringOrganization":{"@type":"Organization","name":"Acme"}}', h1="Welder"), True, ""),
        ("job_posting", "https://s.com/jobs/124", _page('{"@type":"JobPosting","title":"Welder"}', h1="Welder"), False, "no-org-or-date"),
        ("vehicle_ad", "https://s.com/cars/1", _page('{"@type":["Product","Car"],"name":"VW Golf","mileageFromOdometer":{"@type":"QuantitativeValue","value":90000},"offers":{"@type":"Offer","price":"9500","priceCurrency":"EUR"}}', h1="VW Golf"), True, ""),
        ("vehicle_ad", "https://s.com/cars/2", _page('{"@type":"Product","name":"VW Golf","vehicleIdentificationNumber":"WVW123","offers":{"@type":"Offer","price":"9500"}}', h1="VW Golf"), True, ""),
        ("vehicle_ad", "https://s.com/p/drill", _page('{"@type":"Product","name":"Drill","offers":{"@type":"Offer","price":"95"}}', h1="Drill"), False, "type-absent"),
        ("hotel", "https://s.com/hotels/grand", _page('{"@type":"Hotel","name":"Grand","address":{"@type":"PostalAddress","addressLocality":"Rome"}}', h1="Grand"), True, ""),
        ("hotel", "https://s.com/hotels/grand2", _page('{"@type":"Hotel","name":"Grand"}', h1="Grand"), False, "no-address"),
        ("business_place", "https://dir.com/biz/joes-plumbing", _page('{"@type":"Plumber","name":"Joes Plumbing","telephone":"+1 555 010 1234","url":"https://joes.example"}', h1="Joes Plumbing", body="<p>Call 555 010 1234</p>"), True, ""),
        ("business_place", "https://s.com/p/drill", _page('[%s,{"@type":"Product","name":"Acme Tools Drill","offers":{"@type":"Offer","price":"95"}}]' % org, h1="Acme Tools Drill"), False, "embedded-org:product"),
        ("business_place", "https://s.com/blog/how-to-drill", _page('{"@graph":[%s,{"@type":"WebSite","publisher":{"@id":"https://s.com/#org"}}]}' % org, h1="How to drill a hole"), False, "site-owner-org"),
        ("business_place", "https://s.com/contact", _page('{"@graph":[%s,{"@type":"WebSite","publisher":{"@id":"https://s.com/#org"}}]}' % org, h1="Contact us"), True, ""),
        ("review_page", "https://r.com/reviews/acme", _page('{"@type":"LocalBusiness","name":"Acme","aggregateRating":{"@type":"AggregateRating","ratingValue":4.5,"reviewCount":12},"review":[%s]}' % rv, h1="Acme reviews"), True, ""),
        ("review_page", "https://r.com/company/acme", _page('{"@type":"Organization","name":"Acme","aggregateRating":{"@type":"AggregateRating","ratingValue":4.5,"reviewCount":12}}', h1="Acme", body=blocks), True, ""),
        ("review_page", "https://s.com/p/drill", _page('{"@type":"Product","name":"Drill","offers":{"@type":"Offer","price":"95"},"review":[%s]}' % rv, h1="Drill", body='<button class="add-to-cart">Add to cart</button>'), False, "shop-product-page"),
        ("business_place", "https://dir.com/list/plumbers-in-town", _page('{"@type":"Plumber","name":"Joes Plumbing","telephone":"+1 555 010 1234","url":"https://joes.example"}', h1="Plumbers in town"), False, "not-about-business"),
        ("review_page", "https://s.com/blog/how-to-insure", _page('{"@type":"InsuranceAgency","name":"Acme Insurance","review":[%s]}' % rv, h1="How to insure a car"), False, "reviews-not-page-subject"),
        ("event", "https://s.com/events/fair", _page('{"@type":"MusicEvent","name":"Fair","startDate":"2027-01-01","location":{"@type":"Place","name":"Hall","address":"Rome"}}', h1="Fair"), True, ""),
        ("event", "https://s.com/events/", _page('[%s]' % ",".join('{"@type":"Event","name":"E%d","startDate":"2027-01-01","location":"Rome"}' % i for i in range(4)), h1="Events"), False, "listing"),
        ("discussion", "https://f.com/t/how-to/12", _page('{"@type":"DiscussionForumPosting","headline":"How to","author":{"@type":"Person","name":"u1"},"text":"hello"}', h1="How to"), True, ""),
        ("discussion", "https://f.com/q/12", _page('{"@type":"QAPage","mainEntity":{"@type":"Question","name":"Why?","text":"why","author":{"@type":"Person","name":"u"},"answerCount":1,"acceptedAnswer":{"@type":"Answer","text":"because"}}}', h1="Why?"), True, ""),
        ("discussion", "https://f.com/faq", _page('{"@type":"FAQPage","mainEntity":[{"@type":"Question","name":"Why?","acceptedAnswer":{"@type":"Answer","text":"because"}}]}', h1="FAQ"), False, "faq-page"),
        ("hotel", "https://s.com/hotels/micro", _page(body='<div itemscope itemtype="https://schema.org/Hotel"><span itemprop="name">Grand</span><div itemprop="address" itemscope itemtype="https://schema.org/PostalAddress"><span itemprop="addressLocality">Rome</span></div></div>', h1="Grand"), True, ""),
    ]
    bad = 0
    for typ, url, raw, want, why in cases:
        v = check_type(raw, url, url, typ)
        good = v["ok"] == want and (want or v["reason"] == why)
        bad += not good
        print(f"{'ok  ' if good else 'FAIL'} {typ:15s} want {'keep' if want else why:22s} got {'keep' if v['ok'] else v['reason']:22s} "
              f"markup {v['markup']} fields {len(v['fields'])} also {v['also']}")
    print(f"{len(cases) - bad}/{len(cases)} cases as expected")
    sys.exit(1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("harvest")
    h.add_argument("--types", default="all")
    h.add_argument("--per-type", type=int, default=1500, help="candidate URLs per type that are plenty")
    h.add_argument("--hosts", type=int, default=800, help="registrable domains per type that are plenty")
    h.add_argument("--per-host", type=int, default=3)
    h.add_argument("--class-parts", type=int, default=2, help="part files to stream per class that has class-specific files")
    h.add_argument("--mixed-files", type=int, default=30, help="files of the mixed JSON-LD dump to stream at most")
    h.add_argument("--threads", type=int, default=2, help="parallel WDC streams (15 Dec 2026: the server answered 429 "
                                                          "to a third stream; a refused stream waits and tries again)")
    h.add_argument("--max-minutes", type=float, default=10)
    h.add_argument("--seed", type=int, default=1215)
    h.add_argument("--measure", action="store_true", help="count the supply only (whole files, no caps, no candidate "
                                                          "written): usable detail pages and domains per type and file")
    r = sub.add_parser("run")
    r.add_argument("--types", default="all")
    r.add_argument("--keep", type=int, default=150, help="kept pages per type")
    r.add_argument("--max-fetch", type=int, default=600, help="verdicts per type at most")
    r.add_argument("--workers", type=int, default=20, help="Scrape.do calls in flight at most (the gate)")
    r.add_argument("--threads", type=int, default=0, help="worker threads (default 1.5 x workers; each waits on the gate)")
    r.add_argument("--per-host-keep", type=int, default=2, help="kept pages per registrable domain at most")
    r.add_argument("--reviews-allow-shop", action="store_true", help="review_page: also keep shop product pages with reviews")
    r.add_argument("--save-rejects", default="", help="types whose rejected pages (with a verdict) are also saved, "
                                                      "under work/rejects/, to review a rule without fetching again")
    r.add_argument("--rejects-cap", type=int, default=120, help="rejected pages saved per type and call at most")
    r.add_argument("--seed", type=int, default=1215)
    sub.add_parser("status")
    sub.add_parser("report")
    c = sub.add_parser("check")
    c.add_argument("--type", required=True, choices=TYPES)
    c.add_argument("--url", required=True)
    c.add_argument("--explain", action="store_true", help="also list the page's typed nodes (types and property names only)")
    sub.add_parser("selftest")
    rf = sub.add_parser("refilter")
    rf.add_argument("--dry", action="store_true", help="count only, write nothing")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.cmd != "selftest":
        os.makedirs(WORK, exist_ok=True)
    {"harvest": cmd_harvest, "run": cmd_run, "status": cmd_status, "report": cmd_report, "check": cmd_check,
     "selftest": cmd_selftest, "refilter": cmd_refilter}[a.cmd](a)


if __name__ == "__main__":
    main()
