"""Laya listing (overnight 11-12 Nov 2026): one stored page -> everything Laya reads and decides on.

  record = build(pid, sub, gold=None, ...)        cached by ll_data.py under OUT/ll/pages/<set>/<pid>.json
The scorecard's view goes INTO Laya's input (a design decision): every candidate group is written with the scorecard's rank, score
and measurements; every card of the pool is written with its template, what differs from the pool's usual card
(class tokens, data keys, link hosts and paths, image names), the ad rules' findings and its measurements against the
pool's median.
- groups view   the top KG candidate groups (scorecard order), listed in page order
- pool          the cards in and around the seed groups (every sibling template, same-signature groups nearby); the
                per-card decisions (organic entry / sponsored entry / not an entry) are made on the pool
- labels        from exact gold only (eval gold, per-site parser output, factory labels); wrapper-equivalent matching
                exactly as score.py does it
"""
import math
import os
import re
import sys
from collections import Counter, defaultdict
from urllib.parse import urljoin, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import groups as G  # noqa: E402
import ads  # noqa: E402
import assemble as A1  # noqa: E402
import assemble2  # noqa: E402
try:  # minimal: score.py (scoring) is not shipped; only the gold/label branches use it
    import score as S  # noqa: E402
except ImportError:
    S = None
from dom import sig, children, class_tokens, own_short_texts  # noqa: E402
from candidates import PRICE_RE  # noqa: E402

KG = 10          # candidate groups shown to Laya
POOL_CAP = 800   # cards per pool
_SC = None
ADISH = re.compile(r"(?:^|[^a-z])(?:ad|ads|adv|advert\w*|sponsor\w*|promo\w*|promot\w*|featur\w*|premium|boost\w*|partner\w*|paid|"
                   r"criteo|native|banner|reklam\w*|anzeige\w*|publi\w*|patrocin\w*|highlight\w*|top|vip|gold|aclk|sspa|"
                   r"click\w*|track\w*)(?:$|[^a-z])")
# Personal data (repo rule; coordinator, 11 Nov 23:35): phone numbers and e-mail addresses are masked in every text that
# reaches a model, and agent / broker / recruiter / seller / contact blocks are left out of card and block digests.
# One function for training and for serving (ll_run builds every sequence through mask_pii).
CONTACT = {"agent", "agents", "broker", "brokers", "realtor", "realtors", "recruiter", "recruiters", "seller", "sellers", "contact",
           "contacts", "phone", "phones", "tel", "telephone", "whatsapp", "email", "mail", "advertiser", "landlord", "consultant",
           "makler", "anbieter", "vendedor", "vendeur", "inserent", "danisman", "emlakci"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w.,])\+?\(?\d[\d\s().\-/]{6,}\d(?!\w)")
GROUPED = re.compile(r"^\d{1,3}(?:[.,\s\u00a0'’]\d{3})+(?:[.,]\d{1,2})?$")
DATEISH = re.compile(r"^(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})(?:\s+\d{1,2}[:.]\d{2})?$")


def mask_pii(t):
    if not t or not any(ch.isdigit() or ch == "@" for ch in t):
        return t
    t = EMAIL.sub("[email]", t)

    def f(m):
        x = m.group(0).strip()
        d = sum(ch.isdigit() for ch in x)
        if not 8 <= d <= 15 or GROUPED.match(x) or DATEISH.match(x):
            return m.group(0)  # a price, an area, a count, a date
        if not (x[0] in "+0(" or re.search(r"[\s().\-/]", x)):
            return m.group(0)  # a bare long number: an id
        return "[phone]"
    return PHONE.sub(f, t)


def _contactish(e):
    toks = class_tokens(e)
    for a in ("id", "itemprop", "data-testid", "data-test", "data-qa", "data-cy", "data-component"):
        v = e.get(a)
        if v:
            toks = toks | {x for x in re.split(r"[^a-z]+", v.lower()) if x}
    return bool(toks & CONTACT) or (e.tag == "a" and (e.get("href") or "")[:4] in ("tel:", "mail", "sms:"))


def contact_ids(el):
    """Elements inside the card that belong to a contact block (a block holding under half of the card's text)."""
    out = set()
    total = None
    stack = list(children(el))
    while stack:
        e = stack.pop()
        if _contactish(e):
            if total is None:
                total = len(C.text_of(el, 4000))
            if len(C.text_of(e, 4000)) < 0.5 * max(1, total):
                out.update(id(d) for d in e.iter())
                continue
        stack.extend(children(e))
    return out


def clean_text(el, limit=None, skip=None):
    """C.text_of without the card's contact blocks."""
    skip = contact_ids(el) if skip is None else skip
    if not skip:
        return C.text_of(el, limit)
    parts = []

    def walk(e):
        if not isinstance(e.tag, str) or e.tag in C.SKIP_TAGS or id(e) in skip:
            if e.tail:
                parts.append(e.tail)
            return
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
        if e.tail:
            parts.append(e.tail)
    if el.text:
        parts.append(el.text)
    for c in el:
        walk(c)
    t = C.ws(" ".join(parts))
    return t[:limit] if limit else t


PLACEHOLDER = {"skeleton", "placeholder", "shimmer", "loading", "loader", "empty", "ghost", "spinner"}
ROLE_NAMES = ["part", "ads", "related", "other"]


def scorecard():
    global _SC
    if _SC is None:
        import numpy as np
        from rank import vec
        m = C.jload(os.path.join(C.OUT, "models", "fam_scorecard.json"))
        w, mu, sd = np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"])
        _SC = lambda f: float(((vec(f) - mu) / sd) @ w)
    return _SC


def make_D(doc):
    D = S.Doc.__new__(S.Doc)
    D.doc = doc
    D.lm = C.by_lid(doc)
    D._sig = {}
    return D


class GoldEq:
    """gold items (every list) and which page elements are the same entry (score.py's wrapper rule)."""

    def __init__(self, D, gold):
        self.D = D
        gm = S.main_list(gold)
        self.items = []  # (lid, is_main, type, role)
        for L in gold.get("lists", []):
            for it in L.get("items", []):
                self.items.append((it["lid"], L is gm, it.get("type", "organic"), L.get("role")))
        self.by_lid = defaultdict(list)
        for i, it in enumerate(self.items):
            self.by_lid[it[0]].append(i)
        self.main = [i for i, it in enumerate(self.items) if it[1]]

    def of(self, l):
        out = list(self.by_lid.get(l, ()))
        el = self.D.lm.get(l)
        if el is None or not self.by_lid:
            return out
        s = None
        for a in list(el.iterancestors())[:10]:
            la = C.lid(a)
            if la in self.by_lid:
                s = s or self.D.sig(l)
                if self.D.sig(la) == s:
                    out += self.by_lid[la]
        for d in el.iterdescendants():
            if not isinstance(d.tag, str):
                continue
            ld = C.lid(d)
            if ld in self.by_lid:
                s = s or self.D.sig(l)
                if self.D.sig(ld) == s:
                    out += self.by_lid[ld]
        return out

    def label(self, l):
        """0 organic main entry, 1 sponsored main entry, 2 not a main entry; and the gold indices it equals."""
        g = self.of(l)
        m = [i for i in g if self.items[i][1]]
        if not m:
            return 2, g
        return (1 if self.items[m[0]][2] == "sponsored" else 0), g


def _short(t, a=110, b=40):
    t = C.ws(t or "")
    return t if len(t) <= a + b + 5 else t[:a] + " … " + t[-b:]


def _toks(s, n=6):
    return [t for t in re.findall(r"[a-z]{2,}", (s or "").lower())][:n]


def card_attrs(el, url, page_dom):
    """Raw facts of one card: text, structure counts, attribute tokens."""
    skip = contact_ids(el)
    text = clean_text(el, 600, skip)
    cls, data, aria, hosts, paths, imgs, rel = set(class_tokens(el)), set(), [], set(), set(), set(), set()
    n_links = n_imgs = 0
    n = 0
    labels = []
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        n += 1
        if n > 160:
            break
        if id(e) in skip:  # a contact block: counted as structure, never read
            tg = e.tag.split("}")[-1]
            n_links += tg == "a" and bool(e.get("href"))
            n_imgs += tg == "img"
            continue
        if e.tag not in C.SKIP_TAGS and len(labels) < 12:
            for t_ in (e.text, e.tail if e is not el else None, e.get("alt") if e.tag == "img" else None, e.get("data-label")):
                t_ = C.ws(t_ or "")
                if 2 <= len(t_) <= 22 and not t_.isdigit() and t_ not in labels:
                    labels.append(t_)
        if e is not el and n <= 60:
            cls |= class_tokens(e)
        for k, v in e.attrib.items():
            if k.startswith("data-") and k != "data-lid" and n <= 80:
                key = k[5:]
                if len(key) <= 24:
                    v_ = (v or "").strip().lower()
                    data.add(key + ("=" + v_ if 0 < len(v_) <= 12 and re.fullmatch(r"[a-z0-9_-]+", v_) and not v_.isdigit() else ""))
            elif k in ("aria-label", "title") and v and len(aria) < 3 and len(v) <= 60:
                aria.append(C.ws(v)[:40])
            elif k == "rel" and v:
                rel |= set(v.lower().split()) & {"sponsored", "nofollow", "noopener"}
        tag = e.tag.split("}")[-1]
        if tag == "a" and e.get("href"):
            n_links += 1
            try:
                u = urlparse(urljoin(url, e.get("href")))
            except ValueError:
                continue
            if u.hostname and C.reg_domain(u.hostname) != page_dom:
                hosts.add(C.reg_domain(u.hostname))
            paths |= set(_toks(u.path, 5)) | {"?" + q.split("=")[0].lower() for q in (u.query or "").split("&")[:6] if q}
        elif tag == "img":
            n_imgs += 1
            src = e.get("src") or e.get("data-src") or ""
            if not src.startswith("data:"):
                imgs |= set(_toks(os.path.basename(urlparse(src).path).rsplit(".", 1)[0], 3))
            if e.get("alt") and len(e.get("alt")) <= 30:
                imgs.add("alt:" + C.ws(e.get("alt")).lower()[:24])
    if el.tag == "a" and el.get("href"):
        n_links += 0  # counted by el.iter()
    hid = ads.hidden(el, el) or not text and not n_imgs
    ph = bool(cls & PLACEHOLDER)
    cues = ads.card_cues(el, url)
    return {"text": text, "cls": cls, "data": data, "aria": aria, "hosts": hosts, "paths": paths, "imgs": imgs, "rel": rel,
            "n_links": n_links, "n_imgs": n_imgs, "hidden": bool(hid), "placeholder": ph, "cues": {k: v for k, v in cues.items() if v},
            "labels": labels[:8], "price": bool(PRICE_RE.search(text[:400])), "sig": sig(el),
            "entry_like": bool(assemble2.entry_like(el)), "tag": el.tag}


def _equiv(a, b):
    """score.py's wrapper rule for a nested pair: same text, same link and image counts."""
    return (C.norm_text(C.text_of(a)) == C.norm_text(C.text_of(b)) and
            len(a.xpath(".//a[@href]")) + (a.tag == "a") == len(b.xpath(".//a[@href]")) + (b.tag == "a") and
            len(a.xpath(".//img")) + (a.tag == "img") == len(b.xpath(".//img")) + (b.tag == "img"))


def inner_levels(seed_cards):
    """Relative paths (signature chains, depth <= 3) that most seed cards carry and that hold most of the card's text:
    the levels at which 'the card itself' may sit when the group's element is a wrapper."""
    keys, n = Counter(), 0
    for X in seed_cards[:50]:
        tx = len(C.text_of(X, 3000))
        if tx < 10:
            continue
        n += 1
        seen, level, d = set(), [(c, sig(c)) for c in children(X)], 1
        while level and d <= 3:
            nxt = []
            for e, path in level:
                if len(C.text_of(e, 3000)) >= 0.5 * tx:
                    seen.add(path)
                    nxt += [(c, path + ">" + sig(c)) for c in children(e)]
            level, d = nxt, d + 1
        keys.update(seen)
    return sorted((k for k, v in keys.items() if n and v >= 0.6 * n), key=lambda k: k.count(">"))


def _resolve(X, key):
    e = X
    for part in key.split(">"):
        c = [k for k in children(e) if sig(k) == part]
        if not c:
            return None
        e = max(c, key=lambda k: len(C.text_of(k, 2000))) if len(c) > 1 else c[0]
    return e


def level_variants(g, max_n=3):
    """Inner levels of a group's cards that are not the same element as the card on at least one card:
    [(key, [inner element or the card], n_different, [block-only text samples])], outermost first."""
    cards = g.items[:80]
    out = []
    for key in inner_levels(cards):
        ys = [_resolve(x, key) for x in cards]
        diff = [(x, y) for x, y in zip(cards, ys) if y is not None and G._has_content(y) and not _equiv(y, x)]
        if not diff:
            continue
        if out and all(y is not None and py is not None and (y is py or _equiv(y, py)) for y, py in zip(ys, out[-1][4])):
            continue  # the same cards as the previous level
        samples = []
        for x, y in diff[:3]:
            ot, it = clean_text(x, 1200), clean_text(y, 1200)
            samples.append(C.ws(ot.replace(it, " ", 1))[:40] if it else ot[:40])
        out.append((key, [y if (y is not None and G._has_content(y)) else x for x, y in zip(cards, ys)], len(diff), samples, ys))
        if len(out) == max_n:
            break
    return [o[:4] for o in out]


def make_pool(gs, seeds, level=None):
    """Cards in and around the seed groups, in page order: [(element, outer card or None)]. An entry with an outer card
    is an inner alternative of that card (a sibling wrapper that holds one card of the list's template plus other
    content). level: take the primary seed's cards at this inner level (the page-level choice of the main-list question)."""
    from dom import stable_classes, sim, lca
    prim = seeds[0]
    cards, seedish = {}, set()

    def add(el, seed=False):
        if isinstance(el.tag, str) and el.tag not in C.SKIP_TAGS:
            cards[id(el)] = el
            if seed:
                seedish.add(id(el))
    for g in seeds:
        for x in g.items:
            add(x, True)
    msigs = {g.sig for g in seeds}
    csigs = {s for s in msigs if "." in s}  # signatures with a class: safe to look for elsewhere
    ckeys = {s.split(".", 1)[1] for s in csigs}
    for g in gs[:40]:  # the rest of a split grid: same-signature groups near a seed
        if any(g is s for s in seeds) or not g.items or g.sig not in msigs:
            continue
        if any(A1._near(g.container, s.container, 4) for s in seeds if s.sig == g.sig):
            for x in g.items:
                add(x, True)
    # same-template elements in the region around the seeds (sections of a news front, lead + river, split lists)
    R = lca([s.container for s in seeds]) if len(seeds) > 1 else prim.container
    for _ in range(3):
        par = R.getparent() if R is not None else None
        if par is None or R.tag in ("main", "body") or par.tag in ("body", "html"):
            break
        R = par
    if R is not None and (csigs or prim.items[0].tag == "article"):
        ref = prim.items[0]
        n_seen = 0
        for e in R.iter():
            if not isinstance(e.tag, str):
                continue
            n_seen += 1
            if n_seen > 6000 or len(cards) > POOL_CAP:
                break
            if id(e) in cards:
                continue
            ok = sig(e) in csigs or (e.tag == "article" and ref.tag == "article" and sim(ref, e) >= 0.5)
            if not ok:
                continue
            anc = list(e.iterancestors())
            if any(id(x) in cards for x in anc[:8]):
                continue
            stop = next((k for k, x in enumerate(anc) if x is R), 8)
            if any(x.tag in ("nav", "footer", "aside") for x in anc[:stop]):
                continue
            if G._has_content(e):
                add(e, True)
    if level:  # the main-list question chose an inner level: the card itself sits inside the group's element
        for i, el in list(cards.items()):
            if i in seedish and sig(el) == prim.sig:
                y = _resolve(el, level)
                if y is not None and G._has_content(y) and not _equiv(y, el):
                    del cards[i]
                    seedish.discard(i)
                    add(y, True)
    for par in list({id(x.getparent()): x.getparent() for x in cards.values() if x.getparent() is not None}.values()):
        for k in children(par):  # every sibling template (ad cards, banners, promo tiles, headings)
            if id(k) in cards or not G._has_content(k):
                continue
            inner, stack, seen_n = [], list(children(k)), 0
            while stack and seen_n < 600 and ckeys:  # outermost descendants with the list's template (any tag)
                d = stack.pop()
                seen_n += 1
                if ".".join(stable_classes(d)) in ckeys:
                    inner.append(d)
                else:
                    stack.extend(children(d))
            add(k)
            for d in inner:
                add(d, True)
    # nesting: a one-card wrapper with the same content yields to the seed card; an inner card with other content than
    # its wrapper stays next to it as an alternative; an element holding several pool cards stays as one card
    ids = set(cards)
    inside = {}
    for i, el in cards.items():
        for a in el.iterancestors():
            if id(a) in ids:
                inside[i] = id(a)
                break
    drop, alt = set(), {}
    holds = Counter(inside.values())
    for i, a in inside.items():
        if holds[a] == 1 and _equiv(cards[i], cards[a]):
            drop.add(a if i in seedish and a not in seedish else i)
        elif holds[a] == 1:
            alt[i] = a
    out = [(el, cards.get(alt.get(i))) for i, el in cards.items() if i not in drop]
    out.sort(key=lambda t: C.lid(t[0]))
    return out[:POOL_CAP]


def base_list(main, gs, url):
    """The ship pipeline's main list for this group (entries only, rule types): [(lid, type)]."""
    items = assemble2.main_cards(main, gs)
    items = [i for i in items if assemble2.entry_like(i)]
    items = [i for i in items if not assemble2._contains(i, items)]
    if not items:
        return []
    types = assemble2.type_cards(items, None, url)
    return [(C.lid(i), t) for i, (t, _, _) in zip(items, types)]


def _df(bags):
    c = Counter()
    for b in bags:
        c.update(set(b))
    n = max(1, len(bags))
    return {k: v / n for k, v in c.items()}


NO_CTX = {"al": set(), "all": set(), "els": None, "sum": "page data: none"}


def page_ctx(raw, url, doc, gs_sc):
    """The page's embedded-data view (the ship pipeline's data path): which cards the page's own data lists.
    al = lids of cards matched to a data record; all = the list the data path would output (matched cards, same-template
    siblings the data missed, inline ad-cue cards; entries only); els = that list's elements before the entry filter."""
    try:
        import approach_d
        b = approach_d.best_list(raw, url, doc, gs_sc)
    except Exception:  # noqa
        b = None
    if b is None:
        return NO_CTX
    _, L, al = b
    items = [e for e, _ in al]
    if not items:
        return NO_CTX
    ids = {id(e) for e in items}
    dom_sig = max({sig(e) for e in items}, key=lambda s_: sum(1 for e in items if sig(e) == s_))
    full = list(items)
    for p in {id(e.getparent()): e.getparent() for e in items if e.getparent() is not None}.values():
        for k in children(p):
            if id(k) in ids:
                continue
            cu = ads.card_cues(k)
            if (sig(k) == dom_sig and len(C.text_of(k, 200)) >= 10) or cu["text"] or cu["svg"] or cu["url"] or cu["img"]:
                full.append(k)
                ids.add(id(k))
    full.sort(key=C.lid)
    ent = [i for i in full if assemble2.entry_like(i)]
    ent = [i for i in ent if not assemble2._contains(i, ent)]
    return {"al": {C.lid(e) for e in items}, "all": {C.lid(e) for e in ent}, "els": full,
            "sum": f"page data: {str(L.get('source'))[:30]}, {len(L['records'])} records, {len(al)} matched to cards"}


def d_flag(el, ctx):
    """1.0: the page's own data lists this card (a record matched to it); 0.5: the data path would add it; else 0."""
    if not ctx["all"] and not ctx["al"]:
        return 0.0
    l = C.lid(el)
    if l in ctx["al"]:
        return 1.0
    if l in ctx["all"]:
        return 0.5
    inner = []
    for d in el.iterdescendants():
        if isinstance(d.tag, str):
            ld = C.lid(d)
            if ld in ctx["al"] or ld in ctx["all"]:
                inner.append(ld)
                if len(inner) > 1:
                    return 0.0  # a row or wrapper that holds several data cards is not a card of the list
    if len(inner) == 1:
        return 1.0 if inner[0] in ctx["al"] else 0.5
    for a in list(el.iterancestors())[:6]:
        la = C.lid(a)
        if la in ctx["al"] or la in ctx["all"]:
            if len(C.text_of(el, 2000)) >= 0.6 * max(1, len(C.text_of(a, 2000))):
                return 1.0 if la in ctx["al"] else 0.5
            return 0.0
    return 0.0


def pool_record(doc, gs, seeds, url, geq=None, level=None, ctx=None):
    """Cards of the pool with their digest lines, numeric features and (with gold) labels.
    A card's line starts with the rules' views (its template, in/out of the rule list for this block, D/d when the
    page's own data lists it, its size against the usual card), then the ad rules' findings, its box when that is not
    the list's box, its own labels, its text, and last the attribute tokens the usual card does not carry."""
    ctx = ctx or NO_CTX
    page_dom = C.reg_domain(url)
    pairs = make_pool(gs, seeds, level)
    els = [e for e, _ in pairs]
    outer = {C.lid(e): (C.lid(o), o) for e, o in pairs if o is not None}
    prim = seeds[0]
    base = base_list(prim, gs, url)
    if level:  # the rule list at the chosen inner level
        lm = C.by_lid(doc)
        nb = []
        for l, t in base:
            y = _resolve(lm[l], level) if l in lm and sig(lm[l]) == prim.sig else None
            nb.append((C.lid(y) if (y is not None and G._has_content(y) and not _equiv(y, lm[l])) else l, t))
        base = nb
    base_l = [l for l, _ in base]
    base_set = set(base_l)
    A = [card_attrs(e, url, page_dom) for e in els]
    n = len(els)
    if not n:
        return {"cards": [], "base": base, "common": "", "seeds": []}
    df = {k: _df([a[k] for a in A]) for k in ("cls", "data", "paths", "imgs", "hosts")}
    ldf = _df([a["labels"] for a in A])
    adf = _df([a["aria"] for a in A])
    sigs = Counter(a["sig"] for a in A)
    order = [s for s, _ in sigs.most_common()]
    tpl = {s: (chr(65 + i) if i < 26 else "Z") for i, s in enumerate(order)}
    lens = sorted(len(a["text"]) for a in A if a["sig"] == order[0]) or [0]
    med_len = max(1, lens[len(lens) // 2])
    med_links = sorted(a["n_links"] for a in A)[n // 2]
    med_imgs = sorted(a["n_imgs"] for a in A)[n // 2]
    price_share = sum(a["price"] for a in A) / n
    lids = [C.lid(e) for e in els]
    pos = {l: i for i, l in enumerate(lids)}
    b_idx = [pos[l] for l in base_l if l in pos]
    b0, b1 = (min(b_idx), max(b_idx)) if b_idx else (0, n - 1)
    conts = Counter(id(e.getparent()) for e in els)
    main_cont = conts.most_common(1)[0][0]
    cards, heads = [], {}
    for i, (e, a) in enumerate(zip(els, A)):
        # what this card has that the usual card has not: shared by a few cards (a unique token is a slug or a file
        # name), or an ad-like word
        plus = {k: sorted(t for t in a[k] if df[k].get(t, 0) <= 0.34 and (k == "cls" or df[k].get(t, 0) * n >= 1.5 or ADISH.search(t)))[:7]
                for k in ("cls", "data", "paths", "imgs")}
        minus = sorted(t for t, fr in df["cls"].items() if fr >= 0.75 and t not in a["cls"])[:5]
        ratio = len(a["text"]) / med_len
        dfl = d_flag(e, ctx)
        inb = lids[i] in base_set
        lab_new = [t for t in a["labels"] if ldf.get(t, 0) <= 0.34 and len(t) >= 2 and
                   (ldf.get(t, 0) * n >= 1.5 or ADISH.search(t.lower()) or ads.is_disclosure(t))][:4]
        aria_new = [t for t in a["aria"] if adf.get(t, 0) <= 0.34][:1]
        head = f"{tpl[a['sig']]}{'' if a['sig'] == order[0] else '(' + a['tag'] + ')'} {'in' if inb else 'out'}"
        if dfl >= 1.0:
            head += " D"
        elif dfl > 0:
            head += " d"
        head += f" len {ratio:.1f}x L{a['n_links']} I{a['n_imgs']}" + (" $" if a["price"] else "")
        if a["hidden"] or a["placeholder"]:
            head += " hidden" if a["hidden"] else " placeholder"
        parts = [head]
        drop_share = 0.0
        if lids[i] in outer:
            ol, oe = outer[lids[i]]
            ot = clean_text(oe, 1500)
            rest = C.ws(ot.replace(a["text"][:1500], " ", 1)) if a["text"] else ot
            drop_share = 1 - len(a["text"]) / max(1, len(ot))
            parts.insert(0, f"inner part of card {pos[ol] + 1 if ol in pos else '?'}, without {rest[:50]!r}")
        if a["cues"]:
            parts.append("ad-rules " + "; ".join(f"{k}: {str(v)[:22]}" for k, v in a["cues"].items()))
        par = e.getparent()
        if par is not None and id(par) != main_cont:
            if id(par) not in heads:
                heads[id(par)] = (par.tag + ("." + ".".join(sorted(class_tokens(par))[:2]) if class_tokens(par) else ""),
                                  G._heading_before(par, 12)[:30])
            parts.append(f"box {heads[id(par)][0]}" + (f" under {heads[id(par)][1]!r}" if heads[id(par)][1] else ""))
        if lab_new:
            parts.append("own labels: " + " · ".join(lab_new))
        parts.append(repr(_short(a["text"], 95, 30)))
        if plus["cls"]:
            parts.append("+cls " + " ".join(plus["cls"][:4]))
        if minus:
            parts.append("-cls " + " ".join(minus[:4]))
        if plus["data"]:
            parts.append("+data " + " ".join(plus["data"][:4])[:50])
        if a["rel"] - {"noopener"}:
            parts.append("rel " + " ".join(sorted(a["rel"] - {"noopener"})))
        if a["hosts"]:
            parts.append("to " + " ".join(sorted(a["hosts"])[:2]))
        if plus["paths"]:
            parts.append("path " + " ".join(plus["paths"][:4]))
        if plus["imgs"]:
            parts.append("img " + " ".join(plus["imgs"][:3])[:40])
        if aria_new:
            parts.append("aria " + aria_new[0][:30])
        line = " | ".join(parts)
        f = [1.0 if a["sig"] == order[0] else 0.0, 1.0 if inb else 0.0, math.log(max(ratio, 0.02)),
             min(3.0, a["n_links"] / max(1, med_links)), min(3.0, a["n_imgs"] / max(1, med_imgs)), float(a["price"]), price_share,
             float("text" in a["cues"]), float("svg" in a["cues"]), float("img" in a["cues"]), float("url" in a["cues"]),
             float("attr" in a["cues"]), min(7, len(plus["cls"])) / 7, min(5, len(minus)) / 5, float(a["hidden"]), float(a["placeholder"]),
             i / max(1, n - 1), max(-8, min(8, i - b0)) / 8, max(-8, min(8, b1 - i)) / 8, float(a["entry_like"]),
             math.log(1 + len(a["text"])) / 6, float(bool(a["hosts"])), float(a["n_links"] > 0), float(a["n_imgs"] > 0),
             float(id(e.getparent()) == main_cont), sigs[a["sig"]] / n, float("sponsored" in a["rel"]), min(8, len(plus["data"])) / 8,
             float(lids[i] in outer), drop_share, dfl]
        c = {"lid": lids[i], "line": line, "f": [round(x, 4) for x in f], "sig": tpl[a["sig"]], "b": int(inb), "d": dfl}
        if lids[i] in outer:
            c["alt_of"] = outer[lids[i]][0]
        if geq is not None:
            c["y"], c["g"] = geq.label(lids[i])
        cards.append(c)
    common = "templates " + " ".join(f"{tpl[s]}x{k}" for s, k in sigs.most_common(4))
    common += " | usual card: cls " + " ".join(sorted((t for t, fr in df["cls"].items() if fr >= 0.75), key=lambda t: -df["cls"][t])[:8])
    cd = sorted((t for t, fr in df["data"].items() if fr >= 0.75), key=lambda t: -df["data"][t])[:5]
    if cd:
        common += "; data " + " ".join(cd)
    cl = sorted((t for t, fr in ldf.items() if fr >= 0.75 and len(t) >= 2), key=lambda t: -ldf[t])[:4]
    if cl:
        common += "; labels " + " · ".join(cl)
    return {"cards": cards, "base": base, "common": common[:230]}


def group_digest(g, rank, n, prob, doc_len, url, cards_ids, taken_ids, ctx=None):
    f = g.feats
    flags = [x for x, c in (("nav", f.get("in_nav")), ("sidebar", f.get("in_aside")), ("related-heading", f.get("head_reco")),
                            ("ad-heading", f.get("head_ad"))) if c]
    its = [g.items[0], g.items[1], g.items[-1]] if len(g.items) > 1 else [g.items[0]]
    t = [clean_text(i, 200) for i in its]
    cont = g.container
    box = cont.tag + ("." + ".".join(sorted(class_tokens(cont))[:3]) if class_tokens(cont) else "")
    try:
        bc = ads.block_cue(cont, g.items, cards=cards_ids, others=taken_ids)
    except Exception:  # noqa
        bc = None
    dat = ""
    if ctx and ctx["all"]:
        k = sum(1 for x in g.items if d_flag(x, ctx) > 0)
        dat = f" data {round(100 * k / len(g.items))}%"
    s = (f"[scorecard #{rank}/{n} {prob:.2f} | {len(g.items)} items, price {round(100 * f.get('price_frac', 0))}% "
         f"img {round(100 * f.get('img_frac', 0))}% links {10 * f.get('links_per_item', 0):.1f} adcue {round(100 * f.get('ad_frac', 0))}%{dat}"
         f" @{round(100 * f.get('first_pos', 0))}%{' ' + ' '.join(flags) if flags else ''}] "
         f"h: {G._heading_before(cont)[:40]!r} | {box[:34]} | 1: {t[0][:70]!r} | 2: {(t[1][:36] if len(t) > 1 else '')!r}"
         f" | last: {t[-1][:36]!r}")
    if bc:
        s += f" | ad-rule: {str(bc)[:40]}"
    return s


def weak_labels(p):
    """Card labels for a weak page whose labelled cards equal one repeated-card group exactly (wy): -2 an entry (type
    unknown), 2 not an entry of the main list, -1 unknown (left out of the loss). The labels say nothing about ads.
    False when the page's data seems to cover only part of the list (same-template neighbours it does not name)."""
    cards = p["cards"]
    ent = [i for i, c in enumerate(cards) if c.get("y") != 2]
    if len(ent) < 4:
        return False
    sigs = {cards[i]["sig"] for i in ent}
    unk_same = 0
    for c in cards:
        f = c["f"]
        cue = any(f[7:12]) or f[26] > 0
        same_cont = f[24] > 0
        if c.get("y") != 2:
            c["wy"] = -2
        elif "alt_of" in c:
            c["wy"] = -1
        elif c["sig"] in sigs:
            if same_cont:  # a neighbour with the list's template that the data does not name: an ad, or a data gap
                c["wy"] = -1
                unk_same += 1
            else:          # the same template in another box: another list
                c["wy"] = -1 if cue else 2
        else:
            likely = f[19] > 0 and same_cont and abs(f[2]) <= 0.7  # looks like an entry with another template
            c["wy"] = -1 if (cue or likely) else 2
    if unk_same > max(2, 0.1 * len(ent)):
        return False
    unk = [i for i, c in enumerate(cards) if c["wy"] == -1]
    p["w_first"] = ent[0] if not any(i < ent[0] for i in unk) else None
    p["w_last"] = ent[-1] if not any(i > ent[-1] for i in unk) else None
    for c in cards:
        c.pop("g", None)
    p.pop("base", None)
    return True


def build(pid, sub, gold=None, weak=False, want_pools=("oracle", "sc1"), root=None):
    """The cached record of one page (see module doc). gold: materialised gold dict (exact) or a weak label as gold."""
    import numpy as np
    from rank import vec
    raw, meta = load(pid, sub, root)
    url = (gold or {}).get("url") or meta["url"]
    doc = C.parse_doc(raw)
    # minimal: no gold in serving, and score.py is not shipped. The lid map is still built and held, as
    # score.Doc held it in the research path: this code keys sets by id(element), and lxml keeps an element's
    # Python object (and so its id) only while something refers to it
    D = make_D(doc) if gold is not None else C.by_lid(doc)
    gs = G.candidate_groups(doc, url)
    title = doc.xpath("//title")
    h1 = doc.xpath("//h1")
    state = f"url: {url[:160]} | title: {C.ws(title[0].text_content())[:110] if title else ''} | h1: {clean_text(h1[0], 90)[:90] if h1 else ''}"
    rec = {"pid": pid, "sub": sub, "url": url, "state": state, "dsum": NO_CTX["sum"], "n_groups": len(gs), "weak": bool(weak),
           "groups": [], "pools": {}}
    if not gs:
        return rec
    sc = scorecard()
    for g in gs:
        g.score = sc(g.feats)
    scs = np.array([g.score for g in gs])
    pr = np.exp(scs - scs.max())
    pr = pr / pr.sum()
    order = [int(i) for i in np.argsort(-scs, kind="stable")]
    gs_sc = [gs[i] for i in order]  # scorecard order (the pipeline's order)
    # weak pages: their labels come from the page's data, so the data view stays out of the input (no leak)
    ctx = NO_CTX if weak else page_ctx(raw, url, doc, gs_sc)
    rec["dsum"] = ctx["sum"]
    top = sorted(order[:KG], key=lambda i: C.lid(gs[i].items[0]))  # page order
    rank = {gi: r for r, gi in enumerate(order, 1)}
    doc_len = max(1, max((C.lid(e) or 0) for e in doc.iter() if isinstance(e.tag, str)))
    geq = GoldEq(D, gold) if gold is not None else None
    all_cards = {id(i) for g in gs for i in g.items}
    main_ids = {id(i) for i in gs_sc[0].items}
    n_main = len(geq.main) if geq else 0
    best = (0.0, None, None)
    for k, gi in enumerate(top):
        g = gs[gi]
        gr = {"gi": gi, "lids": [C.lid(x) for x in g.items], "rank": rank[gi], "p": round(float(pr[gi]), 4),
              "digest": group_digest(g, rank[gi], len(gs), float(pr[gi]), doc_len, url, all_cards,
                                     main_ids if gi != order[0] else set(), ctx),
              "f": [round(float(x), 4) for x in vec(g.feats)[:26]]}
        if geq is not None:
            eq = [geq.of(l) for l in gr["lids"]]
            if not weak:
                gr["g"] = eq
            hit_main = sum(1 for e in eq if any(geq.items[i][1] for i in e))
            roles = Counter(geq.items[e[0]][3] for e in eq if e and not geq.items[e[0]][1])
            iou = hit_main / max(1, len(eq) + n_main - hit_main)
            gr["iou"], gr["frac_main"] = round(iou, 3), round(hit_main / len(eq), 3)
            if hit_main >= 2 and hit_main / len(eq) >= 0.6:
                gr["role"] = 0
            elif roles.get("sponsored", 0) / len(eq) >= 0.5:
                gr["role"] = 1
            elif roles.get("recommendations", 0) / len(eq) >= 0.5:
                gr["role"] = 2
            else:
                gr["role"] = 3
            if iou > best[0]:
                best = (iou, k, None)
        gr["variants"] = []
        if rank[gi] <= 3 and not weak:
            for key, els_v, n_diff, samples in level_variants(g):
                v = {"key": key, "lids": [C.lid(x) for x in els_v],
                     "digest": (f"same block as the option above, but each entry is its inner part {key[-60:]!r}: differs on "
                                f"{n_diff} of {min(80, len(g.items))} cards; the block's extra content, e.g.: "
                                + " / ".join(repr(x) for x in samples))}
                if geq is not None:
                    hit = sum(1 for l in v["lids"] if any(geq.items[i][1] for i in geq.of(l)))
                    v["iou"] = round(hit / max(1, len(v["lids"]) + n_main - hit), 3)
                    if v["iou"] > best[0] + 1e-9:
                        best = (v["iou"], k, key)
                    if v["iou"] >= 0.5:
                        gr["role"] = 0  # the main list, at an inner level of this block's cards
                gr["variants"].append(v)
        rec["groups"].append(gr)
    rec["q1_opts"] = [[k, None] for k in range(len(rec["groups"]))]
    for k, gr in enumerate(rec["groups"]):
        rec["q1_opts"] += [[k, v["key"]] for v in gr["variants"]]
    rec["q1_opts"].sort(key=lambda o: (o[0], o[1] is not None, o[1] or ""))
    if geq is not None:
        rec["q1"] = rec["q1_opts"].index([best[1], best[2]]) if best[0] >= 0.5 else None  # None = "none of these"
        rec["q1_iou"] = round(best[0], 3)
        rec["gold"] = {"items": [[l, int(m), t, r] for l, m, t, r in geq.items], "main": geq.main}
    if weak:
        if best[1] is not None and best[0] >= 0.999:
            p = pool_for(doc, gs, [top[best[1]]], url, geq, None, NO_CTX)
            if weak_labels(p):
                rec["pools"]["weak"] = p
        rec.pop("gold", None)
        return rec
    # the ship pipeline's own output for this page (scorecard order; the data list when the page's data is confirmed)
    entity = meta.get("entity", "generic")
    try:
        out_s = assemble2.build_items(ctx["els"], gs_sc, entity, url) if ctx.get("els") else assemble2.build(gs_sc[0], gs_sc, entity, url)
    except Exception:  # noqa
        out_s = {"lists": []}
    ls = out_s.get("lists") or []
    rec["ship_main"] = [[it["lid"], it.get("type", "organic"), geq.of(it["lid"]) if geq else None] for it in (ls[0]["items"] if ls else [])]
    rec["ship_ads"] = [[it["lid"], geq.of(it["lid"]) if geq else None] for L in ls[1:] if L.get("role") == "sponsored" for it in L["items"]]
    rec["d_used"] = bool(ctx.get("els"))
    seeds = {"sc1": [order[0]]}
    if geq is not None and "oracle" in want_pools:
        prim = top[best[1]] if best[1] is not None and best[0] >= 0.3 else None
        parts = [g["gi"] for g in rec["groups"] if g.get("role") == 0 and g["gi"] != prim]
        if prim is not None or parts:
            seeds["oracle"] = ([prim] if prim is not None else []) + parts
    for name in want_pools:
        if name in seeds:
            lv = best[2] if (name == "oracle" and best[1] is not None and best[0] >= 0.3) else None
            rec["pools"][name] = pool_for(doc, gs, seeds[name], url, geq, lv, ctx)
    return rec


def pool_for(doc, gs, seed_idx, url, geq=None, level=None, ctx=None):
    seen, sl = set(), []
    for i in seed_idx:
        if 0 <= i < len(gs) and i not in seen:
            seen.add(i)
            sl.append(gs[i])
    p = pool_record(doc, gs, sl, url, geq, level, ctx)
    p["seeds"] = [i for i in seed_idx if i in seen]
    p["level"] = level
    if geq is not None:
        p["base"] = [[l, t, geq.of(l)] for l, t in p["base"]]
        covered = {i for c in p["cards"] for i in c["g"]}
        p["missing_main"] = sum(1 for i in geq.main if i not in covered)
    return p


def pools_on_demand(args):
    """(pid, sub, root, gold or None, [(seed list, level)]) -> {key: pool} for the blocks Laya chose (stage B)."""
    pid, sub, root, gold, seed_lists = args
    raw, meta = load(pid, sub, root)
    url = (gold or {}).get("url") or meta["url"]
    doc = C.parse_doc(raw)
    gs = G.candidate_groups(doc, url)
    geq = GoldEq(make_D(doc), gold) if gold is not None else None
    sc = scorecard()
    for g in gs:
        g.score = sc(g.feats)
    ctx = page_ctx(raw, url, doc, sorted(gs, key=lambda g: -g.score))
    out = {}
    for sl, lv in seed_lists:
        out[",".join(map(str, sl)) + "|" + (lv or "")] = pool_for(doc, gs, sl, url, geq, lv, ctx)
    return pid, out


def load(pid, sub, root=None):
    """Stored page: a listing page folder (OUT then RUN), or another root (the label factory's pages)."""
    if root:
        import gzip
        import json
        with gzip.open(os.path.join(root, pid + ".html.gz"), "rt", encoding="utf-8") as f:
            raw = f.read()
        mp = os.path.join(root, pid + ".json")
        return raw, (json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {})
    return C.load_page(pid, sub)
