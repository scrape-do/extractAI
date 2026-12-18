"""Approach A-learn: a listwise linear ranker over the candidate groups' features, trained on the weak labels.

  python listing/rank.py train [--labels ...] [--sub train_pages]  ->  $LISTING_OUT/models/ranker.json
Per training page: every candidate group; the positive is the group that best matches the labelled cards (IoU >= 0.6
with wrapper equivalence); softmax over the page's groups, L2-regularised, plain gradient descent (numpy).
"""
import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import groups as G  # noqa: E402

KEYS = ["log_n", "mean_len", "cv_len", "link_frac", "links_per_item", "distinct_href", "img_frac", "head_frac", "price_frac",
        "ad_frac", "struct_sim", "depth", "first_pos", "g2", "total_text", "role_words", "neg_words", "in_nav", "in_aside",
        "head_reco", "head_ad", "short_items"]


def vec(f):
    x = [float(f.get(k, 0.0)) for k in KEYS]
    x += [x[0] * x[8], x[0] * x[1], x[10] * x[0], float(f.get("links_per_item", 0) > 0.6)]
    return np.array(x + [1.0])


def same_item(doc_lm, a, b):
    if a == b:
        return True
    ea, eb = doc_lm.get(a), doc_lm.get(b)
    if ea is None or eb is None:
        return False
    if not (any(x is eb for x in ea.iterancestors()) or any(x is ea for x in eb.iterancestors())):
        return False
    return C.norm_text(C.text_of(ea)) == C.norm_text(C.text_of(eb))


def page_rows(lab, sub):
    raw, meta = C.load_page(lab["pid"], lab.get("sub") or sub)
    doc = C.parse_doc(raw)
    lm = C.by_lid(doc)
    gs = G.candidate_groups(doc, meta["url"])
    if len(gs) < 2:
        return None
    gold = [it["lid"] for it in lab["items"]]
    gset = set(gold)
    best, bi = 0.0, None
    for i, g in enumerate(gs):
        gl = g.lids()
        hit = 0
        for l in gl:
            if l in gset or any(same_item(lm, l, x) for x in gold[:300]):
                hit += 1
        iou = hit / (len(gl) + len(gold) - hit)
        if iou > best:
            best, bi = iou, i
    if bi is None or best < 0.6:
        return None
    return np.stack([vec(g.feats) for g in gs]), bi


def train(a):
    files = [f for f in os.listdir(a.labels) if f.endswith(".json") and not f.startswith("_")]
    if a.split == "train":  # phase 2: the dev split stays out of training
        from c_train import is_dev
        files = [f for f in files if not is_dev(C.jload(os.path.join(a.labels, f))["url"])]
    data = []
    miss = 0
    for f in files:
        r = page_rows(C.jload(os.path.join(a.labels, f)), a.sub)
        if r is None:
            miss += 1
        else:
            data.append(r)
    print(f"ranker: {len(data)} pages with a matching candidate group, {miss} without", flush=True)
    d = data[0][0].shape[1]
    X = [x for x, _ in data]
    mu = np.concatenate(X).mean(0)
    sd = np.concatenate(X).std(0) + 1e-6
    mu[-1], sd[-1] = 0.0, 1.0
    w = np.zeros(d)
    lr, lam = 0.5, 1e-3
    for it in range(800):
        grad = lam * w
        loss = 0.0
        for x, y in data:
            z = (x - mu) / sd
            s = z @ w
            s -= s.max()
            p = np.exp(s) / np.exp(s).sum()
            loss -= math.log(p[y] + 1e-12)
            grad += z.T @ (p - np.eye(len(p))[y]) / len(data)
        w -= lr * grad
        if it % 200 == 0:
            acc = sum(int(np.argmax(((x - mu) / sd) @ w) == y) for x, y in data) / len(data)
            print(f"iter {it} loss {loss / len(data):.4f} train top1 {acc:.3f}", flush=True)
    acc = sum(int(np.argmax(((x - mu) / sd) @ w) == y) for x, y in data) / len(data)
    heur = sum(int(y == 0) for x, y in data) / len(data)  # groups come sorted by the heuristic score
    out = {"keys": KEYS, "w": w.tolist(), "mu": mu.tolist(), "sd": sd.tolist(), "train_top1": acc, "heuristic_top1": heur,
           "pages": len(data)}
    name = a.out or ("ranker.json" if a.split == "all" else "ranker_train.json")
    C.jdump(out, os.path.join(C.OUT, "models", name))
    print(f"train top1 {acc:.3f} (heuristic order top1 {heur:.3f})")


def load(path):
    m = C.jload(path)
    w, mu, sd = np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"])
    return lambda f: float(((vec(f) - mu) / sd) @ w)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--labels", default=os.path.join(C.OUT, "labels"))
    ap.add_argument("--sub", default="train_pages")
    ap.add_argument("--split", default="all", choices=["all", "train"])
    ap.add_argument("--out", default=None, help="model file name under OUT/models")
    a = ap.parse_args()
    train(a)
