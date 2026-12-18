"""Laya listing: pre-registration, the confidence gate, and prediction files in the contract format (what score.py reads).

  python listing/ll_final.py prereg --name r2 [--mode auto|laya|edit] [--dry]   ->  OUT/final_preds/PREREG.md + prereg.json
  python listing/ll_final.py run [--sets eval3]                                 ->  OUT/final_preds/<variant>/<set>/<pid>.json + READY.json
  python listing/ll_final.py controls --sets eval3 [--which ship-p2d2r,scorecard-only,fam-laya-scnum]
Variants: laya-listing (the candidate), laya-listing-gated (the same lists plus "confidence", "flagged" and the gate's level per page; ll_gate.py),
ship-p2d2r (the ship pipeline, untouched), scorecard-only (the 27-weight scorecard's block through the ship assembly),
features-net (card decisions from measurements only, no text), fam-laya-scnum (the Laya of 11 Nov: block choice only).
Every threshold is chosen on dev (eval2) and written to prereg.json before a test page is read; `run` only applies it.
"""
import argparse
import concurrent.futures as cf
import hashlib
import math
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FP = os.environ.get("LL_FP") or os.path.join(C.OUT, "final_preds")  # LL_FP: a rehearsal folder (never the real one)
_W = {}


def pages_of(setname):
    if setname in ("eval2", "eval3"):
        return [r["pid"] for r in C.jload(os.path.join(C.OUT, setname + "_summary.json"))["rows"] if r.get("usable")]
    d = os.path.join(C.OUT, setname + "_pages")
    return sorted(f[:-8] for f in os.listdir(d) if f.endswith(".html.gz"))


def _dump(variant, setname, pid, out):
    p = os.path.join(FP, variant, setname, pid + ".json")
    C.jdump(out, p + ".tmp")
    os.replace(p + ".tmp", p)


def _entity(meta):
    return meta.get("entity", "generic")


def _ship(args):
    """The ship pipeline exactly as run.py runs it (P2-D2-R; ads.V3 off)."""
    setname, pid, variant = args
    import run as R
    if "ship" not in _W:
        class A:
            fallback = None
            ckpt = None
            device = "cpu"
            k = 10
        _W["ship"] = R.load_approach("P2-D2-R", A())
    raw, meta = C.load_page(pid, setname + "_pages")
    url, entity = meta["url"], _entity(meta)
    t0 = time.perf_counter()
    doc = C.parse_doc(raw)
    try:
        out = _W["ship"](raw, url, entity, doc)
    except Exception as e:  # noqa
        out = {"entity": entity, "lists": [], "pagination": {}, "error": repr(e)[:200]}
    out.update(page_id=pid, url=url, approach=variant, ms=round((time.perf_counter() - t0) * 1000), device="cpu")
    _dump(variant, setname, pid, out)
    return pid


def _picked(args):
    """A block choice (group index in heuristic order) through the ship assembly: scorecard-only, fam-laya-scnum."""
    setname, pid, variant, pick = args
    import assemble2
    import groups as G
    import p2
    raw, meta = C.load_page(pid, setname + "_pages")
    url, entity = meta["url"], _entity(meta)
    t0 = time.perf_counter()
    doc = C.parse_doc(raw)
    gs = G.candidate_groups(doc, url)
    out = {"entity": entity, "lists": [], "pagination": {}}
    try:
        if gs:
            if pick is None:
                import numpy as np
                import ll_feat
                sc = ll_feat.scorecard()
                pick = int(np.argmax([sc(g.feats) for g in gs]))
            order = [gs[pick]] + [g for i, g in enumerate(gs) if i != pick]
            cards = p2.d_cards(raw, url, doc, order)
            if cards:
                out = assemble2.build_items(cards, order, entity, url)
                out["d_used"] = True
            else:
                out = assemble2.build(order[0], order, entity, url)
            p2.fill_from_data(raw, url, doc, out, order)
    except Exception as e:  # noqa
        out = {"entity": entity, "lists": [], "pagination": {}, "error": repr(e)[:200]}
    out.update(page_id=pid, url=url, approach=variant, ms=round((time.perf_counter() - t0) * 1000), device="cpu")
    _dump(variant, setname, pid, out)
    return pid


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


def write_preds(variant, setname, decs, workers=8):
    """decs: {pid: {"main": [(lid, type)], "blocks": [[lid]], "extra": {...}}}"""
    os.makedirs(os.path.join(FP, variant, setname), exist_ok=True)
    jobs = [(setname, pid, variant, d["main"], d.get("blocks", []), d.get("extra", {})) for pid, d in decs.items()]
    with cf.ProcessPoolExecutor(workers) as ex:
        n = sum(1 for _ in ex.map(_write, jobs, chunksize=2))
    return n


def scnum_picks(setname, pids):
    """The Laya of 11 Nov (fam-laya-scnum): its block choice per page (group index), from its saved per-group scores
    (or scored now with the kept checkpoint)."""
    import numpy as np
    import fam
    sp = os.path.join(fam.FAM, "scores", "laya-scnum", setname + ".json")
    if os.path.exists(sp):
        sc = C.jload(sp)["scores"]
        if all(p in sc for p in pids):
            return {p: (int(np.argmax(fam.vec_of(sc[p], len(sc[p])))) if sc[p] else None) for p in pids}
    import torch
    import laya.train as LT
    fam.SUBS.setdefault(setname, setname + "_pages")
    os.makedirs(os.path.join(fam.FAM, setname), exist_ok=True)
    with cf.ProcessPoolExecutor(8) as ex:
        list(ex.map(fam.build_one, [(setname, p) for p in pids], chunksize=4))
    pages = [C.jload(os.path.join(fam.FAM, setname, p + ".json")) for p in pids if os.path.exists(os.path.join(fam.FAM, setname, p + ".json"))]
    m = C.jload(os.path.join(C.OUT, "models", "fam_scorecard.json"))
    scm = (np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"]))
    scf = fam.scorecard_fn()
    model, tok, cfg = fam.load_text_model("laya")
    fz = fam.Fused(model)
    st = torch.load(os.path.join(fam.CKPTS, "fam-laya-scnum", "fused_state.pt"), map_location="cpu")
    model.load_state_dict({k: v.float() for k, v in st.items()})
    dev = torch.device("cuda")
    model.to(dev).eval()
    out, its, own = {}, [], []
    for p in pages:
        if not p["groups"]:
            out[p["pid"]] = None
            continue
        idx, _ = fam.options(p, "sc", scf)
        got, _ = LT.items_from_rows(tok, [fam.row_for(p, idx)], fam.MAX_LEN, fam.HEAD_LEN)
        if got:
            got[0]["_feats"] = fam.option_feats(p, idx, scm)
            its.append(got[0])
            own.append((p["pid"], idx))
    with torch.no_grad():
        for s0 in range(0, len(its), 8):
            ch = its[s0:s0 + 8]
            batch, F_ = fam.fused_batch(tok, ch, [None] * len(ch))
            lg = fz.forward(batch, F_, dev, amp=False).cpu().numpy()
            for (pid, idx), row, it in zip(own[s0:s0 + 8], lg, ch):
                k = int(np.argmax(row[:it["k"]]))
                out[pid] = idx[k] if k < len(idx) else idx[0]
    del model
    torch.cuda.empty_cache()
    return out


def controls(a):
    which = a.which.split(",")
    done = {}
    for setname in a.sets.split(","):
        pids = pages_of(setname)
        print(setname, len(pids), "pages", flush=True)
        if "ship-p2d2r" in which:
            os.makedirs(os.path.join(FP, "ship-p2d2r", setname), exist_ok=True)
            with cf.ProcessPoolExecutor(a.workers) as ex:
                done["ship-p2d2r"] = sum(1 for _ in ex.map(_ship, [(setname, p, "ship-p2d2r") for p in pids], chunksize=2))
        if "scorecard-only" in which:
            os.makedirs(os.path.join(FP, "scorecard-only", setname), exist_ok=True)
            with cf.ProcessPoolExecutor(a.workers) as ex:
                done["scorecard-only"] = sum(1 for _ in ex.map(_picked, [(setname, p, "scorecard-only", None) for p in pids], chunksize=2))
        if "fam-laya-scnum" in which:
            picks = scnum_picks(setname, pids)
            os.makedirs(os.path.join(FP, "fam-laya-scnum", setname), exist_ok=True)
            with cf.ProcessPoolExecutor(a.workers) as ex:
                done["fam-laya-scnum"] = sum(1 for _ in ex.map(_picked, [(setname, p, "fam-laya-scnum", picks.get(p)) for p in pids], chunksize=2))
        print("  controls", done, flush=True)
    return done


# the confidence gate ("no mistakes" mode) lives in ll_gate.py: seven label-free checks, counted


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


def _sha16(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def prereg(a):
    import ll_data as LD
    import ll_run as R
    card = C.jload(os.path.join(LD.LL, "models", a.name + ".json"))
    _, dev, _ = R.load_recs(["eval2"])
    inf = C.jload(os.path.join(LD.LL, "infer", a.name + "_dev.json"))
    have = [r for r in dev if r["pid"] in inf]
    import ll_sel as SEL
    sel = SEL.select(a.name)  # the staged selection on dev (entries, then types and sponsored blocks)
    mode = sel["chosen"] if a.mode == "auto" else a.mode
    P = sel[mode]["P"]
    res, ship = SEL.ev(have, inf, P), R.agg([R.score(r, R.ship_dec(r)) for r in have])
    own = R.evalP(have, inf, R.DEFAULT)
    import ll_gate as GT
    gate = GT.fit(a.name, P=P, target=a.target)  # seven label-free checks, counted; the cut by leave-one-out
    gp, lo_, nc = gate["points"], gate["loo"], len(gate["checks"])
    glines = ["## Gate (`laya-listing-gated`): yes/no checks, counted (no fitted weights)", "",
              f"A page's confidence is the number of checks that hold, out of {nc}. None of them reads a label:", ""]
    glines += [f"{i}. {GT.CHECK_TEXT[c]} (`{c}`)" for i, c in enumerate(gate["checks"], 1)]
    glines += [
        "",
        f"- **sure** = all {nc} hold. Dev: {GT.fmt_point(gp['sure'])}.",
        f"- **likely** = at least {gate['cut']} hold. Dev: {GT.fmt_point(gp['likely'])}.",
        f"- A page is **flagged when** fewer than {gate['cut']} checks hold. Wider, for first+last only: at least {gate['cut'] - 1} hold: "
        f"{GT.fmt_point(gp['wide'])}.",
        f"- The cut ({gate['cut']}) is the only fitted number: the widest cut whose answered dev pages are at least {gate['target']:.0%} fully right"
        + ("" if gate["target_reached"] else " (not reached on dev, so every check is required)") + ". Chosen again without each page in turn "
        f"(leave-one-out; cuts chosen: {lo_['cuts']}): answers {lo_['coverage']:.0%} ({lo_['answered']}), {lo_['precision']:.0%} of those fully "
        f"right ({lo_['right']}), first+last right on {lo_['fl_precision']:.0%}.",
        "- Dev pages fully right by number of checks that hold: " + "; ".join(
            f"{v}: {b['right']}/{b['pages']}" for v, b in sorted(gate["by_votes"].items(), key=lambda kv: -int(kv[0])) if b["pages"]) + ".",
        "- Caveat: the checks themselves were picked on these 93 pages (three of them after reading the wrong pages), so the dev figures "
        "flatter the gate; leave-one-out covers only the cut. The sealed test is the first fair reading.",
        "- The lists are the same as `laya-listing`. Added per page: `confidence` (the smoothed share of dev pages with that many checks "
        "that were fully right), `flagged`, `gate_level` (sure / likely / flagged), `gate_votes`, `gate_failed` (the checks that do not hold).",
        "- Cost: one more inference pass (the reading with the rules' views hidden)."]
    fsel = sel.get("fnet") or {"chosen": "laya", "P": dict(R.DEFAULT), "dev": None}
    fmode, fP = fsel["chosen"], fsel["P"]
    fd = {"search_" + fmode: dict(fsel["dev"] or {}, P=fP)}
    fnet = os.path.join(LD.LL, "models", a.name + ".fnet.pt")
    pre = {"candidate": "laya-listing", "name": a.name, "ckpt": card["ckpt"], "sha16": card["sha16"], "fnet": fnet, "fnet_sha16": _sha16(fnet),
           "mode": mode, "P": P, "gate": gate, "fnet_mode": fmode, "fnet_P": fP, "written": time.strftime("%Y-%m-%d %H:%M"),
           "dev": {"pages": len(have), "ship": ship, "laya_own": own, "candidate": res, "fnet": fd.get("search_" + fmode)},
           "train": {k: card.get(k) for k in ("train_pages", "train_brands", "weak_pages", "weak_card_pages", "best_epoch")},
           "variants": ["laya-listing", "laya-listing-gated", "ship-p2d2r", "scorecard-only", "features-net", "fam-laya-scnum"]}
    n = len(have)
    lines = [
        "# Laya listing: pre-registration (written before any test page is read)", "",
        f"Written {pre['written']}. Test set: eval3 only (120 pages, sealed 11 Nov 20:36; eval4 was not built). One scoring pass, by the coordinator.", "",
        "## Candidate", "",
        f"- Variant `laya-listing`: checkpoint `{card['ckpt']}`, sha256[:16] of model.safetensors `{card['sha16']}` (round {a.name}, best epoch {card.get('best_epoch')}).",
        f"- Measurements net read by Laya and used as the `features-net` control: `{fnet}`, sha256[:16] `{pre['fnet_sha16']}`.",
        f"- Training data: {card.get('train_pages')} exact pages from {card.get('train_brands')} sites (eval1 gold, learning pages, spec-expansion pages), "
        f"{card.get('weak_pages')} weak pages for the blocks question ({card.get('weak_card_pages')} of them with entry / not-an-entry card labels). "
        "Dev: eval2 gold (93 pages). No eval3 page, label or score was used.",
        f"- Decode mode: **{'the ship list, edited by Laya where the dev-chosen thresholds allow' if mode == 'edit' else 'Laya alone decides'}**. Settings (all chosen on dev):",
        "", "```json", __import__("json").dumps(P, indent=1), "```", "",
        "- How the settings were chosen (`ll_sel.py`, dev only): entries first, one setting at a time, a setting taken only when it wins a "
        "page with the right entries; then types and sponsored blocks from a small grid: among the options within 2 pages of the most "
        f"pages fully right (noise on 93 pages), the best ads F1. With the rules' types instead, the same list gives "
        f"{round(sel[mode]['with_rules_types']['exact_typed'] * len(have))}/{len(have)} pages and ads P/R "
        f"{sel[mode]['with_rules_types']['ads_p']:.2f}/{sel[mode]['with_rules_types']['ads_r']:.2f}.",
        "- Type consistency (`tcons`): on one page, cards of one template with the same ad cues get one type when nine in ten of the "
        "others agree, unless Laya is surer than `tcons` of the odd one out.", "",
        "## Dev numbers (eval2, 93 pages; thresholds were chosen on these pages, so they are optimistic)", "",
        "| Variant | Pages fully right | First+last right | Entries F1 | Type accuracy | Ads P / R |", "|---|---|---|---|---|---|",
        f"| Ship pipeline (reference) | {ship['exact_typed']:.3f} ({round(ship['exact_typed'] * n)}/{n}) | {ship['boundary']:.3f} | {ship['f1']:.3f} | {ship['type_acc']:.3f} | {ship['ads_p']:.2f} / {ship['ads_r']:.2f} |",
        f"| Laya, its own decisions (no dev tuning) | {own['exact_typed']:.3f} ({round(own['exact_typed'] * n)}/{n}) | {own['boundary']:.3f} | {own['f1']:.3f} | {own['type_acc']:.3f} | {own['ads_p']:.2f} / {own['ads_r']:.2f} |",
        f"| `laya-listing` as registered | {res['exact_typed']:.3f} ({round(res['exact_typed'] * n)}/{n}) | {res['boundary']:.3f} | {res['f1']:.3f} | {res['type_acc']:.3f} | {res['ads_p']:.2f} / {res['ads_r']:.2f} |",
        "", *glines, "",
        "## Variants to be scored (eval3)", "",
        "| Variant | What it is |", "|---|---|",
        "| `laya-listing` | the candidate |", "| `laya-listing-gated` | the same lists with the confidence flag |",
        "| `ship-p2d2r` | the ship pipeline, untouched (`run.py P2-D2-R`) |", "| `scorecard-only` | the scorecard's block through the ship assembly |",
        f"| `features-net` | control: card decisions from measurements only (no text), decode settings chosen on dev the same way ({fmode}) |",
        "| `fam-laya-scnum` | the Laya of 11 Nov (block choice only), for continuity |", "",
        "## Rules", "",
        "- Nothing is tuned after this file is written. `ll_final.py run` checks the checkpoint hash and applies `prereg.json` as it stands.",
        "- `OUT\\gold3` is never read by this code; scoring is the coordinator's.", ""]
    if a.dry:
        print("\n".join(lines))
        print("gate:", f"flagged when fewer than {gate['cut']} of {nc} checks hold | sure: {GT.fmt_point(gp['sure'])} | likely: "
              f"{GT.fmt_point(gp['likely'])} | leave-one-out: answers {lo_['coverage']:.0%}, {lo_['precision']:.0%} fully right")
        return
    os.makedirs(FP, exist_ok=True)
    pj = os.path.join(FP, "prereg.json")
    if os.path.exists(pj) and not a.force:
        sys.exit("already pre-registered: " + pj)
    C.jdump(pre, pj)
    with open(os.path.join(FP, "PREREG.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("pre-registered:", a.name, mode, card["sha16"], "dev", R.fmt(res), "| gate: cut", gate["cut"], "likely", gp["likely"]["coverage"], gp["likely"]["precision"])


def run(a):
    import torch
    import ll_data as LD
    import ll_model as M
    import ll_run as R
    import ll_sel as SEL
    import ll_gate as GT
    from collections import Counter
    pre = C.jload(os.path.join(FP, "prereg.json"))
    cdp = os.path.join(LD.LL, "models", pre["name"] + ".json")  # the round's input format (block ad-rule first or last)
    R.ADRULE_FRONT = bool((((C.jload(cdp) if os.path.exists(cdp) else None) or {}).get("args") or {}).get("adrule_front"))
    assert M.sha16(pre["ckpt"]) == pre["sha16"], "the checkpoint is not the pre-registered one"
    assert _sha16(pre["fnet"]) == pre["fnet_sha16"], "the measurements net is not the pre-registered one"
    setname = a.sets.split(",")[0]
    subprocess.run([sys.executable, "-I", "-X", "utf8", os.path.join(HERE, "ll_data.py"), "build", "--sets", setname, "--workers", str(a.workers)],
                   check=True)
    recs = LD.load_set(setname)
    pids = pages_of(setname)
    if set(pids) - {r["pid"] for r in recs}:  # a record lost to a file lock or a crash: build the missing ones once more
        subprocess.run([sys.executable, "-I", "-X", "utf8", os.path.join(HERE, "ll_data.py"), "build", "--sets", setname, "--workers", "4"],
                       check=True)
        recs = LD.load_set(setname)
    miss = sorted(set(pids) - {r["pid"] for r in recs})
    print(setname, "records", len(recs), "of", len(pids), "pages", ("| no record: " + ", ".join(miss)) if miss else "", flush=True)
    nets = R.fnet_load(pre["fnet"])
    R.gpu_wait("final")
    model, tok, cfg = M.load(ckpt=pre["ckpt"])
    device = torch.device("cuda")
    torch.cuda.set_per_process_memory_fraction(0.62)
    model.to(device).eval()
    t0 = time.time()
    inf = R.infer(model, tok, recs, device, log=print, net=nets["all"])
    model_ms = round((time.time() - t0) * 1000 / max(1, len(recs)))
    infh = R.infer(model, tok, recs, device, log=print, net=nets["all"], hide=True)  # the second reading: for the gate only
    del model
    torch.cuda.empty_cache()
    C.jdump(inf, os.path.join(LD.LL, "infer", pre["name"] + "_" + setname + ".json"))
    C.jdump(infh, os.path.join(LD.LL, "infer", pre["name"] + "_" + setname + "_hidden.json"))
    by = {r["pid"]: r for r in recs}
    decs, gated, fdecs = {}, {}, {}
    n_flag, levels = 0, Counter()
    for pid in pids:
        r, o = by.get(pid), inf.get(pid)
        if r is None or o is None:
            decs[pid] = {"main": [], "blocks": [], "extra": {"model_ms": model_ms}}
            gated[pid] = {"main": [], "blocks": [], "extra": {"model_ms": model_ms, "confidence": 0.0, "flagged": True, "gate_level": "flagged",
                                                              "gate_votes": 0, "gate_failed": list(pre["gate"]["checks"])}}
            n_flag += 1
            levels["flagged"] += 1
            continue
        dec = SEL.decode2(r, o, pre["P"])
        main = [(l, t) for l, t, _ in dec["main"]]
        blocks = _blocks(r, o, pre["P"], {l for l, _ in main})
        g = GT.apply(pre["gate"], GT.signals(r, o, infh.get(pid), dec, GT.count_hints(pid, r["sub"], r.get("root"), r["url"])))
        n_flag += g["flagged"]
        levels[g["level"]] += 1
        decs[pid] = {"main": main, "blocks": blocks, "extra": {"model_ms": model_ms, "src": dec.get("src")}}
        gated[pid] = {"main": main, "blocks": blocks, "extra": {"model_ms": 2 * model_ms, "src": dec.get("src"), "confidence": g["confidence"],
                                                                 "flagged": bool(g["flagged"]), "gate_level": g["level"], "gate_votes": g["votes"],
                                                                 "gate_failed": g["failed"]}}
    fi = R.fnet_infer(nets["all"], recs)
    for pid in pids:
        r, o = by.get(pid), fi.get(pid)
        if r is None or o is None:
            fdecs[pid] = {"main": [], "blocks": [], "extra": {}}
            continue
        dec = SEL.decode2(r, o, pre["fnet_P"])
        main = [(l, t) for l, t, _ in dec["main"]]
        fdecs[pid] = {"main": main, "blocks": _blocks(r, o, pre["fnet_P"], {l for l, _ in main}), "extra": {"src": dec.get("src")}}
    done = {"laya-listing": write_preds("laya-listing", setname, decs, a.workers),
            "laya-listing-gated": write_preds("laya-listing-gated", setname, gated, a.workers),
            "features-net": write_preds("features-net", setname, fdecs, a.workers)}
    print("candidate written", done, "flagged", n_flag, "of", len(pids), dict(levels), flush=True)
    a.which = a.run_which
    a.sets = setname
    done.update(controls(a))
    src = __import__("collections").Counter(d["extra"].get("src") for d in decs.values())
    C.jdump({"ready": time.strftime("%Y-%m-%d %H:%M"), "set": setname, "pages": len(pids), "variants": done, "prereg": "PREREG.md",
             "candidate": {"name": pre["name"], "sha16": pre["sha16"], "mode": pre["mode"], "model_ms_per_page_gpu": model_ms,
                           "flagged": n_flag, "answered": len(pids) - n_flag, "gate_levels": dict(levels), "gate_cut": pre["gate"]["cut"],
                           "list_source": dict(src)}},
            os.path.join(FP, "READY.json"))
    print("READY", done, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--name")
    ap.add_argument("--mode", default="auto", choices=["auto", "laya", "edit"])
    ap.add_argument("--target", type=float, default=0.9)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--sets", default="eval3")
    ap.add_argument("--which", default="ship-p2d2r,scorecard-only,fam-laya-scnum")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--run-which", default="ship-p2d2r,scorecard-only,fam-laya-scnum")
    a = ap.parse_args()
    {"prereg": prereg, "run": run, "controls": controls}[a.cmd](a)
