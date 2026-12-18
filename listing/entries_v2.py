"""Main-list cleanup v2 (16 Dec 2026, lists lane): drops what the list model returns as entries of the main list but is
not an entry, behind the switch LISTING_ENTRIES_V2=1 (off by default; ll_final._write applies it when the switch is on).
Read off the entry misses of the two fair tests on unseen sites (<run folder>/training/2026-12-lists-r1/f1, f2),
checked on the 40 comparison pages and the 93 dev pages (no entry lost); the third fresh set (f3) is read once at 00:30.

An entry of the main list is dropped when:
  - it is, or sits inside, a footer, a navigation bar or a page header (tag or ARIA role)
  - it holds only a label ("Anúncio", "Sponsored", a category word): two words or less, no price, no image, while at least
    30% of the entries have a price or an image (an empty ad slot, a category tile)
  - it sits in a carousel or slider (swiper, slick, carousel, slider, splide, glide) while most entries do not, in a list
    where most entries have a price
  - it is another kind of card altogether (another tag, or no class in common with the main card shape), outside the main
    cards' container, in a small group (at most 10% of the entries, or 3), while the main shape covers at least 70% of
    the entries, in a list where most entries have a price (a stray from another module: a link inside a heading, a
    product link from a promo strip; a news lead in its own box is no stray); card variants (featured, offer, wide) share
    a class with the main shape and stay
  - it is a promotion tile: no price while at least 80% of the entries have one, and a call to action ("Jetzt kaufen",
    "Shop now", "Learn more", "Sprawdź" ...), or the main card shape with no link to an entry page
  - (19:10) it is one of three or more entries of a container whose entries show no price and no image, while another
    container of the list holds at least five entries of which 80% show a price (a link list beside the results)
  - (19:45) it is one of three or more price-less entries of a container inside a slider, while a container outside any
    slider holds at least five entries of which 80% show a price (a "new books" carousel after the results)
  - (19:45) the list is rendered twice (five or more entries, 30% of the list or more, repeat the link and title of an
    earlier entry from another container) and its container is hidden on a desktop screen (display:none, hidden,
    aria-hidden, a hidden class without a desktop show class) or built for phones while the other copy's is not
Entries the model typed sponsored that have content (three words or more) are never dropped (sponsored entries inside the
results flow belong to the main list); an ad slot with only its label is not an entry.
"""
import re
from collections import Counter

from common import text_of, ws

AD_LABEL = re.compile(r"^(?:anúncio|anuncio|annonce|anzeige|advertisement|advert|ad|ads|sponsored|gesponsert|publicidad|publicité|"
                      r"pubblicità|reklama|reklam|sponsorlu|реклама|広告|광고|广告|promoted)$", re.I)
CTA = re.compile(r"\b(?:jetzt kaufen|jetzt entdecken|mehr erfahren|zum angebot|shop now|shop all|learn more|discover|see more|view all|"
                 r"découvrir|voir plus|en savoir plus|ver más|descubre|scopri|ontdek|bekijk alles|sprawdź|keşfet|подробнее|смотреть все|"
                 r"voir toutes|voir tous|see all|alle anzeigen|ver todos|ver todas|vedi tutti|zobacz wszystkie|tümünü gör|посмотреть все)\b", re.I)
SHORT_VIS = 0.3   # 18:50: 0.6 before; 0.3 also drops a run of category tiles before a product grid (no page lost)
SLIDER = re.compile(r"carousel|slider|swiper|slick|splide|glide|scroller", re.I)


def _in_chrome(e):
    x = e
    while x is not None:
        if x.tag in ("footer", "nav", "header") or (x.get("role") or "") in ("contentinfo", "navigation", "banner"):
            return True
        x = x.getparent()
    return False


def _in_slider(e, stop=8):
    x = e
    for _ in range(stop):
        if x is None:
            break
        if SLIDER.search(" ".join(filter(None, (x.get("class"), x.get("id"), x.get("aria-roledescription"))))):
            return True
        x = x.getparent()
    return False


HIDDEN_C = re.compile(r"(?:^|\s)(?:d-none|hidden|is-hidden|invisible|visually-hidden|sr-only|(?:md|lg|xl):hidden|d-(?:md|lg|xl)-none|"
                      r"hidden-(?:md|lg|xl)|visible-xs|mobile-only|only-mobile)(?=\s|$)", re.I)
SHOWN_C = re.compile(r"(?:^|\s)(?:(?:sm|md|lg|xl):(?:block|flex|grid|inline-block|inline-flex|table|contents)|"
                     r"d-(?:sm|md|lg|xl)-(?:block|flex|grid|inline-block))(?=\s|$)", re.I)
PHONE = re.compile(r"phone|mobile", re.I)


def _hidden_copy(e, stop=14):
    """The element or a near ancestor is hidden on a desktop screen, or sits in a container built for phones."""
    x = e
    for _ in range(stop):
        if x is None:
            break
        st = (x.get("style") or "").replace(" ", "").lower()
        cls = x.get("class") or ""
        if "display:none" in st or "visibility:hidden" in st or x.get("hidden") is not None or (x.get("aria-hidden") or "") == "true":
            return True
        if HIDDEN_C.search(cls) and not SHOWN_C.search(cls):
            return True
        if PHONE.search(" ".join(filter(None, (cls, x.get("id"))))):
            return True
        x = x.getparent()
    return False


def keep_mask(elements, values, types, sig):
    """elements: the main list's item elements; values: their fields; types: 'organic' / 'sponsored'; sig: dom.sig.
    -> [bool] (True = keep)."""
    n = len(elements)
    if n < 5:
        return [True] * n
    sigs = [sig(e) for e in elements]
    parents = [e.getparent() for e in elements]   # held for the whole call: ids of lxml proxies stay stable only while held
    pars = [id(x) for x in parents]
    top_sig, n_sig = Counter(sigs).most_common(1)[0]
    top_par = Counter(p for p, s in zip(pars, sigs) if s == top_sig).most_common(1)[0][0]
    has_price = [bool(v.get("price")) for v in values]
    has_img = [bool(v.get("image")) for v in values]
    share_price = sum(has_price) / n
    share_vis = sum(1 for a, b in zip(has_price, has_img) if a or b) / n
    sliders = [_in_slider(e) for e in elements]
    # a stray: another kind of card altogether (another tag, or no class in common with the main shape), outside the main
    # cards' container, in a small group (at most 10% of the list); card variants (featured, offer, wide) keep a class
    top_tag, top_cls = top_sig.split(".")[0], set(top_sig.split(".")[1:])
    groups = Counter((s, p) for s, p in zip(sigs, pars))

    def other_kind(s_):
        tag, cls = s_.split(".")[0], set(s_.split(".")[1:])
        return tag != top_tag or not (cls & top_cls)
    stray = [share_price >= 0.5 and sigs[i] != top_sig and pars[i] != top_par and n_sig >= 0.7 * n and other_kind(sigs[i])
             and groups[(sigs[i], pars[i])] <= max(3, 0.1 * n) for i in range(n)]   # priced lists only: a news lead is no stray
    share_slider = sum(sliders) / n
    out = []
    for i, e in enumerate(elements):
        t = ws(text_of(e, 400))
        words = t.split()
        if types[i] == "sponsored" and len(words) >= 3:
            out.append(True)
            continue
        drop = False
        if _in_chrome(e):
            drop = True
        elif len(words) <= 2 and not has_price[i] and not has_img[i] and share_vis >= SHORT_VIS:
            drop = True
        elif AD_LABEL.fullmatch(t or "x"):
            drop = True
        elif sliders[i] and share_slider < 0.5 and share_price >= 0.5:   # priced lists only (news streams sit in scrollers)
            drop = True
        elif stray[i]:
            drop = True
        elif not has_price[i] and share_price >= 0.8 and (CTA.search(t) or (sigs[i] == top_sig and not values[i].get("url"))):
            drop = True   # 19:10: a call to action drops a price-less tile of any card shape (it was the main shape only)
        out.append(not drop)
    # a run of bare links next to a priced run: when the entries of one container mostly show a price, a group of three or
    # more entries in another container with no price and no image is a link list (SEO links, categories), not entries
    runs = {}
    for i, p_ in enumerate(pars):
        runs.setdefault(p_, []).append(i)
    priced = [p_ for p_, ix in runs.items() if len(ix) >= 5 and sum(has_price[i] for i in ix) >= 0.8 * len(ix)]
    if priced:
        for p_, ix in runs.items():
            if p_ in priced or len(ix) < 3:
                continue
            if sum(has_price[i] for i in ix) <= 0.1 * len(ix) and sum(has_img[i] for i in ix) <= 0.1 * len(ix):
                for i in ix:
                    if types[i] != "sponsored":
                        out[i] = False
    # (19:45) an unpriced carousel beside a priced grid: three or more entries of a container inside a slider with no price,
    # while a container outside any slider holds at least five entries of which 80% show a price (a "new books" slider
    # after the results)
    grid = [p_ for p_, ix in runs.items() if len(ix) >= 5 and not any(sliders[i] for i in ix) and sum(has_price[i] for i in ix) >= 0.8 * len(ix)]
    if grid:
        for p_, ix in runs.items():
            if p_ in grid or len(ix) < 3 or not all(sliders[i] for i in ix):
                continue
            if sum(has_price[i] for i in ix) <= 0.1 * len(ix):
                for i in ix:
                    if types[i] != "sponsored":
                        out[i] = False
    # (19:45) the list rendered twice: five or more entries (and 30% of the list or more) repeat the link and the title of
    # an earlier entry from another container; when one copy's container is hidden (display:none, hidden, aria-hidden, a
    # hidden class without a desktop show class) or built for phones, and the other is not, the hidden copy is dropped
    first, copy_of = {}, [None] * n
    for i, v in enumerate(values):
        k = ((v.get("url") or "").strip(), ws(str(v.get("title") or "")).lower())
        if k[0] and k[1]:
            if k in first:
                copy_of[i] = first[k]
            else:
                first[k] = i
    reps = [i for i in range(n) if copy_of[i] is not None]
    if len(reps) >= max(5, 0.3 * n):
        pa = Counter(pars[copy_of[i]] for i in reps).most_common(1)[0][0]
        pb = Counter(pars[i] for i in reps).most_common(1)[0][0]
        if pa != pb:
            A = [i for i in range(n) if pars[i] == pa]
            B = [i for i in range(n) if pars[i] == pb]
            ha = sum(_hidden_copy(elements[i]) for i in A) > 0.5 * len(A)
            hb = sum(_hidden_copy(elements[i]) for i in B) > 0.5 * len(B)
            for i in (B if hb and not ha else A if ha and not hb else []):
                out[i] = False
    # (a rule dropping the hidden entries of any list that mixes five or more hidden with five or more shown ones was tried
    # at 20:20: resto.be lost all 18 of its right entries (the gold's cards are the hidden ones); left out)
    if sum(out) < 3:           # never empty a list
        return [True] * n
    return out
