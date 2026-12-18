"""Which key a page belongs to when one site serves several structures (18 Dec 2026).

One host can serve several page types under URL patterns that do not separate them (sahibinden.com: a car and a flat
are both /ilan/{slug}/detay; eBay: an item and a car are both /itm/{id}), and several templates inside one page type.
A key is therefore host + page type + URL pattern + template: `host|type|pattern` for the first template (the key of
before, so old databases keep working), `host|type|pattern|t2` ... for more.

Each key keeps:
  sig        the template signature (core/signature.py): structure features counted over its pages
  self_sims  how its own pages scored against it when they arrived: the key's own range
  url        its URL words (urlkey path words, counted over its pages): words most of its URLs carry ("vasita",
             "otomobil" on sahibinden's car pages; "216", the car category, on kleinanzeigen)
  n_router_ok  pages whose type the router confirmed

A key's guard threshold is the low end of its own range (the second-lowest of its last 20 scores once it has 6, else
the lowest; minus TEMPLATE_SLACK), never under TEMPLATE_MIN and never over TEMPLATE_STRICT; TEMPLATE_STRICT until it
has 3 such scores (they count from its 6th page). A page "fits" a key when its similarity reaches that threshold and
its URL carries the key's words. Only a page that fits may be answered by the key's parser (the guard).

URL words decide a type only where they separate the site's types (_url_separates): every key of another type whose
words are known lacks a match. eBay's "itm" is on every item and every car, so there the structure decides.
Two keys of different types are compared over what tells them apart (_contest: the features both templates share
weigh signature.SHARED_WEIGHT), because cars and flats of one classifieds site share most of their template.

Resolution, cheapest first (resolve()):
  1. the host's keys with this URL pattern are scored: similarity (about 4 ms for the signature, well under 1 ms for
     all keys) and URL words.
  2. auto: one page type among the keys that fit, and no key of another type nearly as close -> that key, no router.
     A key with fewer than ROUTER_CONFIRM router-confirmed pages asks the router (a new key's first pages only).
     Otherwise the URL words decide when they separate types and the key's type is router-confirmed; else the router
     decides once: the closest key of that type at or over TEMPLATE_MIN, or a new template key.
  3. given type: the same among that type's keys. Evidence of another type (its URL words, or its key closer than
     every key of the given type) -> the router is asked, unless that key's type is confirmed ROUTER_CONFIRM times
     and the evidence is clear. When the router names another type (or none of the types) with ROUTER_MIN or more,
     the page is flagged page_type_mismatch: Laya answers it with the caller's type, it goes on no stack, and (when
     the router named a type) its structure and URL words are remembered on a key of that type, so the next such page
     is recognised without the router. A type with no model here is named in looks_like and kept on no key of its own.
  4. auto, the router names a type with no model here: NoModel (the service answers 503 with metadata.looks_like);
     "none": NotAType (422).
Which pages a key learns from is service._sure(): only pages that fit it, that the router confirmed, or (no router
answer) that the caller typed and that are close enough; error and captcha pages never.
"""
import re
import time
from urllib.parse import urlparse

from . import signature, urlkey

_WORDS = re.compile(r"[-_.+~,;]+")
MAX_WORDS = 40


def url_words(url):
    """Path words with their segment index: '1:vasita', '2:216'. Long numbers (item ids) and tokens that mix letters
    and digits are left out; short numbers (category ids) stay."""
    path = urlparse(url).path or "/"
    segs = [x for x in path.split("/") if x and "=" not in x][:8]
    out = set()
    for i, seg in enumerate(segs):
        for tok in _WORDS.split(seg.lower()):
            if not tok or len(tok) > 30:
                continue
            if tok.isdigit():
                if len(tok) <= 4:
                    out.add(f"{i}:{tok}")
                continue
            if any(c.isdigit() for c in tok):
                continue
            out.add(f"{i}:{tok}")
            if len(out) >= MAX_WORDS:
                return frozenset(out)
    return frozenset(out)


class UrlProfile:
    """URL words counted over a key's pages; its core = the words at least SHARE of them carry."""

    SHARE = 0.6

    def __init__(self, counts=None, n=0):
        self.counts = dict(counts or {})
        self.n = int(n)
        self._core = None

    def add(self, words):
        for w in words:
            self.counts[w] = self.counts.get(w, 0) + 1
        self.n += 1
        self._core = None

    def remove(self, words):
        for w in words:
            c = self.counts.get(w, 0) - 1
            if c > 0:
                self.counts[w] = c
            else:
                self.counts.pop(w, None)
        self.n = max(0, self.n - 1)
        self._core = None

    def core(self, min_n):
        if self.n < min_n:
            return None
        if self._core is None:
            need = self.SHARE * self.n
            self._core = frozenset(w for w, c in self.counts.items() if c >= need)
        return self._core

    def fits(self, words, min_n):
        """True / False (the URL lacks a core word) / None (fewer than min_n URLs seen)."""
        core = self.core(min_n)
        if core is None:
            return None
        return core <= words

    def missing(self, words, min_n):
        core = self.core(min_n)
        return sorted(core - words) if core else []

    def to_json(self):
        return {"n": self.n, "counts": self.counts}

    @classmethod
    def from_json(cls, d):
        d = d or {}
        return cls(d.get("counts"), d.get("n", 0))


def threshold(k, s):
    """The key's guard threshold (see the module doc)."""
    sims = sorted(x for x in k.self_sims if x is not None)
    if len(sims) < 3:
        return s["TEMPLATE_STRICT"]
    low = sims[1] if len(sims) >= 6 else sims[0]  # one odd page does not widen the range alone
    return round(max(s["TEMPLATE_MIN"], min(s["TEMPLATE_STRICT"], low - s["TEMPLATE_SLACK"])), 4)


class NeedType(Exception):
    """Auto mode could not decide the page type (no router, and no key of the site fits the page)."""


class NotAType(Exception):
    """The router says the page is none of the page types (its class "none")."""

    def __init__(self, router):
        super().__init__("the page-type router says this page is none of the page types")
        self.router = router


class NoModel(Exception):
    """Auto mode: the router names a page type this service has no model for (none in its manifest)."""

    def __init__(self, router, page_type):
        super().__init__(f"the page looks like {page_type}, and no model for {page_type} is installed here")
        self.router, self.page_type = router, page_type


def _named(router):
    """The page type the router's class names, with a model here or not (None for "none")."""
    from .pagetype import named_type
    return named_type((router or {}).get("class"))


class Cand:
    __slots__ = ("k", "sim", "sim_w", "thr", "fit", "good")

    def __init__(self, k, sim, sim_w, thr, fit):
        self.k, self.sim, self.sim_w, self.thr, self.fit = k, sim, sim_w, thr, fit
        if k.sig.n == 0:  # a key made before signatures (an old database, a test): it fits until it has learned one
            self.good = fit is not False
        else:
            self.good = sim is not None and sim >= thr and fit is not False


class Resolution:
    def __init__(self, url, given, pattern):
        self.url, self.given, self.pattern = url, given, pattern
        self.key = None            # an existing Key, or None with new_key set
        self.new_key = None        # {"page_type", "type_source"} for a key to make
        self.page_type = given     # the type Laya / the parser read the page as
        self.chosen_by = None
        self.type_from = "given" if given else None
        self.similarity = None
        self.sim_w = None
        self.threshold = None
        self.runner_up = None
        self.candidates = 0
        self.url_hint = None
        self.router = None
        self.mismatch = None
        self.guard_ok = True
        self.guard_reason = None
        self.ms = {"signature": None, "resolve": None}
        self.words = frozenset()

    def meta(self, key):
        return {"chosen_by": self.chosen_by, "type_from": self.type_from, "page_type_given": self.given,
                "similarity": self.similarity, "threshold": self.threshold, "runner_up": self.runner_up,
                "candidates": self.candidates, "url_hint": self.url_hint, "router": self.router,
                "guard": {"ok": self.guard_ok, "reason": self.guard_reason}, "key": key,
                "ms": {k: (round(v, 2) if v is not None else None) for k, v in self.ms.items()}}


def _score(cands, feats, words, s):
    return [Cand(k, signature.similarity(feats, k.sig), None, threshold(k, s), k.url.fits(words, s["URL_MIN"]))
            for k in cands]


def _best(cs):
    """The closest candidate (a key that has no signature yet counts as a match)."""
    return max(cs, key=lambda c: (c.sim if c.sim is not None else (2.0 if c.k.sig.n == 0 else -1.0), c.k.ks.n_requests))


def _contest(feats, a, b):
    """Two keys of different types: the page scored against each over what tells them apart (the features both
    templates share weigh SHARED_WEIGHT). -> (score a, score b); sets sim_w on both."""
    if a.k.sig.n == 0 or b.k.sig.n == 0:
        a.sim_w, b.sim_w = a.sim, b.sim
    else:
        shared = signature.shared_core([a.k.sig, b.k.sig])
        a.sim_w = signature.similarity(feats, a.k.sig, shared)
        b.sim_w = signature.similarity(feats, b.k.sig, shared)
    return a.sim_w, b.sim_w


def _rival(scored, c, s):
    """The closest key of another type than c's (at TEMPLATE_MIN or over), or None."""
    o = [x for x in scored if x.k.page_type != c.k.page_type and x.sim is not None and x.sim >= s["TEMPLATE_MIN"]]
    return _best(o) if o else None


def _runner_up(scored, best):
    rest = [c for c in scored if c is not best and c.sim is not None]
    if not rest:
        return None
    c = _best(rest)
    return {"key": c.k.key, "similarity": c.sim}


def _take(res, c, scored, chosen_by, type_from=None):
    res.key = c.k
    res.page_type = c.k.page_type
    res.chosen_by = chosen_by
    if type_from:
        res.type_from = type_from
    res.similarity, res.sim_w, res.threshold = c.sim, c.sim_w, c.thr
    res.runner_up = _runner_up(scored, c)
    good = c.good
    if not good and c.fit is False and (res.router or {}).get("type") == c.k.page_type:
        # the URL lacked the key's words, but the router confirmed the type: only the structure decides the guard
        good = c.sim is None if c.k.sig.n == 0 else (c.sim is not None and c.sim >= c.thr)
    if not good:
        res.guard_ok = False
        if c.fit is False:
            res.guard_reason = "the URL lacks this key's words: " + ", ".join(c.k.url.missing(res.words, 1))[:120]
        elif c.sim is None:
            res.guard_reason = "the key has no template signature yet"
        else:
            res.guard_reason = f"similarity {c.sim:.3f} under the key's threshold {c.thr:.3f}"



def resolve(url, given, feats, keys, s, router, sig_ms=None):
    """-> Resolution. keys: the host's Key objects (any type, any pattern). router: a callable () -> the router's
    answer (core/pagetype.classify on this page, called at most once) or None when there is no router.
    Raises NeedType / NotAType in auto mode."""
    t0 = time.perf_counter()
    pattern = "/*" if s.get("KEY_MODE", "pattern") == "host" else urlkey.pattern_of(url)
    res = Resolution(url, given, pattern)
    res.ms["signature"] = sig_ms
    words = res.words = url_words(url)
    try:
        cands = [k for k in keys if k.pattern == pattern]
        res.candidates = len(cands)
        scored = _score(cands, feats, words, s)
        asked = {}

        def ask():
            if "r" not in asked:
                asked["r"] = router() if router is not None else None
                if asked["r"] is not None:
                    res.router = {"type": asked["r"]["type"], "class": asked["r"].get("class"),
                                  "score": asked["r"]["score"], "ms": asked["r"]["ms"]}
            return asked["r"]

        if given is None:
            _auto(res, scored, s, ask, router is not None, feats)
        else:
            _given(res, scored, s, ask, router is not None, feats)
        return res
    finally:
        res.ms["resolve"] = (time.perf_counter() - t0) * 1000


def _url_separates(scored, c):
    """The URL words tell c's type apart on this host: c's words fit, and every key of another type whose words are
    known (and whose structure is close) lacks a match. Words every type carries (eBay's "itm") decide nothing."""
    if c.fit is not True:
        return False
    others = [o for o in scored if o.k.page_type != c.k.page_type and o.fit is not None
              and (o.sim is None or o.sim >= 0.5)]
    return bool(others) and all(o.fit is False for o in others)


def _url_decided(scored, best):
    """True when the URL words ruled out a key of another type that the structure alone would have taken."""
    return any(c.fit is False and c.sim is not None and c.sim >= c.thr and c.k.page_type != best.k.page_type
               for c in scored)


def _new(res, page_type, type_source, chosen_by):
    res.key = None
    res.new_key = {"page_type": page_type, "type_source": type_source}
    res.page_type = page_type
    res.chosen_by = chosen_by
    res.guard_ok = True  # a new key is LEARNING: Laya serves anyway


def _auto(res, scored, s, ask, have_router, feats):
    good = [c for c in scored if c.good]
    types = {c.k.page_type for c in good}
    if len(types) == 1:
        best = _best(good)
        rival = _rival(scored, best, s)
        clear = True
        if rival is not None and not _url_separates(scored, best):
            wb, wr = _contest(feats, best, rival)
            clear = wb is None or wr is None or wr < wb - s["TYPE_MARGIN"]
        if clear:
            by = "pattern" if len(scored) == 1 else ("url_hint" if _url_decided(scored, best) or (
                rival is not None and _url_separates(scored, best)) else "signature")
            if by == "url_hint":
                res.url_hint = {"page_type": best.k.page_type, "words": sorted(best.k.url.core(s["URL_MIN"]) or [])[:8]}
            if have_router and best.k.n_router_ok < s["ROUTER_CONFIRM"]:
                r = ask()
                if r is not None and r["type"] is not None and r["type"] != best.k.page_type and r["score"] >= s["ROUTER_MIN"]:
                    return _auto_router(res, scored, s, r)
                if r is not None and r["type"] == best.k.page_type:
                    best.k.n_router_ok += 1
                    return _take(res, best, scored, by, "router")
            return _take(res, best, scored, by, "url_hint" if by == "url_hint" else "signature")
    # nothing fits closely, keys of two types fit, or a key of another type is nearly as close: the URL words decide
    # when they separate the types on this site (a key whose type the router confirmed, structure close enough) ...
    url_keys = [c for c in scored if c.sim is not None and c.sim >= s["TEMPLATE_MIN"]
                and c.k.n_router_ok >= s["ROUTER_CONFIRM"] and _url_separates(scored, c)]
    if len({c.k.page_type for c in url_keys}) == 1:
        best = _best(url_keys)
        res.url_hint = {"page_type": best.k.page_type, "words": sorted(best.k.url.core(s["URL_MIN"]) or [])[:8]}
        return _take(res, best, scored, "url_hint", "url_hint")
    # ... else the router, once
    if not have_router:
        floor = [c for c in scored if c.sim is not None and c.sim >= s["TEMPLATE_MIN"] and c.fit is not False]
        if len({c.k.page_type for c in floor}) == 1:
            return _take(res, _best(floor), scored, "signature", "signature")
        raise NeedType("page_type is needed: no page-type router is installed and no key of this site decides the page")
    r = ask()
    if r is None or r["type"] is None:
        named = _named(res.router)
        if named is not None:  # a page type, but none of this service's: say which, never "none"
            raise NoModel(res.router, named)
        raise NotAType(res.router)
    return _auto_router(res, scored, s, r)


def _auto_router(res, scored, s, r):
    t = r["type"]
    res.type_from = "router"
    tc = [c for c in scored if c.k.page_type == t and c.sim is not None and c.sim >= s["TEMPLATE_MIN"]]
    if tc:  # the router has named the type: URL words no longer matter, the structure picks the template
        best = _best(tc)
        best.k.n_router_ok += 1
        return _take(res, best, scored, "router", "router")
    return _new(res, t, "router", "router")


def _other(r, g, s):
    """The router's answer overrules the caller: another type, or none of the types, with ROUTER_MIN or more."""
    return r is not None and r["type"] != g and r["score"] >= s["ROUTER_MIN"] and (
        r["type"] is not None or r.get("class") not in (None, ""))


def _given(res, scored, s, ask, have_router, feats):
    g = res.given
    gc = [c for c in scored if c.k.page_type == g]
    oc = [c for c in scored if c.k.page_type != g]
    g_close = [c for c in gc if (c.sim is not None and c.sim >= s["TEMPLATE_MIN"]) or c.k.sig.n == 0]
    g_good = [c for c in gc if c.good]
    gbest = _best(g_good or g_close) if (g_good or g_close) else None
    o_close = [c for c in oc if c.sim is not None and c.sim >= s["TEMPLATE_MIN"]]
    obest = _best(o_close) if o_close else None
    # evidence that the page is another type: that type's URL words (where they separate types), or its key is
    # closer than every key of the given type (scored over what tells the two apart)
    looks, by, clear = None, None, False
    if obest is not None:
        if _url_separates(scored, obest) and not (gbest is not None and gbest.fit is True):
            looks, by, clear = obest, "url_hint", True
        elif gbest is None:
            looks, by, clear = obest, "signature", obest.good
        else:
            wg, wo = _contest(feats, gbest, obest)
            if wg is not None and wo is not None and wo > wg:
                looks, by, clear = obest, "signature", obest.good and wo >= wg + s["TYPE_MARGIN"]
    if looks is not None:
        if clear and looks.k.n_router_ok >= s["ROUTER_CONFIRM"]:
            # a key whose type the router has confirmed again and again: no need to ask it once more
            return _mismatch(res, scored, s, looks.k.page_type, by, looks.sim, looks)
        r = ask() if have_router else None
        if r is not None:
            if _other(r, g, s):
                return _mismatch(res, scored, s, r["type"], "router", r["score"])
        elif clear and (looks.k.type_source == "router" or looks.k.n_router_ok > 0):
            # no router now: the evidence is a key whose type the router confirmed before
            return _mismatch(res, scored, s, looks.k.page_type, by, looks.sim, looks)
    if g_good:
        best = _best(g_good)
        if have_router and best.k.n_router_ok < s["ROUTER_CONFIRM"]:
            r = ask()
            if _other(r, g, s):
                return _mismatch(res, scored, s, r["type"], "router", r["score"])
            if r is not None and r["type"] == g:
                best.k.n_router_ok += 1
        return _take(res, best, scored, "pattern" if len(scored) == 1 else "signature")
    # no key of the given type fits closely: a new category of the site, or a new template of this type
    if have_router:
        r = ask()
        if _other(r, g, s):
            return _mismatch(res, scored, s, r["type"], "router", r["score"])
    if g_close:
        best = _best(g_close)
        if (res.router or {}).get("type") == g:
            best.k.n_router_ok += 1
        return _take(res, best, scored, "signature")
    src = "router" if (res.router or {}).get("type") == g else "given"
    return _new(res, g, src, "new")


def _mismatch(res, scored, s, looks_type, by, score, looks=None):
    """Flag the page; Laya answers it with the caller's type; it is remembered on a key of the type it looks like.
    A type the router names that has no model here is reported in looks_like, but kept on the caller's type key."""
    shown = looks_type if looks_type is not None or by != "router" else _named(res.router)
    if looks_type is None:  # none of the page types (an error page, a home page...): kept on the caller's type key
        gc = [c for c in scored if c.k.page_type == res.given]
        looks = _best(gc) if gc else None
    elif looks is None:
        tc = [c for c in scored if c.k.page_type == looks_type and c.sim is not None and c.sim >= s["TEMPLATE_MIN"]]
        looks = _best(tc) if tc else None
    res.mismatch = {"given": res.given, "looks_like": shown, "by": by, "score": round(float(score or 0), 4),
                    "key": looks.k.key if looks else None}
    res.page_type = res.given
    res.chosen_by = "router" if by == "router" else by
    res.type_from = res.chosen_by
    res.guard_ok = False
    res.guard_reason = ("page_type_mismatch: the page looks like " +
                        (shown if shown else "none of the page types") +
                        (", and no model for it is installed here" if shown and looks_type is None else ""))
    if looks is not None:
        res.key = looks.k
        res.similarity, res.sim_w, res.threshold = looks.sim, looks.sim_w, looks.thr
        res.runner_up = _runner_up(scored, looks)
        if by == "router" and looks_type is not None:
            looks.k.n_router_ok += 1
    else:
        res.key = None
        res.new_key = {"page_type": looks_type or res.given, "type_source": by if looks_type else "given"}
    return res
