"""Phase 2 pipeline (no credits): A-learn is the core, D only fills fields, types come from the DOM.

  ranker (train split) -> main group -> assemble2 (entries only, new ad cues, block labels) -> optional validity model
  -> fields from the card (lfields), missing ones filled from the page's embedded records aligned to the same cards
Variants for the before/after table: P2-rules (no validity model), P2 (with it), P2-noD (no data fill).
"""
import os

import common as C
import groups as G
import assemble2
import rank

RANKER = os.path.join(C.OUT, "models", "ranker_train.json")
FILL = ("title", "url", "price", "currency", "image", "rating", "review_count")


def _same(a, b):
    if a is b:
        return True
    if any(x is b for x in a.iterancestors()) or any(x is a for x in b.iterancestors()):
        return C.norm_text(C.text_of(a)) == C.norm_text(C.text_of(b))
    return False


def fill_from_data(raw, url, doc, out, gs):
    import approach_d
    if not out["lists"]:
        return 0
    b = approach_d.best_list(raw, url, doc, gs)
    if b is None:
        return 0
    _, L, al = b
    lm = C.by_lid(doc)
    n = 0
    for it in out["lists"][0]["items"]:
        el = lm.get(it["lid"])
        if el is None:
            continue
        rec = next((r for e, r in al if _same(e, el)), None)
        if rec is None:
            continue
        for f in FILL:
            if f not in it["fields"] and rec.get(f) not in (None, ""):
                it["fields"][f] = str(rec[f])
                n += 1
    return n


def d_cards(raw, url, doc, gs):
    """The page's embedded list, confirmed by the DOM (approach_d.best_list), as main cards: the aligned cards plus
    same-signature cards in the same containers the data missed, plus inline cards with phase-2 ad cues. None when the
    page has no confirmed embedded list."""
    import approach_d
    import ads
    from dom import sig, children
    b = approach_d.best_list(raw, url, doc, gs)
    if b is None:
        return None
    _, L, al = b
    items = [e for e, _ in al]
    ids = {id(e) for e in items}
    dom_sig = max({sig(e) for e in items}, key=lambda s_: sum(1 for e in items if sig(e) == s_))
    for p in {id(e.getparent()): e.getparent() for e in list(items) if e.getparent() is not None}.values():
        for k in children(p):
            if id(k) in ids:
                continue
            cu = ads.card_cues(k)
            if (sig(k) == dom_sig and len(C.text_of(k, 200)) >= 10) or cu["text"] or cu["svg"] or cu["url"] or cu["img"]:
                items.append(k)
                ids.add(id(k))
    items.sort(key=C.lid)
    return items


def make(validity=True, data_fill=True, ranker=RANKER, d_lists=False, validity_path=None, type_model=False):
    rk = rank.load(ranker)
    vm = None
    if validity:
        import validity as V
        vm = V.load(validity_path)
    if type_model:
        import typemodel
        assemble2.TYPEMODEL = typemodel.load()
    else:
        assemble2.TYPEMODEL = None

    def run(raw, url, entity, doc):
        gs = G.candidate_groups(doc, url)
        if not gs:
            return {"entity": entity, "lists": [], "pagination": {}}
        for g in gs:
            g.score = rk(g.feats)
        gs.sort(key=lambda g: -g.score)
        cards = d_cards(raw, url, doc, gs) if d_lists else None
        if cards:  # D picks the list; types and entries follow the phase-2 rules, never the data's flags
            out = assemble2.build_items(cards, gs, entity, url, validity=vm)
            out["d_used"] = True
        else:
            out = assemble2.build(gs[0], gs, entity, url, validity=vm)
        if data_fill:
            out["d_filled"] = fill_from_data(raw, url, doc, out, gs)
        return out
    return run
