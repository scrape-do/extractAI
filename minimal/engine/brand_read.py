"""The brand of a product page, read from every place a page names it (26 Nov 2026, round product-v10).

Why: on two screenshot-keyed sets of held-out shops (363 pages) brand was 102 of the 246 remaining wrong values. In
half of them the right brand was not among the options the model sees (it sits inside the product title, in a
"Brand:" row, or in a brand logo's alt text); in a quarter the model was offered it and returned the shop's name, which
is what the markup of most shops says and so what most training labels say.

`read(page, url, pick, markup, title)` gathers the evidence and returns `(value, how)` or `None` (keep the pick):
  label    a "Brand: X" / "Hersteller X" row, in 40 languages (one element, or a label element and its value)
  line     the same as two lines of text ("Marke" / "Bosch"): weaker, a menu can look like it
  attr     a short element whose class / id / itemprop names it a brand (or the alt text of a logo inside it)
  markup   the brand in the page's own data, when it is not the shop's name
  shop     the shop's own name as the page prints it ("OCC Outdoors", not "OCCOutdoors" or "occoutdoors.com"), when
           nothing names another brand and the pick is a domain, a squashed name or not a brand at all
Used by ai/engine.py when READ_FIXES has "brand2". Product pages only.

18 Dec 2026: the brand name list is gone (brand_names.tsv, built from public product markup, and its two word lists
brand_common_words.txt and brand_compat.txt), and with it the evidence it gave: a known name inside the title, a known
name in the breadcrumb, a known pick. Nothing built from data is read when serving (AGENTS.md, rule 5). The served
product line never read the list (BRAND_OPTS=3 offers options_live(), READ_FIXES has no brand2): on the 60-shop gate
of 15 Dec (180 pages) its reader was called 0 times, and the answers with and without the file were the same on every
page. With the list empty, this file gives the same results as before on every function.
"""
import html as _html
import os
import re
import unicodedata
from urllib.parse import urlparse

PREFIX_PTS = float(os.environ.get("BRAND_READ_PREFIX", "0"))    # "Name - product" as a witness: 0 = off (no net gain on three design sets)
THIN_EXTRA = float(os.environ.get("BRAND_READ_THIN", "0.5"))   # what such thin evidence needs on top to beat a clean shop name
RESPACE = os.environ.get("BRAND_READ_RESPACE", "0") == "1"      # re-space a clean one-word shop name ("OCCOutdoors"): 3 lost of 6 on fresh6
WIN = float(os.environ.get("BRAND_READ_WIN", "3.0"))            # evidence needed to replace a shop-name or broken pick
WIN_OVER = float(os.environ.get("BRAND_READ_OVER", "4.0"))      # ... to replace a pick that nothing on the page supports

LABEL_WORDS = (
    r"brand(?:\s?name)?|merk|marke|marque|marca|marchio|marka|značka|znacka|znamka|blagovna znamka|бренд|брэнд|марка|"
    r"торговая марка|торгова марка|търговска марка|производитель|виробник|производител|произвођач|fabricante|hersteller|"
    r"fabricant|fabrikant|producent|producător|producator|produttore|fabbricante|manufacturer|μάρκα|κατασκευαστής|výrobce|"
    r"výrobca|gamintojas|prekės ženklas|prekinis ženklas|tootja|bränd|kaubamärk|ražotājs|zīmols|üretici|thương hiệu|"
    r"nhãn hiệu|hãng sản xuất|märke|varumärke|tillverkare|merke|produsent|mærke|valmistaja|tuotemerkki|merkki|márka|"
    r"gyártó|proizvođač|proizvodjac|proizvajalec|brend|robna marka|العلامة التجارية|الماركة|ماركة|برند|מותג|יצרן|ブランド|"
    r"メーカー|브랜드|제조사|品牌|廠牌|แบรนด์|ยี่ห้อ|merek|jenama|mfr|mfg")
LABEL_WORDS += r"|hãng sx|nhà sản xuất|nsx|produced by|made by|manufactured by|fabricado por|hergestellt von"
if os.environ.get("BRAND_OPTS", "0") == "4":   # a label word met on a design page whose brand row was not read
    LABEL_WORDS += r"|markenname"
_LAB = rf"(?:{LABEL_WORDS})(?:\s*[/,&]\s*(?:{LABEL_WORDS}))*"     # "Бренд/Производитель"
_LABEL_ONLY = re.compile(rf"^{_LAB}\s*[:：]?$", re.I)
_LABEL_WORD = re.compile(r"^(?:brands?|marken?|marques?|marcas?|merken?|hersteller|manufacturers?|fabricantes?|výrobc[ei]|značk[ay]|"
                         r"бренд[ыа]?|производител[ьи]|виробник[и]?)[:：]?$", re.I)
_INLINE = re.compile(rf"^{_LAB}\s*[:：]\s*(\S.{{0,59}})$", re.I)
_LINE = re.compile(rf"(?:^|\n)[ \t]*{_LAB}(?:[ \t]*[:：][ \t]*([^\n]{{2,60}})|[ \t]*[:：]?[ \t]*\n[ \t]*([^\n]{{2,60}}))", re.I)
# a book's maker is its publisher
PUBLISHER_WORDS = (r"publisher|verlag|издательство|издатель|издавач|видавництво|видавець|издателство|wydawnictwo|wydawca|editorial|"
                   r"éditeur|editeur|editora|editore|uitgever|uitgeverij|kiadó|nakladatelství|nakladatel|vydavateľstvo|vydavateľ|"
                   r"yayınevi|出版社|출판사|forlag|förlag|kustantaja|εκδότης|εκδόσεις|leidėjas|leidykla|izdavač|nakladnik|založba|"
                   r"nhà xuất bản|penerbit|ناشر|הוצאה|shtëpia botuese|botuesi|editura|kirjastus|izdevniecība|izdevējs|vydavatelství|"
                   r"edizioni|casa editrice|éditions?|εκδοτικός οίκος|yayıncı|発行|发行|발행처|دار النشر|založnik|выдавецтва")
_PUB_ONLY = re.compile(rf"^(?:{PUBLISHER_WORDS})\s*[:：]?$", re.I)
_PUB_INLINE = re.compile(rf"^(?:{PUBLISHER_WORDS})\s*[:：]\s*(\S.{{0,59}})$", re.I)
_PAIR_HINT = re.compile(r"attr|spec|feature|param|prop|charact|detail|info|label|name|key|title|term")
_BRAND_HREF = re.compile(r"/(?:brands?|marken?|marques?|marcas?|merken?|manufacturers?|hersteller|fabricantes?|producent[a-z]*|"
                         r"vyrobc[ae]|znack[ay]|vendors?)/([^/?#]{2,50})/?(?:[?#].*)?$", re.I)
_ATTR = re.compile(r"(?:^|[\s_\-:.])(?:brand|marke|marque|marca|merk|marka|manufacturer|hersteller|fabricant|fabricante|"
                   r"producent|vendor|maker|vyrobce|znacka)(?:$|[\s_\-:.])|product[-_]?brand|brand[-_]?name|itemprop\W*brand", re.I)
_ATTR_NOT = re.compile(r"navbar|site[-_]?brand|brand[-_]?logo|header|footer|brands|brand[-_]?(?:list|menu|nav|slider|carousel|filter)|"
                       r"logo|shop[-_]?by|all[-_]?brand|our[-_]?brand|top[-_]?brand", re.I)
_JUNK = re.compile(r"[$€£¥₺₹₽₫₩₪]|@|https?:|www\.|[:：]\s|\d{4,}|[<>{}|]")
_DOMAINISH = re.compile(r"^(?:www\.)?[\w\-]+(?:\.[a-z]{2,10}){1,2}$", re.I)
_YEAR_TAIL = re.compile(r"[\s,©\-–]*(?:19|20)\d\d(?:\s*[-–]\s*(?:19|20)\d\d)?\s*$")
_RIGHTS = re.compile(r"^(?:©|\(c\)|copyright)\s*|\s*(?:all rights? reserved|alle rechte vorbehalten|tous droits réservés|"
                     r"todos los derechos reservados|все права защищены).*$", re.I)
NOT_BRANDS = {
    "home", "homepage", "главная", "головна", "startseite", "inicio", "início", "accueil", "strona główna", "domů", "domov",
    "kezdőlap", "početna", "αρχική", "anasayfa", "ana sayfa", "hem", "forside", "etusivu", "beranda", "trang chủ", "首页",
    "ホーム", "홈", "الرئيسية", "خانه", "דף הבית", "shop", "store", "my store", "products", "product", "categories", "other",
    "others", "generic", "no brand", "unbranded", "none", "n/a", "na", "unknown", "oem", "various", "all", "all brands", "brands",
    "brand", "about", "about us", "description", "select", "choose", "please select", "please choose", "loading", "type",
    "vendor", "outlet", "services", "new", "sale", "logo", "menu", "search", "view all", "see all", "more", "reviews", "details",
    "alle hersteller anzeigen", "hersteller wählen", "beschreibung", "descriere", "descrição", "référence", "khác",
    "đang cập nhật", "китай", "china", "made in china", "taiwan", "pret", "stare", "best seller", "best sellers",
    "bestseller", "bestsellers", "new arrivals", "new in", "featured", "clearance", "gift cards", "gift card", "accessories",
    "all products", "collections", "collection", "catalog", "catalogue", "offers", "special offers", "promotions",
    # countries: where a thing is made, not who makes it ("Gamintojas: LIETUVA")
    "lietuva", "latvija", "eesti", "polska", "deutschland", "germany", "italia", "italy", "france", "españa", "spain",
    "portugal", "nederland", "belgië", "belgique", "österreich", "austria", "schweiz", "suisse", "česko", "česká republika",
    "slovensko", "magyarország", "românia", "romania", "българия", "србија", "srbija", "hrvatska", "slovenija", "ελλάδα",
    "türkiye", "turkey", "россия", "україна", "беларусь", "қазақстан", "usa", "u.s.a", "united states", "uk",
    "united kingdom", "england", "ireland", "danmark", "sverige", "norge", "suomi", "japan", "日本", "korea", "한국",
    "中国", "india", "việt nam", "vietnam", "thailand", "indonesia", "malaysia", "brasil", "brazil", "méxico", "mexico",
    "argentina", "chile", "colombia", "canada", "australia", "eu", "europe", "europa", "prc", "p.r.c", "турция", "германия",
    "италия", "польша", "франция", "испания", "сша", "япония", "корея", "индия"}


def key_of(name):
    """Case, accents, spacing and punctuation do not make two brands: "Pasieka Paproć" = "pasiekapaproc"."""
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return re.sub(r"[\W_]+", "", s)


_SMALL_CAPS = str.maketrans("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡʏᴢ", "ABCDEFGHIJKLMNOPQRSTUVWYZ")


def clean(v):
    v = _html.unescape(_html.unescape(str(v or "")))
    v = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", v).translate(_SMALL_CAPS)).strip(" \t-–—|,;:.\"'»«>›‹→")
    return v


def junk(v, words=4):
    v = str(v or "").strip()
    return (not v or len(v) > 40 or len(v.split()) > words or bool(_JUNK.search(v)) or v.casefold() in NOT_BRANDS
            or not re.search(r"[^\W\d_]", v))



def shop_keys(page, url):
    """-> (the keys of the shop's own name, the key of the domain's first label). A part of the <title> counts as the
    shop's name only when it resembles the domain or the site name: "Ortakis | Flexiva D152 | flaminta.lt" names the
    shop once, not twice."""
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    parts = host.split(".")
    label = key_of(parts[0])
    out = {label, key_of(page.meta.get("og:site_name", ""))}
    if len(parts) > 3 or (len(parts) == 3 and len(parts[-1]) > 2) or (len(parts) == 3 and parts[1] not in
                                                                      ("co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go")):
        out.add(key_of(parts[1]))   # shop.brand.com, astana.floral.kz
    base = {k for k in out if len(k) > 3}
    for part in re.split(r"\s[|\-–—:]\s", page.title_tag or "")[1:]:
        k = key_of(part)
        if len(k) > 3 and any(b in k or k in b for b in base):
            out.add(k)
    return {k for k in out if len(k) > 3}, label


def is_shop(v, shops):
    k = key_of(v)
    return bool(k) and any(s == k or (len(k) > 4 and (k in s or s in k)) for s in shops)


def _words(s):
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", str(s or ""))).casefold().split()



def in_title(v, title):
    """At which word of the title the value starts, or None. Whole words; a name the title writes apart ("Ерго Дизайн"
    for "Ергодизайн") counts too. The whole title is not "in" it."""
    b, t = _words(v), _words(title)
    if not b or not t:
        return None
    if len(b) < len(t):
        at = next((i for i in range(len(t) - len(b) + 1) if t[i:i + len(b)] == b), None)
        if at is not None:
            return at
    k = key_of(v)
    if len(k) >= 5:
        for n in (2, 3):
            for i in range(len(t) - n + 1):
                if n < len(t) and key_of("".join(t[i:i + n])) == k:
                    return i
    return None


def _once(fn):
    """What a page says is read once per page: options() for the model and read() after it share the work."""
    def wrapped(page):
        c = page.__dict__.setdefault("_brand_read", {})
        if fn.__name__ not in c:
            c[fn.__name__] = fn(page)
        return c[fn.__name__]
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped


def clean_text(t):
    return re.sub(r"\s+", " ", t or "").strip()


def _alt(el):
    return next((i.get("alt") for i in el.xpath(".//img[@alt]") if (i.get("alt") or "").strip()), "") if el is not None else ""



def _slug_name(href):
    """/manufacturers/thermona -> "Thermona": the brand a brand link points to, when the link shows only a logo."""
    m = _BRAND_HREF.search(href or "")
    if not m:
        return ""
    v = re.sub(r"\.(?:html?|php|aspx?)$", "", m.group(1))
    v = re.sub(r"[-_+]+", " ", v).strip()
    return v.title() if v.islower() else v


def _href_name(href):
    """The name a brand element's own link points to: its brand path, else its last path segment."""
    v = _slug_name(href)
    if v:
        return v
    path = urlparse(href or "").path.rstrip("/")
    seg = re.sub(r"\.(?:html?|php|aspx?)$", "", path.rsplit("/", 1)[-1])
    seg = re.sub(r"[-_+]+", " ", seg).strip()
    if not (2 <= len(seg) <= 30) or not re.search(r"[^\W\d_]", seg) or len(seg.split()) > 3:
        return ""
    return seg.title() if seg.islower() else seg


def _value_of(el):
    """What a value element says: its text when short, else a logo's alt text, else the brand its link points to."""
    if el is None:
        return ""
    t = re.sub(r"\s+", " ", el.text_content()).strip()
    if t and len(t) <= 40 and ": " not in t:
        return t
    a = _alt(el)
    if a:
        return a
    for l in ([el] if el.tag == "a" else []) + el.xpath(".//a[@href]")[:2]:
        v = _slug_name(l.get("href"))
        if v:
            return v
    return t


def _value_after(el, own, strict=False):
    """The value that belongs to a label element: the next cell or element when it is short, else the rest of the
    parent's text; a logo's alt text or a brand link's target when the value is a picture. strict: the label was found
    as the whole text of a wrapper, so a neighbour counts only when the markup pairs them (class names say so)."""
    nxt = el.getnext()
    if nxt is not None and not isinstance(nxt.tag, str):
        nxt = None
    par = el.getparent()
    hint = " ".join(filter(None, [el.get("class"), el.get("id")] + ([par.get("class"), par.get("id")] if par is not None else []))).lower()
    paired = el.tag in ("dt", "th", "td") or bool(_PAIR_HINT.search(hint))
    if el.tag in ("dt", "th", "td") and nxt is not None:
        return _value_of(nxt)
    if nxt is not None and (paired or not strict):
        v = _value_of(nxt)
        if v and len(v) <= 40:
            return v
    if par is not None:
        full = re.sub(r"\s+", " ", par.text_content()).strip()
        i = full.find(own)
        rest = full[i + len(own):].strip(" :：") if i >= 0 else ""
        if rest and len(rest) <= 60:
            return rest
        if not rest:
            v = _alt(par)
            if v:
                return v
            for l in par.xpath(".//a[@href]"):
                if _slug_name(l.get("href")):
                    return _slug_name(l.get("href"))
            up = par.getnext()   # <div class="attr-name">Label</div><div class="attr-value">Value</div>
            if up is not None and isinstance(up.tag, str) and (par.tag in ("td", "th", "dt") or paired):
                return _value_of(up)
    return ""


def _tidy(vals, words=4):
    res = []
    for v in vals:
        v = clean(re.split(r"\s{2,}|\s[|/•·]\s|\n", str(v or "").strip())[0])
        if not junk(v, words) and not _LABEL_ONLY.match(v) and not any(_LABEL_WORD.match(w) for w in v.split()) and v not in res:
            res.append(v)
    return res



@_once
def label_values(page):
    """-> (values from a brand label and its value, values from two text lines, values from a publisher label).
    A value in the cell next to the label's cell may be a longer name ("MEC TIMING BELT HTD e STD")."""
    strong, cells, weak, pub = [], [], [], []
    for el, own in page.label_els():
        par = el.getparent()
        cell = el.tag in ("dt", "th", "td") or (par is not None and par.tag in ("dt", "th", "td"))
        if _LABEL_ONLY.match(own):
            (cells if cell else strong).append(_value_after(el, own))
        elif _PUB_ONLY.match(own):
            pub.append(_value_after(el, own))
    for el, txt in page.small():
        if len(txt) <= 70:
            bare = txt.lstrip("●•·▪■□○◦*»›→-–— ").strip()
            m = _INLINE.match(bare)
            if m:
                strong.append(m.group(1))
            elif _PUB_INLINE.match(bare):
                pub.append(_PUB_INLINE.match(bare).group(1))
            elif bare != clean_text(el.text) and _LABEL_ONLY.match(bare) and not len(el.xpath(".//*[self::td or self::dd]")):
                strong.append(_value_after(el, txt, strict=True))
    for m in _LINE.finditer(page.text(60000)):
        (strong if m.group(1) else weak).append(m.group(1) or m.group(2))
    strong = _tidy(cells, words=6) + [v for v in _tidy(strong) if v not in _tidy(cells, words=6)]
    return strong, [v for v in _tidy(weak) if v not in strong], [v for v in _tidy(pub, words=6) if v not in strong]


_CRUMB_ATTR = re.compile(r"breadcrumb|bread-crumb|crumbs?\b|brdcrmb|navigation-?path|nav-?path|pathway", re.I)
_CRUMB_SEP = re.compile(r"\s[>›»→/|]\s|\s[>›»→]|[>›»→]\s")


@_once
def crumb_values(page):
    """The entries of the page's breadcrumb trail: a container named so, or a short run of links with > › » between
    them. A brand shop files a product under its brand ("Home > Cases > Pelican")."""
    out = []
    for el in page.doc.xpath("//body//*[@class or @id or @aria-label or @itemtype]"):
        a = " ".join(filter(None, [el.get("class"), el.get("id"), el.get("aria-label"), el.get("itemtype")]))
        if _CRUMB_ATTR.search(a) and len(el.xpath(".//a")) <= 8:
            out += [clean_text(x.text_content()) for x in el.xpath(".//a|.//li|.//span")][:16]
            if out:
                break
    if not out:
        for el in page.doc.xpath("//body//a/.."):
            links = el.xpath("./a")
            if 2 <= len(links) <= 6:
                txt = clean_text(el.text_content())
                if len(txt) <= 200 and len(_CRUMB_SEP.findall(" " + txt + " ")) >= len(links) - 1:
                    out = [clean_text(x.text_content()) for x in links]
                    break
    res = []
    for v in out:
        v = clean(v)
        if v and not junk(v) and v not in res:
            res.append(v)
    return res[1:][-4:] if len(res) > 1 else []


_TITLE_SEP = re.compile(r"^(.{2,30}?)\s(?:[-–—|]|::?)\s\S")


def title_prefix(title):
    """"Ares - Tarp 3x4 M": the part before the first dash or bar of a title, when it reads like a name (one to three
    words, not a lower-case word, not a number)."""
    m = _TITLE_SEP.match(clean(title))
    if not m:
        return ""
    v = clean(m.group(1))
    w = v.split()
    if not (1 <= len(w) <= 3) or junk(v) or any(x.isdigit() for x in w) or (v.islower() and v.isascii()):
        return ""
    return v


@_once
def meta_values(page):
    """The brand in the page's meta tags and microdata (og / product:brand, itemprop=brand): present on the page as
    served, gone from the markup-free copy."""
    out = []
    for k in ("product:brand", "og:brand", "brand", "twitter:data2"):
        v = page.meta.get(k)
        if v and (k != "twitter:data2" or re.search(r"brand|marke|marca|marque", page.meta.get("twitter:label2", ""), re.I)):
            out.append(v)
    for el in (page.itemprops.get("brand") or [])[:3] + (page.itemprops.get("manufacturer") or [])[:2]:
        v = el.get("content") or ""
        if not v:
            inner = el.xpath(".//*[@itemprop='name']")
            v = (inner[0].get("content") or inner[0].text_content()) if inner else el.text_content()
        out.append(v)
    return _tidy(out)


@_once
def attr_values(page):
    """Short elements named a brand by their attributes; a class that names many different values is a menu, not the
    product's brand, and is left out."""
    groups = {}
    for el, a, txt in page.attr_els():
        if not _ATTR.search(a) or _ATTR_NOT.search(a):
            continue
        v = clean(txt)
        m = _INLINE.match(v) if v else None
        if m:
            v = clean(m.group(1))
        if junk(v) or _LABEL_ONLY.match(v):
            v = clean(_alt(el))
        if not v or junk(v):   # a brand element that is only a logo link: <div class="brand"><a href="/cerva"><img></a></div>
            v = next((n for n in (_href_name(l.get("href")) for l in ([el] if el.tag == "a" else []) + el.xpath(".//a[@href]")[:1]) if n), "")
        if v and not junk(v) and not _LABEL_ONLY.match(v):
            groups.setdefault(a, [])
            if v not in groups[a]:
                groups[a].append(v)
    for el in page.doc.xpath("//body//img[@alt]"):
        a = " ".join(filter(None, [el.get("class"), el.get("id"), el.get("itemprop")]))
        par = el.getparent()
        a2 = " ".join(filter(None, [par.get("class"), par.get("id"), par.get("itemprop"), par.get("href")])) if par is not None else ""
        if (_ATTR.search(a) and not _ATTR_NOT.search(a)) or (_ATTR.search(a2) and not _ATTR_NOT.search(a2)):
            v = clean(el.get("alt"))
            if v and not junk(v):
                groups.setdefault("img " + a + " " + a2, [])
                if v not in groups["img " + a + " " + a2]:
                    groups["img " + a + " " + a2].append(v)
    res = []
    for a, vs in groups.items():
        if len(vs) <= 2:
            res += [v for v in vs if v not in res]
    return res


def title_surface(v, title):
    """The name as the title spells it ("Ерго Дизайн" for the markup's "Ергодизайн"), else the value itself."""
    raw = [re.sub(r"^[\W_]+|[\W_]+$", "", w) for w in re.split(r"\s+", unicodedata.normalize("NFKC", str(title or "")).strip())]
    raw = [w for w in raw if w]
    k = key_of(v)
    for n in (1, 2, 3):
        for i in range(len(raw) - n + 1):
            if key_of(" ".join(raw[i:i + n])) == k:
                return " ".join(raw[i:i + n])
    return v


_FOLD = {}
for _cp in range(0x00C0, 0x0250):
    _b = "".join(x for x in unicodedata.normalize("NFKD", chr(_cp)) if not unicodedata.combining(x)).casefold()
    if len(_b) == 1 and _b != chr(_cp):
        _FOLD[_cp] = _b


def _fold_same_length(text):
    """The text lower-cased and without accents, character for character (same length, so positions carry over)."""
    out = text.translate(_FOLD).lower()
    if len(out) == len(text):
        return out
    out = []
    for c in text:   # a letter whose lower case is two characters: keep the positions
        b = c.translate(_FOLD).lower()
        out.append(b if len(b) == 1 else c)
    return "".join(out)


def printed_shop_name(page, label_key):
    """The shop's name as its page prints it with spaces: the text whose letters, squashed, spell the domain's name.
    "occoutdoors" -> "OCC Outdoors", "pasiekapaproc" -> "Pasieka Paproć". Only a form the page uses as a name: in its
    <title>, its site name, a logo's alt text, or twice in its text, and written with a capital. None otherwise."""
    if len(label_key) < 5 or not re.fullmatch(r"[a-z0-9]+", label_key):
        return None
    head = "\n".join([page.meta.get("og:site_name", ""), page.title_tag or ""] + [(el.get("alt") or "") for el in page.doc.xpath("//body//img[@alt]")[:40]])
    body = page.text(40000) + "\n" + page.text(10 ** 7)[-3000:]
    pat = re.compile(r"(?<![^\W_])" + r"[\s'’&.\-]{0,2}".join(re.escape(c) for c in label_key) + r"(?![^\W_])")
    forms = {}
    for weight, hay in ((2, head), (1, body)):
        folded = _fold_same_length(hay)
        if len(folded) != len(hay):
            continue
        for m in pat.finditer(folded):
            seg = hay[m.start():m.end()]
            s = re.sub(r"\s+", " ", seg).strip()
            if " " in s and "\n" not in seg and (re.search(r"[A-ZÀ-ÞĀ-Ž]", s) or not s.isascii()):
                forms[s] = forms.get(s, 0) + weight
    forms = {s: n for s, n in forms.items() if n >= 2}
    if not forms:
        return None
    return max(forms.items(), key=lambda kv: (kv[1], sum(1 for c in kv[0] if c.isupper())))[0]


def split_label(page, label_key):
    """"jsemmaminkou" -> "Jsem Maminkou": the domain's name cut into words the page itself uses (two to four of them,
    each at least three letters, the fewest pieces that work). None when the page's words do not spell it."""
    if not (8 <= len(label_key) <= 30) or not label_key.isalpha():
        return None
    words = {}
    for w in re.findall(r"[^\W\d_]{3,}", page.text(40000) + " " + (page.title_tag or "")):
        k = key_of(w)
        if k and k not in words:
            words[k] = w
    best = {0: []}
    for i in range(1, len(label_key) + 1):
        for j in range(max(0, i - 15), i - 2):
            if j in best and label_key[j:i] in words and len(best[j]) < 4:
                cand = best[j] + [label_key[j:i]]
                if i not in best or len(cand) < len(best[i]):
                    best[i] = cand
    parts = best.get(len(label_key))
    if not parts or len(parts) < 2:
        return None
    return " ".join(p.capitalize() for p in parts)


def tidy_pick(pick):
    """The pick without what is not part of a name: a label in front ("Produttore: Prym"), a copyright mark, a year."""
    s = clean(pick) if isinstance(pick, str) else ""
    m = _INLINE.match(s)
    if m:
        s = clean(m.group(1))
    s = _RIGHTS.sub("", s).strip()
    s = re.sub(r"^(?:19|20)\d\d(?:\s*[-–]\s*(?:19|20)\d\d)?\s*[-–,]?\s*", "", s)   # "© 2026 Name"
    s = clean(_YEAR_TAIL.sub("", s))
    return s



def evidence(page, url, markup=None, title=None, only=None):
    """-> ({key: [surface, score, [evidence], is the shop's own name]}, shop keys, key of the domain label)."""
    use = lambda n: only is None or n in only  # noqa: E731
    shops, label_key = shop_keys(page, url)
    title = title or page.title_tag or ""
    cands = {}

    def add(v, pts, ev, shop_ok=False):
        v = clean(v)
        own = is_shop(v, shops)
        if junk(v) or (own and not shop_ok):
            return
        k = key_of(v)
        if len(k) < 2:
            return
        e = cands.setdefault(k, [v, 0.0, [], own])
        if ev not in e[2]:
            e[1] += pts
            e[2].append(ev)

    if use("label"):
        strong, weak, pub = label_values(page)
        for v in strong:
            add(v, 4.0, "label", shop_ok=True)   # "Brand: <the shop>": the page says its own name is the brand
        if use("line"):
            for v in weak:
                add(v, 1.5, "line")
        if use("publisher"):
            for v in pub:
                add(v, 2.5, "publisher")
    if use("attr"):
        for v in attr_values(page):
            add(v, 2.0, "attr")
    if use("meta"):
        for v in meta_values(page):
            add(v, 2.0, "markup")   # meta tags, microdata and JSON-LD are one witness: the shop's own data
    if use("markup") and isinstance(markup, str):
        add(markup, 2.0, "markup")
    if use("prefix") and PREFIX_PTS > 0:
        v = title_prefix(title)
        if v:
            add(v, PREFIX_PTS, "prefix")
    for k, e in cands.items():
        if in_title(e[0], title) is not None:
            e[1] += 1.5
            e[2].append("title")
            e[0] = title_surface(e[0], title)
    return cands, shops, label_key


def read(page, url, pick, markup=None, title=None, only=None):
    """-> (value, how) to replace the pick with, or None to keep it. `only`: a set of evidence names to use."""
    use = lambda n: only is None or n in only  # noqa: E731
    title = title or page.title_tag or ""
    cands, shops, label_key = evidence(page, url, markup, title, only)
    raw = pick if isinstance(pick, str) else ""
    pick_s = tidy_pick(raw)
    pick_bad = ((not pick_s) or len(pick_s) > 60 or len(pick_s.split()) > 6 or bool(_JUNK.search(pick_s))
                or (pick_s.casefold() in NOT_BRANDS and pick_s.casefold() not in ("oem", "generic", "unbranded", "no brand")))
    domainish = bool(pick_s) and bool(_DOMAINISH.match(pick_s))
    pick_shop = bool(pick_s) and (is_shop(pick_s, shops) or domainish)
    own_at = len(label_key) >= 5 and label_key in key_of(title) and not any("label" in e[2] and not e[3] for e in cands.values())
    best = max(cands.values(), key=lambda e: (e[1], not e[3])) if cands else None
    pick_key = key_of(pick_s)
    if own_at and (pick_bad or label_key in pick_key) and not (best and best[1] >= WIN_OVER):
        sname = printed_shop_name(page, label_key) or title_surface(label_key, title)
        if sname and key_of(sname) == label_key and sname != pick_s and (" " in sname or pick_bad):
            return sname, "brand-read:shop-in-title"
    supported = bool(pick_key) and ((pick_key in cands and cands[pick_key][1] >= 2.0) or in_title(pick_s, title) is not None)
    if best and key_of(best[0]) != pick_key and not (best[3] and pick_shop and not domainish):
        thin = set(best[2]) <= {"prefix", "title", "attr"}   # no label and no data of the page behind it
        need = WIN + (THIN_EXTRA if thin and pick_shop and not pick_bad and not domainish else 0.0)
        if (best[1] >= need and (pick_bad or pick_shop)) or (use("over") and best[1] >= WIN_OVER and not supported):
            return best[0], "brand-read:" + "+".join(best[2])
    if use("shop") and (pick_bad or domainish or (RESPACE and pick_shop and " " not in pick_s)):
        sname = printed_shop_name(page, label_key)
        if sname and sname != pick_s:
            return sname, "brand-read:shop-name"
        if use("split") and (not pick_key or label_key in pick_key or pick_bad):
            sname = split_label(page, label_key)
            if sname:
                return sname, "brand-read:shop-words"
        if pick_bad:
            og = clean(page.meta.get("og:site_name", ""))
            if og and not junk(og) and not _DOMAINISH.match(og):
                return og, "brand-read:site-name"
    if pick_s and pick_s != raw.strip() and not pick_bad:   # also letters in a display font put back to plain ones
        return pick_s, "brand-read:tidy"
    return None


def options(page, url=None, title=None, limit=5):
    """Brand options for the model, before the page's short elements (ai/cand_modes.py, BRAND_OPTS=1): what a brand
    row, a brand element and the product title offer, and the shop's name as printed. [(value, context)]. Only what the
    visible page shows: the same options with and without the page's own data. (Until 18 Dec 2026 these options also
    held known brand names from the title, read off the brand name list; the list is gone.)"""
    url = url or getattr(page, "url", "") or ""
    if title is None:
        h = page.doc.xpath("//h1")
        title = clean_text(h[0].text_content()) if h else re.split(r"\s[|\-–—]\s", page.title_tag or "")[0]
    shops, label_key = shop_keys(page, url)
    out, seen = [], set()

    def add(v, ctx):
        v = clean(v)
        k = key_of(v)
        if junk(v) or len(k) < 2 or k in seen or k == key_of(title):
            return
        seen.add(k)
        out.append((v, ctx))

    strong, weak, pub = label_values(page)
    for v in strong[:2]:
        add(v, "brand label")
    for v in pub[:1]:
        add(v, "publisher label")
    for v in attr_values(page)[:2]:
        add(v, "brand element")
    toks = [re.sub(r"^[\W_]+|[\W_]+$", "", w) for w in re.split(r"\s+", unicodedata.normalize("NFKC", title).strip())]
    toks = [t for t in toks if t]
    if len(toks) > 1 and re.search(r"[^\W\d_]", toks[0]) and len(toks[0]) >= 2 and not (toks[0].islower() and toks[0].isascii()):
        add(toks[0], "start of the product title")
    sname = printed_shop_name(page, label_key)
    if sname:
        add(sname, "the shop's name")
    return out[:limit]


_CODEISH = re.compile(r"^(?=.*\d)(?=.*[^\W\d_])[\w\-./+]{3,}$|^\d[\d\-./x×]{2,}$|^(?=(?:.*\d){2})[\w\-./+]{4,}$")
_LATIN = re.compile(r"^[A-Za-zÀ-ɏ0-9][A-Za-zÀ-ɏ0-9&'’.\-]*$")


def title_words(title, limit=3):
    """Words of a product title that read like a name, with no list behind the choice (BRAND_OPTS=3): a word in Latin
    letters inside a title in another script ("Газовая колонка Ariston FAST"), a capitalised word right before a model
    code ("Montre Connectée Maxwell GTX12"), a word in capitals in a title that is not all capitals. Two such words in
    a row are offered together too ("James Loudspeaker"). The first word is not looked at (it is offered as the title's
    start). [(text, why)], in title order; the model decides whether any of them is the brand."""
    raw = [w for w in re.split(r"\s+", unicodedata.normalize("NFKC", title or "").strip()) if w]
    toks = [re.sub(r"^[\W_]+|[\W_]+$", "", w) for w in raw]
    if len(toks) < 3:
        return []
    other_script = not _LATIN.match(toks[0] or "x") and bool(re.search(r"[^\W\d_]", toks[0] or ""))
    all_caps = sum(1 for t in toks if t.isupper()) > len(toks) / 2

    def namey(t):
        return (len(t) >= 2 and bool(re.search(r"[^\W\d_]", t)) and not _CODEISH.match(t) or bool(re.fullmatch(r"\d[a-zA-Z]{3,}", t))) \
            and not (t.islower() and t.isascii())

    scored = []
    for i in range(1, len(toks)):
        t = toks[i]
        if not t or not namey(t):
            continue
        s, why = 0, "word in the title"
        latin = bool(_LATIN.match(t))
        if other_script and latin:
            s, why = s + 2, "Latin word in the title"
        if i + 1 < len(toks) and _CODEISH.match(toks[i + 1] or "") and (t[0].isupper() or t[0].isdigit()):
            s, why = s + 3, "in the title, before a model code"
        if t.isupper() and len(t) >= 3 and not all_caps:
            s, why = s + 2, why if s else "capitals in the title"
        if raw[i - 1].endswith((",", "-", "–", "—", ":")) and t[0].isupper():
            s += 1
        if s >= 2:
            scored.append((s, i, t, why))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, used = [], set()
    for s, i, t, why in scored[:limit]:
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if nxt and namey(nxt) and nxt[0].isupper() and not _CODEISH.match(nxt) and (i + 1) not in used and len(out) < limit:
            out.append((i, f"{t} {nxt}", why))
        out.append((i, t, why))
        used.add(i)
    out.sort(key=lambda x: x[0])
    return [(t, why) for _, t, why in out][:limit + 1]


_TITLE_PARTS = re.compile(r"\s(?:[|\-–—·•»]|::?)\s")


def address_name(page, url, label_key):
    """The shop's name read off its web address, for a page that prints no spaced form of it: "dom-stroi.by" ->
    "Dom Stroi"; "jsemmaminkou.cz" -> "Jsem Maminkou" when the page's own words spell it. None for a one-word address
    that the page's words do not cut."""
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    first = next((p for p in host.split(".") if key_of(p) == label_key), host.split(".")[0])
    if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+){1,3}", first):
        return " ".join(p.capitalize() for p in re.split(r"[-_]", first))
    return split_label(page, label_key)


def options_live(page, url=None, title=None, limit=6, wide=False, more=False):
    """Brand options for the model with no name list behind them (ai/cand_modes.py, BRAND_OPTS=2; 27 Nov 2026): only
    what this page shows when it is read. A brand row, a brand element, the words of the product title that the page
    also prints as an entry of their own (a breadcrumb, a link, a short element), the start of the title, the part
    before its dash, the shop's name as printed. [(value, context)]. The model decides which of them is the brand."""
    url = url or getattr(page, "url", "") or ""
    if title is None:
        h = page.doc.xpath("//h1")
        title = clean_text(h[0].text_content()) if h else re.split(r"\s[|\-–—]\s", page.title_tag or "")[0]
    shops, label_key = shop_keys(page, url)
    out, seen = [], set()

    def add(v, ctx):
        v = clean(v)
        k = key_of(v)
        if junk(v) or len(k) < 2 or k in seen or k == key_of(title):
            return False
        seen.add(k)
        out.append((v, ctx))
        return True

    strong, weak, pub = label_values(page)
    for v in strong[:2]:
        add(v, "brand label")
    for v in pub[:1]:
        add(v, "publisher label")
    for v in attr_values(page)[:2]:
        add(v, "brand element")
    toks = [re.sub(r"^[\W_]+|[\W_]+$", "", w) for w in re.split(r"\s+", unicodedata.normalize("NFKC", title).strip())]
    toks = [t for t in toks if t]
    own = {}
    for v in crumb_values(page):
        own.setdefault(key_of(v), "breadcrumb")
    for el, txt in page.small(300):
        if len(txt) <= 40 and len(txt.split()) <= 3:
            k = key_of(txt)
            if len(k) >= 2 and k not in own:
                own[k] = "link" if el.tag == "a" or (el.getparent() is not None and el.getparent().tag == "a") else "line"
    n_in = 0
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            if n >= len(toks) or n_in >= 2:
                break
            s = " ".join(toks[i:i + n])
            k = key_of(s)
            where = own.get(k)
            if not where or is_shop(s, shops):
                continue
            if n == 1 and (s.isdigit() or (s.islower() and s.isascii()) or (len(k) < 3 and not s.isupper())):
                continue   # a plain word or a number is not offered on its own
            n_in += add(s, f"in the product title, and a {where} of the page")
    if len(toks) > 1 and re.search(r"[^\W\d_]", toks[0]) and len(toks[0]) >= 2 and not (toks[0].islower() and toks[0].isascii()):
        add(toks[0], "start of the product title")
    pre = title_prefix(title)
    if pre:
        add(pre, "before the dash in the product title")
    caps = [t for t in toks[1:] if len(t) >= 3 and t.isupper() and re.search(r"[^\W\d_]", t)]
    if caps and not title.isupper():
        add(caps[0], "in capitals in the product title")
    def shop_names():
        sname = printed_shop_name(page, label_key) or clean(page.meta.get("og:site_name", ""))
        if sname and not _DOMAINISH.match(sname):
            add(sname, "the shop's name")
        if not more:
            return
        # BRAND_OPTS=4: two more places a page names its shop or the product's maker: the web address, and the parts of
        # the browser title beside the product's name ("Product | Brand | Shop", "Shop - Product").
        addr = address_name(page, url, label_key)
        if addr:
            add(addr, "the shop's web address")
        parts = [p.strip() for p in _TITLE_PARTS.split(page.title_tag or "")]
        head = [t for t in (re.sub(r"^[\W_]+|[\W_]+$", "", w) for w in parts[0].split()) if t]
        if (len(head) > 1 and len(head[0]) >= 2 and re.search(r"[^\W\d_]", head[0]) and not (head[0].islower() and head[0].isascii())
                and key_of(head[0]) not in key_of(title)):
            add(head[0], "start of the browser title")   # the product's name there names a maker that the heading leaves out
        n_tab = 0
        for part in (parts[:0:-1] + parts[:1]) if len(parts) > 1 else []:
            part = _YEAR_TAIL.sub("", part).strip()
            if n_tab < 2 and not _DOMAINISH.match(part):
                n_tab += add(part, "a part of the browser title")

    if more:
        shop_names()   # before the title's loose words: the shop's own name is the brand on four design pages in ten
    if wide:
        # BRAND_OPTS=3: more of the title's own words, for a model that was taught names (training/name_rows.py). Measured
        # on public (product name, brand) pairs: the brand starts the name on 53% of them and is two or three words long
        # on many of those; it is the 2nd to 4th word on 28%, the last word on several more.
        def wordy(t):
            return len(t) >= 2 and bool(re.search(r"[^\W\d_]", t)) and not _CODEISH.match(t) and not (t.islower() and t.isascii())
        joiner = {"&", "and", "of", "the", "de", "la", "le", "by", "+", "x"}
        if len(toks) > 2 and wordy(toks[0]):
            if wordy(toks[1]) or (toks[1].lower() in joiner and len(toks) > 3):
                add(" ".join(toks[:2]) if wordy(toks[1]) else " ".join(toks[:3]), "start of the product title, longer")
            if len(toks) > 3 and wordy(toks[1]) and (wordy(toks[2]) or toks[1].lower() in joiner):
                add(" ".join(toks[:3]), "start of the product title, longer")
        for t, why in title_words(title):
            if not is_shop(t, shops):
                add(t, why)
        n_mid = 0
        for i in (1, 2, 3):
            if i < len(toks) - 1 and wordy(toks[i]) and n_mid < 2:
                n_mid += add(toks[i], f"word {i + 1} of the product title")
        if len(toks) > 3 and wordy(toks[-1]):
            add(toks[-1], "last word of the product title")
    if not more:
        shop_names()
    return out[:limit + 9] if more else out[:limit + 6] if wide else out[:limit]
