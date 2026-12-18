"""From a chosen main group (and the other candidate groups) to the contract output. Shared by approaches A and C.

- main list: the chosen group, plus groups of the same card signature next to it (a results grid split by a banner row),
  plus inline sponsored cards that sit in the same container with a different signature
- types: sponsored when the card carries an ad label (multilingual), an ad click URL or ad markup
- other lists: groups that are mostly ads -> sponsored; recommendation headings -> recommendations
- fields: fields.item_fields (local rules + template voting)
"""
import re

from common import lid, text_of
from dom import ad_evidence, sig, sim, children, lca, xpath_of
import lfields as F

STRONG_ATTR = re.compile(r"sponsor|adholder|advert|promoted|(?:^|[-_ ])is-?ad(?:$|[-_ ])|data-?ad\b|sp-sponsored|pla-unit|"
                         r"(?:^|[-_ ])ad-?(?:slot|unit|card|item|result|container|tile)(?:$|[-_ ])|b_ad\b|commercial-unit", re.I)


def item_type(item, base=""):
    ev = ad_evidence(item, base)
    if ev["label"] or ev["ad_url"] or (ev["ad_attr"] and STRONG_ATTR.search(ev["ad_attr"])):
        return "sponsored", ev
    return "organic", ev


def _near(a, b, levels=4):
    pa = [a] + list(a.iterancestors())[:levels]
    pb = set(id(x) for x in [b] + list(b.iterancestors())[:levels])
    return any(id(x) in pb for x in pa)


def main_items(main, groups):
    items = list(main.items)
    ids = {id(i) for i in items}
    msig = main.sig
    # same-signature groups near the main container: the rest of a split grid
    for g in groups:
        if g is main or g.feats.get("in_nav") or g.feats.get("head_reco"):
            continue
        if g.sig == msig and _near(g.container, main.container) and not any(id(i) in ids for i in g.items):
            nested = any(any(x is m for x in i.iterancestors()) or any(x is i for x in m.iterancestors())
                         for i in g.items[:3] for m in items[:50])
            if not nested:
                items.extend(g.items)
                ids |= {id(i) for i in g.items}
    # inline sponsored cards in the main containers with another signature
    conts = {id(i.getparent()): i.getparent() for i in items if i.getparent() is not None}
    for c in conts.values():
        for k in children(c):
            if id(k) in ids:
                continue
            t, ev = item_type(k)
            if t == "sponsored" and len(text_of(k, 300)) >= 15 and (k.xpath(".//a[@href]") or k.tag == "a"):
                if any(sim(k, i) >= 0.2 for i in items[:5]) or len(text_of(k, 400)) >= 40:
                    items.append(k)
                    ids.add(id(k))
    items.sort(key=lid)
    return items


def build(main, groups, entity, base, conf=None, extra_lists=True, vote=True):
    out = {"entity": entity, "lists": [], "pagination": {}}
    if main is None:
        return out
    items = main_items(main, groups)
    vals, paths = F.item_fields(items, entity, base, vote=vote)
    L = {"role": "main", "container": {"lid": lid(lca(items) if len(items) > 1 else items[0].getparent()),
                                        "xpath": xpath_of(lca(items) if len(items) > 1 else items[0].getparent())},
         "confidence": conf, "items": []}
    for i, (it, v) in enumerate(zip(items, vals), 1):
        t, ev = item_type(it, base)
        L["items"].append({"lid": lid(it), "position": i, "type": t, "fields": v})
    out["lists"].append(L)
    if extra_lists:
        out["lists"] += other_lists(groups, items, entity, base, skip=main)
    return out


def other_lists(groups, items, entity, base, skip=None):
    """Separate ad blocks (role sponsored) and recommendation strips next to the main list."""
    lists = []
    used = {id(i) for i in items}
    for g in groups:
        if g is skip or any(id(i) in used for i in g.items):
            continue
        if items and any(any(x is u for x in g.items[0].iterancestors()) for u in items[:1]):
            continue
        f = g.feats
        role = None
        if f.get("ad_frac", 0) >= 0.5 or f.get("head_ad"):
            role = "sponsored"
        elif f.get("head_reco") and f.get("link_frac", 0) > 0.8 and f.get("mean_len", 0) > 0.02:
            role = "recommendations"
        if not role:
            continue
        gv, _ = F.item_fields(g.items, entity, base)
        lists.append({"role": role, "container": {"lid": lid(g.container), "xpath": xpath_of(g.container)},
                      "confidence": None,
                      "items": [{"lid": lid(it), "position": j,
                                 "type": "sponsored" if role == "sponsored" else item_type(it, base)[0], "fields": v}
                                for j, (it, v) in enumerate(zip(g.items, gv), 1)]})
        used |= {id(i) for i in g.items}
    return lists
