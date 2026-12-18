"""Laya listing: a decoded page (main entries with types, sponsored blocks) -> the contract output with fields.
_write hands its result to _dump; here _dump keeps it in memory for lserve.py (the research code writes a file).
Copied by tools/listing_sync.py from scrape-ai/listing/ll_final.py: only the definitions the serving path needs, each
character for character and in source order (3 kept; left out: HERE, FP, _W, pages_of, _dump, _ship, _picked, write_preds, scnum_picks, controls, _sha16, prereg, run).
"""
import threading
import time

import common as C

_OUT = threading.local()


def _dump(variant, setname, pid, out):
    _OUT.value = out


def _entity(meta):
    return meta.get("entity", "generic")


def _write(args):
    """A decoded page (main lids + types, sponsored blocks) -> contract output with fields."""
    setname, pid, variant, main, blocks, extra = args
    import groups as G
    import lfields as F
    import p2
    import ll_feat
    from dom import lca, xpath_of
    raw, meta = C.load_page(pid, setname + "_pages")
    url, entity = meta["url"], _entity(meta)
    t0 = time.perf_counter()
    doc = C.parse_doc(raw)
    lm = C.by_lid(doc)
    out = {"entity": entity, "lists": [], "pagination": {}}
    try:
        sel = [(lm[l], t) for l, t in main if l in lm]
        if sel:
            items = [e for e, _ in sel]
            vals, _ = F.item_fields(items, entity, url)
            c = lca(items) if len(items) > 1 else items[0].getparent()
            out["lists"].append({"role": "main", "container": {"lid": C.lid(c), "xpath": xpath_of(c)}, "confidence": extra.get("confidence"),
                                 "items": [{"lid": C.lid(e), "position": i, "type": t, "fields": v}
                                           for i, ((e, t), v) in enumerate(zip(sel, vals), 1)]})
            for lids in blocks:
                its = [lm[l] for l in lids if l in lm]
                if not its:
                    continue
                v2, _ = F.item_fields(its, entity, url)
                c2 = lca(its) if len(its) > 1 else its[0].getparent()
                out["lists"].append({"role": "sponsored", "container": {"lid": C.lid(c2), "xpath": xpath_of(c2)}, "confidence": None,
                                     "items": [{"lid": C.lid(e), "position": i, "type": "sponsored", "fields": v}
                                               for i, (e, v) in enumerate(zip(its, v2), 1)]})
            gs = G.candidate_groups(doc, url)
            sc = ll_feat.scorecard()
            for g in gs:
                g.score = sc(g.feats)
            gs.sort(key=lambda g: -g.score)
            out["d_filled"] = p2.fill_from_data(raw, url, doc, out, gs)
            import os as _os   # local: minimal/listing's trimmed copy of this file does not import os at the top
            if _os.environ.get("LISTING_ENTRIES_V2") == "1":   # 16 Dec 2026 (lists lane): main-list cleanup v2, off by default
                import entries_v2
                from dom import sig as _sig
                _L = out["lists"][0]
                _keep = entries_v2.keep_mask([lm[i["lid"]] for i in _L["items"]], [i["fields"] for i in _L["items"]],
                                             [i["type"] for i in _L["items"]], _sig)
                if not all(_keep):
                    _L["items"] = [i for i, k in zip(_L["items"], _keep) if k]
                    for _n, _i in enumerate(_L["items"], 1):
                        _i["position"] = _n
    except Exception as e:  # noqa
        out["error"] = repr(e)[:200]
    out.update(page_id=pid, url=url, approach=variant, device="cpu+gpu", **extra)
    out["ms"] = round((time.perf_counter() - t0) * 1000 + extra.get("model_ms", 0))
    _dump(variant, setname, pid, out)
    return pid


def _blocks(rec, o, P, mset):
    """Sponsored blocks for the output: Laya's "ads" blocks one list each, the rules' sponsored cards one list."""
    out, seen = [], set()
    if P.get("blocks") in ("laya", "both"):
        roles = o.get("roles") or []
        for j, g in enumerate(rec["groups"]):
            r = roles[j] if j < len(roles) else None
            if r and r[1] >= P["ts"] and g["gi"] not in (o.get("seeds") or []):
                lids = [l for l in g["lids"] if l not in mset and l not in seen]
                seen.update(lids)
                if lids:
                    out.append(lids)
    if P.get("blocks") in ("rules", "both"):
        lids = [l for l, _ in rec.get("ship_ads") or [] if l not in mset and l not in seen]
        if lids:
            out.append(lids)
    return out
