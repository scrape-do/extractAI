"""Candidate repeated groups (MDR / DEPTA-style): the shared candidate generator of approaches A and C and of the gold tool.

candidate_groups(doc, url) -> [Group]; a Group is a container plus its item elements in page order, with features.
  G1 sibling groups: children of one parent clustered by tag + class-token similarity (>= 3 members, or 2 with ad cues).
  G2 flattened groups: a sibling group whose members are rows of >= 2 similar cards becomes one group of those cards.
  Wrappers: a member whose only content child carries the content is kept (the outer element is the item).
"""
import re
from collections import Counter

from common import text_of, ws, lid, canon_url
from dom import children, sim, sig, class_tokens, ad_evidence, depth, img_src
from candidates import PRICE_RE

ROLE_WORDS = {
    "result": 2, "results": 2, "product": 2, "products": 2, "item": 1, "items": 1, "card": 1, "listing": 2, "listings": 2,
    "search": 1, "grid": 1, "list": 1, "tile": 1, "job": 2, "jobs": 2, "article": 1, "post": 1, "story": 1, "srp": 2,
    "serp": 2, "organic": 2, "offer": 1, "property": 2, "teaser": 1, "entry": 1, "feed": 1, "hit": 1, "hits": 1, "plp": 2,
}
NEG_WORDS = {"nav": -2, "menu": -2, "footer": -3, "header": -2, "breadcrumb": -3, "filter": -2, "facet": -2, "pagination": -2,
             "pager": -2, "sidebar": -1, "aside": -1, "social": -2, "share": -2, "cookie": -3, "lang": -1, "language": -1,
             "dropdown": -1, "tabs": -1, "tab": -1, "chip": -1, "swatch": -2, "color": -1, "colour": -1, "size": -1,
             "thumbnail": -1, "thumb": -1, "dot": -1, "indicator": -1, "option": -1, "select": -1, "suggest": -1,
             "autocomplete": -2, "mega": -2, "flyout": -2, "drawer": -1, "modal": -1, "popup": -1, "newsletter": -2,
             "related": -1, "recommend": -1, "recommended": -1, "similar": -1, "recent": -1, "recently": -1, "viewed": -1,
             "carousel": -1, "slider": -1, "swiper": -1, "sponsored": 0, "ad": 0, "ads": 0}
SKIP_PARENT = {"select", "ul.pagination", "table.calendar"}
STRUCT_SKIP = {"option", "br", "hr", "source", "track", "wbr", "param", "area", "map", "input", "button", "label"}


class Group:
    __slots__ = ("container", "items", "kind", "feats", "score", "sig")

    def __init__(self, container, items, kind):
        self.container, self.items, self.kind = container, items, kind
        self.feats, self.score = {}, 0.0
        c = Counter(sig(i) for i in items)
        self.sig = c.most_common(1)[0][0] if c else ""

    def lids(self):
        return [lid(i) for i in self.items]

    def summary(self, n=2, chars=70):
        t = [text_of(i, chars * 2)[:chars] for i in self.items]
        return {"container": lid(self.container), "n": len(self.items), "kind": self.kind, "sig": self.sig,
                "first": t[:n], "last": t[-1] if t else "", "score": round(self.score, 3)}


def _has_content(el):
    if el.tag in STRUCT_SKIP:
        return False
    t = text_of(el, 400)
    if len(t) >= 3:
        return True
    return bool(el.xpath(".//img|.//a[@href]")) or el.tag in ("img", "a")


def _cluster(kids, thr=0.5):
    clusters = []
    for k in kids:
        for cl in clusters:
            if sim(cl[0], k) >= thr or (len(cl) > 1 and sim(cl[1], k) >= thr):
                cl.append(k)
                break
        else:
            clusters.append([k])
    return clusters


def _groups_g1(body):
    out = []
    for parent in body.iter():
        if not isinstance(parent.tag, str) or parent.tag in ("select", "head", "script", "style", "svg", "noscript", "template"):
            continue
        kids = [k for k in children(parent) if _has_content(k)]
        if len(kids) < 2:
            continue
        for cl in _cluster(kids):
            if len(cl) >= 3:
                out.append(Group(parent, cl, "g1"))
            elif len(cl) == 2:
                ev = [ad_evidence(c) for c in cl]
                if any(e["label"] or e["ad_url"] for e in ev):
                    out.append(Group(parent, cl, "g1"))
    return out


def _flatten(groups):
    """Rows of cards -> one group of cards (grid rows, multi-column layouts)."""
    out = []
    for g in groups:
        if len(g.items) < 2:
            continue
        inner = []
        ok = True
        ref = None
        for row in g.items:
            kids = [k for k in children(row) if _has_content(k)]
            cl = max(_cluster(kids), key=len) if kids else []
            if len(cl) < 2 and row is not g.items[-1]:
                ok = False
                break
            if ref is None and cl:
                ref = cl[0]
            elif cl and sim(ref, cl[0]) < 0.5:
                ok = False
                break
            inner.extend(cl)
        if ok and len(inner) >= 4:
            out.append(Group(g.container, inner, "g2"))
    return out


def _price_frac(texts):
    return sum(1 for t in texts if PRICE_RE.search(t)) / max(1, len(texts))


def _path_set(el, maxn=60):
    s = set()
    for d in el.iter():
        if not isinstance(d.tag, str):
            continue
        p = []
        e = d
        while e is not None and e is not el and len(p) < 6:
            p.append(e.tag)
            e = e.getparent()
        s.add("/".join(reversed(p)))
        if len(s) >= maxn:
            break
    return s


def _struct_sim(items):
    if len(items) < 2:
        return 0.0
    sample = items[: min(6, len(items))]
    sets = [_path_set(i) for i in sample]
    sims = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            u = sets[i] | sets[j]
            sims.append(len(sets[i] & sets[j]) / len(u) if u else 0)
    return sum(sims) / len(sims)


def _heading_before(el, maxsteps=40):
    """Nearest heading-like text before the container (in document order, a few steps back)."""
    steps = 0
    e = el
    while e is not None and steps < maxsteps:
        prev = e.getprevious()
        while prev is not None and steps < maxsteps:
            steps += 1
            if isinstance(prev.tag, str):
                hs = [prev] if prev.tag in ("h1", "h2", "h3", "h4", "h5") else prev.xpath(".//h1|.//h2|.//h3|.//h4|.//h5")
                if hs:
                    return ws(text_of(hs[-1], 120))[:100]
            prev = prev.getprevious()
        e = e.getparent()
        steps += 1
    return ""


def _words(el):
    toks = set()
    e = el
    for _ in range(4):
        if e is None:
            break
        toks |= class_tokens(e)
        for a in ("id", "role", "aria-label", "data-testid", "data-component-type"):
            v = e.get(a)
            if v:
                toks |= {t for t in re.split(r"[^a-z]+", v.lower()) if len(t) > 1}
        if e.tag in ("nav", "header", "footer", "aside", "main", "article", "ul", "ol", "table"):
            toks.add(e.tag)
        e = e.getparent()
    return toks


def features(g, doc_len, url):
    items = g.items
    texts = [text_of(i, 600) for i in items]
    lens = [len(t) for t in texts]
    n = len(items)
    mean = sum(lens) / n
    var = sum((l - mean) ** 2 for l in lens) / n
    links = [i.xpath(".//a[@href]") + ([i] if i.tag == "a" and i.get("href") else []) for i in items]
    hrefs = [canon_url(l[0].get("href"), url) if l else None for l in links]
    imgs = [bool(i.xpath(".//img")) or i.tag == "img" for i in items]
    heads = [bool(i.xpath(".//h1|.//h2|.//h3|.//h4|.//h5|.//h6")) for i in items]
    ev = [ad_evidence(i) for i in items]
    words = _words(g.container) | set().union(*[class_tokens(i) for i in items[:3]])
    anc = set()
    for a in g.container.iterancestors():
        if a.tag in ("nav", "header", "footer", "aside"):
            anc.add(a.tag)
        anc |= {t for t in class_tokens(a) if t in ("nav", "menu", "footer", "header", "sidebar", "breadcrumb", "filter", "facet")}
    heading = _heading_before(g.container)
    first_pos = lid(items[0]) / max(1, doc_len)
    f = {
        "n": n, "log_n": __import__("math").log(n + 1), "mean_len": min(mean, 600) / 600, "cv_len": (var ** 0.5) / (mean + 1),
        "link_frac": sum(1 for l in links if l) / n, "links_per_item": min(10, sum(len(l) for l in links) / n) / 10,
        "distinct_href": len({h for h in hrefs if h}) / n, "img_frac": sum(imgs) / n, "head_frac": sum(heads) / n,
        "price_frac": _price_frac(texts), "ad_frac": sum(1 for e in ev if e["label"] or e["ad_url"]) / n,
        "struct_sim": _struct_sim(items), "depth": min(depth(g.container), 40) / 40, "first_pos": first_pos,
        "g2": 1.0 if g.kind == "g2" else 0.0, "total_text": min(sum(lens), 20000) / 20000,
        "role_words": sum(ROLE_WORDS.get(w, 0) for w in words) / 4, "neg_words": sum(NEG_WORDS.get(w, 0) for w in words) / 4,
        "in_nav": 1.0 if anc & {"nav", "header", "footer", "menu", "breadcrumb"} else 0.0,
        "in_aside": 1.0 if anc & {"aside", "sidebar", "filter", "facet"} else 0.0,
        "head_reco": 1.0 if re.search(r"recommend|similar|also|related|you may|viewed|popular|trending|ähnlich|empfehl|benzer|"
                                      r"önerilen|similaire|recomend|simil|consigliat|polecane|おすすめ|추천|推荐", heading, re.I) else 0.0,
        "head_ad": 1.0 if re.search(r"sponsor|anzeige|reklam|patrocin|\bads?\b|gesponsert|annonce", heading, re.I) else 0.0,
        "short_items": sum(1 for l in lens if l < 25) / n,
    }
    g.feats = f
    return f


def heuristic_score(f):
    """Hand-set ranker used before any training (A-heuristic). Bigger = more likely the main list."""
    s = 1.0 * f["log_n"] + 2.5 * f["mean_len"] - 0.6 * f["cv_len"] + 1.0 * f["link_frac"] + 0.8 * f["distinct_href"]
    s += 0.8 * f["img_frac"] + 0.6 * f["head_frac"] + 1.6 * f["price_frac"] + 1.2 * f["struct_sim"] + 1.5 * f["total_text"]
    s += 0.5 * f["role_words"] + 0.6 * f["neg_words"] - 2.5 * f["in_nav"] - 1.2 * f["in_aside"] - 1.0 * f["head_reco"]
    s -= 1.5 * f["short_items"]
    s -= 1.5 if f["links_per_item"] > 0.6 else 0.0
    return s


def candidate_groups(doc, url, limit=60):
    body = doc.find("body")
    if body is None:
        return []
    g1 = _groups_g1(body)
    groups = g1 + _flatten(g1)
    doc_len = max(1, max((lid(e) or 0) for e in doc.iter() if isinstance(e.tag, str)))
    # drop near-duplicates: same item set modulo one-child wrappers (keep the outer)
    seen = {}
    for g in groups:
        key = tuple(sorted(lid(i) for i in g.items))
        if key in seen:
            continue
        seen[key] = g
    groups = list(seen.values())
    # a group whose items are each the only content child of another group's items is a wrapper copy: drop it
    outer_lids = {}
    for g in groups:
        for i in g.items:
            outer_lids[lid(i)] = g
    keep = []
    for g in groups:
        parents = [i.getparent() for i in g.items]
        if all(p is not None and lid(p) in outer_lids and len(children(p)) == 1 for p in parents):
            continue
        keep.append(g)
    for g in keep:
        features(g, doc_len, url)
        g.score = heuristic_score(g.feats)
    keep.sort(key=lambda g: -g.score)
    return keep[:limit]
