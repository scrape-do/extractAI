"""Reads what the visible page says about the main product's stock: statements and buttons that speak for the main
product (not a hidden template, a variant picker, a recommendation strip, the header or the footer)."""
import re

from stock_words import OOS_RE, ZERO_RE, IN_RE, PRE_RE, BUY_RE, NOTIFY_RE

# ---------- where a statement does not count ----------
_HIDE_TOKEN = re.compile(r"^(?:hide|hidden|d-none|is-hidden|sr-only|visually-?hidden|screen-reader(?:-text)?|invisible|u-hidden|"
                         r"display-none|js-hidden|hide-me|h-hidden|show-for-sr|h-show-for-sr|element-invisible|offscreen|"
                         r"none|no-display|nodisplay|not-visible)$|"
                         r"(?:--|__)hidden$|[a-z]-hidden$", re.I)
_BREAKPOINT = re.compile(r"hidden-(?:xs|sm|md|lg|xl|xxl|phone|tablet|desktop|print|mobile)", re.I)
# conditions a script resolves in the browser: as fetched, every state of the element is in the page at once
_TPL_ATTR = re.compile(r"^(?:v-if|v-else|v-else-if|v-show|v-cloak|x-show|x-if|x-cloak|ng-if|ng-show|ng-hide|ng-switch-when|\*ngif|:class|"
                       r"v-bind:class|v-bind:disabled|:disabled|data-bind)$", re.I)
# a block of the page that is not the main product's buy area (matched on class and id of blocks beside the heading)
_ZONE = re.compile(r"related|recommend|upsell|up-sell|cross-?sell|similar|also-|recent|viewed|bestsell|best-sell|carousel|slider|swiper|"
                   r"mini-?cart|cart-(?:drawer|block|popup|dropdown|summary)|drawer|offcanvas|modal|popup|pop-up|dialog|tooltip|"
                   r"megamenu|mega-menu|navbar|breadcrumb|wishlist|compare|review|comment|faq|newsletter|cookie|"
                   r"sidebar|footer|product-(?:card|tile|item|grid|list|loop|thumb)|products-(?:grid|list)|card-product|miniature|"
                   r"accessor|bundle|combo|frequently|cart_block|mini-?basket|basket-(?:drawer|popup|dropdown|summary|toggle|preview)", re.I)
_SKIP_TAGS = {"header", "nav", "footer", "select", "option", "optgroup", "datalist", "template", "aside", "dialog", "label"}
# a statement about something else than buying the product online
_OTHER_TOPIC = re.compile(r"pick-?\s?up|retrait|abholung|afhalen|recogida|retirada|ritiro|in[- ]store|en magasin|en tienda|im geschäft|"
                          r"in filiale|store availab|click (?:&|and) collect|odbi[óo]r|osobní odběr|prodejn\w+|showroom|"
                          r"size|taille|größe|talla|tamanho|taglia|maat|velikost|rozmiar|color|colour|couleur|farbe|kleur|barva|"
                          r"variant|option|selected|image|imagem|imagen|photo|coupon|code|gift ?card|financ|klarna|paypal|"
                          # "Full description not available", "Popis produktu není dostupný", "No reviews available"
                          r"descri|beschreibung|popis|opis|описан|опис|leírás|açıklama|beskrivning|beskrivelse|kuvaus|"
                          r"review|rating|recenz|opini|avis|bewertung|отзыв|відгук|video|manual|document|download|pdf|"
                          r"data ?sheet|datasheet|information|details?\b|preview|translation|shipping|delivery|livraison|versand", re.I)


def _attrs_low(el):
    return " ".join(filter(None, [el.get("class"), el.get("id")])).lower()


def hidden(el):
    if el.get("hidden") is not None or el.get("aria-hidden") == "true":
        return True
    st = el.get("style") or ""
    if st and re.search(r"display:\s*none|visibility:\s*hidden", st, re.I):
        return True
    cls = el.get("class") or ""
    return bool(cls) and any(_HIDE_TOKEN.search(t) and not _BREAKPOINT.fullmatch(t) for t in cls.split())


def templated(el):
    return any(isinstance(a, str) and _TPL_ATTR.match(a) for a in el.attrib) or "{{" in (el.text or "")


def repeated(el):
    """One of 3+ same-shaped siblings (a product card, a variant swatch)."""
    p = el.getparent()
    if p is None:
        return False
    key = (el.tag, (el.get("class") or "").split(" ")[0])
    return sum(1 for s in p if isinstance(s.tag, str) and (s.tag, (s.get("class") or "").split(" ")[0]) == key) >= 3


def _cardlike(el):
    return bool(el.xpath(".//a[@href]")) and bool(el.xpath(".//img")) and bool(_PRICEY.search(_txt(el)[:600]))


def _cards(el):
    """el is one of 3+ same-shaped blocks that each link somewhere, show a picture and print a price: product cards.
    Same-shaped layout blocks that do not all do so (the panels and columns of the product's own area) are not."""
    key = (el.tag, (el.get("class") or "").split(" ")[0])
    same = [s for s in el.getparent() if isinstance(s.tag, str) and (s.tag, (s.get("class") or "").split(" ")[0]) == key][:8]
    return sum(1 for s in same if _cardlike(s)) >= 3


def context(el, main_anc=frozenset(), depth=16):
    """Why an element does not speak for the main product: 'hidden', 'template', 'zone:<word>', 'tag:<name>', 'repeat',
    or '' when it does. Blocks that contain the main heading are the product's own area: the climb stops there."""
    return _context_fn(main_anc)(el, depth)  # one implementation: signals() uses the remembering form directly


def _txt(el):
    return re.sub(r"\s+", " ", el.text_content() or "").strip()


def _norm(s):
    return re.sub(r"[\W_]+", " ", str(s or "")).strip().lower()


def _btn_text(el):
    return re.sub(r"\s+", " ", " ".join(filter(None, [el.text_content(), el.get("value"), el.get("title"), el.get("aria-label")]))).strip()


_DISABLED_CLASS = re.compile(r"(?:^|[\s_-])(?:disabled?|is-disabled|inactive|notworking\w*|unavailable|soldout|sold-out|out-of-stock|outofstock)(?:$|[\s_-])")


def _disabled(el):
    return (el.get("disabled") is not None or el.get("aria-disabled") == "true" or bool(_DISABLED_CLASS.search((el.get("class") or "").lower())))


def main_heading(page, title=None):
    """The heading that names the main product: the h1 (else h2) that carries the returned title, else the first h1."""
    hs = [h for h in page.doc.xpath("//body//h1") if _txt(h) and not hidden(h)]
    want = _norm(title)
    if want:
        for h in hs + [h for h in page.doc.xpath("//body//h2") if _txt(h)]:
            t = _norm(_txt(h))
            if t and (t == want or (len(t) > 8 and (t in want or want in t))):
                return h
    return hs[0] if hs else None


def _pure(t, m, words=3):
    """The statement is about the product as a whole: little else in the text than the stock wording."""
    rest = (t[:m.start()] + " " + t[m.end():])
    return len(re.findall(r"[^\W\d_]{2,}", rest)) <= words and not _OTHER_TOPIC.search(rest)


# the product is no longer sold at all: stronger than "out of stock", and it stands even beside a drawn buy button
GONE_RE = re.compile(
    r"(?<![^\W\d_])(?:no longer (?:available|sold|for sale|in production|offered)|discontinued|"
    r"(?:již |už )?není (?:již |už )?(?:v prodeji|v nabídce)|už nie je v ponuke|nie je v ponuke|prodej (?:byl )?ukončen|predaj ukončený|"
    r"снят\w* с (?:продажи|производства)|знят\w* з (?:продажу|виробництва)|"
    r"nicht mehr (?:lieferbar|erhältlich|verfügbar|im sortiment|im programm)|n'est plus (?:disponible|commercialisé|en vente)|"
    r"ya no (?:está |se encuentra )?disponible|descatalogado|não está mais disponível|descontinuado|fuori produzione|"
    r"non (?:è )?più disponibile|niet meer (?:leverbaar|verkrijgbaar|beschikbaar)|wycofan\w+ ze? sprzedaży|megszűnt|kifutott|"
    r"utgått|udgået|poistunut|ni več (?:v prodaji|na voljo)|više nije dostup\w+|"
    r"販売終了|판매\s?종료|已下架|停產|停产)", re.I)
_VARIANT_BLOCK = re.compile(r"variant|variation|swatch")
_PRICEY = re.compile(r"[$€£¥₺₹₽₫₩₪₴]\s?\d|\d\s?(?:[$€£¥₺₹₽₫₩₪₴]|zł|Kč|kr|Ft|лв|руб|грн|EUR|USD)")
_CART_FORM = re.compile(r"cart|basket|buy|add|order|product|purchase|kos|korb|panier|carr|sepet|winkel|kurv|varukorg|koszyk|kosar|"
                        r"košík|корзин|кошик")


_BTN_XP = (".//button|.//input[@type='submit' or @type='button']|.//a[@role='button' or contains(@class,'btn') or "
           "contains(@class,'button') or contains(@class,'cart') or contains(@class,'buy')]")


_WS = re.compile(r"\s+")
# between the texts of one search blob: white space, then a character no pattern here can match or look across, so a
# search over the blob finds a wording exactly when a search over one of its texts would
_SEP = "\n\x00\n"
_EMPTY = ("oos", "zero", "instock", "pre", "notify", "buy", "oos_btn", "notify_btn", "gone", "skipped")


# words for ONE card of a strip (not for the strip): a block named so that has no twin beside it, and whose wrapper
# has none either, is the page's own product block ("product-item product-single"), not a card
_ITEM_ZONE = re.compile(r"product-(?:card|tile|item|thumb)|card-product|miniature", re.I)


def _has_twin(el):
    p = el.getparent()
    if p is None:
        return False
    key = (el.tag, (el.get("class") or "").split(" ")[0])
    return sum(1 for s in p if isinstance(s.tag, str) and (s.tag, (s.get("class") or "").split(" ")[0]) == key) >= 2


def _zone_word(cur):
    """The side-block word in a block's class or id, or None."""
    for m in _ZONE.finditer(_attrs_low(cur)):
        w = m.group(0)
        if _ITEM_ZONE.fullmatch(w) and not _has_twin(cur) and not (cur.getparent() is not None and _has_twin(cur.getparent())):
            continue
        return w
    return None


def _context_fn(main_anc):
    """context() for one page with the per-block verdicts remembered: the same answers, each block examined once."""
    seen = {}

    def block(cur):  # a block above the statement
        r = seen.get(cur)
        if r is None:
            if hidden(cur):
                r = "hidden"
            elif templated(cur):
                r = "template"
            elif cur.tag in _SKIP_TAGS:
                r = f"tag:{cur.tag}"
            else:
                w = _zone_word(cur)
                if w:
                    r = f"zone:{w}"
                elif cur.tag != "tr" and repeated(cur) and (cur.tag in ("li", "option") or _cards(cur)):
                    r = "repeat"
                else:
                    r = ""
            seen[cur] = r
        return r

    def ctx(el, depth=16):
        cur, d = el, 0
        while cur is not None and d < depth:
            if not isinstance(cur.tag, str) or cur.tag in ("body", "html") or cur in main_anc:
                break
            if cur is el:
                if hidden(cur):
                    return "hidden"
                if templated(cur):
                    return "template"
                if cur.tag in _SKIP_TAGS and cur.tag != "label":
                    return f"tag:{cur.tag}"
                w = _zone_word(cur)
                if w:
                    return f"zone:{w}"
            else:
                r = block(cur)
                if r:
                    return r
            cur, d = cur.getparent(), d + 1
        return ""
    return ctx


from bisect import bisect_right


def _blob(texts):
    """The distinct texts in first-seen order, one search blob of them, and where each starts in it."""
    uniq = list(dict.fromkeys(texts))
    starts, pos = [], 0
    for t in uniq:
        starts.append(pos)
        pos += len(t) + len(_SEP)
    return uniq, _SEP.join(uniq), starts


def _hits(rx, blob):
    """The texts of a blob in which rx finds something: one pass over the blob instead of one search per text. No
    pattern here can match the separator or look across it, so a text is hit exactly when rx.search(text) succeeds."""
    uniq, text, starts = blob
    out = set()
    for m in rx.finditer(text):
        out.add(uniq[bisect_right(starts, m.start()) - 1])
    return out


def signals(page, title=None, out_only=False):
    """Statements that speak for the main product, in page order:
    oos / zero / instock / pre / notify: status texts; buy: [(text, disabled)]; oos_btn / notify_btn: buttons;
    h1_oos: the heading itself says sold out; gone: "no longer sold" lines; submit: live submit buttons in a cart form.
    out_only=True: the caller only asks whether anything says "cannot be bought" (h1_oos, gone, oos, oos_btn,
    notify_btn). When no text and no button of the page carries such wording, the empty answer is returned at once;
    otherwise the full answer, the same as with out_only=False."""
    out = {"oos": [], "zero": [], "instock": [], "pre": [], "notify": [], "buy": [], "oos_btn": [], "notify_btn": [],
           "gone": [], "submit": 0, "h1_oos": False, "heading": False, "skipped": []}
    body = page.doc.find("body")
    if body is None:  # a page whose <body> is not a direct child of the root (broken markup), or a fragment
        deep = page.doc.xpath("//body")
        body = deep[0] if deep else page.doc
    h = main_heading(page, title)
    main_anc = frozenset(h.iterancestors()) if h is not None else frozenset()
    out["heading"] = h is not None
    if h is not None and OOS_RE.search(_txt(h)):
        out["h1_oos"] = True
    # every wording is looked for once in all the short texts together and once in all the button texts together
    small = page.small(90)
    blob = _blob(t for _, t in small if len(t) <= 70)
    btns = [(el, _btn_text(el)) for el in body.xpath(_BTN_XP)]
    btn_text = dict(btns)
    bblob = _blob(t for _, t in btns)
    h_o, h_g = _hits(OOS_RE, blob), _hits(GONE_RE, blob)
    b_o, b_n = _hits(OOS_RE, bblob), _hits(NOTIFY_RE, bblob)
    if out_only and not (out["h1_oos"] or h_o or h_g or b_o or b_n):
        return out
    b_b = _hits(BUY_RE, bblob)
    context_of = _context_fn(main_anc)
    for el, t in btns:
        if not t or len(t) > 60:
            continue
        kind = "oos_btn" if t in b_o else "buy" if t in b_b else "notify_btn" if t in b_n else None
        if not kind:
            continue
        why = context_of(el)
        if not why and kind == "oos_btn" and t in b_b:
            why = "multi-state"  # every state of the button in one element: the page was not rendered
        if why:
            out["skipped"].append((kind, t[:40], why))
            continue
        out[kind].append((t[:50], _disabled(el)) if kind == "buy" else t[:50])
    # a live submit button in the product's own cart form, whatever its wording ("Dodaj", an icon, a theme's own label)
    for form in body.xpath(".//form"):
        a = " ".join(filter(None, [form.get("action"), form.get("class"), form.get("id"), form.get("name")])).lower()
        if not _CART_FORM.search(a) or context_of(form):
            continue
        for b in form.xpath(".//button[not(@type) or @type='submit']|.//input[@type='submit']"):
            t = btn_text.get(b)
            if t is None:
                t = _btn_text(b)
                if _disabled(b) or OOS_RE.search(t) or NOTIFY_RE.search(t) or context_of(b):
                    continue
            elif _disabled(b) or t in b_o or t in b_n or context_of(b):
                continue
            out["submit"] += 1
    h_z = _hits(ZERO_RE, blob) if "0" in blob[1] else set()
    h_n, h_p, h_i = _hits(NOTIFY_RE, blob), _hits(PRE_RE, blob), _hits(IN_RE, blob)
    cand = h_z | h_o | h_n | h_p | h_i | h_g
    if not cand:
        return out
    found, child_says = {}, {}
    for el, t in small:
        if t not in cand:
            continue  # longer than a status line, or none of the wordings in it
        ms = found.get(t)
        if ms is None:
            ms = found[t] = (ZERO_RE.search(t) if t in h_z else None, OOS_RE.search(t) if t in h_o else None,
                             NOTIFY_RE.search(t) if t in h_n else None, PRE_RE.search(t) if t in h_p else None,
                             IN_RE.search(t) if t in h_i else None, GONE_RE.search(t) if t in h_g else None)
        mz, mo, mn, mp, mi, mg = ms
        if el.tag in ("h1", "a", "button") or any(a.tag in ("h1", "a", "button") for a in el.iterancestors()):
            continue  # the heading and the buttons are read above; a link is a menu entry, a tab or another product
        inner = False
        for c in el:
            if isinstance(c.tag, str):
                ct = _txt(c)
                r = child_says.get(ct)
                if r is None:
                    r = child_says[ct] = bool(ZERO_RE.search(ct) or OOS_RE.search(ct) or IN_RE.search(ct))
                if r:
                    inner = True
                    break
        if inner:
            continue  # a child carries the statement: read the innermost element once
        why = context_of(el)
        if not why and (mo or mi):
            cur = el
            while cur is not None and cur not in main_anc and isinstance(cur.tag, str) and cur.tag not in ("body", "html"):
                if _VARIANT_BLOCK.search(_attrs_low(cur)):
                    why = "variant-block"  # a status box a script fills or shows per chosen variant: not the page's state as fetched
                    break
                cur = cur.getparent()
        if not why and mo and repeated(el) and any(s is not el and _PRICEY.search(_txt(s)) for s in el.getparent()):
            why = "state-set"  # one of several same-shaped boxes of a price block (price / range / sale / unavailable): a theme's states
        if why:
            out["skipped"].append(("txt", t[:40], why))
            continue
        if mg and _pure(t, mg, 5):
            out["gone"].append(t)
        elif mz:
            out["zero"].append(t)
        elif mo and mi and not (mo.start() <= mi.start() and mi.end() <= mo.end()):
            out["skipped"].append(("txt", t[:40], "says both"))  # "Auf Lager - bald ausverkauft!"
        elif mo:
            (out["oos"] if _pure(t, mo) else out["skipped"]).append(t if _pure(t, mo) else ("txt", t[:40], "not pure"))
        elif mn:
            out["notify"].append(t)
        elif mp:
            out["pre"].append(t)
        elif mi and _pure(t, mi):
            out["instock"].append(t)
    return out
