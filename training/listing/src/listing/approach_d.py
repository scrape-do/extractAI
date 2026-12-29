"""Approach D: embedded data first. When the page carries its list as data (JSON-LD, microdata, inline JSON), map the
records to DOM cards (anchors by URL / id / title), let the DOM confirm order, add cards the data missed (same card
signature in the same container: often the ads), type each card from the DOM, and take fields from the record where
the DOM has none. Otherwise fall back (default: approach A).

run(...) also reports `d_used` (embedded list used) and `d_source` in the output, for the availability number.
"""
from common import lid, text_of
from dom import sig, children, lca, xpath_of
import embedded as E
import lfields as F
import assemble

MIN_ALIGN = 3


def best_list(raw, url, doc, dom_groups=None):
    """The embedded list whose aligned cards the DOM confirms: a results-like group (A's features and score), not a
    menu or footer, and at least 75% as strong as the best repeated group of the page (or overlapping a top-3 group)."""
    import groups as G
    dom_groups = dom_groups if dom_groups is not None else G.candidate_groups(doc, url)
    top = dom_groups[0].score if dom_groups else 0.0
    top_ids = {id(i) for g in dom_groups[:3] for i in g.items}
    doc_len = max(1, max((lid(e) or 0) for e in doc.iter() if isinstance(e.tag, str)))
    best, index = None, None
    for L in E.extract_lists(raw, url, doc):
        index = index or E.Index(doc, url)
        al, st = E.align(doc, L["records"], url, index=index)
        if len(al) < MIN_ALIGN:
            continue
        els = [e for e, _ in al]
        cont = lca(els) if len(els) > 1 else els[0].getparent()
        g = G.Group(cont, els, "d")
        f = G.features(g, doc_len, url)
        g.score = G.heuristic_score(f)
        if f["in_nav"] or f["links_per_item"] > 0.6 or f["mean_len"] * 600 < 20:
            continue
        overlap = sum(1 for e in els if id(e) in top_ids or any(id(x) in top_ids for x in e.iterancestors()) or
                      any(id(x) in top_ids for x in e.iterdescendants())) / len(els)
        if g.score < 0.75 * top and overlap < 0.5:
            continue
        cover = len(al) / max(1, len(L["records"]))
        key = g.score + 2.0 * overlap + 0.5 * cover
        if best is None or key > best[0]:
            best = (key, L, al)
    return best


def complete(al):
    """Cards of the dominant signature in the matched cards' containers that no record matched (ads, data gaps)."""
    els = [e for e, _ in al]
    ids = {id(e) for e in els}
    dom_sig = max({sig(e) for e in els}, key=lambda s: sum(1 for e in els if sig(e) == s))
    parents = {id(e.getparent()): e.getparent() for e in els if e.getparent() is not None}
    extra = []
    for p in parents.values():
        for k in children(p):
            if id(k) in ids:
                continue
            if sig(k) == dom_sig and len(text_of(k, 200)) >= 10:
                extra.append(k)
            elif assemble.item_type(k)[0] == "sponsored" and len(text_of(k, 300)) >= 15 and k.xpath(".//a[@href]"):
                extra.append(k)
    return extra


def run(raw, url, entity, doc, fallback=None):
    import groups as G
    gs = G.candidate_groups(doc, url)
    b = best_list(raw, url, doc, gs)
    if b is None:
        out = fallback(raw, url, entity, doc) if fallback else {"entity": entity, "lists": [], "pagination": {}}
        out["d_used"] = False
        return out
    _, L, al = b
    rec_of = {id(e): r for e, r in al}
    items = [e for e, _ in al] + complete(al)
    items.sort(key=lid)
    vals, _ = F.item_fields(items, entity, url)
    out_items = []
    for i, (it, v) in enumerate(zip(items, vals), 1):
        r = rec_of.get(id(it))
        t, _ = assemble.item_type(it, url)
        if r is not None:
            if r.get("sponsored") is True:
                t = "sponsored"
            for f in ("title", "url", "price", "image", "rating", "review_count", "currency"):
                if r.get(f) not in (None, "") and f not in v:
                    v[f] = str(r[f])
        out_items.append({"lid": lid(it), "position": i, "type": t, "fields": v,
                          "source": "data" if r is not None else "dom"})
    c = lca(items) if len(items) > 1 else items[0].getparent()
    out = {"entity": entity, "pagination": {}, "d_used": True, "d_source": L["source"],
           "lists": [{"role": "main", "container": {"lid": lid(c), "xpath": xpath_of(c)}, "confidence": None, "items": out_items}]}
    out["lists"] += assemble.other_lists(gs, items, entity, url)
    return out
