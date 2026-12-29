"""A page's template signature: the set of its structure features, read from the raw HTML with a few regex passes
(no DOM parse), so it costs a few milliseconds even on a 1 MB page.

Features (text, ids and values are never read):
  c:<token>   each class token (tokens with a digit, hashed CSS-in-JS names and very long tokens are dropped: they
              change with every deploy or every item)
  t:<tag>     each element name used (div, section, table, dl, ...)
  a:<name>    each data-* attribute name
  i:<value>   each data-testid / data-test / data-qa / data-cy value (component names)
  ld:<type>   each JSON-LD @type
  og:<type>   the og:type

A template's signature (TemplateSig) counts, over the key's sample pages, how many pages had each feature. Its
"core" is the features most of its pages have; "seen" is every feature any of its pages had. A page's similarity to a
template is the harmonic mean of two shares:
  core share   how much of the template's core the page has (a page of another structure lacks its components)
  known share  how much of the page's features the template has seen (another structure brings its own components)
Both are weighted: features every template of the site shares (the header, the footer, the grid) weigh little, so
two templates that share a skeleton still separate on what differs.
"""
import re
import time

# Every pattern starts with a literal, so the regex engine jumps between hits (one pass is about 1 ms per MB);
# class values are cut with str.split, faster still. Measured on 1 MB pages: about 5 ms for all features.
_TAG = re.compile(r"<([a-zA-Z][a-zA-Z0-9]*)")
_DATA = re.compile(r"data-([a-zA-Z0-9_-]+)=")
_TESTID = re.compile(r'data-(?:testid|test-id|test|qa|cy)="([^"]{1,80})"')
_LD_TYPE = re.compile(r'"@type"\s*:\s*(?:"([^"]{1,60})"|\[\s*"([^"]{1,60})")')
_OG_TYPE = re.compile(r"""og:type["']\s*content\s*=\s*["']([^"']{1,40})["']""")
_HASHY = re.compile(r"^(?:css|sc|jsx|emotion|svelte|chakra|mui|tw)-|^_|[0-9]")

MAX_TOKEN = 40


def _class_values(html):
    vals = {part.partition('"')[0] for part in html.split('class="')[1:]}
    if "class='" in html:
        vals |= {part.partition("'")[0] for part in html.split("class='")[1:]}
    return vals


def features(html):
    """-> set of feature strings (see the module doc)."""
    if not html:
        return set()
    out = set()
    toks = set(" ".join(_class_values(html)).split())
    out.update("c:" + t for t in toks if len(t) <= MAX_TOKEN and not _HASHY.search(t))
    out.update("t:" + t.lower() for t in set(_TAG.findall(html)))
    out.update("a:" + a.lower() for a in set(_DATA.findall(html)) if not _HASHY.search(a))
    out.update("i:" + v for v in set(_TESTID.findall(html)) if not any(ch.isdigit() for ch in v))
    for a, b in set(_LD_TYPE.findall(html)):
        out.add("ld:" + (a or b))
    m = _OG_TYPE.search(html)
    if m:
        out.add("og:" + m.group(1).lower())
    return out


def of(html):
    """-> (frozenset of features, ms)."""
    t0 = time.perf_counter()
    f = frozenset(features(html))
    return f, (time.perf_counter() - t0) * 1000


class TemplateSig:
    """Feature counts over a template's sample pages (one count per page that had the feature)."""

    CORE_SHARE = 0.6   # a feature in at least this share of the pages is core (with 3 or more pages)

    def __init__(self, counts=None, n=0, updated=None):
        self.counts = dict(counts or {})
        self.n = int(n)
        self.updated = updated
        self._core = self._seen = None

    def add(self, feats):
        for f in feats:
            self.counts[f] = self.counts.get(f, 0) + 1
        self.n += 1
        self.updated = time.time()
        self._core = self._seen = None

    def remove(self, feats):
        """Take one page back out (a split moves pages to another template)."""
        for f in feats:
            c = self.counts.get(f, 0) - 1
            if c > 0:
                self.counts[f] = c
            else:
                self.counts.pop(f, None)
        self.n = max(0, self.n - 1)
        self._core = self._seen = None

    def core(self):
        if self._core is None:
            if self.n <= 2:
                need = self.n  # one or two pages: what they all have
            else:
                need = max(2, int(self.CORE_SHARE * self.n + 0.999))
            self._core = frozenset(f for f, c in self.counts.items() if c >= need)
        return self._core

    def seen(self):
        if self._seen is None:
            self._seen = frozenset(self.counts)
        return self._seen

    def to_json(self):
        return {"n": self.n, "counts": self.counts, "updated": self.updated}

    @classmethod
    def from_json(cls, d):
        d = d or {}
        return cls(d.get("counts"), d.get("n", 0), d.get("updated"))

    def summary(self):
        return {"samples": self.n, "tokens": len(self.counts), "core": len(self.core()), "updated_ts": self.updated}


def similarity(feats, sig, shared=frozenset()):
    """0-1: how well a page (its features) fits a template. `shared` = features every template of the site has (they
    weigh SHARED_WEIGHT instead of 1). None when the template has no pages yet."""
    if sig is None or sig.n == 0 or not feats:
        return None
    core, seen = sig.core(), sig.seen()

    def w(fs):
        if not shared:
            return float(len(fs))
        k = len(fs & shared)
        return (len(fs) - k) + SHARED_WEIGHT * k

    wc = w(core)
    core_share = w(feats & core) / wc if wc else 1.0
    wp = w(feats)
    known_share = w(feats & seen) / wp if wp else 1.0
    if core_share + known_share == 0:
        return 0.0
    return round(2 * core_share * known_share / (core_share + known_share), 4)


SHARED_WEIGHT = 0.1


def shared_core(sigs):
    """Features in the core of every one of these templates (at least two): the site's common skeleton."""
    cores = [s.core() for s in sigs if s is not None and s.n]
    if len(cores) < 2:
        return frozenset()
    out = set(cores[0])
    for c in cores[1:]:
        out &= c
    return frozenset(out)


def distinctive(sig, others, n=12):
    """Up to n core features of `sig` that none of `others` has seen (what makes this template different), for the
    site inspector."""
    seen_elsewhere = set()
    for o in others:
        if o is not None:
            seen_elsewhere |= o.seen()
    own = sorted((f for f in sig.core() if f not in seen_elsewhere), key=lambda f: (-sig.counts.get(f, 0), f))
    return own[:n]
