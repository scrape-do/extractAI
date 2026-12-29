"""Laya listing: sequences, training and inference.

The sequence layout is Laya's own: [CLS] choice question: <instructions> [SEP] [MASK] option ... [SEP] state [SEP]; the
model, head and scorer are Laya's (laya.common.DecisionModel), started from the general Laya checkpoint. Two things differ from
laya.train, both needed for list pages:
- options are not cut at 48 tokens (a candidate block or a card needs about 100 to be described with the scorecard's
  view), so the sequences are built here;
- one sequence can carry several choices at once ("sets" of option markers, a softmax and a cross-entropy per set):
  the main-list choice plus one role choice per block, or one 3-way choice per card of a window plus the first/last
  entry choices. Each set is a plain "choose among options"; packing them keeps a card next to its neighbours and makes
  a pass over a page about 5 times cheaper than one sequence per card.
A row: {"ins", "opts": [text], "caps": [max tokens], "state", "sets": [[option index]], "y": [index in set or -1]}.
"""
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
LAYA = os.path.join(_RUN, "laya-ml-r5b")
SMALL = os.path.join(_RUN, "models", "mmbert-small")
CKPTS = os.path.join(os.environ.get("LISTING_RUN", os.path.join(_RUN, "listing")), "models")


def load(base="laya", ckpt=None):
    """(model, tok, cfg). base: laya (the general checkpoint) or small (mmBERT-small with a fresh Laya head); ckpt: a saved checkpoint dir."""
    import laya.train as LT
    if ckpt:
        return LT.load_checkpoint(ckpt)
    if base == "laya":
        return LT.load_checkpoint(LAYA)
    import fam
    return fam.load_text_model("small")


def encode_rows(tok, rows, max_len):
    """Token ids and marker positions for every row (batched tokenizer calls)."""
    texts, where = [], []
    for ri, r in enumerate(rows):
        texts.append("choice question: " + r["ins"].replace(tok.mask_token, " "))
        where.append((ri, "ins", 0))
        for oi, o in enumerate(r["opts"]):
            texts.append(" " + o.replace(tok.mask_token, " "))
            where.append((ri, "opt", oi))
        texts.append(r["state"].replace(tok.mask_token, " "))
        where.append((ri, "state", 0))
    ids_all = []
    for i in range(0, len(texts), 4096):
        ids_all += tok(texts[i:i + 4096], add_special_tokens=False)["input_ids"]
    per = [dict(ins=None, opts={}, state=None) for _ in rows]
    for (ri, kind, oi), ids in zip(where, ids_all):
        if kind == "opt":
            per[ri]["opts"][oi] = ids
        else:
            per[ri][kind] = ids
    out = []
    for r, p in zip(rows, per):
        ids = [tok.cls_token_id] + p["ins"][:80] + [tok.sep_token_id]
        markers = []
        for oi in range(len(r["opts"])):
            markers.append(len(ids))
            ids.append(tok.mask_token_id)
            ids.extend(p["opts"][oi][:r["caps"][oi]])
        ids.append(tok.sep_token_id)
        room = max(0, max_len - len(ids) - 1)
        ids = ids + p["state"][:room] + [tok.sep_token_id]
        if len(ids) > max_len:  # options alone are too long: cut (markers beyond the cut are dropped by the caller's guard)
            ids = ids[:max_len]
        out.append({"ids": ids, "markers": [m for m in markers if m < max_len], "n_opts": len(r["opts"])})
    return out


def collate(encs, rows, pad_id, device):
    import torch
    n, L = len(encs), max(len(e["ids"]) for e in encs)
    K = max(len(e["markers"]) for e in encs)
    S = max(len(r["sets"]) for r in rows)
    M = max(len(s) for r in rows for s in r["sets"])
    ids = torch.full((n, L), pad_id, dtype=torch.long)
    att = torch.zeros((n, L), dtype=torch.long)
    mpos = torch.zeros((n, K), dtype=torch.long)
    mmask = torch.zeros((n, K), dtype=torch.bool)
    sidx = torch.zeros((n, S, M), dtype=torch.long)
    smask = torch.zeros((n, S, M), dtype=torch.bool)
    sy = torch.full((n, S), -1, dtype=torch.long)
    for i, (e, r) in enumerate(zip(encs, rows)):
        ids[i, :len(e["ids"])] = torch.tensor(e["ids"])
        att[i, :len(e["ids"])] = 1
        k = len(e["markers"])
        mpos[i, :k] = torch.tensor(e["markers"])
        mmask[i, :k] = True
        for si, s in enumerate(r["sets"]):
            ok = [o for o in s if o < k]
            if len(ok) != len(s):
                continue  # a cut sequence: this set is not scored
            sidx[i, si, :len(s)] = torch.tensor(s)
            smask[i, si, :len(s)] = True
            y = r["y"][si] if r.get("y") else -1
            sy[i, si] = y if y is not None else -1
    return {k: v.to(device) for k, v in dict(ids=ids, att=att, mpos=mpos, mmask=mmask, sidx=sidx, smask=smask, sy=sy).items()}


def forward_sets(model, b, amp):
    """Log-probabilities per set: [n, S, M] (masked options at -inf-like)."""
    import torch
    qt = torch.zeros(b["ids"].shape[0], dtype=torch.long, device=b["ids"].device)
    with torch.autocast(b["ids"].device.type, dtype=torch.float16, enabled=amp):
        logits, _ = model(b["ids"], b["att"], b["mpos"], b["mmask"], qt)
    logits = logits.float()
    g = torch.gather(logits[:, None, :].expand(-1, b["sidx"].shape[1], -1), 2, b["sidx"])
    g = g.masked_fill(~b["smask"], -1e4)
    return torch.log_softmax(g, -1)


def batches(encs, budget, shuffle, rng=None):
    """Indices grouped into micro-batches of similar length under a padded-token budget."""
    order = sorted(range(len(encs)), key=lambda i: len(encs[i]["ids"]))
    out, cur, mx = [], [], 0
    for i in order:
        l = len(encs[i]["ids"])
        if cur and max(mx, l) * (len(cur) + 1) > budget:
            out.append(cur)
            cur, mx = [], 0
        cur.append(i)
        mx = max(mx, l)
    if cur:
        out.append(cur)
    if shuffle:
        (rng or random).shuffle(out)
    return out


def predict(model, tok, rows, max_len, device, budget=24000, amp=True):
    """Per row: [probabilities per set] (lists), in row order."""
    import torch
    if not rows:
        return []
    encs = encode_rows(tok, rows, max_len)
    out = [None] * len(rows)
    model.eval()
    with torch.no_grad():
        for bi in batches(encs, budget, False):
            b = collate([encs[i] for i in bi], [rows[i] for i in bi], tok.pad_token_id, device)
            lp = forward_sets(model, b, amp).exp().cpu().numpy()
            sm = b["smask"].cpu().numpy()
            for j, i in enumerate(bi):
                out[i] = [[float(x) for x in lp[j, si, :len(s)]] if sm[j, si, 0] else None for si, s in enumerate(rows[i]["sets"])]
    return out


def train(model, tok, make_rows, max_len, device, epochs=2, enc_lr=2.5e-5, head_lr=1e-4, budget=6000, accum=4, seed=0,
          on_epoch=None, log=print, warm=0.06, class_w=None, grad_ckpt=True):
    """make_rows(epoch) -> rows of that epoch (pages re-sample their windows every epoch)."""
    import torch
    torch.manual_seed(seed)
    rng = random.Random(seed)
    for n, p in model.named_parameters():
        if "tok_embeddings" in n:
            p.requires_grad_(False)
    if grad_ckpt and hasattr(model.encoder, "gradient_checkpointing_enable"):
        model.encoder.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    elif hasattr(model.encoder, "gradient_checkpointing_disable"):
        model.encoder.gradient_checkpointing_disable()
    model.head_checkpointing = bool(grad_ckpt)
    model.to(device).train()
    groups = [{"params": [p for n, p in model.named_parameters() if n.startswith("encoder.") and p.requires_grad], "lr": enc_lr},
              {"params": [p for n, p in model.named_parameters() if not n.startswith("encoder.") and p.requires_grad], "lr": head_lr}]
    opt = torch.optim.AdamW(groups, weight_decay=0.01)
    rows0 = make_rows(0)
    encs0 = encode_rows(tok, rows0, max_len)
    n_b = len(batches(encs0, budget, False))
    total = max(1, math.ceil(n_b / accum) * epochs)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / max(1, warm * total)) *
                                              (0.5 * (1 + math.cos(math.pi * min(1.0, s / total))) * 0.97 + 0.03))
    scaler = torch.amp.GradScaler("cuda")
    params = [p for g in groups for p in g["params"]]
    hist = []
    for ep in range(epochs):
        rows = rows0 if ep == 0 else make_rows(ep)
        encs = encs0 if ep == 0 else encode_rows(tok, rows, max_len)
        bl = batches(encs, budget, True, rng)
        t0, tot, n_st, n_seq = time.time(), 0.0, 0, 0
        model.train()
        opt.zero_grad(set_to_none=True)
        for k, bi in enumerate(bl):
            b = collate([encs[i] for i in bi], [rows[i] for i in bi], tok.pad_token_id, device)
            lp = forward_sets(model, b, True)
            y = b["sy"]
            merged = y == -2  # an entry of unknown type (weak pages): organic or sponsored, the loss is on their sum
            ok = (y >= 0) | merged
            nll = -torch.gather(lp, 2, y.clamp(min=0)[:, :, None]).squeeze(-1)
            nll = torch.where(merged, -torch.logsumexp(lp[:, :, :2], -1), nll)
            w = ok.float()
            sw = torch.ones_like(w)
            for j, i in enumerate(bi):
                if rows[i].get("sw"):
                    k_ = min(len(rows[i]["sw"]), sw.shape[1])
                    sw[j, :k_] = torch.tensor(rows[i]["sw"][:k_], device=w.device)
            w = w * sw
            loss = (nll * w).sum() / w.sum().clamp(min=1.0)
            scaler.scale(loss / accum).backward()
            n_st += 1
            n_seq += len(bi)
            tot += loss.item()
            if n_st % accum == 0 or k == len(bl) - 1:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                scaler.step(opt)
                scaler.update()
                sched.step()
                opt.zero_grad(set_to_none=True)
            if n_st % 200 == 0:
                log(f"  epoch {ep + 1}/{epochs} batch {n_st}/{len(bl)} loss {tot / n_st:.4f} {n_seq / (time.time() - t0):.1f} seq/s")
        hist.append({"epoch": ep + 1, "loss": round(tot / max(1, n_st), 4), "seqs": n_seq, "minutes": round((time.time() - t0) / 60, 1)})
        log(f"epoch {ep + 1}/{epochs}: {hist[-1]}")
        if on_epoch is not None and on_epoch(ep, hist[-1]) is False:
            break
    model.eval()
    return hist


def save(model, tok, cfg, name, max_len):
    import laya.train as LT
    out = os.path.join(CKPTS, name)
    LT.save_checkpoint(model, tok, dict({k: v for k, v in cfg.items() if k not in ("training", "temperature")},
                                        max_len=max_len, fine_tuned=True), out)
    return out


def sha16(path):
    import hashlib
    h = hashlib.sha256()
    with open(os.path.join(path, "model.safetensors"), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]
