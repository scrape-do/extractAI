# -*- coding: utf-8 -*-
"""Product round v22 (17 Dec 2026, brand study): a mark on the brand options and the label rule B22, both read from the
question texts and the page's address alone, so a stored training row gets them from its own texts exactly as a served
page does (training/2026-12-product-v22-brand/b22_rows.py calls apply() and b22_label()). Each part is OFF unless its
name is in LIVE_OPTS; with none of them on, nothing a page is asked changes. Not wired into engine.py (the lane does it).

  shopdata   when the only brand the page's own data names is the shop's own name (a shop-name option carries a page
             data mark, and no other option comes from a brand line, a brand element or the page's own data), each
             shop-name option with that mark says "[the page's own data names only the shop]". This is exactly the
             configuration where rule B16 taught "none" (9,588 of round v19's rows) while the gates' judges take the
             shop's name 211 times, another brand 108 times and none 61 times (gates B-F, judged truth).

Label rule B22 (rows only, b22_label): a brand answer "none" in that configuration becomes the first shop-name option
that carries the page-data mark. Every other answer stays. Terms follow rule B16 (training/2026-12-product-v16/PREREG.md):
shop-name option = context is the shop's identity (copyright line, logo, browser-title suffix, domain name, shop name,
shop address) or the folded value equals / contains the shop key (contained in it with 5+ characters); brand line =
context starts with a brand or publisher label word and a colon; brand element = a class-name token is a brand keyword.

The served value of an option never changes here: only the words the model reads about it."""
import re
import unicodedata
from urllib.parse import urlparse

from brand_read import LABEL_WORDS, PUBLISHER_WORDS   # the reader's own label words (as rule B16 reads them)
from cand_modes import KEYWORDS

MARK = "[the page's own data names only the shop]"
SHOP_CTX = {"© line", "logo", "<title> suffix", "domain name", "shop name", "shop address"}
DATA_MARKS = ("[page data too]", "[page data]", "[page data, NOT printed]")
SLD = {"co", "com", "org", "net", "ac", "gov", "edu"}
_LAB = re.compile(rf"^(?:{LABEL_WORDS})(?:\s*[/,&]\s*(?:{LABEL_WORDS}))*\s*[:：]", re.I)
_PUB = re.compile(rf"^(?:{PUBLISHER_WORDS})\s*[:：]", re.I)
_ORG = {w.lower() for w in KEYWORDS["org"]}


def fold(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c) and c.isalnum()).lower()


def shop_key(url):
    """The longest label of the host, www and the ending (and co/com/... before a two-letter ending) dropped (B16)."""
    labels = [p for p in (urlparse(url or "").hostname or "").lower().split(".") if p and p != "www"]
    if len(labels) >= 2:
        last = labels.pop()
        if len(last) == 2 and len(labels) >= 2 and labels[-1] in SLD:
            labels.pop()
    return fold(max(labels, key=len)) if labels else ""


def _opt(text):
    vpart, _sep, ctx = str(text).partition(" | ")
    ctx = ctx.strip()
    head = ctx.split(" · ")[0] if " · " in ctx else ""
    toks = set(re.split(r"[\s_\-]+", head.lower())) if head else set()
    return {"fv": fold(re.sub(r"\s*\[[^\]]*\]", "", vpart)),
            "shop_src": ctx in SHOP_CTX,
            "line": bool(_LAB.match(ctx)) or bool(_PUB.match(ctx)),
            "element": bool(toks & _ORG),
            "data": any(m in vpart for m in DATA_MARKS)}


def _is_shop(o, key):
    fv = o["fv"]
    return o["shop_src"] or bool(fv and key and (fv == key or key in fv or (len(fv) >= 5 and fv in key)))


def shop_data_keys(crit, url):
    """The shop-name options carrying the page-data mark when they are the only brand the page's data and brand lines
    name; [] otherwise."""
    key = shop_key(url)
    opts = {k: _opt(t) for k, t in crit.items() if k != "none"}
    shop = {k for k, o in opts.items() if _is_shop(o, key)}
    if any((o["line"] or o["element"] or o["data"]) for k, o in opts.items() if k not in shop):
        return []
    return [k for k in opts if k in shop and opts[k]["data"]]


def _add_mark(text, mark):
    head, sep, ctx = text.partition(" | ")
    if mark in head:
        return text
    return f"{head} {mark}{sep}{ctx}"


def shopdata_marks(qs, url):
    if "brand" not in qs:
        return qs
    crit = qs["brand"]["criteria"]
    for k in shop_data_keys(crit, url):
        crit[k] = _add_mark(crit[k], MARK)
    return qs


def b22_label(qs, url, answer):
    """Rule B22 for a row's brand answer: "none" -> the first shop-name option with the page-data mark when that is the
    only brand the page's data and brand lines name. Returns the (possibly new) answer."""
    if "brand" not in qs or answer not in (None, "none"):
        return answer
    keys = shop_data_keys(qs["brand"]["criteria"], url)
    return keys[0] if keys else answer


PARTS = ("shopdata",)


def apply(qs, url, opts):
    """The v22 brand marks named in opts (a set of LIVE_OPTS names) on the questions qs (changed in place and returned)."""
    if "shopdata" in opts:
        shopdata_marks(qs, url)
    return qs
