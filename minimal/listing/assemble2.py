"""Phase 2 assembly: chosen main group -> contract output, with the phase-1 failure fixes.

- entries only: a card must carry an entry (a link, or text >= 15 chars with an image); empty slots are dropped; a
  card that contains two or more other cards (a container) is dropped; nothing nested inside a main card becomes
  its own list (card fragments)
- types from the DOM only (ads.card_cues), normalised per list: a cue that fires on 80%+ of a list's cards is part of
  the template (Cdiscount puts "sponsor" markup on every card) and is ignored unless the block itself is labelled
- a separate block whose heading or label is a disclosure (ads.block_cue) is a sponsored list, every card sponsored
- an optional card-validity model (validity.py) drops cards it scores under the threshold
"""
from common import lid, text_of
from candidates import PRICE_RE
from dom import sim, children, lca, xpath_of
import ads
import assemble as A1
import lfields as F

TEMPLATE_RATE = 0.8
PAGE_RATES = {}  # cue rates over the cards of the page's other candidate lists (set per page in build_items)
TYPEMODEL = None  # set by p2.make: a typemodel.load() function; then the model decides card types (not block labels)
VALID_MIN = 0.2  # dev split: at 0.2 the model drops 3 of 1,161 valid cards and 9 of 14 invalid ones (0.5: 15 and 9)


def entry_like(el):
    """An entry carries a link (its own, inside, or the anchor around it) and something to read or see: text, an
    image, or a labelled link. Empty ad slots, spacers and skeletons have none of these."""
    links = el.xpath(".//a[@href]") + ([el] if el.tag == "a" and el.get("href") else []) +         [a for a in list(el.iterancestors())[:3] if a.tag == "a" and a.get("href")]
    t = len(text_of(el, 300))
    seen = t >= 3 or bool(el.xpath(".//img[@src or @data-src or @srcset or @alt]")) or         any((a.get("aria-label") or a.get("title")) for a in links)
    # link-less tiles (Kaufland's sponsored tiles open by script) still count when they show text and a picture or price
    return bool(links and seen) or (t >= 15 and bool(el.xpath(".//img") or PRICE_RE.search(text_of(el, 300))))


def _contains(a, others):
    return sum(1 for o in others if o is not a and any(x is a for x in o.iterancestors())) >= 2


def type_cards(cards, block=None, base="", main=True):
    """[(type, conf, cues)] for the cards of one list. In the main list a cue on 80%+ of the cards is template noise;
    in a separate block the same rate means the block is ads (every Bing ad carries an ad-click URL), except for
    markup, which stays template noise everywhere."""
    cues = [ads.card_cues(c, base) for c in cards]
    n = len(cards)
    rate = {k: sum(1 for c in cues if c[k]) / n for k in ("text", "svg", "img", "url", "attr")} if n else {}
    # a visible cue on every card can simply mean the whole list is ads; only markup on most cards is template noise
    # (Cdiscount's "sponsor" markup on every card), and so is a visible cue that most cards of the page's other lists
    # carry too (page_rates, filled by build_items)
    if ads.V3:
        noisy = {k for k in rate if n >= 5 and rate[k] >= TEMPLATE_RATE and (k == "attr" or PAGE_RATES.get(k, 0) >= 0.5)}
    else:  # the 09:20 rule: in the main list every cue on 80%+ of the cards is template
        noisy = {k for k in rate if n >= 5 and rate[k] >= TEMPLATE_RATE and (main or k == "attr")}
    if TYPEMODEL is not None and not block and cards:
        import typemodel
        probs = TYPEMODEL(typemodel.list_features(cards, base))
        return [("sponsored" if p >= 0.5 else "organic", round(float(p if p >= 0.5 else 1 - p), 3),
                 {k: v for k, v in c.items() if v}) for p, c in zip(probs, cues)]
    out = []
    for c in cues:
        if block:
            out.append(("sponsored", 0.95, {"block": block}))
            continue
        live = {k: v for k, v in c.items() if v and k not in noisy}
        if live.get("text") or live.get("svg"):
            out.append(("sponsored", 0.95, live))
        elif live.get("url"):
            out.append(("sponsored", 0.9, live))
        elif live.get("img"):
            out.append(("sponsored", 0.8, live))
        elif live.get("attr"):  # paid-only markup (ads.ATTR_STRONG), not on most of the list's cards
            out.append(("sponsored", 0.75, live))
        else:

            out.append(("organic", 0.9, {}))
    return out


def main_cards(main, groups):
    """The chosen group, plus same-signature groups next to it (a split grid), plus inline ad cards with another
    signature in the same container (ads.card_cues), entries only, no containers."""
    items = list(main.items)
    ids = {id(i) for i in items}
    for g in groups:
        if g is main or g.feats.get("in_nav") or g.feats.get("head_reco"):
            continue
        if g.sig == main.sig and A1._near(g.container, main.container) and not any(id(i) in ids for i in g.items):
            nested = any(any(x is m for x in i.iterancestors()) or any(x is i for x in m.iterancestors())
                         for i in g.items[:3] for m in items[:50])
            if not nested:
                items.extend(g.items)
                ids |= {id(i) for i in g.items}
    conts = {id(i.getparent()): i.getparent() for i in items if i.getparent() is not None}
    for c in conts.values():
        for k in children(c):
            if id(k) in ids or not entry_like(k) or len(text_of(k, 300)) < 15:
                continue
            cu = ads.card_cues(k)
            if cu["text"] or cu["svg"] or cu["url"] or cu["img"]:
                if any(sim(k, i) >= 0.2 for i in items[:5]) or len(text_of(k, 400)) >= 40:
                    items.append(k)
                    ids.add(id(k))
    items.sort(key=lid)
    items = [i for i in items if entry_like(i)]
    return [i for i in items if not _contains(i, items)]


def other_lists(groups, main_items, entity, base, skip=None, validity=None):
    lists = []
    taken = list(main_items)
    all_cards = {id(i) for g in groups for i in g.items}  # a label inside any card belongs to that card
    for g in groups:
        if g is skip:
            continue
        its = [i for i in g.items if entry_like(i)]
        if len(its) < 2:
            continue
        # the same cards, fragments (inside a taken card) and containers (around taken cards) are not lists of their own
        taken_ids = {id(t) for t in taken}
        if any(id(i) in taken_ids for i in its) or any(any(x is t for x in its[0].iterancestors()) for t in taken) or \
                any(any(x is i for x in t.iterancestors()) for t in taken[:200] for i in its[:5]):
            continue
        f = g.feats
        # an ad label counts only for the block that owns it (ads._owns): not one shared with the main list
        block = ads.block_cue(g.container, its, cards=all_cards, others=taken_ids)
        types = type_cards(its, block, base, main=False)
        n_ad = sum(1 for t, _, _ in types if t == "sponsored")
        if block or n_ad >= 0.5 * len(its):
            role = "sponsored"
        elif f.get("head_reco") and f.get("link_frac", 0) > 0.8 and f.get("mean_len", 0) > 0.02:
            role = "recommendations"
        else:
            continue
        if validity is not None:
            keep = [k for k, i in enumerate(its) if validity(i, its) >= VALID_MIN]
            its, types = [its[k] for k in keep], [types[k] for k in keep]
            if len(its) < 2:
                continue
        vals, _ = F.item_fields(its, entity, base)
        lists.append({"role": role, "container": {"lid": lid(g.container), "xpath": xpath_of(g.container)}, "confidence": None,
                      "block_cue": block,
                      "items": [{"lid": lid(it), "position": j, "type": "sponsored" if role == "sponsored" else t,
                                 "type_conf": c, "type_evidence": {k: str(v)[:60] for k, v in ev.items()}, "fields": v}
                                for j, (it, (t, c, ev), v) in enumerate(zip(its, types, vals), 1)]})
        taken.extend(its)
    return lists


def build(main, groups, entity, base, validity=None):
    if main is None:
        return {"entity": entity, "lists": [], "pagination": {}}
    return build_items(main_cards(main, groups), groups, entity, base, validity=validity, skip=main)


def build_items(items, groups, entity, base, validity=None, skip=None):
    """Main cards (already chosen, by a group or by the page's data) -> contract output with the phase-2 rules."""
    global PAGE_RATES
    out = {"entity": entity, "lists": [], "pagination": {}}
    ids = {id(i) for i in items}
    others = [i for g in groups[:15] for i in g.items[:20] if id(i) not in ids][:200]
    if others:
        oc = [ads.card_cues(c, base) for c in others]
        PAGE_RATES = {k: sum(1 for c in oc if c[k]) / len(oc) for k in ("text", "svg", "img", "url")}
    else:
        PAGE_RATES = {}
    items = [i for i in items if entry_like(i)]
    items = [i for i in items if not _contains(i, items)]
    # a "card" that holds a whole list of its own (3+ cards of another candidate group, e.g. an ad carousel widget
    # sitting in the results grid) is a block, not an entry: it leaves the main list and its inner list stays a list
    item_ids = {id(i) for i in items}
    inner = {}
    for g in groups[:40]:
        if any(id(x) in item_ids for x in g.items):
            continue
        # only lists of entries count (swatches, thumbnails and badges inside a product card do not)
        if sum(1 for x in g.items if entry_like(x) and len(text_of(x, 200)) >= 15) < 3:
            continue
        for x in g.items:
            if not (entry_like(x) and len(text_of(x, 200)) >= 15):
                continue
            for a in x.iterancestors():
                if id(a) in item_ids:
                    n, t = inner.get(id(a), (0, 0))
                    inner[id(a)] = (n + 1, t + len(text_of(x, 2000)))
                    break

    def is_block(i):  # 3+ inner entries that make up most of the card's text (a variant picker inside a card does not)
        n, t = inner.get(id(i), (0, 0))
        return n >= 3 and t >= 0.6 * max(1, len(text_of(i, 20000)))
    if ads.V3:
        items = [i for i in items if not is_block(i)]
    if validity is not None and len(items) >= 3:
        items = [i for i in items if validity(i, items) >= VALID_MIN] or items
    if not items:
        return out
    vals, _ = F.item_fields(items, entity, base)
    types = type_cards(items, None, base)  # the main flow is never typed by a block label
    c = lca(items) if len(items) > 1 else items[0].getparent()
    out["lists"].append({"role": "main", "container": {"lid": lid(c), "xpath": xpath_of(c)}, "confidence": None,
                         "items": [{"lid": lid(it), "position": i, "type": t, "type_conf": cf,
                                    "type_evidence": {k: str(v)[:60] for k, v in ev.items()}, "fields": v}
                                   for i, (it, (t, cf, ev), v) in enumerate(zip(items, types, vals), 1)]})
    out["lists"] += other_lists(groups, items, entity, base, skip=skip, validity=validity)
    return out
