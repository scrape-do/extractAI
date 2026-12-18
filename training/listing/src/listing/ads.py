"""Phase 2: sponsored evidence for one card and for its block (multilingual, decoded, list-normalised).

card_cues(card, base) -> {"text", "svg", "img", "url", "attr"}: each the evidence string or None
  text  a disclosure word or phrase as short visible text, aria-label, title or alt (also read reversed: eBay keeps
        the real word reversed in a hidden span)
  svg   the same inside SVG <text>/<title> or a data:image/svg+xml URI in a style or src (base64 or URL-encoded),
        after homoglyph folding and bidi/zero-width removal
  img   an image file name or alt that names an ad badge (promoflag, sponsored, anzeige ...)
  url   an ad-click URL
  attr  ad markup in the card's own attributes
block_cue(container) -> evidence when the block's heading or label says the whole block is ads
"""
import base64
import os
import re
import unicodedata
from urllib.parse import unquote

from common import ws, SKIP_TAGS, text_of
from dom import AD_URL

# words and phrases per language (en de tr fr pl es it nl ja sv pt + the usual ad-network words); boosts such as
# "featured", "premium", "top", "highlighted", "wyróżnione", "öne çıkan" are not disclosures and stay out
PHRASES = [
    # en
    "sponsored", "sponsored result", "sponsored results", "sponsored product", "sponsored products", "sponsored listing",
    "sponsored job", "sponsored ad", "sponsored link", "sponsored links", "ad", "ads", "advertisement", "promoted",
    "promoted job", "promoted listing", "paid placement", "paid listing",
    # de
    "anzeige", "anzeigen", "gesponsert", "gesponserte produkte", "gesponserter artikel", "werbung", "sponsored by",
    # tr
    "sponsorlu", "sponsorlu ilan", "sponsorlu urun", "sponsorlu urunler", "reklam", "reklamli", "reklam icerigi",
    # fr
    "sponsorise", "sponsorisee", "sponsorises", "annonce", "annonces", "publicite", "contenu sponsorise",
    # pl
    "sponsorowane", "sponsorowany", "sponsorowana", "promowane", "promowany", "promowana", "reklama", "ogloszenie promowane",
    # es
    "patrocinado", "patrocinada", "patrocinados", "promocionado", "promocionada", "anuncio", "anuncios", "publicidad",
    # it
    "sponsorizzato", "sponsorizzata", "sponsorizzati", "annuncio sponsorizzato", "pubblicita", "inserzione",
    # nl
    "gesponsord", "gesponsorde", "advertentie", "advertenties", "gepromoot",
    # sv
    "annons", "annonser", "sponsrad", "sponsrat", "sponsrade", "betald placering", "betalt samarbete",
    # pt
    "patrocinado", "anuncio patrocinado", "publicidade", "anuncio pago",
    # ja / ko / zh
    "pr", "[pr]", "広告", "スポンサー", "スポンサー広告", "광고", "广告", "推广", "赞助",
]
_PH = sorted({p for p in PHRASES}, key=len, reverse=True)
_RX = re.compile(r"^(?:" + "|".join(re.escape(p) for p in _PH) + r")(?:\s*[·•|:\-–—]\s*.{0,30})?$")
# inside a longer short text only words that mean nothing but "paid placement"; "anzeige", "annonce", "anuncio", "annons",
# "advertentie", "inserzione", "reklam(a)" also name an ordinary classified listing ("Anzeige aufgeben", "Lägg in annons")
UNAMBIGUOUS = ["sponsored", "gesponsert", "gesponserte", "sponsorlu", "sponsorise", "sponsorisee", "sponsorowane",
               "sponsorowany", "sponsorizzato", "sponsorizzata", "gesponsord", "patrocinado", "patrocinada", "promocionado",
               "promocionada", "betald placering", "sponsrad", "sponsrat", "promowane", "promowany", "paid placement",
               "スポンサー", "広告", "광고", "广告", "推广"]
_RX_ANY = re.compile(r"(?<![a-z])(?:" + "|".join(re.escape(p) for p in sorted(UNAMBIGUOUS, key=len, reverse=True)) + r")(?![a-z])")
# Cyrillic and Greek letters used as Latin look-alikes (eBay's "Аnzеigе")
HOMO = str.maketrans({"а": "a", "е": "e", "і": "i", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "к": "k", "м": "m",
                      "т": "t", "н": "h", "в": "b", "г": "r", "з": "3", "А": "A", "Е": "E", "І": "I", "О": "O", "Р": "P",
                      "С": "C", "Т": "T", "Н": "H", "К": "K", "М": "M", "В": "B", "Х": "X", "ο": "o", "α": "a", "ε": "e",
                      "ι": "i", "Α": "A", "Ε": "E", "Ι": "I", "Ο": "O", "Ζ": "Z", "ν": "v", "τ": "t", "ı": "i", "İ": "I"})
BIDI = re.compile(r"[​-‏‪-‮⁦-⁩­﻿]")
IMG_AD = re.compile(r"promo[-_]?flag|sponsor|anzeige|gesponsert|werbung|reklam|advert|(?:^|[/_\-.])ad[-_]?(?:badge|label|tag|flag)", re.I)
ATTR_AD = re.compile(r"sponsor|adholder|advert|promoted|(?:^|[-_ ])is-?ad(?:$|[-_ ])|data-?ad\b|sp-sponsored|pla-unit|"
                     r"(?:^|[-_ ])ad-?(?:slot|unit|card|item|result|container|tile|badge|label)(?:$|[-_ ])|b_ad\b|"
                     r"commercial-unit|result--ad", re.I)


# ad markup that only means "paid": "ad-card", "ad-item", "data-ad" also name an ordinary listing on classifieds sites
ATTR_STRONG = re.compile(r"sponsor|adholder|sp-sponsored|pla-unit|commercial-unit|result--ad\b|\bb_ad\b|data-is-ad|"
                         r"data-sponsored|(?:^|[-_ =])is-?ad(?:$|[-_ ])|promoted|advert", re.I)


def fold(s):
    """Text as a reader sees it: homoglyphs folded, invisible marks removed, accents stripped, case folded."""
    s = BIDI.sub("", s or "").translate(HOMO)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().casefold()


def is_disclosure(s):
    f = fold(s).strip(" ·•|:-–—()[]")
    if not f or len(f) > 45:
        return False
    # reversed text (eBay hides the real word reversed) only for longer words: "da" reversed is "ad"
    return bool(_RX.match(f) or (len(f) >= 6 and _RX.match(f[::-1])) or (len(f) <= 30 and _RX_ANY.search(f)))


def _svg_texts(svg_markup):
    return [m.group(1) for m in re.finditer(r"<(?:text|tspan|title)[^>]*>([^<]{1,60})<", svg_markup)]


def _data_uris(el):
    out = []
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        for a in ("style", "src", "data-src", "href", "xlink:href"):
            v = e.get(a) or ""
            for m in re.finditer(r"data:image/svg\+xml(;base64)?,([^\"')\s]+)", v):
                try:
                    out.append(base64.b64decode(m.group(2) + "===").decode("utf-8", "ignore") if m.group(1) else unquote(m.group(2)))
                except Exception:
                    pass
    return out


# V3 = the sponsored rules developed 09:35-10:10 on learning/dev pages (visible cues only, header-line labels, block
# markup, list-holding cards leave the main list). Off by default since the final fresh-eval run (11 Nov 2026): they
# raised sponsored recall but cost type accuracy and exact-typed pages there, so the ship candidate (P2-D2-R) uses the
# 09:20 rules. LISTING_ADS_V3=1 turns them on (P2-D3-R / P2-D4-R of the final run).
V3 = os.environ.get("LISTING_ADS_V3", "0") != "0"
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)|font-size\s*:\s*0"
                          r"(?:px|em|rem)?\s*(?:;|$)|color\s*:\s*transparent|(?:^|;)\s*(?:width|height)\s*:\s*0(?:px)?\s*(?:;|$)", re.I)
HIDDEN_CLASS = {"sr-only", "visually-hidden", "visuallyhidden", "screen-reader-text", "screenreader", "a11y-hidden", "hidden",
                "d-none", "invisible", "offscreen", "u-hidden", "is-hidden", "hide", "sr_only", "srOnly".lower()}


def hidden(e, stop=None):
    """The element (or an ancestor up to `stop`) is not seen by a reader: hidden attributes, inline styles that hide it,
    or the usual screen-reader-only / hidden class names."""
    x = e
    while x is not None:
        if x.get("hidden") is not None or x.get("aria-hidden") == "true":
            return True
        if HIDDEN_STYLE.search(x.get("style") or ""):
            return True
        if {c.lower() for c in (x.get("class") or "").split()} & HIDDEN_CLASS:
            return True
        if x is stop:
            break
        x = x.getparent()
    return False


def card_cues(card, base=""):
    """Cues a reader can see: text in a hidden element or only in an aria-label does not count (eBay keeps the real
    word reversed in an invisible span)."""
    cues = {"text": None, "svg": None, "img": None, "url": None, "attr": None}
    for e in card.iter():
        if not isinstance(e.tag, str):
            continue
        if e.tag in ("script", "style", "noscript", "template"):
            continue
        if e.tag == "svg" or e.tag.endswith("}svg"):
            for t in [ws(x.text or "") for x in e.iter() if isinstance(x.tag, str) and x.tag.split("}")[-1] in ("text", "tspan", "title")]:
                if t and is_disclosure(t):
                    cues["svg"] = cues["svg"] or t
            continue
        if e.tag in SKIP_TAGS:
            continue
        if not cues["text"] and (not V3 or not hidden(e, card)):
            for t in ((e.text, e.get("title"), e.get("alt"), e.get("data-label"), e.tail if e is not card else None) if V3 else
                      (e.text, e.get("aria-label"), e.get("title"), e.get("alt"), e.get("data-label"), e.tail if e is not card else None)):
                t = ws(t or "")
                if t and len(t) <= 45 and is_disclosure(t):
                    cues["text"] = cues["text"] or t
        if e.tag == "img":
            src = " ".join(e.get(a) or "" for a in ("src", "data-src", "srcset", "alt", "title"))
            if IMG_AD.search(src):
                cues["img"] = cues["img"] or src[:80]
        if e.tag == "a" and AD_URL.search(e.get("href") or ""):
            cues["url"] = cues["url"] or (e.get("href") or "")[:80]
    for svg in _data_uris(card):
        for t in _svg_texts(svg):
            if is_disclosure(t):
                cues["svg"] = cues["svg"] or ws(t)
    if card.tag == "a" and AD_URL.search(card.get("href") or ""):
        cues["url"] = cues["url"] or card.get("href")[:80]
    attrs = " ".join(f"{k}={v}" for e in [card] + [x for x in card.iter() if isinstance(x.tag, str)][:40]
                     for k, v in e.attrib.items() if k in ("class", "id", "data-component-type", "data-testid", "data-type", "data-ad",
                                                          "data-is-ad", "data-sponsored", "data-adtype", "data-ad-id") + (() if V3 else ("aria-label",)) and v)
    m = ATTR_STRONG.search(attrs)
    if m:
        cues["attr"] = m.group(0)
    return cues


def has_disclosure(t):
    """A label line, or one part of a header line split at " | ", " · ", " - " ("Meistverkaufte Artikel | Anzeigen")."""
    if not t:
        return False
    if len(t) <= 45 and is_disclosure(t):
        return True
    return V3 and len(t) <= 160 and any(len(p) <= 45 and is_disclosure(p) for p in re.split(r"\s*[|·•]\s*|\s[-–—]\s", t) if p.strip())


def _owns(label, container, others):
    """An ad label counts only for the list block that owns it: the smallest element holding both the label and the
    block must hold no card of another list (the main list, or a list already accepted)."""
    if not others:
        return True
    anc = [label] + list(label.iterancestors())
    cont_chain = {id(x) for x in [container] + list(container.iterancestors())}
    lca = next((a for a in anc if id(a) in cont_chain), None)
    if lca is None:
        return False
    return not any(id(d) in others for d in lca.iter())


def block_cue(container, items=None, levels=2, cards=None, others=None):
    """The block says it is ads: its own label attributes, a short label inside it that comes before its first card,
    or a heading right before it. A label inside any card (`cards`: ids of every candidate card on the page) belongs to
    that card, not to the block; a label shared with another list (`others`: ids of the main list's and accepted lists'
    cards) belongs to neither (see _owns). Climbs only through thin wrappers (a parent that holds little besides the
    block), so a display-ad label elsewhere in a page column does not turn a list into ads."""
    from common import lid
    items = items or []
    first = min(items, key=lid) if items else None
    item_ids = {id(i) for i in items}
    card_ids = (cards or set()) | item_ids
    e = container
    for _ in range(levels + 1):
        if e is None or e.tag in ("body", "html"):
            return None
        for a in ("aria-label", "title", "data-label", "data-title"):
            v = e.get(a)
            if v and is_disclosure(v) and _owns(e, container, others):
                return v
        # paid-only markup on the block itself (class, id, data attributes of the container or a thin wrapper)
        mk = " ".join(f"{k}={v}" for k, v in e.attrib.items() if k in ("class", "id", "data-component-type", "data-testid",
                                                                     "data-type", "data-ad", "data-sponsored") and v)
        m = ATTR_STRONG.search(mk) if V3 else None
        if m and _owns(e, container, others):
            return "markup:" + m.group(0)
        if first is not None:
            first_lid = lid(first)
            anc = {id(x) for x in first.iterancestors()}
            before = []
            for d in e.iter():
                if not isinstance(d.tag, str) or d.tag in SKIP_TAGS or id(d) in anc:
                    continue
                if lid(d) is None or lid(d) >= first_lid:
                    break
                if id(d) in card_ids or any(id(x) in card_ids for x in d.iterancestors()):
                    continue
                t = ws(d.text or "")
                if t:
                    before.append((t, d))
            for t, d in before[-6:]:  # the few texts right before the first card
                if has_disclosure(t) and _owns(d, container, others):
                    return t
        prev, n = e.getprevious(), 0
        while prev is not None and n < 2:
            if isinstance(prev.tag, str) and prev.tag not in SKIP_TAGS:
                t = text_of(prev, 300)
                if t and len(t) <= 80 and is_disclosure(t) and _owns(prev, container, others):
                    return t
                # a header block before the list (store name, "Sponsorlu", "see all"): any of its own short texts
                if t and len(t) <= 200:
                    for d in prev.iter():
                        if isinstance(d.tag, str) and d.tag not in SKIP_TAGS and id(d) not in card_ids:
                            for x in (d.text, d.get("aria-label")):
                                x = ws(x or "")
                                if x and has_disclosure(x) and _owns(d, container, others):
                                    return x
                if t:
                    break  # only the nearest non-empty element before the block counts as its heading
            prev, n = prev.getprevious(), n + 1
        p = e.getparent()
        if p is None or len(text_of(p, 20000)) > 1.5 * len(text_of(e, 20000)) + 200:
            return None
        e = p
    return None
