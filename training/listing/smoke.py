"""Smoke test of training/listing/src: the copy alone is enough to retrain the listing model (CPU, a few TRAIN pages).

  python -I training/listing/smoke.py        (run by training/tests/test_listing_smoke.py)

Steps: import every module of the copy (each must load from src/, never from the repo) -> page records of 2-3 eval1
gold pages (a TRAIN set; never eval2 or eval3) -> one training step from the live checkpoint on CPU -> inference with
the rule views shown and hidden -> decode with the live model's settings -> confidence gate -> score against the gold.
Prints SMOKE-OK and a JSON summary; exit 0. Exit 3 (SMOKE-SKIP) when the data is not configured.

Data paths come from the environment (nothing is written outside LL_SMOKE_OUT, a scratch folder):
  LL_SMOKE_RUN     folder with eval1 `gold/<pid>.json` and `pages/<pid>.html.gz` (<run folder>\\listing)
  LL_SMOKE_MODELS  the rule system's files: fam_scorecard.json and ranker2.json (OUT\\models)
  LL_SMOKE_FROZEN  brand_split's frozen brand list, seen_brands_frozen.json (OUT\\seeds)
  LL_SMOKE_CKPT    a Laya-listing checkpoint folder (the live model, e.g. <run folder>\\listing\\models\\ll-r1)
  optional: LL_SMOKE_FNET (<name>.fnet.pt), LL_SMOKE_SEL (<name>.sel.json), LL_SMOKE_GATE (<name>.gate.json),
            LL_SMOKE_PIDS (comma list of eval1 page ids), LL_SMOKE_OUT (scratch folder; default a new temp folder)
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src", "listing")


def need(name):
    v = os.environ.get(name)
    if not v or not os.path.exists(v):
        print(f"SMOKE-SKIP: {name} is not set or does not exist")
        sys.exit(3)
    return v


def main():
    t00 = time.time()
    run_dir, models, frozen, ckpt = (need(n) for n in ("LL_SMOKE_RUN", "LL_SMOKE_MODELS", "LL_SMOKE_FROZEN", "LL_SMOKE_CKPT"))
    out = os.environ.get("LL_SMOKE_OUT") or tempfile.mkdtemp(prefix="ll_smoke_")
    os.makedirs(os.path.join(out, "models"), exist_ok=True)
    os.makedirs(os.path.join(out, "seeds"), exist_ok=True)
    for f in ("fam_scorecard.json", "ranker2.json"):
        shutil.copy(os.path.join(models, f), os.path.join(out, "models", f))
    shutil.copy(frozen, os.path.join(out, "seeds", "seen_brands_frozen.json"))
    os.environ["LISTING_OUT"], os.environ["LISTING_RUN"] = out, run_dir
    os.environ.pop("LISTING_EVAL", None)
    sys.path.insert(0, SRC)
    summary = {"scratch": out}

    # 1. every module of the copy imports, from the copy
    import importlib
    mods = sorted(f[:-3] for f in os.listdir(SRC) if f.endswith(".py"))
    for m in mods:
        mod = importlib.import_module(m)
        assert os.path.abspath(mod.__file__).startswith(os.path.abspath(SRC)), f"{m} loaded from {mod.__file__}"
    import candidates
    from core import secrets_env
    for mod in (candidates, secrets_env):
        assert os.path.abspath(mod.__file__).startswith(os.path.dirname(os.path.abspath(SRC))), mod.__file__
    summary["modules_imported"] = len(mods) + 2
    print(f"1 imports: {len(mods)} listing modules + ai/candidates + core/secrets_env, all from src/", flush=True)

    # 2. page records of TRAIN pages (eval1 gold)
    import common as C
    import ll_data as LD
    gdir = os.path.join(run_dir, "gold")
    pids = [p for p in (os.environ.get("LL_SMOKE_PIDS") or "").split(",") if p]
    if not pids:          # default: the 3 smallest of the first 6 usable gold pages (CPU time), one of them with ads
        cand = []
        for f in sorted(os.listdir(gdir)):
            g = C.jload(os.path.join(gdir, f)) if f.endswith(".json") and not f.startswith("_") else None
            if g and LD._usable(g):
                n = sum(len(L["items"]) for L in g["lists"])
                ads = sum(1 for L in g["lists"] for it in L["items"] if it["type"] == "sponsored")
                cand.append((n, ads, f[:-5]))
            if len(cand) == 12:
                break
        small = sorted(cand)[:3]
        if not any(a for _, a, _ in small) and any(a for _, a, _ in cand):
            small[-1] = min((c for c in cand if c[1]), key=lambda c: c[0])
        pids = [p for _, _, p in small]
    t0 = time.time()
    for pid in pids:
        _, st = LD._build({"set": "eval1", "pid": pid, "sub": "pages", "gold": os.path.join(gdir, pid + ".json")})
        assert st == "ok", f"record {pid}: {st}"
    recs = [r for r in LD.load_set("eval1") if r["pid"] in pids]
    assert len(recs) == len(pids) and all(r["allowed"] and r.get("groups") and not r.get("dev") and not r.get("test") for r in recs)
    summary["pages"] = pids
    summary["records_s"] = round(time.time() - t0, 1)
    print(f"2 records: {len(recs)} TRAIN pages, {sum(len(r['groups']) for r in recs)} blocks, "
          f"{sum(len(p['cards']) for r in recs for p in r['pools'].values())} pool cards, {summary['records_s']} s", flush=True)

    # 3. one training step from the live checkpoint, on CPU
    import torch
    import ll_model as M
    import ll_run as R
    dev = torch.device("cpu")
    # The model code asks for float16 autocast (written for the GPU); on most CPUs float16 matrix products have no fast
    # path, so the smoke test (only here, the copied code is unchanged) runs CPU autocast disabled, in float32.
    _autocast = torch.autocast

    def _cpu_fp32_autocast(device_type, *args, **kw):
        if device_type == "cpu":
            kw["enabled"] = False
        return _autocast(device_type, *args, **kw)
    torch.autocast = _cpu_fp32_autocast
    torch.set_num_threads(max(1, min(8, os.cpu_count() or 1)))
    nets = R.fnet_bundle(recs, log=print)                       # the measurements nets (fewer than 200 cards: none)
    if os.environ.get("LL_SMOKE_FNET"):
        nets = R.fnet_load(os.environ["LL_SMOKE_FNET"])         # the live model's nets
    rows = R.train_rows(recs, [], 0, 0, nets=nets if nets.get("all") else None)
    assert rows, "no training rows"
    model, tok, cfg = M.load(ckpt=ckpt)
    # the step's rows: card windows first (they carry the most labelled choices), then the blocks sequences
    cards_first = sorted(rows, key=lambda r: -sum(1 for y in (r.get("y") or []) if y is not None and y >= 0))
    step_rows = cards_first[:3]
    n_lab = sum(1 for r in step_rows for y in (r.get("y") or []) if y is not None and y >= 0)
    assert n_lab > 0, "the step's rows carry no label"

    def mean_loss():   # the training loss of the step's rows, unrounded (the same formula as ll_model.train)
        encs = M.encode_rows(tok, step_rows, R.MAX_LEN)
        b = M.collate(encs, step_rows, tok.pad_token_id, dev)
        model.eval()
        with torch.no_grad():
            lp = M.forward_sets(model, b, True)
        y = b["sy"]
        ok = y >= 0
        nll = -torch.gather(lp, 2, y.clamp(min=0)[:, :, None]).squeeze(-1)
        return float((nll * ok.float()).sum() / ok.float().sum().clamp(min=1.0))
    head = [p for n, p in model.named_parameters() if not n.startswith("encoder.")][0]
    before, l0 = head.detach().clone(), mean_loss()
    t0 = time.time()
    hist = M.train(model, tok, lambda ep: step_rows, R.MAX_LEN, dev, epochs=1, budget=4000, accum=1, grad_ckpt=False,
                   log=print)
    l1 = mean_loss()
    moved = float((head.detach() - before).abs().max())
    assert hist and l1 == l1 and moved > 0 and l1 != l0, f"the step changed nothing: {hist} {moved} {l0} {l1}"
    summary["train"] = {"rows_built": len(rows), "rows_trained": len(step_rows), "labelled_choices": n_lab,
                        "loss_before": l0, "loss_after": l1, "head_change": moved, "seconds": round(time.time() - t0, 1)}
    print(f"3 train: {len(rows)} rows built, {len(step_rows)} trained ({n_lab} labelled choices), loss {l0:.3e} -> {l1:.3e}, "
          f"head moved {moved:.2e}, {summary['train']['seconds']} s", flush=True)

    # 4. inference (rule views shown and hidden), 5. decode, 6. gate, 7. score against the gold
    import ll_sel as SEL
    import ll_gate as G
    net = nets.get("all")
    t0 = time.time()
    inf = R.infer(model, tok, recs, dev, workers=2, net=net)
    infh = R.infer(model, tok, recs, dev, workers=2, net=net, hide=True)
    P = (C.jload(os.environ["LL_SMOKE_SEL"])["P"] if os.environ.get("LL_SMOKE_SEL") else dict(R.DEFAULT))
    gate = (C.jload(os.environ["LL_SMOKE_GATE"]) if os.environ.get("LL_SMOKE_GATE") else
            {"checks": list(G.CHECKS), "cut": 6, "cut_sure": 7, "conf": {}})
    pages = []
    for rec in recs:
        o, oh = inf[rec["pid"]], infh[rec["pid"]]
        dec = SEL.decode2(rec, o, P)
        hints = G.count_hints(rec["pid"], rec["sub"], rec.get("root"), rec["url"])
        v = G.apply(gate, G.signals(rec, o, oh, dec, hints))
        sc = R.score(rec, dec)
        pages.append({"pid": rec["pid"], "entries": len(dec["main"]),
                      "sponsored": sum(1 for _, t, _ in dec["main"] if t == "sponsored"),
                      "level": v["level"], "votes": v["votes"], "score": {k: sc[k] for k in sc if not isinstance(sc[k], (list, dict))}})
        print(f"  {rec['pid']}: {len(dec['main'])} entries, gate {v['level']} ({v['votes']} of {len(gate['checks'])}), "
              f"score {pages[-1]['score']}", flush=True)
    summary["infer_s"] = round(time.time() - t0, 1)
    summary["pages_out"] = pages
    summary["total_s"] = round(time.time() - t00, 1)
    print(f"4-7 infer + decode + gate + score: {summary['infer_s']} s", flush=True)
    print("SMOKE-OK " + json.dumps(summary, ensure_ascii=False))
    if not os.environ.get("LL_SMOKE_OUT"):
        shutil.rmtree(out, ignore_errors=True)     # a scratch folder this run made itself


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
    main()
