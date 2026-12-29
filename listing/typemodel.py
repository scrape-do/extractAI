"""Sponsored/organic type model (CPU): logistic regression over a card's ad cues and its list's cue rates.

  python listing/typemodel.py train  ->  OUT/models/typemodel.json (train split of labels2; dev split reported)
Labels: labels2 items typed "sponsored" (two signals agree) or "organic" (no signal); "unknown" cards are left out.
The labels come from page data and markup only. Because the labels are built from the same kinds of signals, the
model mostly learns how to weigh them (which single signals are enough); it is compared with the rules on dev.
"""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import ads  # noqa: E402

KEYS = ["text", "svg", "img", "url", "attr", "r_text", "r_svg", "r_url", "r_attr", "log_n"]


def list_features(cards, base=""):
    cues = [ads.card_cues(c, base) for c in cards]
    n = max(1, len(cards))
    rate = {k: sum(1 for c in cues if c[k]) / n for k in ("text", "svg", "img", "url", "attr")}
    rows = []
    for c in cues:
        rows.append([float(bool(c["text"])), float(bool(c["svg"])), float(bool(c["img"])), float(bool(c["url"])),
                     float(bool(c["attr"])), rate["text"], rate["svg"], rate["url"], rate["attr"], math.log1p(n) / 5, 1.0])
    return np.array(rows)


def build(labs):
    X, Y = [], []
    for lab in labs:
        raw, meta = C.load_page(lab["pid"], lab.get("sub") or "train_pages")
        doc = C.parse_doc(raw)
        lm = C.by_lid(doc)
        cards = [lm.get(it["lid"]) for it in lab["items"]]
        keep = [(c, it) for c, it in zip(cards, lab["items"]) if c is not None]
        if not keep:
            continue
        F = list_features([c for c, _ in keep], lab["url"])
        for f, (_, it) in zip(F, keep):
            if it.get("type") in ("sponsored", "organic"):
                X.append(f)
                Y.append(1.0 if it["type"] == "sponsored" else 0.0)
    return np.array(X), np.array(Y)


def fit(X, Y, iters=800, lr=0.5, lam=1e-3):
    w = np.zeros(X.shape[1])
    pos, neg = Y.sum(), Y.size - Y.sum()
    sw = np.where(Y > 0.5, min(20.0, neg / max(1.0, pos)), 1.0)
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(X @ w)))
        w -= lr * (X.T @ ((p - Y) * sw) / Y.size + lam * w)
    return w


def train():
    from c_train import is_dev
    d = os.path.join(C.OUT, "labels2")
    labs = [C.jload(os.path.join(d, f)) for f in os.listdir(d) if f.endswith(".json") and not f.startswith("_")]
    tr, dv = [l for l in labs if not is_dev(l["url"])], [l for l in labs if is_dev(l["url"])]
    X, Y = build(tr)
    Xd, Yd = build(dv)
    out = {"keys": KEYS, "train_cards": int(Y.size), "train_sponsored": int(Y.sum()), "dev_cards": int(Yd.size),
           "dev_sponsored": int(Yd.sum())}
    if Y.sum() < 20:
        out["note"] = "too few sponsored training cards; not fitted"
        C.jdump(out, os.path.join(C.OUT, "models", "typemodel.json"))
        print(out)
        return
    w = fit(X, Y)

    def rep(A, B):
        p = 1 / (1 + np.exp(-(A @ w))) >= 0.5
        tp = float((p & (B == 1)).sum()); fp = float((p & (B == 0)).sum()); fn = float((~p & (B == 1)).sum())
        return {"P": round(tp / max(1, tp + fp), 4), "R": round(tp / max(1, tp + fn), 4)}

    def rules(A, B):  # the P2 rule on the same cards: a visible label, a decoded label, an ad URL or a badge image
        p = (A[:, 0] + A[:, 1] + A[:, 2] + A[:, 3]) > 0
        tp = float((p & (B == 1)).sum()); fp = float((p & (B == 0)).sum()); fn = float((~p & (B == 1)).sum())
        return {"P": round(tp / max(1, tp + fp), 4), "R": round(tp / max(1, tp + fn), 4)}
    out.update({"w": w.tolist(), "train": rep(X, Y), "dev": rep(Xd, Yd), "dev_rules": rules(Xd, Yd),
                "weights": {k: round(float(x), 3) for k, x in zip(KEYS + ["bias"], w)}})
    C.jdump(out, os.path.join(C.OUT, "models", "typemodel.json"))
    print({k: v for k, v in out.items() if k != "w"})


def load(path=None):
    m = C.jload(path or os.path.join(C.OUT, "models", "typemodel.json"))
    if "w" not in m:
        return None
    w = np.array(m["w"])
    return lambda F: 1 / (1 + np.exp(-(F @ w)))


if __name__ == "__main__":
    train()
