"""Laya listing: sequences (several choices per sequence) and inference. The model, head and tokenizer are Laya's
(laya.train.load_checkpoint); lserve.py loads them.
Copied by tools/listing_sync.py from scrape-ai/listing/ll_model.py: only the definitions the serving path needs, each
character for character and in source order (6 kept; left out: _RUN, LAYA, SMALL, CKPTS, load, train, save).
"""
import os
import random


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


def sha16(path):
    import hashlib
    h = hashlib.sha256()
    with open(os.path.join(path, "model.safetensors"), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]
