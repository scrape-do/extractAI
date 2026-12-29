"""Approach B: node tagging (MarkupLM-style sequence labelling) with Laya's encoder (mmBERT-base, from the general Laya checkpoint).

The pruned DOM is written as one token stream, one short string per element ("<tag cls> own text"); the encoder reads it in
1024-token windows and two heads tag each element at its first token:
  item head:  O / ITEM (a main-list card) / ITEM_AD (a sponsored main-list card)
  field head: O / TITLE / URL / PRICE / IMAGE (the element that holds the field)
Decoding: predicted item roots in page order = the main list (nested predictions keep the outer); per card, the
highest-scoring element per field; other fields come from fields.item_fields on the predicted cards.

  python listing/approach_b.py train --labels $LISTING_OUT/labels --sub train_pages --epochs 2
  python listing/run.py B --device cuda       (predict; uses the in-memory weights file models/b_heads.pt + encoder deltas)
"""
import argparse
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

BASE = os.path.join(C.RUN_ROOT, "laya-ml-r5b")
WIN, STRIDE = 1024, 768
ITEM_CLS = ["O", "ITEM", "ITEM_AD"]
FIELD_CLS = ["O", "title", "url", "price", "image"]
MAX_NODES = 6000
CKPT = os.path.join(C.OUT, "models", "b_tagger.pt")


def linearize(doc, with_depth=False):
    """[(lid, string)] (or (lid, string, depth)) for the pruned DOM in page order."""
    body = doc.find("body")
    if body is None:
        return []
    out = []

    def keep(e):
        return isinstance(e.tag, str) and e.tag not in C.SKIP_TAGS and e.get("hidden") is None and \
            "display:none" not in (e.get("style") or "").replace(" ", "")

    stack = [(body, 0)]
    while stack and len(out) < MAX_NODES:
        e, dep = stack.pop()
        if not keep(e):
            continue
        own = C.ws(e.text or "")
        cls = [c for c in (e.get("class") or "").split() if len(c) < 30][:2]
        extra = ""
        if e.tag == "a" and e.get("href"):
            extra = " href"
        elif e.tag == "img":
            extra = " alt=" + C.ws(e.get("alt") or "")[:30]
        s = f"<{e.tag}{(' ' + ' '.join(cls)) if cls else ''}{extra}> {' '.join(own.split()[:8])}"
        out.append((C.lid(e), s.strip(), dep) if with_depth else (C.lid(e), s.strip()))
        kids = [c for c in e if isinstance(c.tag, str)]
        stack.extend((k, dep + 1) for k in reversed(kids))
    return out


def tokenize(nodes, tok):
    enc = tok([s for _, s in nodes], add_special_tokens=False)["input_ids"]
    ids, starts = [], []
    for e in enc:
        starts.append(len(ids))
        ids.extend(e[:24] if e else [tok.unk_token_id or 0])
    return ids, starts


def windows(n_tokens):
    if n_tokens <= WIN:
        return [(0, n_tokens)]
    out, s = [], 0
    while s < n_tokens:
        out.append((s, min(n_tokens, s + WIN)))
        if s + WIN >= n_tokens:
            break
        s += STRIDE
    return out


def load_encoder(device):
    import torch
    from safetensors import safe_open
    from transformers import ModernBertConfig, ModernBertModel, PreTrainedTokenizerFast
    cfg = ModernBertConfig.from_pretrained(os.path.join(BASE, "encoder"))
    cfg._attn_implementation = "sdpa"
    enc = ModernBertModel(cfg)
    sd = {}
    with safe_open(os.path.join(BASE, "model.safetensors"), "pt") as f:
        for k in f.keys():
            if k.startswith("encoder."):
                sd[k[len("encoder."):]] = f.get_tensor(k)
    missing, unexpected = enc.load_state_dict(sd, strict=False)
    tok = PreTrainedTokenizerFast.from_pretrained(os.path.join(BASE, "tokenizer"))
    return enc.to(device), tok, (missing, unexpected)


class Tagger:
    def __init__(self, device="cuda"):
        import torch
        self.torch = torch
        self.device = device
        self.enc, self.tok, _ = load_encoder(device)
        h = self.enc.config.hidden_size
        self.item_head = torch.nn.Linear(h, len(ITEM_CLS)).to(device)
        self.field_head = torch.nn.Linear(h, len(FIELD_CLS)).to(device)

    def parameters(self, train_embeddings=False):
        ps = [p for n, p in self.enc.named_parameters() if train_embeddings or not n.startswith("embeddings.")]
        return ps + list(self.item_head.parameters()) + list(self.field_head.parameters())

    def forward(self, ids):
        torch = self.torch
        x = torch.tensor([ids], device=self.device)
        with torch.autocast(device_type="cuda" if "cuda" in self.device else "cpu", dtype=torch.bfloat16):
            hs = self.enc(input_ids=x, attention_mask=torch.ones_like(x)).last_hidden_state[0]
        return self.item_head(hs.float()), self.field_head(hs.float())

    def save(self, path):
        torch = self.torch
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # only what training changed: encoder layers (embeddings frozen) and the heads, in bf16 (~220 MB)
        sd = {"enc." + k: v.to(torch.bfloat16) for k, v in self.enc.state_dict().items() if not k.startswith("embeddings.")}
        sd.update({"item." + k: v for k, v in self.item_head.state_dict().items()})
        sd.update({"field." + k: v for k, v in self.field_head.state_dict().items()})
        torch.save(sd, path)

    def load(self, path):
        torch = self.torch
        sd = torch.load(path, map_location=self.device)
        self.enc.load_state_dict({k[4:]: v.float() for k, v in sd.items() if k.startswith("enc.")}, strict=False)
        self.item_head.load_state_dict({k[5:]: v for k, v in sd.items() if k.startswith("item.")})
        self.field_head.load_state_dict({k[6:]: v for k, v in sd.items() if k.startswith("field.")})

    def predict_nodes(self, nodes):
        torch = self.torch
        ids, starts = tokenize(nodes, self.tok)
        n = len(nodes)
        item_p = [[0.0] * len(ITEM_CLS) for _ in range(n)]
        field_p = [[0.0] * len(FIELD_CLS) for _ in range(n)]
        seen = [0] * n
        self.enc.eval()
        with torch.no_grad():
            for s, e in windows(len(ids)):
                li, lf = self.forward(ids[s:e])
                pi, pf = torch.softmax(li, -1).cpu().tolist(), torch.softmax(lf, -1).cpu().tolist()
                for j, st in enumerate(starts):
                    if s <= st < e:
                        # a node in the window's overlap is read twice: keep the read with more context (middle)
                        w = min(st - s, e - st) + 1
                        if w > seen[j]:
                            seen[j] = w
                            item_p[j], field_p[j] = pi[st - s], pf[st - s]
        return item_p, field_p


def node_labels(nodes, label):
    lab_item = {it["lid"]: (2 if it["type"] == "sponsored" else 1) for it in label["items"]}
    lab_field = {}
    for it in label["items"]:
        for f, l in it["fields"].items():
            if f in FIELD_CLS:
                lab_field[l] = FIELD_CLS.index(f)
    return [lab_item.get(l, 0) for l, _ in nodes], [lab_field.get(l, 0) for l, _ in nodes]


def _equiv(el):
    """lids of el and of its same-text wrappers above and below (the scorer's item identity)."""
    sigf = lambda e: (C.norm_text(C.text_of(e)), len(e.xpath(".//a[@href]")) + (e.tag == "a"), len(e.xpath(".//img")) + (e.tag == "img"))
    s0 = sigf(el)
    out = {C.lid(el)}
    p = el.getparent()
    while p is not None and p.tag not in ("body", "html") and sigf(p) == s0:
        out.add(C.lid(p))
        p = p.getparent()
    for d in el.iterdescendants():
        if isinstance(d.tag, str) and len(C.text_of(d)) == len(s0[0]) and sigf(d) == s0:
            out.add(C.lid(d))
    return out


def dev_prep(labs, sub, tok):
    out = []
    for lab in labs:
        raw, meta = C.load_page(lab["pid"], sub)
        doc = C.parse_doc(raw)
        nodes = linearize(doc, with_depth=True)
        lm = C.by_lid(doc)
        eq = [_equiv(lm[it["lid"]]) for it in lab["items"] if it["lid"] in lm]
        if len(eq) < 3 or not nodes:
            continue
        out.append(([(l, s) for l, s, _ in nodes], [d for _, _, d in nodes], eq))
    return out


def decode_roots(nodes, depths, ip):
    """Predicted roots in page order; a root inside a kept root's subtree is dropped (keep the outer)."""
    keep, inside_until = [], -1
    for j, p in enumerate(ip):
        if inside_until >= 0 and depths[j] > inside_until:
            continue
        inside_until = -1
        if p[1] + p[2] > 0.5:
            keep.append(nodes[j][0])
            inside_until = depths[j]
    return keep


def dev_score(T, dev):
    tp = npred = ngold = exact = 0
    for nodes, depths, eq in dev:
        ip, _ = T.predict_nodes(nodes)
        roots = decode_roots(nodes, depths, ip)
        used, hit = set(), 0
        for r in roots:
            for k, e in enumerate(eq):
                if k not in used and r in e:
                    used.add(k)
                    hit += 1
                    break
        tp, npred, ngold = tp + hit, npred + len(roots), ngold + len(eq)
        exact += int(hit == len(roots) == len(eq))
    p = tp / npred if npred else 0.0
    r = tp / ngold if ngold else 0.0
    return {"p": round(p, 4), "r": round(r, 4), "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
            "page_exact": round(exact / max(1, len(dev)), 4), "pages": len(dev)}


def train(a):
    import torch
    import guard
    guard.wait_ok(gpu=True, label="B train")
    from c_train import is_dev  # same domain-disjoint split as C: dev pages are not trained on
    labs = [C.jload(os.path.join(a.labels, f)) for f in os.listdir(a.labels) if f.endswith(".json") and not f.startswith("_")]
    dev_labs = [l for l in labs if is_dev(l["url"])]
    labs = [l for l in labs if not is_dev(l["url"])]
    rnd = random.Random(0)
    rnd.shuffle(labs)
    # Windows backs GPU allocations with commit charge: cap the caching allocator (added after the 05:27 freeze)
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    T = Tagger(a.device)
    data = []
    for lab in labs:
        raw, meta = C.load_page(lab["pid"], a.sub)
        doc = C.parse_doc(raw)
        nodes = linearize(doc)
        if not nodes:
            continue
        yi, yf = node_labels(nodes, lab)
        if sum(1 for y in yi if y) < 3:
            continue
        ids, starts = tokenize(nodes, T.tok)
        data.append((ids, starts, yi, yf))
    dev = dev_prep(dev_labs, a.sub, T.tok)
    print(f"B train: {len(data)} pages, dev {len(dev)} pages", flush=True)
    curve, best, bad = [], -1.0, 0
    opt = torch.optim.AdamW(T.parameters(), lr=a.lr, weight_decay=0.01)
    # class weights: item roots and field nodes are rare
    wi = torch.tensor([1.0, 20.0, 40.0], device=a.device)
    wf = torch.tensor([1.0, 15.0, 15.0, 15.0, 15.0], device=a.device)
    steps = 0
    t0 = time.time()
    for ep in range(a.epochs):
        rnd.shuffle(data)
        T.enc.train()
        tot = 0.0
        for ids, starts, yi, yf in data:
            wins = windows(len(ids))
            if len(wins) > a.max_windows:
                # keep windows with labelled nodes plus a sample of the others
                lab_w = [w for w in wins if any(w[0] <= st < w[1] and (yi[j] or yf[j]) for j, st in enumerate(starts))]
                other = [w for w in wins if w not in lab_w]
                wins = lab_w + rnd.sample(other, min(len(other), max(1, a.max_windows - len(lab_w))))
            for s, e in wins:
                pos = [(st - s, j) for j, st in enumerate(starts) if s <= st < e]
                if not pos:
                    continue
                li, lf = T.forward(ids[s:e])
                idx = torch.tensor([p for p, _ in pos], device=a.device)
                ti = torch.tensor([yi[j] for _, j in pos], device=a.device)
                tf = torch.tensor([yf[j] for _, j in pos], device=a.device)
                loss = torch.nn.functional.cross_entropy(li[idx], ti, weight=wi) + \
                    torch.nn.functional.cross_entropy(lf[idx], tf, weight=wf)
                (loss / a.accum).backward()
                steps += 1
                tot += loss.item()
                if steps % a.accum == 0:
                    torch.nn.utils.clip_grad_norm_(T.parameters(), 1.0)
                    opt.step()
                    opt.zero_grad()
                if steps % 200 == 0:
                    print(f"ep {ep} step {steps} loss {tot / 200:.4f} {time.time() - t0:.0f}s "
                          f"vram {torch.cuda.max_memory_allocated() / 1e9:.2f} GB", flush=True)
                    tot = 0.0
                    if os.path.exists(guard.PAUSE):
                        print("gpu.pause: stopping B training (best checkpoint so far is on disk)", flush=True)
                        C.jdump(curve, os.path.join(C.OUT, "scores", "b_curve.json"))
                        return
        d = dev_score(T, dev)
        curve.append({"epoch": ep + 1, "steps": steps, "secs": round(time.time() - t0), **d})
        C.jdump(curve, os.path.join(C.OUT, "scores", "b_curve.json"))
        print("dev", curve[-1], flush=True)
        if d["f1"] > best:
            best, bad = d["f1"], 0
            T.save(CKPT)
            print("saved best", CKPT, flush=True)
        else:
            bad += 1
            if bad >= a.patience:
                print("early stop", flush=True)
                break
    print("done", f"{time.time() - t0:.0f}s best dev f1 {best}", flush=True)


def make(a):
    import lfields as F
    from dom import lca, xpath_of
    import assemble
    T = Tagger(a.device)
    T.load(a.ckpt or CKPT)

    def run(raw, url, entity, doc):
        nodes = linearize(doc)
        if not nodes:
            return {"entity": entity, "lists": [], "pagination": {}}
        ip, fp = T.predict_nodes(nodes)
        lm = C.by_lid(doc)
        roots = [(nodes[j][0], p) for j, p in enumerate(ip) if p[1] + p[2] > 0.5]
        # nested roots: keep the outer one
        rl = {l for l, _ in roots}
        keep = []
        for l, p in roots:
            e = lm.get(l)
            if e is None or any(C.lid(x) in rl for x in e.iterancestors()):
                continue
            keep.append((l, p))
        if not keep:
            return {"entity": entity, "lists": [], "pagination": {}}
        items = [lm[l] for l, _ in keep]
        vals, _ = F.item_fields(items, entity, url)
        # B's own core fields: per card, the best-scoring element for each field
        idx = {l: j for j, (l, _) in enumerate(nodes)}
        out_items = []
        for i, ((l, p), it, v) in enumerate(zip(keep, items, vals), 1):
            sub = [C.lid(e) for e in it.iter() if isinstance(e.tag, str) and C.lid(e) in idx]
            for k, f in enumerate(FIELD_CLS[1:], 1):
                best = max(sub, key=lambda x: fp[idx[x]][k], default=None)
                if best is not None and fp[idx[best]][k] > 0.3:
                    e = lm[best]
                    kind = {"title": "text", "url": "@href", "price": "text", "image": "img"}[f]
                    if f == "url" and e.tag != "a":
                        a_ = e if e.get("href") else next(iter(e.iter("a")), None)
                        e = a_ if a_ is not None else e
                    val = F.read(kind, e, url)
                    if val:
                        v[f] = val
            out_items.append({"lid": l, "position": i, "type": "sponsored" if p[2] > p[1] else "organic",
                              "type_conf": round(max(p[1], p[2]) / max(1e-6, p[1] + p[2]), 3), "fields": v})
        c = lca(items) if len(items) > 1 else items[0].getparent()
        return {"entity": entity, "pagination": {}, "lists": [{"role": "main", "container": {"lid": C.lid(c), "xpath": xpath_of(c)},
                                                               "confidence": None, "items": out_items}]}
    return run


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--labels", default=os.path.join(C.OUT, "labels"))
    ap.add_argument("--sub", default="train_pages")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--accum", type=int, default=8)
    ap.add_argument("--max-windows", type=int, default=12)
    ap.add_argument("--patience", type=int, default=2)
    ap.add_argument("--vram-frac", type=float, default=0.45)
    a = ap.parse_args()
    if a.cmd == "train":
        train(a)
