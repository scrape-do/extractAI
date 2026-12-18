"""Model-family comparison for the list picker (11 Nov 2026 evening): one shared candidate-group dataset for every family.

  python listing/fam.py data   [--set train|eval3|eval2]  ->  OUT/fam/<set>/<pid>.json (groups, measurements, texts)
Per page: the candidate repeated groups in heuristic order (groups.candidate_groups), each with its item lids, the
scorecard measurements (rank.vec input), the text description C/Laya reads (approach_c.describe), and for training
pages the best-matching group (IoU >= 0.6 with the labelled cards, wrapper-equivalent) as the positive.
Training pages: the 1,464 two-source labelled pages (OUT/labels2); dev = the domain-disjoint split (c_train.is_dev).
"""
import argparse
import concurrent.futures as cf
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

FAM = os.path.join(C.OUT, "fam")
SUBS = {"eval3": "eval3_pages", "eval2": "eval2_pages"}


def group_record(g, rank_i):
    import approach_c as AC
    import groups as G
    return {"lids": [C.lid(x) for x in g.items], "feats": {k: float(v) for k, v in g.feats.items()
                                                          if isinstance(v, (int, float, bool))},
            "desc": AC.describe(g), "heading": G._heading_before(g.container)[:60], "h_rank": rank_i,
            "container": C.lid(g.container)}


def build_one(args):
    kind, ref = args
    import groups as G
    import approach_c as AC
    from rank import same_item
    try:
        if kind == "train":
            lab = C.jload(ref)
            pid, sub, url = lab["pid"], lab.get("sub") or "train2_pages", lab["url"]
        else:
            pid, sub = ref, SUBS[kind]
            lab, url = None, None
        raw, meta = C.load_page(pid, sub)
        url = url or meta["url"]
        entity = (lab or {}).get("entity") or meta.get("entity", "generic")
        doc = C.parse_doc(raw)
        gs = G.candidate_groups(doc, url)
        rec = {"pid": pid, "sub": sub, "url": url, "entity": entity, "state": AC.page_state(doc, url, entity),
               "groups": [group_record(g, i) for i, g in enumerate(gs)]}
        if lab is not None:
            from c_train import is_dev
            lm = C.by_lid(doc)
            gold = [it["lid"] for it in lab["items"]]
            gset = set(gold)
            best, bi = 0.0, None
            for i, g in enumerate(rec["groups"]):
                gl = g["lids"]
                hit = sum(1 for l in gl if l in gset or any(same_item(lm, l, x) for x in gold[:300]))
                iou = hit / (len(gl) + len(gold) - hit) if gl else 0.0
                if iou > best:
                    best, bi = iou, i
            rec.update(pos=bi if best >= 0.6 else None, pos_iou=round(best, 3), dev=bool(is_dev(url)),
                       vertical=lab.get("vertical"), source=lab.get("source"))
        out = os.path.join(FAM, kind, pid + ".json")
        C.jdump(rec, out)
        return pid, len(gs), rec.get("pos")
    except Exception as e:  # noqa
        return ref, -1, repr(e)[:200]


def data(a):
    if a.set == "train":
        d = os.path.join(C.OUT, "labels2")
        jobs = [("train", os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith(".json") and not f.startswith("_")]
    else:
        summ = C.jload(os.path.join(C.OUT, f"{a.set}_summary.json"))
        jobs = [(a.set, r["pid"]) for r in summ["rows"] if r.get("usable")]
    os.makedirs(os.path.join(FAM, a.set), exist_ok=True)
    n_ok = n_pos = n_err = 0
    with cf.ProcessPoolExecutor(a.workers) as ex:
        for pid, n, pos in ex.map(build_one, jobs, chunksize=4):
            if n < 0:
                n_err += 1
                print("error", pid, pos, flush=True)
            else:
                n_ok += 1
                n_pos += pos is not None and not isinstance(pos, str)
    print(f"{a.set}: {n_ok} pages, {n_pos} with a positive group, {n_err} errors", flush=True)


# ---------- shared helpers ----------

def load_set(name):
    d = os.path.join(FAM, name)
    return [C.jload(os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith(".json")]


def split_train():
    pages = load_set("train")
    return [p for p in pages if not p["dev"]], [p for p in pages if p["dev"]]


def X_of(page):
    import numpy as np
    from rank import vec
    return np.stack([vec(g["feats"]) for g in page["groups"]]) if page["groups"] else np.zeros((0, 27))


def save_scores(variant, setname, scores, extra=None):
    """scores: {pid: [score per group index, None for groups the model did not score]}"""
    C.jdump({"variant": variant, "set": setname, "scores": scores, **(extra or {})},
            os.path.join(FAM, "scores", variant, setname + ".json"))


def gpu_ok(label):
    """GPU jobs: no gpu.pause, commit headroom >= 6 GB, C: >= 1.5 GB, D: >= 3 GB, no browser running (render slots)."""
    import shutil
    import time
    import guard
    while True:
        why = []
        if os.path.exists(guard.PAUSE):
            why.append("gpu.pause")
        if guard.free_commit() < 6e9:
            why.append(f"commit {guard.free_commit() / 1e9:.1f} GB < 6")
        if os.environ.get("LISTING_FLOOR_SYSTEM") and shutil.disk_usage(os.environ["LISTING_FLOOR_SYSTEM"]).free < 1.5e9:
            why.append("C: < 1.5 GB")
        if os.environ.get("LISTING_FLOOR_DATA") and shutil.disk_usage(os.environ["LISTING_FLOOR_DATA"]).free < 3e9:
            why.append("D: < 3 GB")
        sd = os.path.join(C.OUT, "browser_slots")
        if os.path.isdir(sd) and os.listdir(sd):
            why.append("a browser is running")
        if not why:
            return
        print(f"[gpu_ok] {label} waiting: {'; '.join(why)}", flush=True)
        time.sleep(30)


# ---------- 1. scorecard (linear listwise ranker) ----------

def scorecard(a):
    import math
    import numpy as np
    tr, dv = split_train()
    data = [(X_of(p), p["pos"]) for p in tr if p["pos"] is not None and len(p["groups"]) >= 2]
    X = np.concatenate([x for x, _ in data])
    mu, sd = X.mean(0), X.std(0) + 1e-6
    mu[-1], sd[-1] = 0.0, 1.0
    w = np.zeros(X.shape[1])
    for it in range(800):
        grad = 1e-3 * w
        for x, y in data:
            z = (x - mu) / sd
            s_ = z @ w
            s_ -= s_.max()
            pr = np.exp(s_) / np.exp(s_).sum()
            grad += z.T @ (pr - np.eye(len(pr))[y]) / len(data)
        w -= 0.5 * grad
    model = {"w": w.tolist(), "mu": mu.tolist(), "sd": sd.tolist()}
    C.jdump(model, os.path.join(C.OUT, "models", "fam_scorecard.json"))
    acc = lambda pages: sum(int(int(np.argmax(((X_of(p) - mu) / sd) @ w)) == p["pos"]) for p in pages if p["pos"] is not None) /         max(1, sum(1 for p in pages if p["pos"] is not None))
    print(f"scorecard: train pages {len(data)}, train top1 {acc(tr):.3f}, dev top1 {acc(dv):.3f} ({len(dv)} dev pages)")
    for name in ("train", "eval3", "eval2"):
        if os.path.isdir(os.path.join(FAM, name)):
            save_scores("scorecard", name, {p["pid"]: (((X_of(p) - mu) / sd) @ w).tolist() for p in load_set(name)})


def scorecard_fn():
    import numpy as np
    m = C.jload(os.path.join(C.OUT, "models", "fam_scorecard.json"))
    w, mu, sd = np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"])
    return lambda page: (((X_of(page) - mu) / sd) @ w) if page["groups"] else np.zeros(0)


# ---------- 2. basic AI on measurements (MLP) ----------

def mlp(a):
    import time
    import numpy as np
    import torch
    torch.manual_seed(0)
    tr, dv = split_train()
    def pack(pages):
        pages = [p for p in pages if p["pos"] is not None and len(p["groups"]) >= 2]
        G = max(len(p["groups"]) for p in pages)
        X = np.zeros((len(pages), G, 26), dtype=np.float32)
        M = np.zeros((len(pages), G), dtype=bool)
        y = np.array([p["pos"] for p in pages])
        for i, p in enumerate(pages):
            x = X_of(p)[:, :26]
            X[i, :len(x)] = x
            M[i, :len(x)] = True
        return torch.tensor(X), torch.tensor(M), torch.tensor(y)
    Xt, Mt, yt = pack(tr)
    Xd, Md, yd = pack(dv)
    flat = Xt[Mt]
    mu, sd = flat.mean(0), flat.std(0) + 1e-6
    net = torch.nn.Sequential(torch.nn.Linear(26, 64), torch.nn.GELU(), torch.nn.Dropout(0.1), torch.nn.Linear(64, 64),
                              torch.nn.GELU(), torch.nn.Linear(64, 1))
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-3)
    def fwd(X, M):
        s_ = net((X - mu) / sd).squeeze(-1)
        return s_.masked_fill(~M, -1e4)
    best, best_state, bad = -1, None, 0
    for ep in range(400):
        net.train()
        perm = torch.randperm(len(Xt))
        for i in range(0, len(perm), 64):
            b = perm[i:i + 64]
            loss = torch.nn.functional.cross_entropy(fwd(Xt[b], Mt[b]), yt[b])
            opt.zero_grad()
            loss.backward()
            opt.step()
        net.eval()
        with torch.no_grad():
            acc = (fwd(Xd, Md).argmax(-1) == yd).float().mean().item()
        if acc > best:
            best, bad = acc, 0
            best_state = {k: v.clone() for k, v in net.state_dict().items()}
        else:
            bad += 1
            if bad >= 40:
                break
    net.load_state_dict(best_state)
    net.eval()
    with torch.no_grad():
        tr_acc = (fwd(Xt, Mt).argmax(-1) == yt).float().mean().item()
    torch.save({"state": best_state, "mu": mu, "sd": sd}, os.path.join(C.OUT, "models", "fam_mlp.pt"))
    n_par = sum(p.numel() for p in net.parameters())
    print(f"mlp: {n_par} params, stopped at epoch {ep + 1}, train top1 {tr_acc:.3f}, dev top1 {best:.3f}")
    for name in ("train", "eval3", "eval2"):
        if os.path.isdir(os.path.join(FAM, name)):
            sc = {}
            t0 = time.perf_counter()
            for p in load_set(name):
                if not p["groups"]:
                    sc[p["pid"]] = []
                    continue
                with torch.no_grad():
                    x = torch.tensor(X_of(p)[:, :26], dtype=torch.float32)
                    sc[p["pid"]] = net((x - mu) / sd).squeeze(-1).tolist()
            save_scores("mlp", name, sc, {"ms_per_page_cpu": round((time.perf_counter() - t0) * 1000 / max(1, len(sc)), 3),
                                          "params": n_par})


# ---------- 3/4/8/10. text models (Laya, mmBERT-small) choosing among candidate groups ----------

LAYA = os.path.join(C.RUN_ROOT, "laya-ml-r5b")
SMALL = os.path.join(C.RUN_ROOT, "models", "mmbert-small")
CKPTS = os.path.join(C.RUN, "models")
MAX_LEN, HEAD_LEN = 1024, 640


def softmax(x):
    import numpy as np
    x = np.asarray(x, dtype=float)
    e = np.exp(x - x.max())
    return e / e.sum()


def options(page, mode, scf=None, k=10):
    """Group indices offered to the text model, and per-option scorecard prefixes (mode scpre) or None."""
    import numpy as np
    n = len(page["groups"])
    if mode == "heur":
        return list(range(min(k, n))), None
    sc = scf(page)
    order = [int(i) for i in np.argsort(-sc)]
    if mode == "sc3":
        return order[:3], None
    idx = order[:k]
    if mode == "sc":
        return idx, None
    pr = softmax(sc)
    pre = []
    for r, gi in enumerate(idx, 1):
        f = page["groups"][gi]["feats"]
        nav = "yes" if f.get("in_nav") else "no"
        side = "yes" if f.get("in_aside") else "no"
        pre.append(f"[scorecard: rank {r}/{n}, score {pr[gi]:.2f}, {len(page['groups'][gi]['lids'])} items, "
                   f"price {round(100 * f.get('price_frac', 0))}%, image {round(100 * f.get('img_frac', 0))}%, "
                   f"links/item {f.get('links_per_item', 0):.1f}, nav {nav}, sidebar {side}] ")
    return idx, pre


def row_for(page, idx, pre=None):
    import approach_c as AC
    crit = {f"c{i}": (pre[i] if pre else "") + page["groups"][gi]["desc"] for i, gi in enumerate(idx)}
    crit["none"] = "none of these is a results list"
    exp = f"c{idx.index(page['pos'])}" if page.get("pos") is not None and page["pos"] in idx else "none"
    return {"state": page["state"], "questions": {"main": {"type": "choice", "instructions": AC.MAIN_Q, "criteria": crit}},
            "expected": {"main": exp}}


def load_text_model(base):
    import laya.train as LT
    if base == "laya":
        return LT.load_checkpoint(LAYA)
    from transformers import AutoModel, AutoTokenizer
    from laya.common import DecisionModel
    from transformers import AutoConfig, ModernBertModel
    from safetensors.torch import load_file
    # the safetensors file (PR #1 conversion) stores the tied token embeddings once, under decoder.weight; build the
    # encoder from its config and load every encoder tensor by name (strict), mapping the embeddings back
    enc = ModernBertModel(AutoConfig.from_pretrained(SMALL, trust_remote_code=False), )
    sd = load_file(os.path.join(SMALL, "model.safetensors"))
    state = {k[len("model."):]: v for k, v in sd.items() if k.startswith("model.")}
    state["embeddings.tok_embeddings.weight"] = sd["decoder.weight"]
    enc.load_state_dict(state, strict=True)
    enc.config._attn_implementation = "sdpa"
    model = DecisionModel(enc, head_layers=2, n_act=2)
    tok = AutoTokenizer.from_pretrained(os.path.join(LAYA, "tokenizer"))  # the same 256k mmBERT vocabulary
    cfg = C.jload(os.path.join(LAYA, "rl_agent_config.json"))
    cfg = {k: v for k, v in cfg.items() if k not in ("training", "temperature")}
    cfg["encoder"] = SMALL
    return model.float(), tok, cfg


def text_scores(model, tok, pages, mode, scf, dev, bs=8):
    """{pid: [prob per group or None]}, {pid: prob of none}, ms per page."""
    import time
    import numpy as np
    import laya.train as LT
    items, owners = [], []
    for p in pages:
        if not p["groups"]:
            continue
        idx, pre = options(p, mode, scf)
        its, _ = LT.items_from_rows(tok, [row_for(p, idx, pre)], MAX_LEN, HEAD_LEN)
        if its:
            items.append(its[0])
            owners.append((p["pid"], idx))
    t0 = time.perf_counter()
    recs = LT.calibration_records(model, tok, items, dev, MAX_LEN, HEAD_LEN, batch_size=bs) if items else []
    ms = (time.perf_counter() - t0) * 1000 / max(1, len(items))
    out = {p["pid"]: [None] * len(p["groups"]) for p in pages}
    none = {}
    for (pid, idx), (_, lg, _, k) in zip(owners, recs):
        pr = softmax(np.asarray(lg)[:k])
        for i, gi in enumerate(idx):
            out[pid][gi] = float(pr[i])
        none[pid] = float(pr[len(idx)]) if len(pr) > len(idx) else None
    return out, none, ms


class _Stop(Exception):
    pass


def text(a):
    import time
    import torch
    import laya.train as LT
    gpu_ok(a.name)
    tr, dv = split_train()
    scf = scorecard_fn()
    model, tok, cfg = load_text_model(a.base)
    dev = LT.resolve_device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    for n, prm in model.named_parameters():
        if "tok_embeddings" in n:
            prm.requires_grad_(False)
    model.to(dev)
    items, sk = LT.items_from_rows(tok, [row_for(p, *options(p, a.mode, scf)) for p in tr], MAX_LEN, HEAD_LEN)
    ditems, _ = LT.items_from_rows(tok, [row_for(p, *options(p, a.mode, scf)) for p in dv], MAX_LEN, HEAD_LEN)
    print(f"{a.name}: base {a.base}, mode {a.mode}, train items {len(items)} (skipped {sk}), dev items {len(ditems)}", flush=True)
    kw = {"head_lr": a.head_lr} if a.head_lr else {}
    config = LT.TrainConfig(epochs=a.epochs, loss="soft-ce", shuffle_options=("choice",), micro_batch=a.micro_batch,
                            grad_accum=a.grad_accum, gradient_checkpointing=True, calib_frac=0.0, **kw)
    hist, best = [], {"acc": -1.0, "state": None, "epoch": 0}

    def acc(its):
        import numpy as np
        recs = LT.calibration_records(model, tok, its, dev, MAX_LEN, HEAD_LEN)
        return sum(int(np.argmax(lg) == np.argmax(np.asarray(t))) for _, lg, t, _ in recs) / max(1, len(recs))

    def on_end(ep, loss):
        am = acc(ditems)
        hist.append({"epoch": ep + 1, "train_loss": round(loss, 4), "dev_main_acc": round(am, 4)})
        C.jdump(hist, os.path.join(FAM, "curves", a.name + ".json"))
        print("dev", hist[-1], flush=True)
        model.train()
        if am > best["acc"]:
            best.update(acc=am, epoch=ep + 1,
                        state={k: v.detach().to("cpu", torch.bfloat16).clone() for k, v in model.state_dict().items()})
        elif ep + 1 - best["epoch"] >= a.patience:
            raise _Stop()

    t0 = time.time()
    try:
        LT.train_model(model, tok, items, config, dev, MAX_LEN, HEAD_LEN, on_epoch_end=on_end)
    except _Stop:
        print("early stop", flush=True)
    train_min = round((time.time() - t0) / 60, 1)
    model.load_state_dict({k: v.float() for k, v in best["state"].items()})
    model.eval()
    n_par = sum(p.numel() for p in model.parameters())
    out = os.path.join(CKPTS, "fam-" + a.name)
    LT.save_checkpoint(model, tok, dict(cfg, max_len=MAX_LEN, head_max_len=HEAD_LEN, fine_tuned=True), out)
    size_mb = round(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs) / 1e6)
    info = {"base": a.base, "mode": a.mode, "best_epoch": best["epoch"], "dev_top1": best["acc"], "curve": hist,
            "params": n_par, "checkpoint": out, "size_mb": size_mb, "train_minutes": train_min}
    print(info, flush=True)
    modes = [a.mode] + (["sc3"] if a.mode == "heur" else [])
    for name in ("train", "eval3", "eval2"):
        pages = load_set(name)
        if name == "train":
            pages = [p for p in pages if p["dev"]]
            name = "dev"
        for m in modes:
            sc, none, ms = text_scores(model, tok, pages, m, scf, dev)
            save_scores(a.name + ("" if m == a.mode else "-" + m), name, sc,
                        {"none": none, "ms_per_page_gpu": round(ms, 1), **info})
            print(name, m, "scored", len(sc), f"{ms:.0f} ms/page GPU", flush=True)
    model.to("cpu")
    torch.cuda.empty_cache()
    pages = [p for p in load_set("eval3") if p["groups"]][:10]
    t0 = time.perf_counter()
    for p in pages:
        text_scores(model, tok, [p], a.mode, scf, torch.device("cpu"), bs=1)
    info["ms_per_page_cpu"] = round((time.perf_counter() - t0) * 1000 / len(pages))
    C.jdump(info, os.path.join(FAM, "models", a.name + ".json"))
    print("cpu ms/page", info["ms_per_page_cpu"], flush=True)


# ---------- 8(ii)/10(ii). scorecard numbers joined onto the text model's option vectors before its decision layer ----------

NF = 29  # 26 standardized scorecard measurements + scorecard rank share + scorecard probability + "none option" flag


def option_feats(page, idx, scm):
    """Per option (idx order, then 'none'): the scorecard's view as numbers."""
    import numpy as np
    w, mu, sd = scm
    X = (X_of(page) - mu) / sd
    sc = X @ w
    pr = softmax(sc)
    rank = {int(g): r for r, g in enumerate(np.argsort(-sc), 1)}
    rows = [list(X[gi, :26]) + [1.0 / rank[gi], float(pr[gi]), 0.0] for gi in idx]
    rows.append([0.0] * 28 + [1.0])
    return rows


class Fused:
    """Wraps a laya DecisionModel: same encoder, head and marker gathering; the scorer's first linear layer gets NF extra
    inputs (zero-initialised, so training starts from the text model's own decision)."""

    def __init__(self, base):
        import torch
        self.base = base
        d = base.encoder.config.hidden_size
        lin1 = base.scorer[1]
        self.lin1 = torch.nn.Linear(d + NF, d)
        with torch.no_grad():
            self.lin1.weight.zero_()
            self.lin1.weight[:, :d] = lin1.weight
            self.lin1.bias.copy_(lin1.bias)
        base.fuse_lin1 = self.lin1  # registered as a submodule: trained, saved and moved with the model

    def forward(self, batch, feats, device, amp):
        import torch
        b = self.base
        ids, att = batch["input_ids"].to(device), batch["attention_mask"].to(device)
        with torch.autocast(device.type, dtype=torch.float16, enabled=amp):
            h = b.encoder(input_ids=ids, attention_mask=att).last_hidden_state
            h = h + b.type_emb(batch["qtype"].to(device))[:, None, :]
            if b.head is not None:
                pad = ~att.bool()
                for layer in b.head.layers:
                    if b.head_checkpointing and b.training and torch.is_grad_enabled():
                        from torch.utils.checkpoint import checkpoint
                        h = checkpoint(layer, h, src_key_padding_mask=pad, use_reentrant=False)
                    else:
                        h = layer(h, src_key_padding_mask=pad)
            mp = batch["marker_pos"].to(device)
            m = torch.gather(h, 1, mp.clamp(min=0)[:, :, None].expand(-1, -1, h.size(-1)))
        z = b.scorer[0](m.float())
        z = torch.cat([z, feats.to(device)], -1)
        z = b.scorer[2](b.fuse_lin1(z))
        logits = b.scorer[3](z).squeeze(-1).float()
        return logits.masked_fill(~batch["marker_mask"].to(device), -1e4)


def fused_batch(tok, chunk_items, orders):
    import torch
    import laya.train as LT
    from laya.common import collate_items
    enc = [LT.encode_item(tok, it, MAX_LEN, HEAD_LEN, o) for it, o in zip(chunk_items, orders)]
    batch = collate_items([enc], tok.pad_token_id)
    kmax = batch["marker_pos"].shape[1]
    F = torch.zeros((len(enc), kmax, NF))
    for i, (it, o) in enumerate(zip(chunk_items, orders)):
        fe = it["_feats"] if o is None else [it["_feats"][j] for j in o]
        F[i, :len(fe)] = torch.tensor(fe, dtype=torch.float32)
    return batch, F


def fused(a):
    import math
    import random
    import time
    import numpy as np
    import torch
    import laya.train as LT
    gpu_ok(a.name)
    tr, dv = split_train()
    m = C.jload(os.path.join(C.OUT, "models", "fam_scorecard.json"))
    scm = (np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"]))
    scf = scorecard_fn()
    model, tok, cfg = load_text_model(a.base)
    fz = Fused(model)
    dev = LT.resolve_device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    for n, prm in model.named_parameters():
        if "tok_embeddings" in n:
            prm.requires_grad_(False)
    model.encoder.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.head_checkpointing = True
    model.to(dev)

    def items_of(pages):
        its, own = [], []
        for p in pages:
            if not p["groups"]:
                continue
            idx, _ = options(p, "sc", scf)
            got, _ = LT.items_from_rows(tok, [row_for(p, idx)], MAX_LEN, HEAD_LEN)
            if got:
                got[0]["_feats"] = option_feats(p, idx, scm)
                its.append(got[0])
                own.append((p["pid"], idx))
        return its, own
    items, _ = items_of(tr)
    ditems, _ = items_of(dv)
    print(f"{a.name}: base {a.base}, train items {len(items)}, dev items {len(ditems)}", flush=True)
    groups = [{"params": [p for n, p in model.named_parameters() if n.startswith("encoder.") and p.requires_grad], "lr": 2.5e-5},
              {"params": [p for n, p in model.named_parameters() if not n.startswith("encoder.") and not n.startswith("fuse_")], "lr": 1e-4},
              {"params": list(model.fuse_lin1.parameters()), "lr": 1e-3}]
    opt = torch.optim.AdamW(groups, weight_decay=0.01)
    steps = math.ceil(len(items) / a.micro_batch)
    updates = max(1, math.ceil(steps / a.grad_accum) * a.epochs)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=updates, eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda")

    @torch.no_grad()
    def logits_of(its, bs=8):
        model.eval()
        out = []
        for s0 in range(0, len(its), bs):
            ch = its[s0:s0 + bs]
            batch, F = fused_batch(tok, ch, [None] * len(ch))
            lg = fz.forward(batch, F, dev, amp=False).cpu().numpy()
            out += [row[:it["k"]] for row, it in zip(lg, ch)]
        return out

    def acc(its):
        lg = logits_of(its)
        return sum(int(np.argmax(l) == np.argmax(np.asarray(it["target"]))) for l, it in zip(lg, its)) / max(1, len(its))
    hist, best = [], {"acc": acc(ditems), "state": None, "epoch": 0}
    print("dev before training (zero-initialised numbers = the base model)", round(best["acc"], 4), flush=True)
    rng = random.Random(7)
    t0 = time.time()
    for ep in range(a.epochs):
        model.train()
        order = list(range(len(items)))
        random.Random(100 + ep).shuffle(order)
        tot, n_st = 0.0, 0
        opt.zero_grad(set_to_none=True)
        for s0 in range(0, len(order), a.micro_batch):
            ch = [items[i] for i in order[s0:s0 + a.micro_batch]]
            ords = []
            for it in ch:
                o = list(range(it["k"]))
                rng.shuffle(o)
                ords.append(o)
            batch, F = fused_batch(tok, ch, ords)
            lg = fz.forward(batch, F, dev, amp=True)
            loss = LT.soft_ce_loss(lg, batch["target"].to(dev), batch["marker_mask"].to(dev))
            scaler.scale(loss / a.grad_accum).backward()
            n_st += 1
            tot += loss.item()
            if n_st % a.grad_accum == 0 or s0 + a.micro_batch >= len(order):
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_([p for g in groups for p in g["params"]], 1.0)
                scaler.step(opt)
                scaler.update()
                sched.step()
                opt.zero_grad(set_to_none=True)
        am = acc(ditems)
        hist.append({"epoch": ep + 1, "train_loss": round(tot / max(1, n_st), 4), "dev_main_acc": round(am, 4)})
        C.jdump(hist, os.path.join(FAM, "curves", a.name + ".json"))
        print("dev", hist[-1], flush=True)
        if am > best["acc"] or best["state"] is None:
            best.update(acc=max(am, best["acc"]) if best["state"] is not None else am, epoch=ep + 1,
                        state={k: v.detach().to("cpu", torch.bfloat16).clone() for k, v in model.state_dict().items()})
        elif ep + 1 - best["epoch"] >= a.patience:
            print("early stop", flush=True)
            break
    train_min = round((time.time() - t0) / 60, 1)
    model.load_state_dict({k: v.float() for k, v in best["state"].items()})
    model.eval()
    n_par = sum(p.numel() for p in model.parameters())
    out = os.path.join(CKPTS, "fam-" + a.name)
    os.makedirs(out, exist_ok=True)
    torch.save({k: v.half() for k, v in model.state_dict().items()}, os.path.join(out, "fused_state.pt"))
    size_mb = round(os.path.getsize(os.path.join(out, "fused_state.pt")) / 1e6)
    info = {"base": a.base, "mode": "scnum", "best_epoch": best["epoch"], "dev_top1": best["acc"], "curve": hist,
            "params": n_par, "checkpoint": out, "size_mb": size_mb, "train_minutes": train_min}
    print(info, flush=True)
    for name in ("train", "eval3", "eval2"):
        pages = load_set(name)
        if name == "train":
            pages = [p for p in pages if p["dev"]]
            name = "dev"
        its, own = items_of(pages)
        t1 = time.perf_counter()
        lg = logits_of(its)
        ms = (time.perf_counter() - t1) * 1000 / max(1, len(its))
        sc = {p["pid"]: [None] * len(p["groups"]) for p in pages}
        for (pid, idx), l in zip(own, lg):
            pr = softmax(l)
            for i, gi in enumerate(idx):
                sc[pid][gi] = float(pr[i])
        save_scores(a.name, name, sc, {"ms_per_page_gpu": round(ms, 1), **info})
        print(name, "scored", len(sc), f"{ms:.0f} ms/page GPU", flush=True)
    C.jdump(info, os.path.join(FAM, "models", a.name + ".json"))


# ---------- 9. Scorecard -> Laya, per entry: every card in and around the scorecard's list, in or out, ad or organic ----------

ENTRY_Q = ("Is this block an entry of the page's main results list (what the visitor searched or browsed for), an "
           "advertising entry placed in those results, or something else (banner, heading, filter, empty slot, another list)?")
ENTRY_OPTS = {"main": "an entry of the main results list", "ad": "a sponsored or advertising entry in the results",
              "other": "not an entry of the main results list"}
MAX_CARDS = 120


def cards_around(main, gs):
    """The pipeline's main cards for the scorecard's group, their siblings, and same-template groups nearby."""
    import assemble2
    import assemble as A1
    from dom import children, sig
    base = assemble2.main_cards(main, gs)
    pool, ids = list(base), {id(x) for x in base}
    for x in main.items:
        if id(x) not in ids:
            pool.append(x)
            ids.add(id(x))
    msig = sig(main.items[0]) if main.items else None
    for g in gs[:20]:
        if g is main or not g.items:
            continue
        if A1._near(g.container, main.container) and sig(g.items[0]) == msig:
            for x in g.items:
                if id(x) not in ids:
                    pool.append(x)
                    ids.add(id(x))
    for par in {id(x.getparent()): x.getparent() for x in list(pool) if x.getparent() is not None}.values():
        for k in children(par):
            if id(k) not in ids and (len(C.text_of(k, 40)) >= 2 or k.xpath(".//img")):
                pool.append(k)
                ids.add(id(k))
    pool = [x for x in pool if not any(id(a) in ids for a in x.iterancestors())] or pool  # outermost cards only
    pool.sort(key=C.lid)
    return pool[:MAX_CARDS], msig


def card_text(c, i, n, msig, view, url):
    import ads
    from dom import sig
    cu = ads.card_cues(c, url)
    cues = ",".join(k for k, v in cu.items() if v) or "none"
    return (f"{view} card {i + 1}/{n}, same template as the list: {'yes' if sig(c) == msig else 'no'}, "
            f"{len(c.xpath('.//a[@href]'))} links, {len(c.xpath('.//img'))} images, ad cues: {cues} | "
            f"text: {C.text_of(c, 200)!r}")


def entry_rows_page(args):
    """(pid, rows, lids) for one page: one choice row per card. Training pages get the expected answer."""
    kind, ref = args
    import numpy as np
    import groups as G
    import approach_c as AC
    from rank import same_item
    try:
        if kind == "train":
            page = C.jload(ref)
            lab = C.jload(os.path.join(C.OUT, "labels2", page["pid"] + ".json"))
        else:
            page, lab = C.jload(ref), None
        raw, meta = C.load_page(page["pid"], page["sub"])
        url = page["url"]
        doc = C.parse_doc(raw)
        gs = G.candidate_groups(doc, url)
        if not gs:
            return page["pid"], [], []
        sc = scorecard_fn()(page)
        pick = int(np.argmax(sc))
        assert [C.lid(x) for x in gs[pick].items] == page["groups"][pick]["lids"]
        pool, msig = cards_around(gs[pick], gs)
        pr = softmax(sc)
        f = page["groups"][pick]["feats"]
        view = (f"[list view: scorecard rank 1/{len(gs)}, score {pr[pick]:.2f}, {len(gs[pick].items)} items, "
                f"price {round(100 * f.get('price_frac', 0))}%, image {round(100 * f.get('img_frac', 0))}%]")
        state = AC.page_state(doc, url, page["entity"])
        exp = None
        if lab is not None:
            lm = C.by_lid(doc)
            gold = {it["lid"]: it.get("type", "organic") for it in lab["items"]}
            gl = list(gold)
            exp = []
            for c in pool:
                l = C.lid(c)
                hit = next((x for x in gl if x == l or same_item(lm, l, x)), None)
                exp.append("other" if hit is None else ("ad" if gold[hit] == "sponsored" else "main"))
        rows = []
        for i, c in enumerate(pool):
            q = {"type": "choice", "instructions": ENTRY_Q,
                 "criteria": {**{"main": ENTRY_OPTS["main"], "ad": ENTRY_OPTS["ad"], "other": ENTRY_OPTS["other"]}}}
            st = dict(state, card=card_text(c, i, len(pool), msig, view, url))
            rows.append({"state": st, "questions": {"entry": q}, "expected": {"entry": exp[i] if exp else "other"}})
        return page["pid"], rows, [C.lid(c) for c in pool]
    except Exception as e:  # noqa
        return page.get("pid", str(ref)) if isinstance(ref, str) else str(ref), [], repr(e)[:200]


def entry_data(a):
    import concurrent.futures as cf
    import random
    jobs = []
    for name in ("train", "eval3", "eval2"):
        d = os.path.join(FAM, name)
        jobs += [(("train" if name == "train" else "eval"), os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith(".json")]
    out = {}
    with cf.ProcessPoolExecutor(a.workers) as ex:
        for (kind, ref), (pid, rows, lids) in zip(jobs, ex.map(entry_rows_page, jobs, chunksize=4)):
            name = os.path.basename(os.path.dirname(ref))
            out.setdefault(name, {})[pid] = {"rows": rows, "lids": lids}
    for name, d in out.items():
        C.jdump(d, os.path.join(FAM, "entry", name + ".json"))
        n = sum(len(v["rows"]) for v in d.values())
        print(name, len(d), "pages", n, "cards", flush=True)


def entry_train(a):
    """Laya fine-tune on the per-card rows (train split; up to 30 cards per page, every boundary-near card kept)."""
    import random
    import time
    import numpy as np
    import torch
    import laya.train as LT
    gpu_ok(a.name)
    tr = C.jload(os.path.join(FAM, "entry", "train.json"))
    dev_ids = {p["pid"] for p in load_set("train") if p["dev"]}
    rng = random.Random(5)
    train_rows, dev_rows = [], []
    for pid, d in tr.items():
        rows = d["rows"]
        if pid in dev_ids:
            dev_rows += rows
            continue
        pos = [i for i, r in enumerate(rows) if r["expected"]["entry"] != "other"]
        keep = set(i for i, r in enumerate(rows) if r["expected"]["entry"] != "main")  # every 'other' and 'ad' card
        if pos:
            keep |= set(pos[:3] + pos[-3:])  # the list's edges
            mid = pos[3:-3]
            keep |= set(rng.sample(mid, min(len(mid), 10)))
        train_rows += [rows[i] for i in sorted(keep)][:40]
    model, tok, cfg = load_text_model(a.base)
    dev = LT.resolve_device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    for n, prm in model.named_parameters():
        if "tok_embeddings" in n:
            prm.requires_grad_(False)
    model.to(dev)
    ml, hl = 512, 192
    items, sk = LT.items_from_rows(tok, train_rows, ml, hl)
    ditems, _ = LT.items_from_rows(tok, dev_rows[:3000], ml, hl)
    from collections import Counter
    print(f"{a.name}: train cards {len(items)} {dict(Counter(r['expected']['entry'] for r in train_rows))}, dev cards {len(ditems)}", flush=True)
    config = LT.TrainConfig(epochs=a.epochs, loss="soft-ce", shuffle_options=("choice",), micro_batch=16, grad_accum=2,
                            gradient_checkpointing=True, calib_frac=0.0)
    hist, best = [], {"acc": -1.0, "state": None, "epoch": 0}

    def on_end(ep, loss):
        recs = LT.calibration_records(model, tok, ditems, dev, ml, hl, batch_size=32)
        am = sum(int(np.argmax(lg) == np.argmax(np.asarray(t))) for _, lg, t, _ in recs) / max(1, len(recs))
        hist.append({"epoch": ep + 1, "train_loss": round(loss, 4), "dev_card_acc": round(am, 4)})
        C.jdump(hist, os.path.join(FAM, "curves", a.name + ".json"))
        print("dev", hist[-1], flush=True)
        model.train()
        if am > best["acc"]:
            best.update(acc=am, epoch=ep + 1, state={k: v.detach().to("cpu", torch.bfloat16).clone() for k, v in model.state_dict().items()})
    t0 = time.time()
    LT.train_model(model, tok, items, config, dev, ml, hl, on_epoch_end=on_end)
    model.load_state_dict({k: v.float() for k, v in best["state"].items()})
    model.eval()
    out = os.path.join(CKPTS, "fam-" + a.name)
    LT.save_checkpoint(model, tok, dict(cfg, max_len=ml, head_max_len=hl, fine_tuned=True), out)
    size_mb = round(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs) / 1e6)
    info = {"base": a.base, "mode": "entry", "best_epoch": best["epoch"], "dev_card_acc": best["acc"], "curve": hist,
            "params": sum(p.numel() for p in model.parameters()), "checkpoint": out, "size_mb": size_mb,
            "train_minutes": round((time.time() - t0) / 60, 1)}
    print(info, flush=True)
    for name in ("eval3", "eval2"):
        d = C.jload(os.path.join(FAM, "entry", name + ".json"))
        allrows, own = [], []
        for pid, v in d.items():
            for r, l in zip(v["rows"], v["lids"]):
                allrows.append(r)
                own.append((pid, l))
        its, _ = LT.items_from_rows(tok, allrows, ml, hl)
        assert len(its) == len(allrows)
        t1 = time.perf_counter()
        recs = LT.calibration_records(model, tok, its, dev, ml, hl, batch_size=32)
        ms = (time.perf_counter() - t1) * 1000 / max(1, len(d))
        res = {}
        for (pid, l), (_, lg, _, k) in zip(own, recs):
            pr = softmax(np.asarray(lg)[:k])  # option order: main, ad, other
            res.setdefault(pid, []).append([l, float(pr[0]), float(pr[1]), float(pr[2])])
        save_scores(a.name, name, res, {"ms_per_page_gpu": round(ms, 1), **info})
        print(name, "scored", len(res), f"{ms:.0f} ms/page GPU", flush=True)
    C.jdump(info, os.path.join(FAM, "models", a.name + ".json"))


# ---------- evaluation: every picker inside the same assembly, alone and in the full pipeline ----------

GOLDS = {"eval3": (os.path.join(C.OUT, "gold3", "materialised"), os.path.join(C.OUT, "gold3", "specs")),
         "eval2": (os.path.join(C.RUN, "gold2", "materialised"), os.path.join(C.RUN, "gold2", "specs"))}
EPS = 1e-4


def load_scores(variant, setname):
    p = os.path.join(FAM, "scores", variant, setname + ".json")
    return C.jload(p)["scores"] if os.path.exists(p) else None


def vec_of(scores, n):
    """Model scores -> numpy vector with -inf where the model gave no score."""
    import numpy as np
    if scores is None:
        return None
    return np.array([(-np.inf if s is None else float(s)) for s in scores] + [-np.inf] * (n - len(scores)))[:n]


def logp(scores, n):
    import numpy as np
    v = vec_of(scores, n)
    return None if v is None else np.where(np.isfinite(v), np.log(np.maximum(v, EPS)), np.log(EPS))


def blend_pick(page_sc, w):
    """argmax of scorecard score + sum w_i * log p_i (the text models' probabilities; EPS outside their options)."""
    import numpy as np
    tot = np.array(page_sc[0], dtype=float)
    for wi, lp in zip(w, page_sc[1:]):
        tot = tot + wi * lp
    return int(np.argmax(tot))


def picks_for(setname, dev_fit=None):
    """{variant: {pid: group index or None}} plus gate info, for one page set ('dev', 'eval3', 'eval2')."""
    import numpy as np
    pages = load_set("train") if setname == "dev" else load_set(setname)
    if setname == "dev":
        pages = [p for p in pages if p["dev"]]
    S = {v: load_scores(v, setname if setname != "dev" else "train" if v in ("scorecard", "mlp") else "dev")
         for v in ("scorecard", "mlp", "laya-heur", "laya-heur-sc3", "small-heur", "small-heur-sc3", "laya-scpre",
                   "small-scpre", "laya-scnum", "small-scnum")}
    P, gates = {}, {}

    def am(v):
        return None if v is None or not np.isfinite(v).any() else int(np.argmax(v))
    fits = dev_fit or {}
    for p in pages:
        n, pid = len(p["groups"]), p["pid"]
        if n == 0:
            continue
        sc = vec_of(S["scorecard"][pid], n)
        P.setdefault("Scorecard only", {})[pid] = am(sc)
        if S["mlp"]:
            P.setdefault("Basic AI alone (measurements)", {})[pid] = am(vec_of(S["mlp"][pid], n))
        for fam_, key in (("Laya", "laya"), ("Basic AI (reads text)", "small")):
            alone = S[f"{key}-heur"]
            if not alone or pid not in alone:
                continue
            lp = logp(alone[pid], n)
            P.setdefault(f"{fam_} only" if key == "laya" else "Basic AI alone (reads text)", {})[pid] = am(vec_of(alone[pid], n))
            sh = S[f"{key}-heur-sc3"]
            if sh and pid in sh:
                P.setdefault(f"Scorecard + {fam_}: shortlist 3", {})[pid] = am(vec_of(sh[pid], n))
            w = fits.get(f"blend-{key}")
            if w is not None:
                P.setdefault(f"Scorecard + {fam_}: extra measurement", {})[pid] = blend_pick([sc, lp], [w])
            a_sc, a_tx = am(sc), am(vec_of(alone[pid], n))
            gates.setdefault(f"Scorecard + {fam_}: agreement gate", {})[pid] = a_sc == a_tx
            P.setdefault(f"Scorecard + {fam_}: agreement gate", {})[pid] = a_sc
            pre = S[f"{key}-scpre"]
            if pre and pid in pre:
                P.setdefault(f"Scorecard -> {fam_} (text prefix)", {})[pid] = am(vec_of(pre[pid], n))
            num = S[f"{key}-scnum"]
            if num and pid in num:
                P.setdefault(f"Scorecard -> {fam_} (numbers)", {})[pid] = am(vec_of(num[pid], n))
        if fits.get("blend-all") is not None and S["laya-heur"] and S["small-heur"] and pid in S["laya-heur"] and pid in S["small-heur"]:
            P.setdefault("All three stacked", {})[pid] = blend_pick([sc, logp(S["laya-heur"][pid], n), logp(S["small-heur"][pid], n)],
                                                                     fits["blend-all"])
    return pages, P, gates


def fit_blends():
    """Blend weights on the dev split only (pick accuracy against the labelled positive group)."""
    import itertools
    import numpy as np
    pages = [p for p in load_set("train") if p["dev"] and p["groups"] and p["pos"] is not None]
    sc = load_scores("scorecard", "train")
    fits = {}
    grid = [0, 0.25, 0.5, 1, 2, 3, 5, 8, 12]
    for key in ("laya", "small"):
        tx = load_scores(f"{key}-heur", "dev")
        if not tx:
            continue
        best = max(grid, key=lambda w: (sum(int(blend_pick([vec_of(sc[p["pid"]], len(p["groups"])),
                                                           logp(tx.get(p["pid"]), len(p["groups"]))], [w]) == p["pos"])
                                            for p in pages if p["pid"] in tx), w > 0, -w))  # ties: give the model a say
        fits[f"blend-{key}"] = best
    la, sm = load_scores("laya-heur", "dev"), load_scores("small-heur", "dev")
    if la and sm:
        fits["blend-all"] = list(max(itertools.product(grid, grid), key=lambda w: (sum(
            int(blend_pick([vec_of(sc[p["pid"]], len(p["groups"])), logp(la.get(p["pid"]), len(p["groups"])),
                            logp(sm.get(p["pid"]), len(p["groups"]))], list(w)) == p["pos"])
            for p in pages if p["pid"] in la and p["pid"] in sm), sum(w) > 0, -sum(w))))
    return fits


def _eval_page(args):
    """One eval page: every distinct pick, alone and in the pipeline -> score rows; plus candidate-vs-gold IoU."""
    setname, pid, picks = args
    import assemble2
    import groups as G
    import p2
    import score as S
    gdir, sdir = GOLDS[setname]
    sub = SUBS[setname]
    raw, meta = C.load_page(pid, sub)
    url, entity = meta["url"], meta.get("entity", "generic")
    gold = C.jload(os.path.join(gdir, pid + ".json"))
    D = S.Doc.__new__(S.Doc)
    D.doc = C.parse_doc(raw)
    D.lm = C.by_lid(D.doc)
    D._sig = {}
    gm = S.main_list(gold)
    Gl = [it["lid"] for it in gm["items"]] if gm else []
    res = {}
    cand_best = 0.0
    for pick in sorted(set(picks), key=lambda x: -1 if x is None else x):
        for mode in ("alone", "pipeline"):
            doc = C.parse_doc(raw)
            gs = G.candidate_groups(doc, url)
            if pick is None or not gs:
                out = {"entity": entity, "lists": [], "pagination": {}}
            else:
                order = [gs[pick]] + [g for i, g in enumerate(gs) if i != pick]
                cards = p2.d_cards(raw, url, doc, order) if mode == "pipeline" else None
                if cards:
                    out = assemble2.build_items(cards, order, entity, url)
                    out["d_used"] = True
                else:
                    out = assemble2.build(order[0], order, entity, url)
                if mode == "pipeline":
                    p2.fill_from_data(raw, url, doc, out, order)
            row = S.score_page(pid, out, D=D, gold=gold, spec_dir=sdir)
            pm = S.main_list(out)
            P = [it["lid"] for it in pm["items"]] if pm else []
            m = len(S.match(D, P, Gl))
            row["pred_iou"] = m / max(1, len(P) + len(Gl) - m)
            row["d_used"] = bool(out.get("d_used"))
            res[(pick, mode)] = (row, out)
            if pick == picks[0] and mode == "alone" and gs:
                for g in gs:
                    gl = [C.lid(x) for x in g.items]
                    mm = len(S.match(D, gl, Gl))
                    cand_best = max(cand_best, mm / max(1, len(gl) + len(Gl) - mm))
    return pid, {f"{k[0]}|{k[1]}": v for k, v in res.items()}, cand_best


def err_class(row, cand_best):
    if row["boundary"]:
        return "right"
    if row.get("pred_iou", 0) >= 0.5:
        return "right list, wrong first/last"
    if cand_best >= 0.6:
        return "wrong group (right one was a candidate)"
    return "no candidate matched"


def evaluate(a):
    import json
    from collections import Counter
    fits = fit_blends()
    C.jdump(fits, os.path.join(FAM, "blend_fits.json"))
    print("blend weights (dev):", fits, flush=True)
    # dev pick accuracy
    dpages, dP, dgates = picks_for("dev", fits)
    devacc = {v: round(sum(int(pk.get(p["pid"]) == p["pos"]) for p in dpages if p["pos"] is not None and p["pid"] in pk) /
                       max(1, sum(1 for p in dpages if p["pos"] is not None and p["pid"] in pk)), 4) for v, pk in dP.items()}
    summary = {"dev_top1": devacc, "fits": fits, "sets": {}}
    for setname in a.sets.split(","):
        pages, P, gates = picks_for(setname, fits)
        by_page = {}
        for v, pk in P.items():
            for pid, g in pk.items():
                by_page.setdefault(pid, []).append(g)
        jobs = [(setname, pid, [P["Scorecard only"].get(pid)] + [g for g in gl if g != P["Scorecard only"].get(pid)])
                for pid, gl in by_page.items()]
        import concurrent.futures as cf
        results, cand = {}, {}
        with cf.ProcessPoolExecutor(a.workers) as ex:
            for pid, res, cb in ex.map(_eval_page, jobs, chunksize=2):
                results[pid], cand[pid] = res, cb
        sdir = os.path.join(C.OUT, "scores_" + setname)
        ss = {}
        for v, pk in P.items():
            for mode in ("alone", "pipeline"):
                rows = []
                for pid, g in pk.items():
                    row, out = results[pid][f"{g}|{mode}"]
                    row = dict(row)
                    row["err_class"] = err_class(row, cand[pid])
                    row["cand_best"] = round(cand[pid], 3)
                    row["pick"] = g
                    rows.append(row)
                name = f"fam-{v}-{mode}".replace(" ", "_").replace(":", "").replace("(", "").replace(")", "").replace(">", "")
                C.jdump({"approach": name, "rows": rows}, os.path.join(sdir, name + ".json"))
                e = Counter(r["err_class"] for r in rows)
                ss[f"{v} | {mode}"] = {"file": name, "pages": len(rows), "errors": dict(e)}
                if v in gates:
                    ag = [r for r in rows if gates[v].get(r["pid"])]
                    ss[f"{v} | {mode}"]["gate"] = {
                        "answered_share": round(len(ag) / max(1, len(rows)), 3),
                        "answered_boundary": round(sum(r["boundary"] for r in ag) / max(1, len(ag)), 3),
                        "answered_exact_typed": round(sum(r["exact_typed"] for r in ag) / max(1, len(ag)), 3),
                        "flagged_share": round(1 - len(ag) / max(1, len(rows)), 3),
                        "flagged_boundary": round(sum(r["boundary"] for r in rows if not gates[v].get(r["pid"])) /
                                                  max(1, len(rows) - len(ag)), 3)}
        summary["sets"][setname] = ss
        print(setname, json.dumps({k: v["errors"] for k, v in ss.items()}, ensure_ascii=False)[:3000], flush=True)
    C.jdump(summary, os.path.join(FAM, "evaluate.json"))



def _eval_entry_page(args):
    setname, pid, cards, sc_pick = args
    import assemble2
    import groups as G
    import p2
    import score as S
    import lfields as F
    from dom import lca, xpath_of
    gdir, sdir = GOLDS[setname]
    raw, meta = C.load_page(pid, SUBS[setname])
    url, entity = meta["url"], meta.get("entity", "generic")
    gold = C.jload(os.path.join(gdir, pid + ".json"))
    D = S.Doc.__new__(S.Doc)
    D.doc = C.parse_doc(raw)
    D.lm = C.by_lid(D.doc)
    D._sig = {}
    gm = S.main_list(gold)
    Gl = [it["lid"] for it in gm["items"]] if gm else []
    res = {}
    for mode in ("alone", "pipeline"):
        doc = C.parse_doc(raw)
        lm = C.by_lid(doc)
        gs = G.candidate_groups(doc, url)
        out = {"entity": entity, "lists": [], "pagination": {}}
        if gs and sc_pick is not None:
            order = [gs[sc_pick]] + [g for i, g in enumerate(gs) if i != sc_pick]
            dc = p2.d_cards(raw, url, doc, order) if mode == "pipeline" else None
            if dc:
                out = assemble2.build_items(dc, order, entity, url)
                out["d_used"] = True
            else:
                sel = [(lm[l], pa > pm) for l, pm, pa, po in cards if pm + pa > po and l in lm]
                if sel:
                    items = [e for e, _ in sel]
                    vals, _ = F.item_fields(items, entity, url)
                    c = lca(items) if len(items) > 1 else items[0].getparent()
                    out["lists"].append({"role": "main", "container": {"lid": C.lid(c), "xpath": xpath_of(c)}, "confidence": None,
                                         "items": [{"lid": C.lid(e), "position": i, "type": "sponsored" if ad else "organic",
                                                    "fields": v} for i, ((e, ad), v) in enumerate(zip(sel, vals), 1)]})
                    out["lists"] += assemble2.other_lists(order, items, entity, url, skip=order[0])
            if mode == "pipeline":
                p2.fill_from_data(raw, url, doc, out, order)
        row = S.score_page(pid, out, D=D, gold=gold, spec_dir=sdir)
        pm_ = S.main_list(out)
        P = [it["lid"] for it in pm_["items"]] if pm_ else []
        m = len(S.match(D, P, Gl))
        row["pred_iou"] = m / max(1, len(P) + len(Gl) - m)
        res[mode] = row
    return pid, res


def evaluate_entry(a):
    import concurrent.futures as cf
    from collections import Counter
    ev = C.jload(os.path.join(FAM, "evaluate.json"))
    v = "Scorecard -> Laya, per entry"
    for setname in a.sets.split(","):
        sc = load_scores("laya-entry", setname)
        if not sc:
            continue
        P = {pid: (int(__import__("numpy").argmax(vec_of(s, len(s)))) if s else None)
             for pid, s in load_scores("scorecard", setname).items()}
        base = {r["pid"]: r for r in C.jload(os.path.join(C.OUT, "scores_" + setname, "fam-Scorecard_only-alone.json"))["rows"]}
        jobs = [(setname, pid, sc.get(pid, []), P.get(pid)) for pid in base]
        rows = {"alone": [], "pipeline": []}
        with cf.ProcessPoolExecutor(a.workers) as ex:
            for pid, res in ex.map(_eval_entry_page, jobs, chunksize=2):
                for mode, row in res.items():
                    row = dict(row)
                    row["err_class"] = err_class(row, base[pid]["cand_best"])
                    rows[mode].append(row)
        for mode, rs in rows.items():
            name = f"fam-Scorecard_-_Laya_per_entry-{mode}"
            C.jdump({"approach": name, "rows": rs}, os.path.join(C.OUT, "scores_" + setname, name + ".json"))
            ev["sets"][setname][f"{v} | {mode}"] = {"file": name, "pages": len(rs), "errors": dict(Counter(r["err_class"] for r in rs))}
        print(setname, {m: dict(Counter(r["err_class"] for r in rs)) for m, rs in rows.items()}, flush=True)
    C.jdump(ev, os.path.join(FAM, "evaluate.json"))



# ---------- 9b. per-entry Laya as an edge editor on the scorecard's list (thresholds chosen on dev) ----------

def entry_score_dev(a):
    """Card probabilities on the dev pages (all cards) with the saved per-entry checkpoint."""
    import numpy as np
    import torch
    import laya.train as LT
    gpu_ok("entry dev")
    tr = C.jload(os.path.join(FAM, "entry", "train.json"))
    dev_ids = {p["pid"] for p in load_set("train") if p["dev"]}
    model, tok, cfg = LT.load_checkpoint(os.path.join(CKPTS, "fam-laya-entry"))
    dev = LT.resolve_device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    model.to(dev).eval()
    rows, own = [], []
    for pid in dev_ids:
        for r, l in zip(tr[pid]["rows"], tr[pid]["lids"]):
            rows.append(r)
            own.append((pid, l))
    its, _ = LT.items_from_rows(tok, rows, 512, 192)
    recs = LT.calibration_records(model, tok, its, dev, 512, 192, batch_size=32)
    res = {}
    for (pid, l), (_, lg, _, k) in zip(own, recs):
        pr = softmax(np.asarray(lg)[:k])
        res.setdefault(pid, []).append([l, float(pr[0]), float(pr[1]), float(pr[2])])
    save_scores("laya-entry", "dev", res)
    print("dev cards scored", len(own), flush=True)


T_GRID = (0.5, 0.7, 0.85, 0.95, 1.01)  # 1.01 = never


def edit_list(main_lids, cards, t_rm, t_add):
    """Drop end cards Laya calls 'other' (p >= t_rm); add neighbouring pool cards it calls entries (p >= t_add)."""
    if not main_lids:
        return main_lids
    order = [c[0] for c in cards]
    p = {c[0]: c for c in cards}
    out = list(main_lids)
    while len(out) > 1 and out[0] in p and p[out[0]][3] >= t_rm:
        out.pop(0)
    while len(out) > 1 and out[-1] in p and p[out[-1]][3] >= t_rm:
        out.pop()
    if out[0] in order:
        i = order.index(out[0]) - 1
        while i >= 0 and p[order[i]][1] + p[order[i]][2] >= t_add and order[i] not in out:
            out.insert(0, order[i])
            i -= 1
    if out[-1] in order:
        i = order.index(out[-1]) + 1
        while i < len(order) and p[order[i]][1] + p[order[i]][2] >= t_add and order[i] not in out:
            out.append(order[i])
            i += 1
    return out


def _edge_dev_page(args):
    """Dev page: boundary right (vs the page's labelled cards) for each threshold pair, editing the scorecard's list."""
    pid, cards = args
    import numpy as np
    import assemble2
    import groups as G
    import score as S
    page = C.jload(os.path.join(FAM, "train", pid + ".json"))
    lab = C.jload(os.path.join(C.OUT, "labels2", pid + ".json"))
    raw, _ = C.load_page(pid, page["sub"])
    doc = C.parse_doc(raw)
    gs = G.candidate_groups(doc, page["url"])
    if not gs:
        return pid, None
    pick = int(np.argmax(scorecard_fn()(page)))
    order = [gs[pick]] + [g for i, g in enumerate(gs) if i != pick]
    out = assemble2.build(order[0], order, page["entity"], page["url"])
    pm = S.main_list(out)
    base = [it["lid"] for it in pm["items"]] if pm else []
    D = S.Doc.__new__(S.Doc)
    D.doc = C.parse_doc(raw)
    D.lm = C.by_lid(D.doc)
    D._sig = {}
    gl = [it["lid"] for it in lab["items"]]
    res = {}
    for t_rm in T_GRID:
        for t_add in T_GRID:
            e = edit_list(base, cards, t_rm, t_add)
            res[f"{t_rm}|{t_add}"] = bool(e and gl and D.same(e[0], gl[0]) and D.same(e[-1], gl[-1]))
    return pid, res


def edge_fit(a):
    import concurrent.futures as cf
    sc = load_scores("laya-entry", "dev")
    with cf.ProcessPoolExecutor(a.workers) as ex:
        got = [r for _, r in ex.map(_edge_dev_page, list(sc.items()), chunksize=2) if r]
    tot = {k: sum(r[k] for r in got) for k in got[0]}
    best = max(tot, key=lambda k: (tot[k], k == "1.01|1.01"))  # ties: no edit
    C.jdump({"pages": len(got), "boundary_right": tot, "best": best}, os.path.join(FAM, "edge_fit.json"))
    print("dev pages", len(got), "no edit:", tot["1.01|1.01"], "best", best, tot[best], flush=True)


def _eval_edge_page(args):
    setname, pid, cards, sc_pick, t_rm, t_add = args
    import assemble2
    import groups as G
    import p2
    import score as S
    import lfields as F
    from dom import lca, xpath_of
    gdir, sdir = GOLDS[setname]
    raw, meta = C.load_page(pid, SUBS[setname])
    url, entity = meta["url"], meta.get("entity", "generic")
    gold = C.jload(os.path.join(gdir, pid + ".json"))
    D = S.Doc.__new__(S.Doc)
    D.doc = C.parse_doc(raw)
    D.lm = C.by_lid(D.doc)
    D._sig = {}
    gm = S.main_list(gold)
    Gl = [it["lid"] for it in gm["items"]] if gm else []
    res = {}
    for mode in ("alone", "pipeline"):
        doc = C.parse_doc(raw)
        lm = C.by_lid(doc)
        gs = G.candidate_groups(doc, url)
        out = {"entity": entity, "lists": [], "pagination": {}}
        if gs and sc_pick is not None:
            order = [gs[sc_pick]] + [g for i, g in enumerate(gs) if i != sc_pick]
            dc = p2.d_cards(raw, url, doc, order) if mode == "pipeline" else None
            if dc:
                out = assemble2.build_items(dc, order, entity, url)
                out["d_used"] = True
            else:
                out = assemble2.build(order[0], order, entity, url)
                pm = S.main_list(out)
                base = [it["lid"] for it in pm["items"]] if pm else []
                ed = edit_list(base, cards, t_rm, t_add)
                if ed and ed != base:
                    items = [lm[l] for l in ed if l in lm]
                    out = assemble2.build_items(items, order, entity, url)
            if mode == "pipeline":
                p2.fill_from_data(raw, url, doc, out, order)
        row = S.score_page(pid, out, D=D, gold=gold, spec_dir=sdir)
        pm_ = S.main_list(out)
        P = [it["lid"] for it in pm_["items"]] if pm_ else []
        m = len(S.match(D, P, Gl))
        row["pred_iou"] = m / max(1, len(P) + len(Gl) - m)
        res[mode] = row
    return pid, res


def evaluate_edge(a):
    import concurrent.futures as cf
    from collections import Counter
    import numpy as np
    fit = C.jload(os.path.join(FAM, "edge_fit.json"))
    t_rm, t_add = (float(x) for x in fit["best"].split("|"))
    ev = C.jload(os.path.join(FAM, "evaluate.json"))
    v = "Scorecard -> Laya, per entry (edge editor)"
    for setname in a.sets.split(","):
        sc = load_scores("laya-entry", setname)
        P = {pid: (int(np.argmax(vec_of(s, len(s)))) if s else None) for pid, s in load_scores("scorecard", setname).items()}
        base = {r["pid"]: r for r in C.jload(os.path.join(C.OUT, "scores_" + setname, "fam-Scorecard_only-alone.json"))["rows"]}
        jobs = [(setname, pid, sc.get(pid, []), P.get(pid), t_rm, t_add) for pid in base]
        rows = {"alone": [], "pipeline": []}
        with cf.ProcessPoolExecutor(a.workers) as ex:
            for pid, res in ex.map(_eval_edge_page, jobs, chunksize=2):
                for mode, row in res.items():
                    row = dict(row)
                    row["err_class"] = err_class(row, base[pid]["cand_best"])
                    rows[mode].append(row)
        for mode, rs in rows.items():
            name = f"fam-Scorecard_-_Laya_per_entry_edge-{mode}"
            C.jdump({"approach": name, "rows": rs}, os.path.join(C.OUT, "scores_" + setname, name + ".json"))
            ev["sets"][setname][f"{v} | {mode}"] = {"file": name, "pages": len(rs), "errors": dict(Counter(r["err_class"] for r in rs))}
        print(setname, "thresholds", t_rm, t_add, {m: dict(Counter(r["err_class"] for r in rs)) for m, rs in rows.items()}, flush=True)
    C.jdump(ev, os.path.join(FAM, "evaluate.json"))


# ---------- the plain-language table ----------

FAMILY_OF = {"Scorecard only": "scorecard", "Basic AI alone (measurements)": "mlp", "Basic AI alone (reads text)": "small-heur",
             "Laya only": "laya-heur", "Scorecard + Laya: shortlist 3": "laya-heur", "Scorecard + Laya: extra measurement": "laya-heur",
             "Scorecard + Laya: agreement gate": "laya-heur", "Scorecard + Basic AI (reads text): shortlist 3": "small-heur",
             "Scorecard + Basic AI (reads text): extra measurement": "small-heur",
             "Scorecard + Basic AI (reads text): agreement gate": "small-heur", "All three stacked": "laya-heur+small-heur",
             "Scorecard -> Laya (text prefix)": "laya-scpre", "Scorecard -> Laya (numbers)": "laya-scnum",
             "Scorecard -> Basic AI (reads text) (text prefix)": "small-scpre", "Scorecard -> Basic AI (reads text) (numbers)": "small-scnum",
             "Scorecard -> Laya, per entry": "laya-entry", "Scorecard -> Laya, per entry (edge editor)": "laya-entry"}


def model_info(key):
    if key == "scorecard":
        return {"params": 27, "size_mb": 0.001, "ms_gpu": None, "ms_cpu": 0.05}
    if key == "mlp":
        s = C.jload(os.path.join(FAM, "scores", "mlp", "eval3.json"))
        return {"params": s.get("params"), "size_mb": 0.03, "ms_gpu": None, "ms_cpu": s.get("ms_per_page_cpu")}
    tot = {"params": 0, "size_mb": 0, "ms_gpu": 0, "ms_cpu": 0}
    for k in key.split("+"):
        p = os.path.join(FAM, "models", k + ".json")
        if not os.path.exists(p):
            return {}
        m = C.jload(p)
        sc = C.jload(os.path.join(FAM, "scores", k, "eval3.json"))
        tot["params"] += m.get("params", 0)
        tot["size_mb"] += m.get("size_mb", 0)
        tot["ms_gpu"] += sc.get("ms_per_page_gpu") or 0
        tot["ms_cpu"] += m.get("ms_per_page_cpu") or 0
    return tot


def table(a):
    import score as S
    ev = C.jload(os.path.join(FAM, "evaluate.json"))
    out = {}
    lines = []
    for setname in a.sets.split(","):
        rows_out = []
        for key, info in ev["sets"][setname].items():
            v, mode = key.split(" | ")
            rows = C.jload(os.path.join(C.OUT, "scores_" + setname, info["file"] + ".json"))["rows"]
            ag = S.aggregate(rows)
            mi = model_info(FAMILY_OF.get(v, ""))
            r = {"variant": v, "mode": mode, "pages": len(rows), "exact_typed": ag["page_exact_typed"],
                 "first_last": ag["boundary_exact"], "entries_f1": ag["seg_p_r_f1"][2], "type_acc": ag["type_acc"],
                 "ads_p": ag["sponsored_p_r_f1"][0], "ads_r": ag["sponsored_p_r_f1"][1], "core_f1": ag["core_field_f1"],
                 "dev_top1": ev["dev_top1"].get(v), "errors": info["errors"], "gate": info.get("gate"), **mi}
            rows_out.append(r)
        shipped = os.path.join(C.OUT, "scores_" + setname, "P2-D2-R.json")
        if os.path.exists(shipped):
            ag = C.jload(shipped)["summary"]
            rows_out.append({"variant": "Shipped P2-D2-R (reference)", "mode": "pipeline", "pages": ag["pages"],
                             "exact_typed": ag["page_exact_typed"], "first_last": ag["boundary_exact"],
                             "entries_f1": ag["seg_p_r_f1"][2], "type_acc": ag["type_acc"],
                             "ads_p": ag["sponsored_p_r_f1"][0], "ads_r": ag["sponsored_p_r_f1"][1],
                             "core_f1": ag["core_field_f1"]})
        out[setname] = rows_out
        cols = [("exact_typed", "Page fully right (with types)"), ("first_last", "Main list first+last right"),
                ("entries_f1", "Entries F1"), ("type_acc", "Type accuracy"), ("ads_p", "Ads precision"), ("ads_r", "Ads recall"),
                ("dev_top1", "Dev pick accuracy")]
        for mode in ("alone", "pipeline"):
            rs = [r for r in rows_out if r["mode"] == mode]
            best = {c: max((r.get(c) or 0) for r in rs) for c, _ in cols}
            lines.append(f"\n### {setname} ({'sealed, final' if setname == 'eval3' else 'seen, continuity'}): list picker {mode}"
                         f"{' (no page data)' if mode == 'alone' else ' inside the full pipeline (page data, ad and type rules)'}\n")
            lines.append("| Variant | " + " | ".join(n for _, n in cols) + " | Errors: wrong group / first-last / no candidate | Size | CPU ms | GPU ms |")
            lines.append("|---" * (len(cols) + 5) + "|")
            rs.sort(key=lambda r: (-(r.get("exact_typed") or 0), -(r.get("first_last") or 0)))
            for r in rs:
                cells = []
                for c, _ in cols:
                    x = r.get(c)
                    cells.append("-" if x is None else (f"**{x:.3f}**" if abs(x - best[c]) < 1e-9 else f"{x:.3f}"))
                e = r.get("errors") or {}
                err = f"{e.get('wrong group (right one was a candidate)', 0)} / {e.get('right list, wrong first/last', 0)} / " \
                      f"{e.get('no candidate matched', 0)}" if e else "-"
                size = f"{r['params'] / 1e6:.0f}M params, {r['size_mb']:.0f} MB" if r.get("params", 0) and r["params"] > 1e5 else \
                    (f"{r['params']} weights" if r.get("params") else "-")
                lines.append(f"| {r['variant']} | " + " | ".join(cells) + f" | {err} | {size} | {r.get('ms_cpu') if r.get('ms_cpu') is not None else '-'} | "
                             f"{round(r['ms_gpu']) if r.get('ms_gpu') else '-'} |")
            gl = [r for r in rs if r.get("gate")]
            for r in gl:
                g = r["gate"]
                lines.append(f"\n{r['variant']} ({mode}): answers {g['answered_share']:.0%} of pages, first+last right on "
                             f"{g['answered_boundary']:.0%} of those, fully right with types on {g['answered_exact_typed']:.0%}; "
                             f"flags {g['flagged_share']:.0%} (first+last right on {g['flagged_boundary']:.0%} of the flagged).")
    C.jdump(out, os.path.join(FAM, "table.json"))
    open(os.path.join(FAM, "table.md"), "w", encoding="utf-8").write("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--set", default="train")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--name")
    ap.add_argument("--base", default="laya", choices=["laya", "small"])
    ap.add_argument("--mode", default="heur", choices=["heur", "sc", "scpre"])
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--patience", type=int, default=2)
    ap.add_argument("--micro-batch", type=int, default=4)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--head-lr", type=float, default=None)
    ap.add_argument("--vram-frac", type=float, default=0.45)
    ap.add_argument("--sets", default="eval3,eval2")
    a = ap.parse_args()
    {"data": data, "scorecard": scorecard, "mlp": mlp, "text": text, "evaluate": evaluate, "fused": fused, "table": table, "entry_data": entry_data,
     "entry_train": entry_train, "evaluate_entry": evaluate_entry, "entry_score_dev": entry_score_dev,
     "edge_fit": edge_fit, "evaluate_edge": evaluate_edge}[a.cmd](a)
