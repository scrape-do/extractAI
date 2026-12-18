"""Seed list of e-commerce domains with product URLs verified today, for retraining Laya's product model.

Output folder (OUT: env SEEDS_OUT, default <run>/product_seeds_2026-11-24, where <run> is SCRAPE_AI_RUN from the
environment or the repo's .env, else <repo>/data/run):
  ecommerce_domains.csv       one row per verified e-commerce domain, up to 3 verified product URLs each
  ecommerce_product_urls.csv  one row per verified URL
  stats.json, README.md       counts by language, country, platform, label source, fetch level; drops; credits
  ledger.jsonl                every Scrape.do call: url, level, status, cost (the scrape.do-request-cost header)
  html/                       gzipped HTML of the verified pages (capped at HTML_CAP bytes)
  work/                       resumable state: domains.jsonl (one line per finished domain), checks.jsonl (one line
                              per URL verdict), candidate files of the harvests, run.log, concurrency.txt, STOP

Subcommands (from the repo root: .venv\\Scripts\\python.exe -I corpus_tools/product_seeds.py <cmd>):
  holdouts   registrable domains of every held-out set (docs/TRAINING.md split rules) -> work/holdouts.json
  harvest    stream more Web Data Commons Product parts (Oct 2024), keep detail pages on country-code TLDs,
             capped per host and per TLD -> work/cands_wdc_ext.jsonl (one part at a time, resumable)
  crux       popular sites per country from the Chrome UX Report lists -> work/cands_crux.jsonl (no URLs yet:
             the run finds product URLs from the home page, products.json or the sitemaps)
  run        verify candidates domain by domain through Scrape.do; finished domains are skipped on a restart
             and every URL verdict is cached, so a crash loses only the domains in flight
  export     write the CSVs, stats.json and README.md from work/
  recheck    draw N verified domains at random, fetch product_url_1 again, report how many still pass
  status     one-line progress

The check for one URL (check_page): fetched through Scrape.do today (plain, then render for a thin JavaScript shell,
super for a block page, super+render last); final status 200 with HTML on the same registrable domain; not the home
page, a search page, an error, parked, login, age-gate or bot-check page; exactly one product declared (JSON-LD or
microdata Product with a name and a price above 0, or og:type product with price meta), not many (3+ distinct
products, or a list of products and no single main one); no non-shop main entity (event, job, real estate, travel,
recipe, software, vehicle); and a shop signal in the HTML (cart, basket, checkout in any of ~30 languages, or a shop
platform). A page without structured data passes only on strong signals (one h1, a price near it, an add-to-cart
control) and is marked label_source "none".

Every Scrape.do call is logged to the ledger.
The token is read through autoparser/core/secrets_env.py and never printed; errors are logged by type only.
"""
import argparse
import collections
import concurrent.futures as cf
import csv
import datetime as dt
import gzip
import hashlib
import html as htmllib
import io
import json
import os
import random
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request

import httpx
from lxml import etree, html as lhtml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "autoparser"))
sys.path.insert(0, os.path.join(REPO, "listing"))
from core.secrets_env import secret  # noqa: E402
import guard  # noqa: E402

RUN = secret("SCRAPE_AI_RUN") or os.path.join(REPO, "data", "run")   # the run folder: environment, then .env
OUT = os.environ.get("SEEDS_OUT") or os.path.join(RUN, "product_seeds_2026-11-24")
WORK = os.path.join(OUT, "work")
HTML_DIR = os.path.join(OUT, "html")
LEDGER = os.path.join(OUT, "ledger.jsonl")
DOMAINS = os.path.join(WORK, "domains.jsonl")
CHECKS = os.path.join(WORK, "checks.jsonl")
CONC_FILE = os.path.join(WORK, "concurrency.txt")
STOP_FILE = os.path.join(WORK, "STOP")
HOLDOUTS = os.path.join(WORK, "holdouts.json")
HTML_CAP = float(os.environ.get("SEEDS_HTML_CAP", 2.8e9))  # bytes of gzipped pages kept; a second harvest raises it
MIN_C, MIN_D, MIN_D_HTML = 2.0e9, 4.0e9, 6.0e9
API = "https://api.scrape.do/"
LEVELS = {"plain": {}, "render": {"render": "true"}, "super": {"super": "true"},
          "super+render": {"super": "true", "render": "true"}}
RANK = {"plain": 0, "render": 1, "super": 2, "super+render": 3}
NEXT_BLOCK = {"plain": "super", "render": "super+render", "super": "super+render", "super+render": None}
NEXT_THIN = {"plain": "render", "render": None, "super": "super+render", "super+render": None}
DEFAULT_INPUTS = [(os.path.join(RUN, "prod", "urls_wdc_product.jsonl"), "wdc-2024"),
                  (os.path.join(RUN, "pod_keep", "prod2", "urls.jsonl"), "wdc-2024")]


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ domains, countries

import tldextract  # noqa: E402

_TLDX = tldextract.TLDExtract(suffix_list_urls=(), include_psl_private_domains=True)


def host_of(url):
    try:
        h = (urllib.parse.urlsplit(url).hostname or "").lower().strip(".")
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def reg_domain(host_or_url):
    h = host_of(host_or_url) if "://" in host_or_url else host_or_url.lower().strip(".")
    h = h[4:] if h.startswith("www.") else h
    e = _TLDX(h)
    return f"{e.domain}.{e.suffix}" if e.domain and e.suffix else h


def tld_of(domain):
    return domain.rsplit(".", 1)[-1]


GENERIC_CC = set("io co me tv ai ly fm gg to cc ws la nu tk sh ac vc ag gd ms st su bz cx ml ga cf gq tf eu "
                 "im ps fo gy mu nf pw sc vu ki je".split())
GENERIC = set("com net org info biz us edu gov mil int app dev xyz online site website top club life live world "
              "shop store tech space fun pro name mobi asia blog global store design art agency boutique "
              "fashion clothing jewelry beauty market sale deals".split())
ENGLISH_CC = set("uk au ca nz ie za sg ph ng ke gh jm tt".split())
CC_FIX = {"uk": "GB", "el": "GR"}
CURRENCY_CC = {"GBP": "GB", "JPY": "JP", "KRW": "KR", "CNY": "CN", "RMB": "CN", "INR": "IN", "BRL": "BR", "MXN": "MX",
               "TRY": "TR", "TL": "TR", "RUB": "RU", "RUR": "RU", "UAH": "UA", "PLN": "PL", "CZK": "CZ", "HUF": "HU",
               "RON": "RO", "SEK": "SE", "DKK": "DK", "NOK": "NO", "CHF": "CH", "ILS": "IL", "NIS": "IL", "SAR": "SA",
               "AED": "AE", "EGP": "EG", "IDR": "ID", "VND": "VN", "THB": "TH", "MYR": "MY", "PHP": "PH", "SGD": "SG",
               "NZD": "NZ", "ZAR": "ZA", "NGN": "NG", "KES": "KE", "ARS": "AR", "CLP": "CL", "COP": "CO", "PEN": "PE",
               "BGN": "BG", "RSD": "RS", "HKD": "HK", "TWD": "TW", "PKR": "PK", "BDT": "BD", "LKR": "LK", "KZT": "KZ",
               "GEL": "GE", "CAD": "CA", "AUD": "AU", "ISK": "IS", "MAD": "MA", "DZD": "DZ", "TND": "TN", "QAR": "QA",
               "KWD": "KW", "BHD": "BH", "OMR": "OM", "JOD": "JO", "BYN": "BY", "MDL": "MD", "AMD": "AM", "AZN": "AZ",
               "UYU": "UY", "PYG": "PY", "BOB": "BO", "CRC": "CR", "GTQ": "GT", "DOP": "DO", "UZS": "UZ", "MNT": "MN",
               "NPR": "NP", "MKD": "MK", "BAM": "BA", "ALL": "AL", "HRK": "HR"}
EUR_LANG = {"de": "DE", "fr": "FR", "it": "IT", "es": "ES", "nl": "NL", "pt": "PT", "el": "GR", "fi": "FI", "et": "EE",
            "lv": "LV", "lt": "LT", "sk": "SK", "sl": "SI", "hr": "HR", "mt": "MT", "ga": "IE", "lb": "LU"}


def country_of(tld, currency, lang, region):
    """(country, source). ccTLD first, then a one-country currency, then the page's locale region, then EUR/USD by
    language. Empty when none of them decides."""
    t = (tld or "").lower()
    if len(t) == 2 and t not in GENERIC_CC:
        return CC_FIX.get(t, t.upper()), "tld"
    cur = (currency or "").upper()
    if cur in CURRENCY_CC:
        return CURRENCY_CC[cur], "currency"
    if region and len(region) == 2 and region.isalpha() and not (region.upper() == "US" and cur not in ("", "USD")):
        return region.upper(), "page-locale"
    if cur == "EUR" and lang in EUR_LANG:
        return EUR_LANG[lang], "currency+language"
    if cur == "USD" and lang == "en":
        return "US", "currency+language"
    return "", ""


# ------------------------------------------------------------------------------------------------ language

STOP = {
    "en": "the and with for you your this our are from all shipping add cart more free product".split(),
    "de": "und der die das mit für ist nicht sie auf den ein eine zum versand warenkorb oder auch".split(),
    "fr": "le la les et des une pour avec vous est sur du dans livraison panier plus votre nous".split(),
    "es": "el los las y para con una por del envío carrito más tu su como productos gratis".split(),
    "pt": "o os e para com uma por do da não frete carrinho você seu produtos mais grátis".split(),
    "it": "il gli e di per con una del della che non spedizione carrello sono prodotti tutti".split(),
    "nl": "de het een en van voor met niet op je uw bij verzending winkelwagen zijn wij ook".split(),
    "pl": "i w z na do nie się jest dla oraz od koszyk dostawa produkt cena lub".split(),
    "tr": "ve bir bu ile için ürün sepet kargo sepete ücretsiz tüm değil olarak ürünler".split(),
    "cs": "a je na se v z do pro nebo košík doprava cena které jsou zboží".split(),
    "sk": "a je na sa v z do pre alebo košík doprava cena ktoré sú tovar".split(),
    "ro": "și de la în cu pentru pe din este coș livrare produs produse nu sau".split(),
    "hu": "és a az egy hogy nem kosár szállítás termék ingyenes vagy is ez meg van".split(),
    "sv": "och att det för med är på av som varukorg frakt inte till din".split(),
    "da": "og at det for med er på af til kurv fragt ikke din du købe".split(),
    "no": "og at det for med er på av til handlekurv frakt ikke din du kjøp".split(),
    "fi": "ja on ei se että tai kanssa ostoskori toimitus tuote hinta kaikki myös sekä".split(),
    "et": "ja on ei see et või ostukorv tarne toode hind kõik ka oma tasuta".split(),
    "lv": "un ir ar uz par no vai grozs piegāde cena produkts visi".split(),
    "lt": "ir su į kad ar nuo iš krepšelis pristatymas kaina prekė visos už".split(),
    "sl": "in je na za se z v ali košarica dostava cena izdelek brezplačna".split(),
    "hr": "i je na za se u s ili košarica dostava cijena proizvod besplatna".split(),
    "id": "dan yang di untuk dengan ini ke dari keranjang pengiriman harga produk tidak kami anda".split(),
    "vi": "và của có cho với các không được giỏ hàng giá sản phẩm mua người".split(),
    "ca": "els les i per amb del que enviament cistella més".split(),
    "sq": "dhe të në për me një është shportë çmimi".split(),
}
STOP_SETS = {k: set(v) for k, v in STOP.items()}
WORD = re.compile(r"[^\W\d_]+", re.U)


def script_lang(text):
    """Language from the writing system when it is not Latin, else None."""
    c = collections.Counter()
    for ch in text[:6000]:
        o = ord(ch)
        if o < 0x250:
            if ch.isalpha():
                c["latin"] += 1
        elif 0x400 <= o <= 0x4FF:
            c["cyr"] += 1
        elif 0x370 <= o <= 0x3FF:
            c["el"] += 1
        elif 0x600 <= o <= 0x6FF or 0x750 <= o <= 0x77F:
            c["ar"] += 1
        elif 0x590 <= o <= 0x5FF:
            c["he"] += 1
        elif 0x900 <= o <= 0x97F:
            c["hi"] += 1
        elif 0x980 <= o <= 0x9FF:
            c["bn"] += 1
        elif 0xA80 <= o <= 0xAFF:
            c["gu"] += 1
        elif 0xA00 <= o <= 0xA7F:
            c["pa"] += 1
        elif 0xB80 <= o <= 0xBFF:
            c["ta"] += 1
        elif 0xC00 <= o <= 0xC7F:
            c["te"] += 1
        elif 0xC80 <= o <= 0xCFF:
            c["kn"] += 1
        elif 0xD00 <= o <= 0xD7F:
            c["ml"] += 1
        elif 0xD80 <= o <= 0xDFF:
            c["si"] += 1
        elif 0xE00 <= o <= 0xE7F:
            c["th"] += 1
        elif 0xE80 <= o <= 0xEFF:
            c["lo"] += 1
        elif 0x1000 <= o <= 0x109F:
            c["my"] += 1
        elif 0x1780 <= o <= 0x17FF:
            c["km"] += 1
        elif 0x10A0 <= o <= 0x10FF:
            c["ka"] += 1
        elif 0x530 <= o <= 0x58F:
            c["hy"] += 1
        elif 0x1200 <= o <= 0x137F:
            c["am"] += 1
        elif 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF:
            c["ko"] += 1
        elif 0x3040 <= o <= 0x30FF:
            c["kana"] += 1
        elif 0x4E00 <= o <= 0x9FFF:
            c["han"] += 1
    if not c:
        return None
    top, n = c.most_common(1)[0]
    cjk = c["kana"] + c["han"]
    if cjk >= 30 and cjk >= c["latin"] * 0.5:
        return "ja" if c["kana"] >= max(5, cjk * 0.05) else "zh"
    if top == "latin" or n < 30:
        return None
    if top == "cyr":
        t = text[:6000]
        if re.search(r"[әғқңөұүһ]", t) and len(re.findall(r"[әғқңөұүһ]", t)) > 5:
            return "kk"
        if len(re.findall(r"[ієїґ]", t)) > 5:
            return "uk"
        if len(re.findall(r"[ђјљњћџ]", t)) > 5:
            return "sr"
        if len(re.findall(r"[ѓќѕ]", t)) > 3:
            return "mk"
        if "ў" in t:
            return "be"
        if len(re.findall(r"ъ", t)) > 5 and len(re.findall(r"[ыэ]", t)) < 3:
            return "bg"
        return "ru"
    if top == "ar":
        t = text[:6000]
        if len(re.findall(r"[ٹڈڑےں]", t)) > 5:
            return "ur"
        if len(re.findall(r"[پچژگ]", t)) > 5 and len(re.findall(r"ی", t)) > 5:
            return "fa"
        return "ar"
    return {"kana": "ja", "han": "zh"}.get(top, top)


def stop_lang(text):
    """(lang, hits, second-best hits) from stop-word counts over Latin-script text."""
    words = WORD.findall(text[:12000].lower())
    if len(words) < 20:
        return None, 0, 0
    sc = collections.Counter()
    for w in words:
        for lg, s in STOP_SETS.items():
            if w in s:
                sc[lg] += 1
    if not sc:
        return None, 0, 0
    (l1, n1), *rest = sc.most_common(2)
    return l1, n1, (rest[0][1] if rest else 0)


def norm_lang(v):
    v = (v or "").strip().replace("_", "-").lower()
    m = re.match(r"^([a-z]{2,3})(?:-([a-z]{2,4}))?", v)
    if not m:
        return "", ""
    lg, reg = m.group(1), (m.group(2) or "")
    lg = {"iw": "he", "in": "id", "nb": "no", "nn": "no", "ji": "yi", "jw": "jv", "zh": "zh", "fil": "tl",
          "gr": "el", "jp": "ja", "kr": "ko", "cz": "cs", "dk": "da", "se": "sv", "ua": "uk", "eng": "en",
          "ger": "de", "deu": "de", "fra": "fr", "fre": "fr", "spa": "es", "ita": "it", "rus": "ru"}.get(lg, lg)
    reg = reg.upper() if len(reg) == 2 else ""
    return lg, reg


def detect_lang(doc, text):
    """(lang, source, region). <html lang> first; overruled when the text's script or stop words clearly say another
    language (an English default left in a theme), else the text alone."""
    attr = ""
    for xp in ("/html/@lang", "/html/@xml:lang", "//meta[@http-equiv='content-language' or @http-equiv='Content-Language']/@content"):
        try:
            v = doc.xpath(xp)
        except Exception:
            v = None
        if v:
            attr = str(v[0])
            break
    lg, reg = norm_lang(attr)
    if not reg:
        loc = doc.xpath("//meta[@property='og:locale']/@content")
        if loc:
            reg = norm_lang(str(loc[0]))[1]
    sl = script_lang(text)
    if sl:
        if lg and lg == sl:
            return lg, "html-lang", reg
        if lg in ("sr", "bs", "hr", "mk", "bg", "ru", "uk", "be", "kk") and sl in ("ru", "sr", "mk", "bg", "uk", "be", "kk"):
            return lg, "html-lang", reg  # Cyrillic splits from letters are weaker than the declared language
        if lg in ("ar", "fa", "ur") and sl in ("ar", "fa", "ur"):
            return lg, "html-lang", reg
        if lg in ("hi", "mr", "ne", "sa") and sl == "hi":
            return lg, "html-lang", reg
        return sl, "text-script", reg
    tl, n1, n2 = stop_lang(text)
    if lg and len(lg) == 2:
        if lg == "en" and tl and tl != "en" and n1 >= 15 and n1 >= 3 * max(n2, 1) / 2 and n1 >= 3 * STOP_SETS_EN_HITS(text):
            return tl, "text-words", reg
        return lg, "html-lang", reg
    if tl and n1 >= 6 and n1 >= 1.3 * max(n2, 1):
        return tl, "text-words", reg
    return (lg or ""), ("html-lang" if lg else ""), reg


def STOP_SETS_EN_HITS(text):
    return sum(1 for w in WORD.findall(text[:12000].lower()) if w in STOP_SETS["en"])


# ------------------------------------------------------------------------------------------------ platform

PLATFORMS = [
    ("Shopify", r"cdn\.shopify\.com|shopify\.theme|shopify-section|myshopify\.com"),
    ("Salesforce Commerce", r"/on/demandware\.(?:static|store)|demandware\.edgesuite|dwanalytics"),
    ("SAP Commerce", r"/_ui/responsive/|hybris|/medias/sys_master"),
    ("HCL Commerce", r"/wcsstore/"),
    ("VTEX", r"vteximg\.com|vtexassets\.com|vtex\.com\.br|\.vtexcommercestable|vtex-render"),
    ("Magento", r"mage/cookies|magento_|data-mage-init|/static/version\d+/frontend/|skin/frontend/|mage\.cookies|magento"),
    ("BigCommerce", r"cdn\d*\.bigcommerce\.com|bigcommerce"),
    ("thirty bees", r"thirtybees|thirty bees"),
    ("PrestaShop", r"var prestashop\s*=|prestashop|/modules/ps_"),
    ("Shopware", r"shopware|/bundles/storefront/|/theme/[0-9a-f]{32}/"),
    ("OpenCart", r"catalog/view/(?:theme|javascript)|route=product/product|opencart"),
    ("WooCommerce", r"/wp-content/plugins/woocommerce|woocommerce"),
    ("Wix", r"static\.wixstatic\.com|wix-warmup-data|_wixcss|wixstores"),
    ("Squarespace", r"static1\.squarespace\.com|squarespace"),
    ("Ecwid", r"ecwid"),
    ("Tiendanube", r"tiendanube|nuvemshop|d26lpennugtm8s\.cloudfront\.net|mitiendanube"),
    ("Ticimax", r"ticimax"),
    ("IdeaSoft", r"ideasoft|myideasoft"),
    ("T-Soft", r"tsoft|t-soft"),
    ("1C-Bitrix", r"/bitrix/(?:js|templates|cache|components)|bx-core|bxsession|bitrix"),
    ("InSales", r"insales"),
    ("Tilda", r"tildacdn|tilda\.ws|tilda-blocks"),
    ("Shoper", r"shoper\.pl|shoper"),
    ("IdoSell", r"idosell|iai-shop|iai_ajax"),
    ("Shoptet", r"shoptet"),
    ("Lightspeed", r"webshopapp\.com|lightspeedhq|seoshop"),
    ("JTL-Shop", r"jtl-shop|jtlshop|jtl_token"),
    ("Gambio", r"gambio"),
    ("plentymarkets", r"plentymarkets|plenty-"),
    ("OXID", r"oxid(?:esales)?"),
    ("CS-Cart", r"cs-cart|cscart|tygh"),
    ("nopCommerce", r"nopcommerce"),
    ("Zen Cart", r"zen-cart|zencart"),
    ("osCommerce", r"oscommerce"),
    ("Volusion", r"volusion"),
    ("Shift4Shop", r"3dcart|shift4shop"),
    ("Big Cartel", r"bigcartel"),
    ("Salla", r"salla\.(?:sa|network)|cdn\.salla"),
    ("Zid", r"zid\.store|zidship|zid\.sa"),
    ("YouCan", r"youcan\.shop"),
    ("Dukaan", r"mydukaan|dukaan"),
    ("Shopline", r"shoplineapp|shopline"),
    ("Cafe24", r"cafe24"),
    ("Makeshop", r"makeshop"),
    ("Godomall", r"godomall|godo\.co\.kr"),
    ("Imweb", r"imweb"),
    ("Color Me Shop", r"shop-pro\.jp|colorme"),
    ("BASE", r"thebase\.in|base\.shop|baseec"),
    ("STORES", r"stores\.jp"),
    ("Loja Integrada", r"lojaintegrada"),
    ("Tray", r"tray\.com\.br|traycdn"),
    ("Wake", r"fbits|wake\.tech"),
    ("Jumpseller", r"jumpseller"),
    ("Webflow", r"webflow"),
    ("Weebly/Square", r"editmysite|weebly|squareup\.com|square\.site"),
    ("GoDaddy", r"img1\.wsimg\.com|godaddy"),
    ("Jimdo", r"jimdo"),
    ("Webnode", r"webnode"),
    ("Sylius", r"sylius"),
    ("Spree", r"spree"),
    ("VirtueMart", r"virtuemart"),
    ("HikaShop", r"hikashop"),
    ("Drupal Commerce", r"drupal-commerce|commerce-product"),
]
PLATFORMS_RE = [(n, re.compile(p, re.I)) for n, p in PLATFORMS]
SHOP_PLATFORMS = {n for n, _ in PLATFORMS} - {"Webflow", "GoDaddy", "Jimdo", "Webnode", "Squarespace", "Wix", "Tilda"}


def platform_of(raw):
    s = raw[:600000]
    for name, rx in PLATFORMS_RE:
        if rx.search(s):
            return name
    return "custom"


# ------------------------------------------------------------------------------------------------ page check

CART_RE = re.compile(
    r"add[-_ ]?to[-_ ]?(?:cart|bag|basket)|addtocart|/cart\b|cart[-_]?(?:count|drawer|icon|link|button|items|total)|"
    r"mini-?cart|shopping[-_ ]?(?:cart|bag|basket)|\bbasket\b|checkout|warenkorb|panier|carrito|carrinho|carrello|"
    r"winkelwagen|winkelmand|koszyk|sepet|корзин|кошик|košík|košar|coș|cosul|καλάθι|kosár|varukorg|indkøbskurv|"
    r"handlekurv|ostoskori|ostukorv|krepšel|grozs|カート|買い物かご|장바구니|购物车|購物車|سلة|العربة|עגלת|סל קניות|"
    r"कार्ट|keranjang|troli|giỏ hàng|ตะกร้า|cesta de compra|kurv\b|handlevogn|ostoskor", re.I)
ADD_RE = re.compile(
    r"add[-_ ]?to[-_ ]?(?:cart|bag|basket)|addtocart|add_to_cart|in den warenkorb|ajouter au panier|añadir al carrito|"
    r"agregar al carrito|adicionar ao carrinho|aggiungi al carrello|in winkelwagen|toevoegen aan winkel|do koszyka|"
    r"sepete ekle|в корзину|до кошика|у кошик|do košíku|în coș|in cos|στο καλάθι|kosárba|lägg i varukorg|"
    r"læg i kurv|legg i handlekurv|lisää ostoskori|lisa ostukorvi|į krepšelį|grozā|カートに入れる|カートに追加|"
    r"장바구니 담기|장바구니에 담기|加入购物车|加入購物車|أضف إلى السلة|اضف الى السلة|أضف للسلة|הוסף לסל|הוספה לסל|"
    r"कार्ट में जोड़ें|tambah ke keranjang|masukkan keranjang|thêm vào giỏ|เพิ่มลงในตะกร้า|หยิบใส่ตะกร้า|"
    r"name=[\"']add[\"']|/cart/add", re.I)
PRICE_RE = re.compile(
    r"(?:[$€£¥₹₺₽₴₩₫฿₪₦]|\b(?:USD|EUR|GBP|TL|TRY|RUB|руб|грн|zł|PLN|Kč|CZK|lei|RON|Ft|HUF|SEK|DKK|NOK|CHF|R\$|Rp|RM|"
    r"AED|SAR|EGP|INR|Rs\.?)\s?)\s?\d[\d.,\s]{0,12}\d|\d[\d.,\s]{0,12}\s?(?:[$€£¥₹₺₽₴₩₫฿₪]|\b(?:USD|EUR|GBP|TL|"
    r"руб|грн|zł|Kč|lei|Ft|kr|CHF|円|元|원|đ|บาท|ريال|درهم|ر\.س|Rp)\b)", re.I)
BOT_RE = re.compile(r"captcha|access denied|are you a robot|verify you are human|unusual traffic|cf-chl|"
                    r"challenge-platform|px-captcha|datadome|perimeterx|request unsuccessful|incapsula|"
                    r"pardon our interruption|bot detection|just a moment|attention required|checking your browser|"
                    r"ddos-guard|security check", re.I)
ERROR_RE = re.compile(r"\b404\b|not found|page not found|seite nicht gefunden|page introuvable|página no encontrada|"
                      r"pagina non trovata|niet gevonden|nie znaleziono|sayfa bulunamad|страница не найдена|"
                      r"не найден|error 404|\boops\b|no longer available|nicht gefunden|introuvable", re.I)
PARKED_RE = re.compile(r"domain (?:is )?for sale|buy this domain|this domain (?:name )?(?:may be|is) for sale|"
                       r"parked (?:free|domain)|sedoparking|dan\.com|afternic|hugedomains|domain parking|parkingcrew|"
                       r"bodis|this domain has expired|domain has been registered", re.I)
LOGIN_RE = re.compile(r"\b(?:log ?in|sign ?in|anmelden|connexion|iniciar sesi|accedi|inloggen|zaloguj|giriş yap|"
                      r"вход|войти|ログイン|로그인|登录|登入)\b", re.I)
AGE_RE = re.compile(r"age verification|are you (?:over )?(?:18|21)|you must be (?:18|21)|altersverifi|"
                    r"vérification de l'âge|verificación de edad|verifica dell'età", re.I)
SEARCH_RE = re.compile(r"/(?:search|suche|recherche|buscar|busca|ricerca|zoeken|szukaj|arama|poisk|catalogsearch)(?:/|\?|$)|"
                       r"[?&](?:q|s|search|query|keyword|k)=", re.I)
GIFT_RE = re.compile(r"gift ?card|gift ?voucher|\bvouchers?\b|waardebon|e-?gift|gutschein|geschenkkarte|bon cadeau|carte cadeau|tarjeta regalo|"
                     r"cheque regalo|buono regalo|carta regalo|cadeaubon|cadeaukaart|karta podarunkowa|hediye kart|"
                     r"подарочн|vale presente|cartão presente|presentkort|gavekort|lahjakortti|ギフトカード|기프트카드|礼品卡", re.I)
TICKET_RE = re.compile(r"\b(?:registration|tickets?|entrada|eintrittskarte|billet d'entrée|admission)\b", re.I)
CHECKIN_RE = re.compile(r"\bcheck[- ]in\b|\barrival date\b|\bfecha de llegada\b|\banreise\b|\bdate d'arrivée\b", re.I)
CATEGORY_PATH = re.compile(
    r"/(?:category|categories|product-category|product-categories|product_cat|kategorie|kategorien|kategori|"
    r"kategoriler|kategoria|kategorii|kategorija|kategorija|categorie|categorieen|categorieën|categoria|categorias|"
    r"categorías|catégorie|rubrique|rubriek|collection|catalog/category|kategorier|kategoriat|категория|категории|"
    r"каталог/категория|c|cat)/[^/]+", re.I)
PRESTA_CAT = re.compile(r"/\d+-[^/.]+/?$")
PRODUCT_BODY = re.compile(r"\b(?:single-product|page-product|catalog-product-view|template-product|template--product|"
                          r"is-ctl-product|product-template|productpage|product-page|page-template-product|"
                          r"fs-body-product)\b|id=product\b|id=product-page\b|id=fs_productdetails\b", re.I)
# a product marker after the category part (/category/42/item/1543853/, /catalog/product/view/, /c/products/51)
PRODUCT_MARK = re.compile(r"/(?:item|items|product|products|p|dp|prod|artikel|produkt|produto|producto|"
                          r"catalog/product/view)/", re.I)
CATEGORY_BODY = re.compile(r"\b(?:tax-product_cat|tax-product_tag|post-type-archive-product|catalog-category-view|"
                           r"page-category|template-collection|template--collection|is-ctl-navigation|"
                           r"category-page|catalogsearch-result-index)\b|id=category\b", re.I)
LISTING_QUERY = re.compile(r"[?&](?:sort|sortby|sort_by|order|orderby|dir|filter[_a-z]*|page|limit|per_page|"
                           r"product_list_order|product_list_limit)=", re.I)
ROOM_PATH = re.compile(r"/(?:rooms?|suites?|rooms-suites|habitacion(?:es)?|zimmer|chambres?|accommodations?|"
                       r"alojamientos?|unterkunft|camere|quartos)(?:/|$)", re.I)
STAY_RE = re.compile(r"\b(?:nights?|noches?|nächte|nuits?|guests|huéspedes|gäste|ospiti|notti)\b", re.I)
PRODUCT_T = {"product","productgroup", "individualproduct", "productmodel", "someproducts"}
NONSHOP_T = {"event", "musicevent", "theaterevent", "sportsevent", "jobposting", "realestatelisting", "accommodation",
             "apartment", "house", "singlefamilyresidence", "residence", "hotel", "lodgingbusiness", "trip",
             "touristtrip", "flight", "recipe", "softwareapplication", "mobileapplication", "webapplication",
             "videogame", "course", "car", "vehicle", "motorcycle", "movie"}
SKIP_KEYS = {"isrelatedto", "issimilarto", "hasvariant", "isvariantof", "isaccessoryorsparepartfor", "isconsumablefor",
             "model", "itemoffered", "subjectof", "mentions", "about", "review", "isbasedon", "hasmerchantreturnpolicy"}


def _types(node):
    t = node.get("@type")
    if t is None:
        return set()
    if not isinstance(t, list):
        t = [t]
    out = set()
    for x in t:
        if isinstance(x, str):
            out.add(x.rsplit("/", 1)[-1].rsplit(":", 1)[-1].lower())
    return out


def _walk(node, ctx, acc, depth=0):
    if depth > 30:
        return
    if isinstance(node, list):
        for x in node:
            _walk(x, ctx, acc, depth + 1)
        return
    if not isinstance(node, dict):
        return
    ts = _types(node)
    if ts & PRODUCT_T:
        if ctx == "main":
            acc["main"].append(node)
        else:
            acc["listed"] += 1
        return
    if ctx == "main":
        acc["nonshop"] |= (ts & NONSHOP_T)
    for k, v in node.items():
        kl = k.lower()
        if kl in SKIP_KEYS:
            continue
        if kl == "itemlistelement":
            _walk(v, "list", acc, depth + 1)
        else:
            _walk(v, ctx, acc, depth + 1)


def _load_json(txt):
    t = txt.strip()
    t = re.sub(r"^\s*(?:<!\[CDATA\[|<!--)", "", t)
    t = re.sub(r"(?:\]\]>|-->)\s*$", "", t)
    for cand in (t, re.sub(r",\s*([}\]])", r"\1", t)):
        try:
            return json.loads(cand, strict=False)
        except ValueError:
            pass
    # several objects one after the other
    out, dec, i = [], json.JSONDecoder(strict=False), 0
    while i < len(t):
        while i < len(t) and t[i] in " \t\r\n,;":
            i += 1
        if i >= len(t):
            break
        try:
            o, j = dec.raw_decode(t, i)
        except ValueError:
            break
        out.append(o)
        i = j
    return out or None


def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.,\-]", "", str(v))
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _str(v):
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, dict):
        v = v.get("@value") or v.get("name")
    if v is None:
        return ""
    return re.sub(r"\s+", " ", htmllib.unescape(str(v))).strip()


def offer_of(p, depth=0):
    """(price, currency, availability) of a Product node; price is the first above 0 found."""
    best = (None, "", "")
    offs = p.get("offers")
    if isinstance(offs, dict):
        offs = [offs]
    if not isinstance(offs, list):
        offs = []
    for o in offs:
        if not isinstance(o, dict):
            continue
        price = None
        for k in ("price", "lowPrice", "highPrice"):
            price = num(o.get(k)) if not isinstance(o.get(k), (list, dict)) else num(_str(o.get(k)))
            if price:
                break
        cur = _str(o.get("priceCurrency"))
        ps = o.get("priceSpecification")
        if isinstance(ps, list):
            ps = ps[0] if ps else None
        if isinstance(ps, dict):
            price = price or num(ps.get("price"))
            cur = cur or _str(ps.get("priceCurrency"))
        avail = _str(o.get("availability")).rsplit("/", 1)[-1]
        if not price and depth < 2 and isinstance(o.get("offers"), (list, dict)):
            price, c2, a2 = offer_of(o, depth + 1)
            cur, avail = cur or c2, avail or a2
        if price and price > 0:
            return price, cur, avail
        if not best[2] and avail:
            best = (None, cur, avail)
    p0 = num(p.get("price")) if not isinstance(p.get("price"), (list, dict)) else None
    if p0 and p0 > 0:
        return p0, _str(p.get("priceCurrency")) or best[1], best[2]
    return best


def _lower_xp(attr):
    return f"translate({attr},'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')"


MICRO_P = f"contains({_lower_xp('@itemtype')},'schema.org/product') or contains({_lower_xp('@itemtype')},'data-vocabulary.org/product')"


def _attr_or_text(el):
    for a in ("content", "value"):
        v = el.get(a)
        if v:
            return v.strip()
    return re.sub(r"\s+", " ", el.text_content() or "").strip()


def microdata(doc):
    prods = doc.xpath(f"//*[@itemscope and ({MICRO_P})]")
    top = [e for e in prods if not e.xpath(f"ancestor::*[@itemscope and ({MICRO_P})]")]
    if not top:
        return 0, None
    e = top[0]
    name = e.xpath(".//*[@itemprop='name']")
    price = e.xpath(".//*[@itemprop='price' or @itemprop='lowPrice']")
    cur = e.xpath(".//*[@itemprop='priceCurrency']")
    av = e.xpath(".//*[@itemprop='availability']")
    info = {"name": _attr_or_text(name[0])[:300] if name else "",
            "price": num(_attr_or_text(price[0])) if price else None,
            "currency": _attr_or_text(cur[0])[:8] if cur else "",
            "availability": ((av[0].get("href") or _attr_or_text(av[0])) if av else "").rsplit("/", 1)[-1]}
    return len(top), info


def og_meta(doc):
    meta = {}
    for m in doc.xpath("//meta[@property or @name]"):
        k = (m.get("property") or m.get("name") or "").strip().lower()
        if k and k not in meta and m.get("content") is not None:
            meta[k] = m.get("content").strip()
    return meta


def decode(body, ctype):
    cs = None
    m = re.search(r"charset=([\w\-:.]+)", ctype or "", re.I)
    if m:
        cs = m.group(1)
    if not cs:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w\-:.]+)", body[:6000], re.I)
        if m:
            cs = m.group(1).decode("ascii", "ignore")
    cs = (cs or "utf-8").lower()
    if cs in ("utf8",):
        cs = "utf-8"
    try:
        return body.decode(cs, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def check_page(raw, url, final_url):
    """Verdict for one fetched page (status 200 already). -> dict(ok, reason, labels, thin, ...)."""
    v = {"ok": False, "reason": "", "labels": [], "thin": False, "lang": "", "lang_src": "", "region": "",
         "currency": "", "platform": "", "title": "", "price": None, "n_main": 0, "listed": 0, "cart": False,
         "shop": False, "name_match": False}
    head = raw[:3000].lower()
    if "<html" not in raw[:200000].lower() and "<body" not in raw[:400000].lower() and "<!doctype html" not in head:
        v["reason"] = "not-html"
        return v
    try:
        doc = lhtml.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", raw))
    except (etree.ParserError, ValueError):
        v["reason"] = "parse-error"
        return v
    low = raw[:2000000]
    v["platform"] = platform_of(low)
    title = _str(" ".join(doc.xpath("//title//text()")))[:300]
    # structured data first (scripts are removed before the text is read)
    acc = {"main": [], "listed": 0, "nonshop": set()}
    n_ld = 0
    for s in doc.xpath("//script[contains(translate(@type,'LDJSON','ldjson'),'ld+json')]"):
        data = _load_json(s.text or "")
        if data is not None:
            n_ld += 1
            _walk(data, "main", acc)
    n_micro, micro = microdata(doc)
    meta = og_meta(doc)
    b0 = doc.find("body")
    battrs = ((b0.get("class") or "") + " id=" + (b0.get("id") or "")) if b0 is not None else ""
    for bad in doc.xpath("//script|//style|//noscript|//template"):
        bad.drop_tree() if bad.getparent() is not None else None
    body = doc.find("body")
    text = re.sub(r"\s+", " ", (body.text_content() if body is not None else doc.text_content()) or "").strip()
    h1s = [re.sub(r"\s+", " ", h.text_content() or "").strip() for h in doc.xpath("//h1")]
    h1s = [h for h in h1s if 2 <= len(h) <= 300]
    n_links = len(doc.xpath("//a[@href]"))
    v["thin"] = len(text) < 1200 or n_links < 15
    lang_text = " ".join([title, " ".join(h1s[:2]), meta.get("description", ""), text[:10000]])
    v["lang"], v["lang_src"], v["region"] = detect_lang(doc, lang_text)
    v["cart"] = bool(ADD_RE.search(low))
    v["shop"] = bool(CART_RE.search(low)) or v["platform"] in SHOP_PLATFORMS
    path = urllib.parse.urlsplit(final_url or url).path or "/"

    if path in ("/", "") or re.fullmatch(r"/(?:[a-z]{2}(?:[-_][a-z]{2})?|index\.\w+)/?", path, re.I):
        v["reason"] = "home"
        return v
    if SEARCH_RE.search(urllib.parse.urlsplit(final_url or url).path + "?" + urllib.parse.urlsplit(final_url or url).query):
        v["reason"] = "search"
        return v
    short = len(text) < 3000
    if PARKED_RE.search(title) or (short and PARKED_RE.search(text[:3000])):
        v["reason"] = "parked"
        return v
    if BOT_RE.search(title) or (short and BOT_RE.search(text[:3000])) or (len(text) < 600 and BOT_RE.search(raw[:20000])):
        v["reason"] = "bot-check"
        return v

    # JSON-LD: one main product (distinct names), not a list of them
    names = collections.OrderedDict()
    for p in acc["main"]:
        nm = _str(p.get("name")).lower() or _str(p.get("@id")) or _str(p.get("url")) or f"#{len(names)}"
        names.setdefault(nm, []).append(p)
    v["n_main"], v["listed"] = len(names), acc["listed"]
    ld_ok = ld_price = None
    if names:
        if len(names) >= 3:
            v["reason"] = "listing"
            return v
        # the product whose name matches the h1 / title, else the first one with a price
        cands = []
        for nm, ps in names.items():
            for p in ps:
                price, cur, av = offer_of(p)
                match = any(nm and nm[:40] in (x or "").lower() for x in h1s[:2] + [title])
                cands.append((bool(price), match, p, price, cur, av))
        cands.sort(key=lambda c: (not c[0], not c[1]))
        has_price, v["name_match"], p, price, cur, av = cands[0]
        ld_price = (price, cur, av)
        if has_price and _str(p.get("name")):
            ld_ok = (_str(p.get("name")), price, cur, av)
    elif acc["listed"] >= 3:
        v["reason"] = "listing"
        return v
    mi_ok = None
    if n_micro >= 3 and not ld_ok:
        v["reason"] = "listing"
        return v
    if micro and micro["name"] and micro["price"] and micro["price"] > 0 and n_micro < 3:
        mi_ok = micro
    # category URL shapes (coordinator review, 24 Nov): a Shopify /collections/<x> URL without /products/ is never a
    # product; /category/, /product-category/, /c/<x> and their kin pass only with one Product entity on the page
    pl = path.lower()
    single = len(names) == 1 or n_micro == 1
    if not names and micro and micro.get("name"):
        mn = micro["name"].lower()[:40]
        v["name_match"] = any(mn and mn in (x or "").lower() for x in h1s[:2] + [title])
    if "/collections/" in pl and "/products/" not in pl:
        v["reason"] = "category-url"
        return v
    q = urllib.parse.urlsplit(final_url or url).query
    if LISTING_QUERY.search("?" + q):
        v["reason"] = "listing-url"
        return v
    # second review (24 Nov): category pages carrying one stray Product entity got through. The page template's own
    # body class / id names the page type on WooCommerce, PrestaShop, Magento, Shopify themes, Shopware: a category
    # template is rejected anywhere, and a category-shaped URL passes only with a product template
    product_body = bool(PRODUCT_BODY.search(battrs))
    if CATEGORY_BODY.search(battrs) and not product_body:
        v["reason"] = "category-page"
        return v
    if CATEGORY_PATH.search(pl) and not PRODUCT_MARK.search(pl) and not product_body:
        v["reason"] = "category-url"
        return v
    # PrestaShop (and forks): /<id>-<slug> without .html is a category; products end in .html
    if v["platform"] in ("PrestaShop", "thirty bees") and PRESTA_CAT.search(pl) and not product_body:
        v["reason"] = "category-url"
        return v
    ogt = meta.get("og:type", "").lower()
    og_price = num(meta.get("product:price:amount") or meta.get("og:price:amount") or meta.get("product:sale_price:amount"))
    og_ok = ogt in ("product", "og:product", "product.item") and og_price and og_price > 0
    labels = []
    if ld_ok:
        labels.append("jsonld")
    if mi_ok:
        labels.append("microdata")
    if og_ok:
        labels.append("og-meta")
    if labels and re.search(r"\b404\b|page not found|nicht gefunden|introuvable|no encontrada|non trovata|bulunamad|"
                            r"не найден", title, re.I):
        v["reason"] = "error-page"
        return v
    if labels:
        if acc["nonshop"]:
            v["reason"] = "non-shop:" + sorted(acc["nonshop"])[0]
            return v
        pname = (ld_ok[0] if ld_ok else (mi_ok["name"] if mi_ok else meta.get("og:title", ""))) or ""
        if GIFT_RE.search(pname):
            v["reason"] = "gift-card"
            return v
        if TICKET_RE.search(pname):
            v["reason"] = "non-shop:ticket"
            return v
        if (CHECKIN_RE.search(raw[:400000]) and STAY_RE.search(text[:20000]) and not v["cart"]) or ROOM_PATH.search(path):
            v["reason"] = "non-shop:booking"
            return v
        if not v["shop"]:
            v["reason"] = "no-shop-signal"
            return v
        if ld_ok:
            v["title"], v["price"], v["currency"] = ld_ok[0][:200], ld_ok[1], (ld_ok[2] or "")
        elif mi_ok:
            v["title"], v["price"], v["currency"] = mi_ok["name"][:200], mi_ok["price"], mi_ok["currency"]
        else:
            v["title"], v["price"] = _str(meta.get("og:title") or (h1s[0] if h1s else title))[:200], og_price
        v["currency"] = (v["currency"] or (mi_ok or {}).get("currency") or meta.get("product:price:currency")
                         or meta.get("og:price:currency") or "").upper()[:6]
        if not v["currency"]:
            m = re.search(r"Shopify\.currency\s*=\s*\{\s*\"active\"\s*:\s*\"([A-Z]{3})", raw)
            v["currency"] = m.group(1) if m else ""
        v["ok"], v["labels"] = True, labels
        return v
    if names or micro or ogt.startswith("product"):
        v["reason"] = "no-price"
        if acc["nonshop"]:
            v["reason"] = "non-shop:" + sorted(acc["nonshop"])[0]
        return v
    if acc["nonshop"]:
        v["reason"] = "non-shop:" + sorted(acc["nonshop"])[0]
        return v
    if ERROR_RE.search(title) or (short and ERROR_RE.search(text[:400])):
        v["reason"] = "error-page"
        return v
    if AGE_RE.search(text[:5000]) and short:
        v["reason"] = "age-gate"
        return v
    if LOGIN_RE.search(title) and doc.xpath("//input[@type='password']") and short:
        v["reason"] = "login"
        return v
    if v["thin"]:
        v["reason"] = "thin"
        return v
    # no structured data: strong signals only (one h1, a price near it, an add-to-cart control)
    if len(h1s) == 1 and v["cart"]:
        i = text.find(h1s[0])
        near = text[i: i + 1500] if i >= 0 else ""
        m = PRICE_RE.search(near)
        if m:
            v.update(ok=True, labels=["none"], title=h1s[0][:200], price=None)
            v["currency"] = (meta.get("product:price:currency") or "").upper()[:6]
            return v
    v["reason"] = "no-product-data"
    return v


# ------------------------------------------------------------------------------------------------ Scrape.do

_tls = threading.local()
_flock = threading.Lock()
STATS = collections.Counter()
_slock = threading.Lock()
ABORT = threading.Event()
STOPPING = threading.Event()
HTML_BYTES = [0]


def client():
    c = getattr(_tls, "c", None)
    if c is None:
        c = _tls.c = httpx.Client(timeout=httpx.Timeout(110, connect=20), follow_redirects=False,
                                  limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))
    return c


def append(path, obj):
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    with _flock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)


class Gate:
    """Caps the number of Scrape.do calls in flight; the limit changes while the run goes (auto-tune or the
    concurrency.txt file)."""

    def __init__(self, n):
        self.limit, self.active, self.cv = n, 0, threading.Condition()

    def __enter__(self):
        with self.cv:
            while self.active >= self.limit and not ABORT.is_set():
                self.cv.wait(1)
            self.active += 1

    def __exit__(self, *a):
        with self.cv:
            self.active -= 1
            self.cv.notify()

    def set(self, n):
        with self.cv:
            self.limit = n
            self.cv.notify_all()


GATE = Gate(30)


def sdo(url, level, purpose, timeout=110):
    """One Scrape.do call. -> dict(status, body bytes, ctype, final, cost, err, secs). Retries Scrape.do 429s and
    connection errors twice. The token never leaves this function; errors are logged by type."""
    token = secret("SCRAPE_DO_TOKEN")
    # Scrape.do's own timeout (ms): its 60 s default let dead or slow sites hold a concurrency slot for a minute
    sd_timeout = {"plain": 25000, "super": 30000, "render": 45000, "super+render": 50000}[level]
    params = {"token": token, "url": url, "timeout": str(sd_timeout), **LEVELS[level]}
    out = None
    for attempt in range(7):
        if ABORT.is_set():
            return {"status": 0, "body": b"", "ctype": "", "final": url, "cost": 0, "err": "aborted", "secs": 0}
        t0 = time.time()
        with GATE:
            try:
                r = client().get(API, params=params, timeout=timeout)
                body = r.content
                out = {"status": r.status_code, "body": body, "ctype": r.headers.get("content-type", ""),
                       "final": r.headers.get("scrape.do-resolved-url") or url,
                       "cost": int(float(r.headers.get("scrape.do-request-cost", "0") or 0)), "err": None}
            except httpx.HTTPError as e:
                out = {"status": 0, "body": b"", "ctype": "", "final": url, "cost": 0, "err": type(e).__name__}
        out["secs"] = round(time.time() - t0, 1)
        with _slock:
            STATS["req"] += 1
            STATS["credits"] += out["cost"]
            STATS[f"lvl_{level}"] += 1
            if out["status"] == 429:
                STATS["s429"] += 1
            elif out["status"] == 0:
                STATS["conn"] += 1
            elif out["status"] >= 500:
                STATS["s5xx"] += 1
        append(LEDGER, {"ts": now(), "url": url, "level": level, "purpose": purpose, "status": out["status"],
                        "cost": out["cost"], "secs": out["secs"], "err": out["err"]})
        # A target site's own 401 page can hold the word "token" too (a forum's login wall did, 15 Dec 2026, and ended
        # two harvest runs). Scrape.do charges for a page it fetched, so a 401 that carries a request cost is the
        # site's answer and gets a verdict like any other page; only an uncharged one is Scrape.do refusing the key.
        if out["status"] == 401 and not out["cost"] and b"token" in out["body"][:400].lower():
            ABORT.set()
            print("[abort] Scrape.do rejected the token (401)", flush=True)
            return out
        # 429 = over the account's concurrency (or the site's rate limit): wait and retry, never a verdict
        if out["status"] == 429 and attempt < 6:
            time.sleep(4 + 4 * attempt + random.random() * 4)
            continue
        if out["status"] == 0 and attempt < 2 and out["err"] in ("ConnectError", "RemoteProtocolError", "ReadError",
                                                                "WriteError", "PoolTimeout"):
            time.sleep(3 + random.random() * 3)
            continue
        break
    return out


# ------------------------------------------------------------------------------------------------ one domain

LOC_RE = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", re.I)
SM_HINT = re.compile(r"product|produkt|produit|producto|produto|prodott|urun|ürün|item|goods|tovar|товар|catalog|"
                     r"sitemap_products|store-products|artikel|termek|tuote", re.I)
SM_BAD = re.compile(r"blog|post|news|page|categor|collection|tag|author|brand|image|video|manufacturer|cms|store-locator|"
                    r"kategori|categorie|kategorie|categoria|marque|marca|lookbook|faq", re.I)
URL_SKIP = re.compile(r"\.(?:jpe?g|png|gif|webp|pdf|svg|mp4|xml|css|js)(?:\?|$)|/(?:blog|blogs|news|tag|tags|category|"
                      r"categories|categorie|kategorie|kategori|collections?/?$|pages?|author|cart|account|login|search|"
                      r"brand|brands|marque|marken|cms|help|faq|contact|about)(?:/|$)", re.I)
PROD_SEG = re.compile(r"^(?:products?|produkte?|produits?|produit|producto|productos|produto|produtos|prodotto|prodotti|"
                      r"product-page|urun|item|items|p|dp|goods|tovar|shop|store|tienda|catalog|katalog|artikel|"
                      r"article|termek|tuote|vara|produkter|product-detail|detail|details)$", re.I)
PROD_PATH = re.compile(r"/(?:products?|produkte?|produits?|producto|produto|prodott[oi]|urun|item|p|dp|goods|tovar|"
                       r"artikel|product-detail)/[^/]+|[-_/]p-?\d{3,}|/\d{4,}[-_.]|[-_]\d{4,}(?:\.html?)?$|"
                       r"\.html?$|/[^/]*-i\.\d+\.\d+", re.I)


SM_CAT = re.compile(r"taxonom|_cat\b|_cat[-_.]|product[-_]cat|product[-_]tag|categor|brand|collection|kategor", re.I)


def prod_map_name(u):
    name = u.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    return bool(SM_HINT.search(name)) and not SM_CAT.search(name)


def shape(url):
    segs =[s for s in urllib.parse.urlsplit(url).path.rstrip("/").split("/") if s]
    seg = next((s.lower() for s in segs[:-1] if PROD_SEG.match(s)), None)
    ext = os.path.splitext(segs[-1])[1].lower() if segs else ""
    return seg, len(segs), ext


def same_shape(u, want):
    s = shape(u)
    if want[0]:
        return s[0] == want[0]
    return s[1] == want[1] and s[2] == want[2] and want[1] >= 1


def spread(pool, n, seed):
    """n URLs spread over the pool (sitemaps are usually ordered by category or date), different parent paths first."""
    pool = list(dict.fromkeys(pool))
    rnd = random.Random(seed)
    if len(pool) <= n:
        rnd.shuffle(pool)
        return pool
    m = min(len(pool), 3 * n)
    picks = [pool[int((k + 0.5) * len(pool) / m)] for k in range(m)]
    seen, first, rest = set(), [], []
    for u in picks:
        par = urllib.parse.urlsplit(u).path.rstrip("/").rsplit("/", 1)[0]
        (rest if par in seen else first).append(u)
        seen.add(par)
    rnd.shuffle(first)
    rnd.shuffle(rest)
    return (first + rest)[:n]


def url_pattern(urls):
    u = urls[0]
    sp = urllib.parse.urlsplit(u)
    segs = sp.path.rstrip("/").split("/")
    return f"{sp.scheme}://{sp.netloc}" + "/".join(segs[:-1] + ["*"]) if len(segs) > 1 else ""


class Dom:
    def __init__(self, job, holdout):
        self.domain = job["domain"]
        self.root = job["root"]
        self.cands = job["urls"]
        self.source = job["source"]
        self.holdout = holdout
        self.discover_first = job.get("discover_first", False)
        self.country_hint = job.get("country_hint", "")
        self.floor = "plain"
        self.checks, self.ok, self.tried = [], [], set()
        self.platforms = collections.Counter()
        self.alive = False
        self.dead_hits = 0
        self.credits = 0
        self.more, self.more_kind = "", ""
        self.shopify_js = None
        self.srcs = set()
        self.notes = []
        self.home_prod = None
        self.rate_limited = False


CACHE = {}
# a quick-pass failure worth a sitemap rescue: the site answered, only the year-old WDC URLs were dead or wrong
RESCUE = {"status-404", "status-410", "home", "no-product-data", "error-page", "category-url", "listing", "search",
          "thin", ""}
MODE = ["full"]   # quick: WDC candidates only (rows fast); fill: discovery for the quick pass's domains; full: both


def fetch_page(dom, url, purpose):
    """Fetch with escalation; -> (resp, verdict, level, tries). verdict is None for non-200 answers."""
    level, tries = dom.floor, []
    resp = verdict = None
    while level:
        resp = sdo(url, level, purpose)
        dom.credits += resp["cost"]
        st = resp["status"]
        verdict = None
        if st == 200 and resp["body"]:
            raw = decode(resp["body"], resp["ctype"])
            verdict = check_page(raw, url, resp["final"])
            verdict["_raw"] = raw
            dom.alive = True
            if verdict.get("platform") and verdict["reason"] not in ("bot-check", "parked", "not-html"):
                dom.platforms[verdict["platform"]] += 1
        tries.append([level, st, verdict["reason"] if verdict else (resp["err"] or "")])
        if verdict and verdict["ok"]:
            break
        if st == 429:
            dom.rate_limited = True
            break
        if st in (404, 410):
            dom.alive = True
            break
        nxt = None
        if st in (401, 403, 405, 406, 407, 409, 451, 503, 520, 521, 522, 523, 524, 525, 526, 529) or \
                (verdict and verdict["reason"] == "bot-check"):
            nxt = NEXT_BLOCK[level]
        elif st == 0 or st >= 500:
            nxt = "super" if level == "plain" else None
        elif verdict and verdict["reason"] in ("thin", "not-html") and verdict["thin"]:
            nxt = NEXT_THIN[level]
        if nxt is None:
            break
        level = nxt
    if verdict and verdict["ok"] and RANK[level] > RANK[dom.floor]:
        dom.floor = level
    if resp["status"] == 0 or (resp["status"] >= 500 and not verdict):
        dom.dead_hits += 1
    return resp, verdict, level, tries


def save_html(dom, url, body):
    if HTML_BYTES[0] >= HTML_CAP:
        return ""
    try:
        if shutil.disk_usage(os.environ.get("GATE_FLOOR_DRIVE", "D:\\")).free < MIN_D_HTML:  # 17 Dec: switch, default D:
            return ""
    except OSError:
        return ""
    h = hashlib.md5(dom.domain.encode()).hexdigest()[:2]
    rel = os.path.join("html", h, f"{dom.domain}__{hashlib.md5(url.encode()).hexdigest()[:12]}.html.gz")
    path = os.path.join(OUT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = gzip.compress(body, 6)
    with open(path, "wb") as f:
        f.write(data)
    with _slock:
        HTML_BYTES[0] += len(data)
    return rel.replace("\\", "/")


def check_url(dom, url, src):
    if url in dom.tried:
        return None
    dom.tried.add(url)
    if url in CACHE:
        rec = CACHE[url]
        dom.checks.append(rec)
        if rec["ok"]:
            dom.ok.append(rec)
            dom.alive = True
            if rec.get("platform"):
                dom.platforms[rec["platform"]] += 1
        elif rec.get("status") in (200, 404, 410):
            dom.alive = True
        return rec
    c0 = dom.credits
    resp, v, level, tries = fetch_page(dom, url, "verify")
    final = resp["final"] or url
    rec = {"url": url, "final_url": final, "domain": dom.domain, "src": src, "ok": False, "level": level,
           "status": resp["status"], "tries": tries, "checked_at": now(), "cost": dom.credits - c0}
    if v:
        rec.update({k: v[k] for k in ("reason", "labels", "lang", "lang_src", "region", "currency", "platform", "title",
                                      "price", "n_main", "listed", "cart")})
        rec["ok"] = v["ok"]
        if v["ok"] and reg_domain(final) != dom.domain:
            rec["ok"], rec["reason"] = False, "moved-domain:" + reg_domain(final)
        if rec["ok"] and any(r["final_url"].rstrip("/") == final.rstrip("/") for r in dom.ok):
            rec["ok"], rec["reason"] = False, "duplicate-final-url"
        if rec["ok"]:
            rec["html"] = save_html(dom, final, resp["body"])
    else:
        rec["reason"] = f"status-{resp['status']}" if resp["status"] else f"error-{resp['err']}"
    if resp["status"] == 429:   # no verdict: not cached, not counted, the domain is redone on a restart
        dom.tried.discard(url)
        return None
    dom.checks.append(rec)
    if rec["ok"]:
        dom.ok.append(rec)
        dom.srcs.add(src)
    append(CHECKS, rec)
    return rec


def fetch_raw(dom, url, purpose):
    level = "super" if RANK[dom.floor] >= RANK["super"] else "plain"
    r = sdo(url, level, purpose, timeout=90)
    dom.credits += r["cost"]
    if r["status"] == 429:
        dom.rate_limited = True
    if r["status"] in (403, 503) and level == "plain":
        r = sdo(url, "super", purpose, timeout=90)
        dom.credits += r["cost"]
    body = r["body"] or b""
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError):
            body = b""
    return r["status"], body


def shopify_products(dom, n):
    st, body = fetch_raw(dom, dom.root + "/products.json?limit=250", "products.json")
    if st != 200:
        return []
    try:
        j = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return []
    prods = [p for p in (j.get("products") or []) if isinstance(p, dict) and p.get("handle")
             and not re.search(r"gift|card|test|sample|dummy", p["handle"], re.I)]
    if not prods:
        return []
    dom.more, dom.more_kind = dom.root + "/products.json", "products.json"
    by_type = collections.defaultdict(list)
    for p in prods:
        by_type[(p.get("product_type") or "").strip().lower()].append(p)
    rnd = random.Random(dom.domain)
    groups = list(by_type.values())
    for g in groups:
        rnd.shuffle(g)
    rnd.shuffle(groups)
    picks = []
    while len(picks) < n and any(groups):
        for g in groups:
            if g and len(picks) < n:
                picks.append(g.pop())
    return [dom.root + "/products/" + urllib.parse.quote(p["handle"], safe="-_.~%") for p in picks]


def sitemap_urls(dom, shapes):
    st, body = fetch_raw(dom, dom.root + "/robots.txt", "robots")
    maps = []
    if st == 200 and body and b"<html" not in body[:500].lower():
        maps += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body.decode("utf-8", "replace"))
    maps += [dom.root + p for p in ("/sitemap.xml", "/sitemap_index.xml", "/product-sitemap.xml", "/wp-sitemap.xml")]
    queue, seen = list(dict.fromkeys(maps)), set()
    prod_maps, prod_urls, generic = [], [], collections.OrderedDict()
    fallback = None
    while queue and len(seen) < 5:
        m = queue.pop(0)
        if m in seen:
            continue
        seen.add(m)
        st, body = fetch_raw(dom, m, "sitemap")
        if st != 200 or not body:
            continue
        text = body.decode("utf-8", "replace")
        found = [htmllib.unescape(u) for u in LOC_RE.findall(text)]
        if "<sitemapindex" in text[:5000].lower():
            good = [u for u in found if prod_map_name(u)]
            other = [u for u in found if u not in good and not SM_BAD.search(u.rsplit("/", 1)[-1])]
            if good:
                # several product sitemaps (sitemap_products_1..9): take a spread of them
                good = spread(good, 3, dom.domain)
            queue = good + queue + other[:3]
            continue
        urls = [u for u in found if reg_domain(u) == dom.domain and not URL_SKIP.search(u)]
        if prod_map_name(m) and urls:
            return urls, m, "sitemap"   # the first product sitemap with URLs is enough
        name = m.split("?")[0].rsplit("/", 1)[-1]
        if fallback is None and not SM_BAD.search(name):
            cand = [u for u in urls if (any(same_shape(u, s) for s in shapes) if shapes
                                        else PROD_PATH.search(urllib.parse.urlsplit(u).path))]
            if len(cand) >= 3:
                fallback = (cand, m, "sitemap")
    return fallback or ([], "", "")


def home_links(dom, shapes):
    resp, v, level, tries = fetch_page(dom, dom.root + "/", "home")
    if not v or "_raw" not in v:
        return [], v
    try:
        doc = lhtml.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", v["_raw"]))
    except (etree.ParserError, ValueError):
        return [], v
    base = resp["final"] or dom.root + "/"
    links = []
    for a in doc.xpath("//a[@href]/@href"):
        u = urllib.parse.urljoin(base, a.strip()).split("#")[0]
        if u.startswith("http") and reg_domain(u) == dom.domain and not URL_SKIP.search(u):
            links.append(u)
    links = list(dict.fromkeys(links))
    prod = [u for u in links if (any(same_shape(u, s) for s in shapes) if shapes else PROD_PATH.search(urllib.parse.urlsplit(u).path))]
    return prod, v


def discover(dom, need):
    """More product URLs of the site, and where a crawler gets the rest (more_urls_from)."""
    plat = dom.platforms.most_common(1)[0][0] if dom.platforms else ""
    shapes = list({shape(r["final_url"]) for r in dom.ok} | {shape(u) for u in dom.cands[:3]})
    shapes = [s for s in shapes if s[1] >= 1]
    if plat == "Shopify" or any("/products/" in u for u in dom.cands[:3]):
        urls = shopify_products(dom, max(need * 3, 6))
        if urls:
            return [u for u in urls if u not in dom.tried], "products.json"
    urls, sm, kind = sitemap_urls(dom, shapes)
    if urls:
        dom.more, dom.more_kind = sm, "sitemap"
        return [u for u in spread([u for u in urls if u not in dom.tried], max(need * 3, 6), dom.domain)], "sitemap"
    if need <= 0:
        return [], ""
    links = dom.home_prod if dom.home_prod is not None else home_links(dom, shapes)[0]
    if links:
        return spread([u for u in links if u not in dom.tried], max(need * 3, 6), dom.domain), "home-links"
    return [], ""


def shopify_js(dom):
    for r in dom.ok:
        m = re.search(r"/products/([^/?#]+)", urllib.parse.urlsplit(r["final_url"]).path)
        if m:
            sp = urllib.parse.urlsplit(r["final_url"])
            st, body = fetch_raw(dom, f"{sp.scheme}://{sp.netloc}/products/{m.group(1)}.js", "shopify-js")
            try:
                j = json.loads(body.decode("utf-8", "replace")) if st == 200 else None
            except ValueError:
                j = None
            return bool(isinstance(j, dict) and j.get("title") and (j.get("price") is not None or j.get("variants")))
    return None


def process(job, holdouts):
    if STOPPING.is_set() or ABORT.is_set():
        return None
    dom = Dom(job, holdouts.get(job["domain"], ""))
    if MODE[0] == "quick" and dom.discover_first:
        return None
    for rec in job.get("preload") or []:       # fill mode: what the quick pass verified
        dom.ok.append(rec)
        dom.checks.append(rec)
        dom.tried.add(rec["url"])
        dom.srcs.add(rec.get("src") or "wdc")
        if rec.get("platform"):
            dom.platforms[rec["platform"]] += 1
    if job.get("preload") is not None:
        dom.tried |= set(job.get("tried") or [])
        dom.alive = True
        dom.floor = job.get("floor") or "plain"
    try:
        if MODE[0] == "quick":
            for u in dom.cands[:3]:
                if len(dom.ok) >= 3 or dom.dead_hits >= 2 or STOPPING.is_set():
                    break
                check_url(dom, u, "wdc")
            if dom.ok:
                dom.more, dom.more_kind = url_pattern([r["final_url"] for r in dom.ok]) or "", "url-pattern"
            return finish(dom, "" if dom.ok else ("site-unreachable" if dom.dead_hits >= 2 and not dom.alive else ""))
        if dom.discover_first:
            prod, v = home_links(dom, [])
            if not v:
                return finish(dom, "home-unreachable")
            if v.get("reason") == "bot-check":
                return finish(dom, "home-blocked")
            if not v.get("shop") and v.get("platform") not in SHOP_PLATFORMS:
                return finish(dom, "not-a-shop")
            dom.home_prod = prod
            dom.cands = []
        for u in dom.cands[:4]:
            if len(dom.ok) >= 3 or dom.dead_hits >= 2 or STOPPING.is_set():
                break
            check_url(dom, u, "wdc")
        if dom.dead_hits >= 2 and not dom.alive:
            return finish(dom, "site-unreachable")
        need = 3 - len(dom.ok)
        if dom.alive or dom.ok:
            urls, kind = discover(dom, need)
            n_bad = 0
            for u in urls:
                if len(dom.ok) >= 3 or len(dom.tried) >= 11 or STOPPING.is_set():
                    break
                rec = check_url(dom, u, kind)
                if rec and not rec["ok"]:
                    n_bad += 1
                    if n_bad >= 4 and not dom.ok:
                        break
                    if n_bad >= 6:
                        break
        if dom.ok and not dom.more:
            pat = url_pattern([r["final_url"] for r in dom.ok])
            if pat:
                dom.more, dom.more_kind = pat, "url-pattern"
        if dom.ok and (dom.platforms.most_common(1)[0][0] if dom.platforms else "") == "Shopify":
            dom.shopify_js = shopify_js(dom)
        return finish(dom, "")
    except Exception as e:  # one broken domain must not stop the run
        dom.notes.append(f"exception {type(e).__name__}: {str(e)[:200]}")
        return finish(dom, "exception")


def finish(dom, why):
    if not dom.ok and dom.rate_limited:
        with _slock:
            STATS["dom_ratelimited"] += 1
        return None   # not written: a restart does this domain again
    reasons = collections.Counter(r.get("reason") or "" for r in dom.checks if not r["ok"])
    if dom.ok:
        status, reason = "ok", ""
    else:
        status = "fail"
        reason = why or (reasons.most_common(1)[0][0] if reasons else ("no-product-urls" if dom.alive else "site-unreachable"))
    rec = {"domain": dom.domain, "root": dom.root, "tld": tld_of(dom.domain), "source": dom.source,
           "holdout": dom.holdout, "status": status, "reason": reason, "urls": dom.ok[:3],
           "n_checked": len(dom.checks), "reasons": dict(reasons), "platform": dom.platforms.most_common(1)[0][0] if dom.platforms else "",
           "more_urls_from": dom.more, "more_kind": dom.more_kind, "shopify_js": dom.shopify_js,
           "srcs": sorted(dom.srcs), "credits": dom.credits, "alive": dom.alive, "floor": dom.floor,
           "country_hint": dom.country_hint, "notes": dom.notes, "phase": MODE[0], "checked_at": now()}
    append(DOMAINS, rec)
    with _slock:
        STATS["dom_done"] += 1
        STATS["dom_ok"] += status == "ok"
    return rec


# ------------------------------------------------------------------------------------------------ inputs

def load_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def build_jobs(inputs, holdouts, done, include_holdouts=True):
    by = {}
    for path, source in inputs:
        for r in load_jsonl(path):
            if r.get("url"):
                h = host_of(r["url"])
                if not h:
                    continue
                d = reg_domain(h)
                j = by.setdefault(d, {"domain": d, "hosts": collections.Counter(), "urls": [], "listing": [],
                                      "source": source, "scheme": urllib.parse.urlsplit(r["url"]).scheme or "https"})
                j["hosts"][urllib.parse.urlsplit(r["url"]).netloc.lower()] += 1
                (j["urls"] if int(r.get("entities", 1) or 1) <= 2 else j["listing"]).append(r["url"])
            elif r.get("domain"):
                d = r["domain"]
                if d in by:
                    continue
                by[d] = {"domain": d, "hosts": collections.Counter({urllib.parse.urlsplit(r["root"]).netloc: 1}),
                         "urls": [], "listing": [], "source": r.get("source", source), "discover_first": True,
                         "scheme": urllib.parse.urlsplit(r["root"]).scheme or "https",
                         "country_hint": r.get("country_hint", "")}
    jobs = []
    for d, j in by.items():
        if d in done or tld_of(d) in ("gov", "edu", "mil") or "." not in d:
            continue
        if d in holdouts and not include_holdouts:
            continue
        host = j["hosts"].most_common(1)[0][0]
        jobs.append({"domain": d, "root": f"{j['scheme']}://{host}", "urls": list(dict.fromkeys(j["urls"]))[:6],
                     "source": j["source"], "discover_first": j.get("discover_first", False) or not j["urls"],
                     "country_hint": j.get("country_hint", ""),
                     "kind": 0 if (j["urls"] or j.get("discover_first")) else 1})
    # order: every TLD gets a turn before any TLD gets its second (languages first), .com weighted up; held-out last
    rnd = random.Random(11)
    buckets = collections.defaultdict(list)
    for j in jobs:   # a .com shop whose URLs are in Arabic, Thai, Hebrew... gets its own turn, like a ccTLD
        if j["source"] == "crux" and j.get("country_hint"):
            buckets["crux-" + j["country_hint"].lower()].append(j)   # CrUX sites: one turn per country list
        else:
            buckets[bucket_of(j["domain"], j["urls"])].append(j)
    keyed = []
    for t, js in buckets.items():
        rnd.shuffle(js)
        w = 4.0 if t == "com" else (1.5 if t in ("net", "org", "shop", "store") else 1.0)
        # WDC domains with detail URLs first (they pass most often), then CrUX sites (discovery from the home page,
        # ~4% are shops), then WDC domains with listing pages only (coordinator, 24 Nov: CrUX last)
        n = collections.Counter()
        for j in js:
            kind = 1 if j["source"] == "crux" else (0 if j["kind"] == 0 else 2)
            keyed.append(((j["domain"] in holdouts), kind, n[kind] / w, t, j))
            n[kind] += 1
    keyed.sort(key=lambda k: k[:4])
    return [k[-1] for k in keyed]


# ------------------------------------------------------------------------------------------------ holdouts

URL_KEY = re.compile(rb'"(?:url|page_url|source_url|start_url|final_url)"\s*:\s*"(https?://[^"\\/]+)')
HOST_KEY = re.compile(rb'"(?:host|domain|site)"\s*:\s*"([A-Za-z0-9.-]+\.[A-Za-z]{2,})"')
ANY_URL = re.compile(rb'"(https?://[^"\\/]+)')


def cmd_holdouts(a):
    sets = collections.defaultdict(set)

    def scan_lines(path, name, head=800):
        with open(path, "rb") as f:
            for line in f:
                m = URL_KEY.search(line[:head])
                if m:
                    sets[name].add(reg_domain(m.group(1).decode("utf-8", "ignore")))
                for m in HOST_KEY.finditer(line[:head]):
                    sets[name].add(reg_domain(m.group(1).decode("utf-8", "ignore")))

    data = os.path.join(RUN, "data")
    for fn, name in [("product_dev.jsonl", "product_dev"), ("product_dev_bare.jsonl", "product_dev"),
                     ("product_dev_scrambled.jsonl", "product_dev"), ("product_test.jsonl", "product_test"),
                     ("product_test_bare.jsonl", "product_test"), ("product_test_scrambled.jsonl", "product_test"),
                     ("product_fresh_raw.jsonl", "product_fresh"), ("product_wdc.jsonl", "product_wdc"),
                     ("tasks_crux_dev_v4.jsonl", "crux_dev_v4"), ("tasks_crux_test_v4.jsonl", "crux_test_v4")]:
        p = os.path.join(data, fn)
        if os.path.exists(p):
            scan_lines(p, name)
    lb = os.path.join(RUN, "lockbox")
    for fn in os.listdir(lb):
        p = os.path.join(lb, fn)
        if fn == "product_lockbox_raw.jsonl":
            scan_lines(p, "lockbox")
        elif fn.endswith((".json", ".jsonl")) and os.path.isfile(p):
            raw = open(p, "rb").read()
            for m in ANY_URL.finditer(raw):
                sets["lockbox"].add(reg_domain(m.group(1).decode("utf-8", "ignore")))
            for m in HOST_KEY.finditer(raw):
                sets["lockbox"].add(reg_domain(m.group(1).decode("utf-8", "ignore")))
    man = os.path.join(lb, "corpus", "manifest.jsonl")
    if os.path.exists(man):
        scan_lines(man, "lockbox", head=4000)
    for root in (os.path.join(REPO, "competitor-test", "data"), os.path.join(RUN, "competitor-test")):
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in ("raw", "html", "calls", "docs")]
            for fn in fns:
                if fn in ("forbidden_hosts.json", "accounts-before.json", "accounts-after.json"):
                    continue
                p = os.path.join(dp, fn)
                if "sitemap_pool" in dp and fn.endswith(".json"):
                    sets["competitor-test"].add(reg_domain(fn[:-5]))
                    continue
                if not fn.endswith((".json", ".jsonl")) or os.path.getsize(p) > 50e6:
                    continue
                raw = open(p, "rb").read()
                for m in URL_KEY.finditer(raw):
                    sets["competitor-test"].add(reg_domain(m.group(1).decode("utf-8", "ignore")))
                for m in HOST_KEY.finditer(raw):
                    sets["competitor-test"].add(reg_domain(m.group(1).decode("utf-8", "ignore")))
    prio = ["lockbox", "competitor-test", "product_test", "product_dev", "product_fresh", "product_wdc",
            "crux_test_v4", "crux_dev_v4"]
    out = {}
    for name in reversed(prio):
        for d in sets[name]:
            if d and "." in d:
                out[d] = name if d not in out else out[d]
    # a domain in several sets: name every one of them
    multi = collections.defaultdict(list)
    for name in prio:
        for d in sets[name]:
            multi[d].append(name)
    out = {d: "+".join(ns) for d, ns in multi.items() if d and "." in d}
    os.makedirs(WORK, exist_ok=True)
    json.dump(out, open(HOLDOUTS, "w", encoding="utf-8"), indent=0, sort_keys=True)
    print(json.dumps({k: len(v) for k, v in sets.items()}), f"-> {len(out)} held-out domains in {HOLDOUTS}")


# ------------------------------------------------------------------------------------------------ harvest (WDC)

THIN_ONLY = [False]
ONLY_TLDS = [None]
WDC = "https://data.dws.informatik.uni-mannheim.de/structureddata/2024-12/quads/classspecific/Product"
TYPE_RE = re.compile(r'^(?:_:\S+|<[^>]+>) <http://www\.w3\.org/1999/02/22-rdf-syntax-ns#type> '
                     r'<https?://schema\.org/Product> <([^>]+)>')


def _exists(k):
    try:
        urllib.request.urlopen(urllib.request.Request(f"{WDC}/part_{k}.gz", method="HEAD"), timeout=30)
        return True
    except Exception:
        return False


def count_parts():
    lo, hi = 0, 1
    while _exists(hi):
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if _exists(mid) else (lo, mid)
    return hi


def wanted_tld(t):
    return len(t) == 2 and t not in GENERIC_CC and t not in ("us",)


SCRIPT_BUCKETS = [("ar", r"[؀-ۿ]"), ("he", r"[֐-׿]"), ("th", r"[฀-๿]"),
                  ("ko", r"[가-힯]"), ("ja", r"[぀-ヿ]"), ("zh", r"[一-鿿]"),
                  ("hi", r"[ऀ-ॿ]"), ("el", r"[Ͱ-Ͽ]"), ("cyr", r"[Ѐ-ӿ]"),
                  ("vi", r"[ươđạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹƯƠĐ]"), ("tr", r"[şğıŞĞİ]")]
# no IGNORECASE: with it, Python matches the Turkish dotless/dotted i against every ASCII i
SCRIPT_BUCKETS = [(k, re.compile(p)) for k, p in SCRIPT_BUCKETS]
THIN_TLDS = set("tr th id vn sa ae eg in il kr jp tw hk gr ua cn ma dz qa kw my ph pk bd ir jo lb om bh tn iq "
                "kz uz az ge am lk np mn kh la mm".split())


def url_script(url):
    """The non-Latin script (or Turkish / Vietnamese letters) of a URL's decoded path, else ''."""
    try:
        p = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    except ValueError:
        return ""
    for k, rx in SCRIPT_BUCKETS:
        if rx.search(p):
            return k
    return ""


def bucket_of(domain, urls):
    """Ordering bucket: the TLD, or for a generic TLD the script its URLs are written in (g-ar, g-th, ...)."""
    t = tld_of(domain)
    if len(t) == 2 and t not in GENERIC_CC:
        return t
    for u in urls[:4]:
        s = url_script(u)
        if s:
            return "g-" + s
    return t


def harvest_part(k, known, per_host):
    url = f"{WDC}/part_{k}.gz"
    hosts = collections.OrderedDict()
    cur, n = None, 0

    def flush(page, n):
        if not page or n > 2:
            return
        h = host_of(page)
        if not h:
            return
        d = reg_domain(h)
        if d in known:
            return
        t = tld_of(d)
        if THIN_ONLY[0]:   # thin languages: their ccTLDs, or a generic TLD with URLs in their script
            if not (t in THIN_TLDS or (bucket_of(d, [page]).startswith("g-") and bucket_of(d, [page]) != "g-cyr")):
                return
        elif ONLY_TLDS[0]:   # a harvest of named endings (--only-tlds com): the frozen product sets are half .com
            if t not in ONLY_TLDS[0]:
                return
        elif not wanted_tld(t):
            return
        lst = hosts.setdefault(d, [])
        if len(lst) < per_host:
            lst.append((page, n))

    for attempt in range(6):
        if attempt:
            time.sleep(30 * attempt)  # the WDC server refuses more than a few parallel downloads per client
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "scrape-ai-corpus/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                for line in io.TextIOWrapper(gzip.GzipFile(fileobj=r), encoding="utf-8", errors="replace"):
                    if "schema.org/Product>" not in line:
                        continue
                    m = TYPE_RE.match(line)
                    if not m:
                        continue
                    page = m.group(1)
                    if page != cur:
                        flush(cur, n)
                        cur, n = page, 0
                    n += 1
                flush(cur, n)
            return k, hosts
        except Exception as e:
            print(f"part {k} attempt {attempt + 1} failed: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
            hosts.clear()
            cur, n = None, 0
    return k, None


def cmd_harvest(a):
    THIN_ONLY[0] = a.thin
    ONLY_TLDS[0] = set(a.only_tlds.split(",")) if a.only_tlds else None
    guard.wait_ok(label="harvest")
    os.makedirs(WORK, exist_ok=True)
    tag = ("_" + a.tag) if a.tag else ""      # a tagged harvest keeps its own candidate file and list of parts done
    out = os.path.join(WORK, f"cands_wdc_ext{tag}.jsonl")
    done_f = os.path.join(WORK, f"harvest_parts_done{tag}.txt")
    done = set(int(x) for x in open(done_f).read().split()) if os.path.exists(done_f) else set()
    known = set()
    for p, _ in DEFAULT_INPUTS:
        for r in load_jsonl(p):
            if r.get("url"):
                known.add(reg_domain(host_of(r["url"])))
    tld_n = collections.Counter()
    for r in load_jsonl(out):
        d = reg_domain(host_of(r["url"]))
        if d not in known:
            known.add(d)
            tld_n[tld_of(d)] += 1
    total = count_parts()
    rnd = random.Random(a.seed)
    order = [k for k in rnd.sample(range(total), total) if k not in done]
    picks = order[: max(0, a.parts - len(done))]
    print(f"{total} Product parts; {len(done)} done; streaming {len(picks)} more with {a.threads} threads", flush=True)
    lock = threading.Lock()

    def cap(t):
        return a.cap_english if t in ENGLISH_CC else a.cap_tld

    with cf.ThreadPoolExecutor(a.threads) as ex:
        futs = [ex.submit(harvest_part, k, set(known), a.per_host) for k in picks]
        for f in cf.as_completed(futs):
            k, hosts = f.result()
            if hosts is None:
                continue
            n_new = 0
            with lock:
                with open(out, "a", encoding="utf-8") as fo:
                    for d, pages in hosts.items():
                        t = bucket_of(d, [p for p, _ in pages])
                        if d in known or tld_n[t] >= cap(t):
                            continue
                        known.add(d)
                        tld_n[t] += 1
                        n_new += 1
                        for page, n in sorted(pages, key=lambda x: x[1]):
                            fo.write(json.dumps({"url": page, "host": host_of(page), "tld": t, "type": "Product",
                                                 "entities": n, "part": k}) + "\n")
                with open(done_f, "a") as fd:
                    fd.write(f"{k}\n")
            print(f"part {k}: {len(hosts)} ccTLD domains seen, {n_new} new; top TLDs {tld_n.most_common(8)}", flush=True)
    print(f"harvest done: {sum(tld_n.values())} new domains in {out}", flush=True)


# ------------------------------------------------------------------------------------------------ CrUX

CRUX = "https://raw.githubusercontent.com/zakird/crux-top-lists/main/data/country/{cc}/{month}.csv.gz"
CRUX_SKIP = re.compile(r"porn|xxx|sex|nude|naked|hentai|escort|onlyfans|xvideo|xnxx|redtube|brazzers|cam4|chaturbate|"
                       r"adult|casino|bet|google|facebook|youtube|wikipedia|instagram|twitter|tiktok|whatsapp|"
                       r"\.gov|\.edu|\.mil|bank|news|gazet|zeitung|journal|tv\b|radio|weather|mail|login|cloud|"
                       r"\.ac\.|univ|school|hospital|clinic|police|tax|forum|wiki|blog|torrent|anime|manga|game", re.I)


def cmd_crux(a):
    os.makedirs(WORK, exist_ok=True)
    known = set(json.load(open(HOLDOUTS, encoding="utf-8"))) if os.path.exists(HOLDOUTS) else set()
    for p in [x for x, _ in DEFAULT_INPUTS] + [os.path.join(WORK, "cands_wdc_ext.jsonl")]:
        for r in load_jsonl(p):
            if r.get("url"):
                known.add(reg_domain(host_of(r["url"])))
    out = a.out or os.path.join(WORK, "cands_crux.jsonl")
    for r in load_jsonl(out):
        known.add(r["domain"])
    rnd = random.Random(a.seed)
    n_all = 0
    with open(out, "a", encoding="utf-8") as fo:
        for cc in a.countries.split(","):
            rows = None
            for month in a.months.split(","):
                try:
                    raw = urllib.request.urlopen(CRUX.format(cc=cc, month=month), timeout=60).read()
                    rows = list(csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)), encoding="utf-8")))
                    break
                except Exception:
                    continue
            if not rows:
                print(f"{cc}: no list", flush=True)
                continue
            n = 0
            for bucket, share in ((1000, 0.15), (10000, 0.4), (100000, 0.45)):
                pool = [r["origin"] for r in rows if int(r["rank"]) == bucket and not CRUX_SKIP.search(r["origin"])]
                rnd.shuffle(pool)
                k = 0
                for o in pool:
                    if k >= int(a.per_country * share):
                        break
                    h = host_of(o)
                    d = reg_domain(h)
                    if not h or d in known:
                        continue
                    known.add(d)
                    fo.write(json.dumps({"domain": d, "root": o.rstrip("/"), "source": "crux", "country_hint": cc.upper(),
                                         "rank": bucket}) + "\n")
                    k += 1
                    n += 1
            n_all += n
            print(f"{cc}: {n} sites", flush=True)
    print(f"{n_all} sites -> {out}")


# ------------------------------------------------------------------------------------------------ run

def monitor(t0, a):
    last = dict(STATS)
    last_t = time.time()
    tune_t = time.time()
    win = collections.Counter()
    paused = False
    while not STOPPING.is_set():
        time.sleep(15)
        if os.path.exists(STOP_FILE):
            STOPPING.set()
            print("[stop] STOP file found: finishing the domains in flight", flush=True)
        fixed = None
        try:
            txt = open(CONC_FILE).read().strip()
            if txt.startswith("fixed"):
                fixed = int(txt.split()[1])
        except (OSError, ValueError, IndexError):
            pass
        try:
            free_c, free_d = shutil.disk_usage("C:\\").free, shutil.disk_usage("D:\\").free
        except OSError:
            free_c = free_d = 1e12
        if free_c < MIN_C or free_d < MIN_D or guard.free_commit() < guard.MIN_COMMIT:
            if not paused:
                print(f"[guard] pausing: C {free_c / 1e9:.1f} GB, D {free_d / 1e9:.1f} GB free", flush=True)
            GATE.set(0)
            paused = True
            continue
        if paused:
            paused = False
            GATE.set(a.workers)
        cur = dict(STATS)
        d = {k: cur.get(k, 0) - last.get(k, 0) for k in cur}
        win.update(d)
        dt_s = time.time() - last_t
        if time.time() - tune_t >= 120:
            req = max(win["req"], 1)
            err = (win["s429"] + win["conn"]) / req
            if fixed:
                GATE.set(fixed)
            elif err < 0.03 and GATE.limit < a.max_workers:
                GATE.set(min(a.max_workers, GATE.limit + a.step))
            elif err > 0.10:
                GATE.set(max(10, int(GATE.limit * 0.8)))
            print(f"[tune] window req={win['req']} err={err:.1%} (429={win['s429']} conn={win['conn']} 5xx={win['s5xx']})"
                  f" -> concurrency {GATE.limit}", flush=True)
            win.clear()
            tune_t = time.time()
            try:
                with open(CONC_FILE + ".now", "w") as f:
                    f.write(str(GATE.limit))
            except OSError:
                pass
        if int(time.time() - t0) % 60 < 15:
            el = (time.time() - t0) / 60
            print(f"[{el:5.1f} min] domains {cur.get('dom_done', 0)} ok {cur.get('dom_ok', 0)} | req {cur.get('req', 0)} "
                  f"({d.get('req', 0) / max(dt_s, 1):.1f}/s) credits {cur.get('credits', 0)} | 429 {cur.get('s429', 0)} "
                  f"conn {cur.get('conn', 0)} | conc {GATE.limit} active {GATE.active} | html {HTML_BYTES[0] / 1e9:.2f} GB",
                  flush=True)
        last, last_t = cur, time.time()


def cmd_run(a):
    guard.wait_ok(label="product_seeds run")
    os.makedirs(WORK, exist_ok=True)
    if not secret("SCRAPE_DO_TOKEN"):
        sys.exit("SCRAPE_DO_TOKEN not found")
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    holdouts = json.load(open(HOLDOUTS, encoding="utf-8")) if os.path.exists(HOLDOUTS) else {}
    if not holdouts:
        sys.exit("run `holdouts` first")
    # a failed domain whose checks ended on a 429 (before 24 Nov 2026 15:00 the run recorded those) is done again
    done = {r["domain"] for r in load_jsonl(DOMAINS)
            if r["status"] == "ok" or not any("429" in k for k in (r.get("reasons") or {}))}
    for r in load_jsonl(CHECKS):
        if r.get("status") != 429:
            CACHE[r["url"]] = r
    for dp, _, fns in os.walk(HTML_DIR):
        for fn in fns:
            HTML_BYTES[0] += os.path.getsize(os.path.join(dp, fn))
    inputs = []
    for spec in a.inputs.split(","):
        p, _, src = spec.partition("=")
        inputs.append((p, src or "wdc-2024"))
    MODE[0] = a.mode
    jobs = build_jobs(inputs, holdouts, done if a.mode != "fill" else set(), include_holdouts=not a.skip_holdouts)
    if a.mode == "fill":
        # the quick pass's domains: ok ones get up to 3 URLs and a sitemap / products.json; alive failures get a rescue
        order = {j["domain"]: i for i, j in enumerate(jobs)}
        by = {j["domain"]: j for j in jobs}
        tried = collections.defaultdict(list)
        for c in load_jsonl(CHECKS):
            tried[c["domain"]].append(c["url"])
        fills = []
        for d, r in latest_domains().items():
            if r.get("phase") != "quick":
                continue
            if r["status"] == "ok" and len(r["urls"]) >= 3 and (not a.fill_all or r.get("more_kind") not in ("url-pattern", "")):
                continue
            if r["status"] != "ok" and (not r.get("alive") or r["reason"].split(":")[0] not in RESCUE):
                continue
            j = dict(by.get(d) or {"domain": d, "root": r["root"], "urls": [], "source": r["source"]})
            j["preload"] = r["urls"] if r["status"] == "ok" else []
            j["tried"] = tried[d]
            j["floor"] = r.get("floor")
            j["discover_first"] = False
            j["urls"] = [u for u in j.get("urls", []) if u not in set(tried[d])]
            fills.append(j)
        # custom and other platforms before Shopify / WooCommerce (independent templates first)
        plat = {d: r.get("platform") for d, r in latest_domains().items()}
        # verified shops short of 3 URLs before rescues of failed ones (rescues pass ~15%)
        fills.sort(key=lambda j: (not j["preload"], plat.get(j["domain"]) in ("Shopify", "WooCommerce"),
                                  order.get(j["domain"], 10 ** 9)))
        if a.crux_share > 0:
            # thin languages while the fill runs: CrUX sites (one turn per country list) mixed in at crux_share
            seen = set(latest_domains())
            crux = [j for j in jobs if j["source"] == "crux" and j["domain"] not in seen and j["domain"] not in holdouts]
            mixed, k = [], max(1, round(1 / a.crux_share) - 1)
            ci = iter(crux)
            for i, j in enumerate(fills):
                mixed.append(j)
                if (i + 1) % k == 0:
                    nxt = next(ci, None)
                    if nxt:
                        mixed.append(nxt)
            mixed += list(ci)
            fills = mixed
        jobs = fills
    if a.only_holdouts:
        jobs = [j for j in jobs if j["domain"] in holdouts]
    if a.only_thin:   # thin languages: their ccTLDs, or generic-TLD shops whose URLs are in their script
        jobs = [j for j in jobs if j["source"] != "crux" and (tld_of(j["domain"]) in THIN_TLDS or (
            bucket_of(j["domain"], j["urls"]).startswith("g-") and bucket_of(j["domain"], j["urls"]) != "g-cyr"))]
    if a.limit:
        jobs = jobs[: a.limit]
    print(f"{len(jobs)} domains to do ({len(done)} done before, {len(CACHE)} cached URL checks, "
          f"{sum(j['domain'] in holdouts for j in jobs)} held-out last); concurrency {a.workers} -> max {a.max_workers}",
          flush=True)
    GATE.set(a.workers)
    t0 = time.time()
    threading.Thread(target=monitor, args=(t0, a), daemon=True).start()
    with cf.ThreadPoolExecutor(a.threads) as ex:
        futs = [ex.submit(process, j, holdouts) for j in jobs]
        for f in cf.as_completed(futs):
            f.result()
    STOPPING.set()
    print(f"run finished: {STATS.get('dom_done', 0)} domains, {STATS.get('dom_ok', 0)} ok, credits {STATS.get('credits', 0)}",
          flush=True)


# ------------------------------------------------------------------------------------------------ export

DOM_COLS = ["domain", "tld", "country", "language", "currency", "platform", "product_url_1", "product_url_2",
            "product_url_3", "verified_urls", "label_source", "fetch_level", "more_urls_from", "holdout", "source",
            "checked_at"]
URL_COLS = ["domain", "url", "language", "currency", "platform", "label_source", "fetch_level", "http_status", "title",
            "checked_at"]
LABEL_ORDER = ["jsonld", "microdata", "og-meta", "shopify-json"]


def latest_domains():
    last = {}
    for r in load_jsonl(DOMAINS):
        prev = last.get(r["domain"])
        if prev is None or r["status"] == "ok" or prev["status"] != "ok":
            last[r["domain"]] = r
    return last


# country codes written where a language code belongs (<html lang="gb">, "mx", "vn"): the language they stand for
LANG_FIX = {"gb": "en", "us": "en", "au": "en", "mx": "es", "vn": "vi", "br": "pt", "cn": "zh", "tw": "zh",
            "hk": "zh", "ee": "et", "rs": "sr", "al": "sq", "by": "be", "il": "he", "ge": "ka", "kz": "kk",
            "at": "de", "ch": "de", "be": "be", "kh": "km", "pe": "es", "cl": "es", "co": "es", "ar": "ar"}


def fix_lang(v):
    v = (v or "").lower()
    return LANG_FIX.get(v, v)


def majority(vals):
    vals = [v for v in vals if v]
    return collections.Counter(vals).most_common(1)[0][0] if vals else ""


def domain_row(r, holdouts):
    urls = r["urls"][:3]
    labels = set()
    for u in urls:
        labels |= set(u.get("labels") or [])
    if r.get("shopify_js"):
        labels.add("shopify-json")
    lab = "+".join(x for x in LABEL_ORDER if x in labels) or "none"
    lang = majority([fix_lang(u.get("lang")) for u in urls])
    cur = majority([u.get("currency") for u in urls]).upper()
    region = majority([u.get("region") for u in urls])
    country, csrc = country_of(r["tld"], cur, lang, region)
    if not country and r.get("country_hint"):
        country, csrc = r["country_hint"], "crux-list"
    plat = majority([u.get("platform") for u in urls]) or r.get("platform") or "custom"
    level = min((u.get("level") or "plain" for u in urls), key=lambda x: RANK.get(x, 9))
    src = r["source"]
    extra = sorted(set(r.get("srcs") or []) - {"wdc"})
    if extra:
        src += "+" + "+".join(extra)
    return {"domain": r["domain"], "tld": r["tld"], "country": country, "language": lang, "currency": cur,
            "platform": plat, "product_url_1": urls[0]["final_url"] if urls else "",
            "product_url_2": urls[1]["final_url"] if len(urls) > 1 else "",
            "product_url_3": urls[2]["final_url"] if len(urls) > 2 else "", "verified_urls": len(urls),
            "label_source": lab, "fetch_level": level, "more_urls_from": r.get("more_urls_from") or "",
            "holdout": holdouts.get(r["domain"], r.get("holdout") or ""), "source": src,
            "checked_at": max(u["checked_at"] for u in urls) if urls else r["checked_at"], "_country_src": csrc}


def ledger_totals():
    tot = collections.Counter()
    by_level = collections.Counter()
    by_purpose = collections.Counter()
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                tot["requests"] += 1
                tot["credits"] += r.get("cost") or 0
                by_level[r.get("level")] += r.get("cost") or 0
                by_purpose[r.get("purpose")] += r.get("cost") or 0
    return {"requests": tot["requests"], "credits": tot["credits"], "credits_by_level": dict(by_level),
            "credits_by_purpose": dict(by_purpose)}


def cmd_export(a):
    holdouts = json.load(open(HOLDOUTS, encoding="utf-8")) if os.path.exists(HOLDOUTS) else {}
    last = latest_domains()
    refl = load_refilter()
    scr = load_screen()
    rows, url_rows, nomark = [], [], []
    for d, r in sorted(last.items()):
        if r["status"] != "ok":
            continue
        # a URL whose stored page fails the current rules is dropped; a domain left with none is dropped too
        bad = [u for u in r["urls"] if refl.get(u["final_url"], {}).get("ok") is False
               or scr.get(u["final_url"], {}).get("action") == "drop"]
        for u in bad:
            if u["final_url"] not in refl or refl[u["final_url"]].get("ok") is not False:
                refl[u["final_url"]] = {"ok": False, "reason": "screen:" + (scr[u["final_url"]].get("reason") or "doubtful")}
        if bad:
            r["urls"] = [u for u in r["urls"] if u not in bad]
            if not r["urls"]:
                r["status"] = "fail"
                r["reason"] = "refilter:" + (refl[bad[0]["final_url"]]["reason"] or "?")
                continue
        # pages without markup cannot give training labels (coordinator review, 24 Nov): a domain whose verified
        # pages are all label_source none goes to no_markup_domains.csv; elsewhere its unlabelled URLs are left out
        labelled = [u for u in r["urls"] if set(u.get("labels") or []) - {"none"}]
        if not labelled:
            nomark.append(domain_row(r, holdouts))
            r["status"], r["reason"] = "no-markup", "no-markup"
            continue
        r["urls"] = labelled
        row = domain_row(r, holdouts)
        rows.append(row)
        dom_js = bool(r.get("shopify_js"))
        for u in r["urls"][:3]:
            labs = set(u.get("labels") or [])
            if dom_js and "/products/" in u["final_url"]:
                labs.add("shopify-json")
            url_rows.append({"domain": d, "url": u["final_url"], "language": fix_lang(u.get("lang")),
                             "currency": (u.get("currency") or "").upper(), "platform": u.get("platform") or "custom",
                             "label_source": "+".join(x for x in LABEL_ORDER if x in labs) or "none",
                             "fetch_level": u.get("level", ""), "http_status": u.get("status", ""),
                             "title": re.sub(r"[\r\n\t]+", " ", u.get("title") or "")[:200],
                             "checked_at": u["checked_at"]})
    with open(os.path.join(OUT, "ecommerce_domains.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, DOM_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(OUT, "ecommerce_product_urls.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, URL_COLS)
        w.writeheader()
        w.writerows(url_rows)
    with open(os.path.join(OUT, "no_markup_domains.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, DOM_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(nomark)
    stats = make_stats(rows, url_rows, last)
    stats["totals"]["no_markup_domains"] = len(nomark)
    json.dump(stats, open(os.path.join(OUT, "stats.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    write_readme(stats)
    s = stats["totals"]
    print(f"domains {s['domains']} (non-held-out {s['domains_trainable']}), urls {s['urls']}, languages {s['languages']}, "
          f"credits {stats['credits']['credits']}")
    print("languages:", list(stats["by_language"].items())[:45])
    print("platforms:", list(stats["by_platform"].items())[:15])
    print("label_source:", stats["by_label_source"])


def make_stats(rows, url_rows, last):
    C = collections.Counter
    train = [r for r in rows if not r["holdout"]]
    attempted = list(last.values())
    fails = [r for r in attempted if r["status"] != "ok"]
    url_checks = load_jsonl(CHECKS)
    seen_urls = {}
    for c in url_checks:
        if c.get("status") != 429:
            seen_urls[c["url"]] = c
    url_reasons = C((c.get("reason") or "?").split(":")[0] for c in seen_urls.values() if not c["ok"])
    src_attempt = C(r["source"] for r in attempted)
    src_ok = C(r["source"] for r in attempted if r["status"] == "ok")
    lab_each = C()
    for r in rows:
        for x in r["label_source"].split("+"):
            lab_each[x] += 1
    plat = C(r["platform"] for r in rows)
    themes = sum(plat[p] for p in ("Shopify", "WooCommerce"))
    indep = [r for r in rows if r["platform"] not in ("Shopify", "WooCommerce")]
    independent = {"domains": len(indep), "domains_trainable": sum(1 for r in indep if not r["holdout"]),
                   "custom_only": sum(1 for r in indep if r["platform"] == "custom"),
                   "urls": sum(r["verified_urls"] for r in indep),
                   "languages": len({r["language"] for r in indep if r["language"]}),
                   "countries": len({r["country"] for r in indep if r["country"]}),
                   "by_language": dict(C(r["language"] or "?" for r in indep).most_common()),
                   "by_country": dict(C(r["country"] or "?" for r in indep).most_common()),
                   "by_label_source": dict(C(r["label_source"] for r in indep).most_common()),
                   "by_platform": dict(C(r["platform"] for r in indep).most_common())}
    return {
        "independent_platforms": independent,
        "built_at": now(),
        "totals": {"domains": len(rows), "domains_trainable": len(train), "domains_held_out": len(rows) - len(train),
                   "urls": len(url_rows), "languages": len({r["language"] for r in rows if r["language"]}),
                   "countries": len({r["country"] for r in rows if r["country"]}),
                   "domains_attempted": len(attempted), "domain_pass_rate": round(len(rows) / max(len(attempted), 1), 3),
                   "url_checks": len(seen_urls), "url_pass_rate": round(sum(c["ok"] for c in seen_urls.values()) / max(len(seen_urls), 1), 3),
                   "shopify_woocommerce_share": round(themes / max(len(rows), 1), 3),
                   "verified_urls_per_domain": dict(sorted(C(r["verified_urls"] for r in rows).items()))},
        "by_language": dict(C(r["language"] or "?" for r in rows).most_common()),
        "by_language_trainable": dict(C(r["language"] or "?" for r in train).most_common()),
        "by_country": dict(C(r["country"] or "?" for r in rows).most_common()),
        "country_source": dict(C(r["_country_src"] or "none" for r in rows).most_common()),
        "by_platform": dict(plat.most_common()),
        "by_label_source": dict(C(r["label_source"] for r in rows).most_common()),
        "label_source_any": dict(lab_each.most_common()),
        "by_fetch_level": dict(C(r["fetch_level"] for r in rows).most_common()),
        "by_source": dict(C(r["source"] for r in rows).most_common()),
        "by_holdout": dict(C(r["holdout"] or "-" for r in rows).most_common()),
        "more_urls_from_kind": dict(C(last[r["domain"]].get("more_kind") or "none" for r in rows).most_common()),
        "pass_rate_by_source": {s: {"attempted": n, "ok": src_ok[s], "rate": round(src_ok[s] / n, 3)} for s, n in src_attempt.items()},
        "dropped_domains_by_reason": dict(C((r["reason"] or "?").split(":")[0] for r in fails).most_common()),
        "dropped_urls_by_reason": dict(url_reasons.most_common()),
        "credits": ledger_totals(),
        "html_store_gb": round(sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(HTML_DIR) for f in fs) / 1e9, 3),
    }


def _table(d, n=60, head=("value", "domains")):
    lines = [f"| {head[0]} | {head[1]} |", "|---|---:|"]
    for k, v in list(d.items())[:n]:
        lines.append(f"| {k} | {v} |")
    if len(d) > n:
        lines.append(f"| ({len(d) - n} more in stats.json) | |")
    return "\n".join(lines)


def write_readme(s):
    t = s["totals"]
    rc = ""
    rp = os.path.join(OUT, "recheck.json")
    if os.path.exists(rp):
        r = json.load(open(rp, encoding="utf-8"))
        rc = f"Last self-check ({r['at']}): {r['pass']} of {r['n']} random rows still pass on a fresh fetch of product_url_1."
    txt = f"""# E-commerce product seed list ({s['built_at'][:10]})

Seed domains for retraining Laya's product model. **{t['domains']} verified e-commerce domains** ({t['domains_trainable']}
not in any held-out set), **{t['urls']} verified product URLs**, {t['languages']} languages, {t['countries']} countries.
{rc}

## Files

| File | What |
|---|---|
| `ecommerce_domains.csv` | one row per domain (columns below) |
| `ecommerce_product_urls.csv` | one row per verified URL: domain, url, language, currency, platform, label_source, fetch_level, http_status, title, checked_at |
| `no_markup_domains.csv` | {t.get('no_markup_domains', 0)} shops whose verified pages carry no product markup (same columns): no training labels, and the likeliest wrong page type; kept apart |
| `stats.json` | every count in this file, plus pass rates and drop reasons |
| `ledger.jsonl` | every Scrape.do call (url, level, purpose, status, credits) |
| `html/` | gzipped HTML of the verified pages ({s['html_store_gb']} GB), file named `<domain>__<md5(url)[:12]>.html.gz` |
| `work/` | resumable state of the run (domains.jsonl, checks.jsonl, candidate files, run.log) |

## How it was built

1. **Candidates.** Web Data Commons, Oct 2024 extraction, pages that publish schema.org Product: the two earlier
   harvests (47,569 + 61,277 URLs) plus new Product parts streamed today, keeping detail pages on country-code TLDs
   (capped per host and per TLD). Popular sites per country from the Chrome UX Report lists (`crux`) for thin languages.
2. **Order.** Every TLD got a turn before any TLD got its second, so languages fill before more `.com`.
   Held-out domains were checked last.
3. **Verify** (code: `corpus_tools/product_seeds.py`, `check_page`). Each URL fetched through Scrape.do today:
   plain first, render for a thin JavaScript shell, super for a block page, super+render last. A URL passes when
   the final status is 200 with HTML on the same registrable domain, the page is not home, search, error, parked,
   login, age-gate or bot-check, it declares exactly one product (JSON-LD or microdata Product with a name and a price
   above 0, or `og:type` product with price meta; 3+ distinct products or a product list without one main product is a
   listing and fails), no non-shop main entity (event, job, real estate, travel, recipe, software, vehicle), and the
   HTML carries a shop signal (cart, basket or checkout in ~30 languages, or a shop platform). Pages without structured
   data pass only on one h1 + a price near it + an add-to-cart control, with `label_source` = `none`; those shops are
   kept apart in `no_markup_domains.csv`.
   Category screens (after two independent reviews): a category page template (`tax-product_cat`, PrestaShop
   `id="category"`, Magento `catalog-category-view`, Shopify `template-collection`, Shopware navigation...) fails
   anywhere; a category-shaped URL (`/collections/<x>` without `/products/`, `/category/`, `/product-category/`,
   `/c/<x>`, PrestaShop `/<id>-<slug>` without `.html`, ...) passes only on a product template; sort/filter/page
   query strings fail; og-meta alone needs `og:type` product and a price; gift cards, vouchers, tickets, rooms fail.
   Every stored page is re-run under the latest rules (`refilter`), and category-shaped URLs were fetched again
   (`screen`): a doubtful URL is dropped when its shop has another verified URL.
4. **Passes.** A quick pass checked the WDC candidate URLs only (rows fast); a fill pass then brought shops up to 3
   URLs and rescued live sites whose year-old URLs were dead: Shopify `products.json` (spread over product types),
   else the product sitemap (robots.txt / sitemap indexes; picks spread across the file), else product-shaped links
   on the home page; custom platforms first. Up to 11 URLs checked per domain.
5. **Holdouts.** Registrable domains of product_dev, product_test, product_fresh, product_wdc, tasks_crux_dev_v4,
   tasks_crux_test_v4, the lockbox and the competitor test. They stay in the CSV with `holdout` filled:
   **training must skip every row whose `holdout` is not empty.**

## Columns of ecommerce_domains.csv

| Column | Meaning |
|---|---|
| domain, tld | registrable domain (public suffix list, private suffixes such as myshopify.com included) |
| country | ccTLD; else a one-country currency; else the page locale region; else EUR/USD + language; else empty |
| language | `<html lang>` of the verified pages (majority); the text's script or stop words overrule an English default |
| currency | the offer's priceCurrency (else og price currency, else Shopify's active currency) |
| platform | HTML fingerprints (Shopify, WooCommerce, Magento, PrestaShop, ... ~60), `custom` when none fits |
| product_url_1..3 | verified product pages (final URL after redirects) |
| verified_urls | how many of the three are filled |
| label_source | where training labels can come from: jsonld, microdata, og-meta, shopify-json (`/products/<handle>.js` answered), joined with `+`; `none` = no markup |
| fetch_level | cheapest Scrape.do level that worked: plain, render, super, super+render |
| more_urls_from | products.json, a product sitemap URL, or a URL pattern (`*` = any handle) |
| holdout | held-out set(s) the domain is in, else empty |
| source | wdc-2024 or crux, `+products.json` / `+sitemap` / `+home-links` when URLs came from there |
| checked_at | UTC time of the last verification |

## Counts

Shopify + WooCommerce share: **{t['shopify_woocommerce_share']:.0%}** of domains (one theme on many shops is one
template: cap them per theme family when sampling for training). Domain pass rate {t['domain_pass_rate']:.0%} of
{t['domains_attempted']} domains tried; URL pass rate {t['url_pass_rate']:.0%} of {t['url_checks']} URLs checked.

### Shopify + WooCommerce vs custom and other platforms

Shopify and WooCommerce shops share a few themes each, so many of their domains are few templates. The rows on any
other platform (custom builds, Magento, PrestaShop, OpenCart, Wix, VTEX, Ticimax, ...) are the independent templates.

| | Shopify + WooCommerce | custom and other platforms |
|---|---:|---:|
| domains | {t['domains'] - s['independent_platforms']['domains']} | {s['independent_platforms']['domains']} (custom alone: {s['independent_platforms']['custom_only']}) |
| share | {t['shopify_woocommerce_share']:.0%} | {1 - t['shopify_woocommerce_share']:.0%} |
| verified URLs | {t['urls'] - s['independent_platforms']['urls']} | {s['independent_platforms']['urls']} |
| languages | | {s['independent_platforms']['languages']} |
| countries | | {s['independent_platforms']['countries']} |

Custom and other platforms by language:
{_table(s['independent_platforms']['by_language'], 40)}

Custom and other platforms by label source:
{_table(s['independent_platforms']['by_label_source'], 15)}

Custom and other platforms by platform:
{_table(s['independent_platforms']['by_platform'], 30)}

### By language
{_table(s['by_language'])}

### By country
{_table(s['by_country'], 50)}

### By platform
{_table(s['by_platform'], 40)}

### By label source
{_table(s['by_label_source'], 20)}

### By fetch level
{_table(s['by_fetch_level'], 10)}

### By source
{_table(s['by_source'], 20)}

### Held-out domains in the file
{_table(s['by_holdout'], 20)}

## What was dropped and why

Domains ({t['domains_attempted'] - t['domains']} dropped; main reason of each):
{_table(s['dropped_domains_by_reason'], 30, ('reason', 'domains'))}

URLs ({t['url_checks']} checked):
{_table(s['dropped_urls_by_reason'], 30, ('reason', 'urls'))}

## Credits

{s['credits']['requests']} Scrape.do requests, **{s['credits']['credits']} credits** (by level: {s['credits']['credits_by_level']};
by purpose: {s['credits']['credits_by_purpose']}). Every call is in `ledger.jsonl`.

## Re-run

From the scrape-ai repo root (`.venv\\Scripts\\python.exe -I corpus_tools/product_seeds.py <cmd>`):

```
holdouts                                          # held-out domains -> work/holdouts.json
harvest --parts 34 --threads 2                    # more WDC Product parts, ccTLD detail pages (the WDC server
harvest --thin --parts 70 --threads 2             #   refuses more than ~2 parallel downloads); --thin: thin languages
crux --countries sa,ae,...,ph --per-country 1200 --out work/cands_crux_thin.jsonl
run --mode quick --inputs <WDC files>             # candidate URLs only: rows fast (country TLDs first, .com later)
run --mode quick --only-holdouts --inputs ...     # held-out domains, so they are in the file, marked
run --mode quick --only-thin --inputs ...         # thin-language TLDs and script buckets
run --mode fill --crux-share 0.25 --inputs <WDC files>,work/cands_crux_thin.jsonl=crux
                                                  # up to 3 URLs + sitemap/products.json, rescue of live sites with
                                                  #   dead WDC URLs (custom platforms first), CrUX sites mixed in
refilter                                          # re-run the current rules over every stored page
screen --domains <d1,d2>                          # fetch category-shaped URLs (and named domains) again, decide
export                                            # CSVs, stats.json, this README
recheck --n 150                                   # fetch product_url_1 of 150 random usable rows again
```
`<WDC files>` = `<run>/prod/urls_wdc_product.jsonl=wdc-2024,<run>/pod_keep/prod2/urls.jsonl=wdc-2024,
<run>/product_seeds_2026-11-24/work/cands_wdc_ext.jsonl=wdc-2024` (`<run>` = SCRAPE_AI_RUN). Keep `--max-workers 100`
(the Scrape.do account is shared with other jobs).

**Where the run stopped** is in `work/run.log` (last line) and `work/domains.jsonl`: re-running the same `run` command
continues with the domains not done yet. The quick pass covered every WDC candidate on country-code TLDs that it
reached by interleaving TLDs; `.com` candidates and CrUX sites are only partly done (see "Counts" for what was tried).
`run` is resumable: every finished domain is a line in `work/domains.jsonl` and every URL verdict a line in
`work/checks.jsonl`; a restart skips both. Put a file named `STOP` in `work/` to stop cleanly; write `fixed N` into
`work/concurrency.txt` to pin the concurrency.
"""
    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write(txt)


# ------------------------------------------------------------------------------------------------ refilter

RULES_VERSION = "2026-11-24j"   # bump when check_page changes; refilter re-runs the stored pages under the new rules
REFILTER = os.path.join(WORK, "refilter.jsonl")


def _refilter_one(item):
    url, rel = item
    try:
        with open(os.path.join(OUT, rel), "rb") as f:
            body = gzip.decompress(f.read())
        v = check_page(decode(body, ""), url, url)
        return url, bool(v["ok"]), v["reason"], v["lang"]
    except Exception as e:
        return url, None, f"refilter-error {type(e).__name__}", ""


def load_refilter():
    out = {}
    for r in load_jsonl(REFILTER):
        if r.get("rules") == RULES_VERSION:
            out[r["url"]] = r
    return out


def cmd_refilter(a):
    """Re-run check_page on the stored HTML of every verified URL under the current rules (pages verified by an
    earlier version of the rules must still pass)."""
    done = load_refilter()
    items = []
    for r in latest_domains().values():
        if r["status"] == "ok":
            for u in r["urls"][:3]:
                if u.get("html") and u["final_url"] not in done:
                    items.append((u["final_url"], u["html"]))
    print(f"{len(items)} stored pages to re-check under rules {RULES_VERSION}", flush=True)
    n_bad = collections.Counter()
    with cf.ProcessPoolExecutor(a.procs) as ex:
        for url, ok, reason, lang in ex.map(_refilter_one, items, chunksize=20):
            if ok is None:
                continue
            append(REFILTER, {"url": url, "ok": ok, "reason": reason, "rules": RULES_VERSION})
            if not ok:
                n_bad[reason.split(":")[0]] += 1
    print(f"refilter: {sum(n_bad.values())} of {len(items)} no longer pass: {n_bad.most_common()}")


# ------------------------------------------------------------------------------------------------ screen

SCREEN = os.path.join(WORK, "screen.jsonl")
SCREEN_RX = re.compile(r"/collections/[^/]+/?$|/product-category/|/category/[^/]+/?$", re.I)


def load_screen():
    return {r["url"]: r for r in load_jsonl(SCREEN)}


def cmd_screen(a):
    """Fetch doubtful URLs of the delivered file once more and decide (coordinator review, 24 Nov): URLs with a
    category shape, and every URL of the domains named with --domains. A doubtful URL is dropped when its shop has
    another verified URL; an only URL is kept only when the fresh page passes with exactly one Product and no list."""
    rows = list(csv.DictReader(open(os.path.join(OUT, "ecommerce_domains.csv"), encoding="utf-8")))
    named = set(x for x in a.domains.split(",") if x)
    done = load_screen()
    targets = []
    for r in rows:
        urls = [r[f"product_url_{i}"] for i in (1, 2, 3) if r[f"product_url_{i}"]]
        for u in urls:
            if (SCREEN_RX.search(urllib.parse.urlsplit(u).path) or r["domain"] in named) and u not in done:
                targets.append((r, u, [x for x in urls if x != u]))
    print(f"{len(targets)} URLs to screen", flush=True)
    GATE.set(a.workers)
    last = latest_domains()

    def one(t):
        r, u, others = t
        rec = last.get(r["domain"], {})
        dom = Dom({"domain": r["domain"], "root": rec.get("root") or f"https://{r['domain']}", "urls": [],
                   "source": "screen"}, "")
        dom.floor = r["fetch_level"] or "plain"
        resp, v, level, tries = fetch_page(dom, u, "screen")
        v = v or {}
        fresh_ok = bool(v.get("ok")) and v.get("n_main", 0) <= 1 and not v.get("listed") and \
            urllib.parse.urlsplit(resp["final"] or u).path.rstrip("/") == urllib.parse.urlsplit(u).path.rstrip("/")
        others_ok = [x for x in others if not SCREEN_RX.search(urllib.parse.urlsplit(x).path)]
        if r["domain"] in named:
            action = "keep" if fresh_ok else "drop"
        else:
            action = "drop" if others_ok or not fresh_ok else "keep"
        return {"domain": r["domain"], "url": u, "action": action, "fresh_ok": fresh_ok, "status": resp["status"],
                "final_url": resp["final"], "reason": v.get("reason", ""), "n_main": v.get("n_main"),
                "listed": v.get("listed"), "title": (v.get("title") or "")[:120], "labels": v.get("labels"),
                "other_urls": len(others_ok), "level": level, "checked_at": now()}

    with cf.ThreadPoolExecutor(a.workers) as ex:
        for res in ex.map(one, targets):
            append(SCREEN, res)
            print(f"{res['action']:4} {res['domain']:30} fresh_ok={res['fresh_ok']} reason={res['reason']} "
                  f"main={res['n_main']} listed={res['listed']} others={res['other_urls']} {res['url'][-60:]}", flush=True)


# ------------------------------------------------------------------------------------------------ recheck, status

def cmd_recheck(a):
    holdouts = json.load(open(HOLDOUTS, encoding="utf-8"))
    last = latest_domains()
    ok = [r for r in last.values() if r["status"] == "ok"]
    csv_path = os.path.join(OUT, "ecommerce_domains.csv")
    if os.path.exists(csv_path):   # the delivered file: usable rows only (labelled, not held out), its product_url_1
        rows = [x for x in csv.DictReader(open(csv_path, encoding="utf-8")) if not x["holdout"]]
        ok = []
        for x in rows:
            r = dict(last[x["domain"]])
            u = next((u for u in r["urls"] if u["final_url"] == x["product_url_1"]), r["urls"][0])
            r["urls"] = [u]
            ok.append(r)
    rnd = random.Random(a.seed or int(time.time()))
    sample = rnd.sample(ok, min(a.n, len(ok)))
    GATE.set(a.workers)
    os.makedirs(WORK, exist_ok=True)

    def one(r):
        u = r["urls"][0]
        dom = Dom({"domain": r["domain"], "root": r["root"], "urls": [], "source": "recheck"}, holdouts.get(r["domain"], ""))
        dom.floor = u.get("level") or "plain"
        resp, v, level, tries = fetch_page(dom, u["final_url"], "recheck")
        good = bool(v and v["ok"] and reg_domain(resp["final"] or u["final_url"]) == r["domain"])
        return {"domain": r["domain"], "url": u["final_url"], "pass": good, "level": level,
                "reason": (v or {}).get("reason") or f"status-{resp['status']}"}

    with cf.ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(one, sample))
    n_pass = sum(x["pass"] for x in res)
    out = {"at": now(), "n": len(res), "pass": n_pass, "fails": [x for x in res if not x["pass"]]}
    json.dump(out, open(os.path.join(OUT, "recheck.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    append(os.path.join(WORK, "recheck_history.jsonl"), {k: out[k] for k in ("at", "n", "pass")})
    print(f"recheck: {n_pass}/{len(res)} pass; fail reasons {collections.Counter(x['reason'] for x in out['fails']).most_common()}")


def cmd_status(a):
    last = latest_domains()
    ok = [r for r in last.values() if r["status"] == "ok"]
    langs = collections.Counter(majority([u.get("lang") for u in r["urls"]]) for r in ok)
    hold = sum(1 for r in ok if r.get("holdout"))
    print(f"domains tried {len(last)}, ok {len(ok)} (held-out {hold}), languages {len(langs)}; "
          f"ledger {ledger_totals()['credits']} credits")
    print("top languages:", langs.most_common(40))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("holdouts")
    h = sub.add_parser("harvest")
    h.add_argument("--parts", type=int, default=24)
    h.add_argument("--threads", type=int, default=4)
    h.add_argument("--per-host", type=int, default=4)
    h.add_argument("--cap-tld", type=int, default=1200)
    h.add_argument("--cap-english", type=int, default=250)
    h.add_argument("--seed", type=int, default=2026)
    h.add_argument("--thin", action="store_true", help="only thin-language TLDs and generic TLDs with URLs in their script")
    h.add_argument("--only-tlds", default="", help="comma list of endings to keep instead of country endings (e.g. com)")
    h.add_argument("--tag", default="", help="suffix for this harvest's candidate file and parts-done list (e.g. com)")
    c = sub.add_parser("crux")
    c.add_argument("--countries", default="jp,kr,tw,hk,th,vn,id,my,ph,in,sa,ae,eg,il,gr,hu,ro,cz,sk,bg,ua,ru,kz,tr,"
                                          "pl,se,dk,no,fi,pt,br,mx,ar,cl,co,it,es,fr,de,nl,be,at,ch,rs,hr,si,lt,lv,ee,"
                                          "pk,bd,ng,ke,ma,dz")
    c.add_argument("--per-country", type=int, default=300)
    c.add_argument("--months", default="202610,202609,202608")
    c.add_argument("--seed", type=int, default=24)
    c.add_argument("--out", default="")
    r = sub.add_parser("run")
    r.add_argument("--inputs", default=",".join(f"{p}={s}" for p, s in DEFAULT_INPUTS))
    r.add_argument("--workers", type=int, default=30, help="starting Scrape.do concurrency")
    r.add_argument("--max-workers", type=int, default=200)
    r.add_argument("--step", type=int, default=20)
    r.add_argument("--threads", type=int, default=260, help="domain threads (each waits on the concurrency gate)")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--skip-holdouts", action="store_true")
    r.add_argument("--only-holdouts", action="store_true", help="verify only the held-out domains among the candidates "
                                                                "(so they are in the file, marked)")
    r.add_argument("--mode", default="full", choices=["full", "quick", "fill"])
    r.add_argument("--only-thin", action="store_true", help="only thin-language candidates (THIN_TLDS, script buckets)")
    r.add_argument("--crux-share", type=float, default=0.0, help="fill: share of jobs given to CrUX sites (thin languages)")
    r.add_argument("--fill-all", action="store_true", help="fill: also domains with 3 URLs whose more_urls_from is only "
                                                           "a URL pattern (by default they are skipped)")
    sub.add_parser("export")
    sc = sub.add_parser("screen")
    sc.add_argument("--domains", default="", help="also every URL of these domains (comma-separated)")
    sc.add_argument("--workers", type=int, default=20)
    rf = sub.add_parser("refilter")
    rf.add_argument("--procs", type=int, default=6)
    rc = sub.add_parser("recheck")
    rc.add_argument("--n", type=int, default=150)
    rc.add_argument("--workers", type=int, default=40)
    rc.add_argument("--seed", type=int, default=0)
    sub.add_parser("status")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.makedirs(WORK, exist_ok=True)
    {"holdouts": cmd_holdouts, "harvest": cmd_harvest, "crux": cmd_crux, "run": cmd_run, "export": cmd_export,
     "refilter": cmd_refilter, "screen": cmd_screen, "recheck": cmd_recheck, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
