"""Phase 2 card-validity model: is this card a real entry of its list (not a promo tile, banner, empty slot, notice,
"create alert" card or stray block)? Logistic regression on card features, CPU only.

  python listing/validity.py train   ->  OUT/models/validity.json (train split of the weak labels; dev split reported)
Training cards: the phase-2 pipeline's main-list cards before the validity step, on weak-labelled training pages where
the chosen list overlaps the labelled cards (IoU >= 0.6). A card is valid when it is a labelled card (wrapper-equivalent).
Labels come only from page markup and the sites' own data (train_labels.py).
"""
import math
import os
import re
import statistics
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
from dom import sig, class_tokens, sim  # noqa: E402
from candidates import PRICE_RE  # noqa: E402

BAD_TOK = {"promo", "banner", "teaser", "placeholder", "skeleton", "loading", "loader", "empty", "spacer", "divider", "notice",
           "alert", "cta", "newsletter", "info", "message", "hint", "tip", "survey", "feedback", "marketing", "campaign",
           "editorial", "story", "widget", "hero", "carousel", "slot", "native", "gap", "filler", "upsell"}
KEYS = ["log_text", "text_ratio", "n_links", "has_img", "has_head", "has_price", "same_sig", "struct_sim", "log_desc",
        "desc_ratio", "first", "last", "bad_tok", "distinct_href", "short", "no_link", "img_only"]


def _paths(el, maxn=50):
    s = set()
    for d in el.iter():
        if not isinstance(d.tag, str):
            continue
        p, e = [], d
        while e is not None and e is not el and len(p) < 5:
            p.append(e.tag)
            e = e.getparent()
        s.add("/".join(reversed(p)))
        if len(s) >= maxn:
            break
    return s


class Ctx:
    """Per-list statistics the card features compare against."""

    def __init__(self, cards):
        self.cards = cards
        sigs = [sig(c) for c in cards]
        self.dom_sig = max(set(sigs), key=sigs.count) if sigs else ""
        lens = [len(C.text_of(c, 1000)) for c in cards]
        self.med_len = statistics.median(lens) if lens else 1
        descs = [len(c.xpath(".//*")) for c in cards]
        self.med_desc = statistics.median(descs) if descs else 1
        ref = [c for c in cards if sig(c) == self.dom_sig][:3] or cards[:3]
        self.ref_paths = [_paths(c) for c in ref]
        hrefs = [c.xpath(".//a/@href")[:1] for c in cards]
        self.href_count = {}
        for h in hrefs:
            if h:
                self.href_count[h[0]] = self.href_count.get(h[0], 0) + 1
        self.index = {id(c): i for i, c in enumerate(cards)}


def features(card, ctx):
    t = C.text_of(card, 1000)
    links = card.xpath(".//a[@href]") + ([card] if card.tag == "a" and card.get("href") else [])
    desc = len(card.xpath(".//*"))
    ps = _paths(card)
    ss = [len(ps & r) / max(1, len(ps | r)) for r in ctx.ref_paths] or [0.0]
    toks = class_tokens(card)
    for d in card.xpath("./*")[:3]:
        toks |= class_tokens(d)
    h = card.xpath(".//a/@href")[:1]
    i = ctx.index.get(id(card), -1)
    f = {"log_text": math.log1p(len(t)) / 7, "text_ratio": min(3.0, len(t) / max(1, ctx.med_len)), "n_links": min(10, len(links)) / 10,
         "has_img": float(bool(card.xpath(".//img")) or card.tag == "img"),
         "has_head": float(bool(card.xpath(".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"))), "has_price": float(bool(PRICE_RE.search(t[:400]))),
         "same_sig": float(sig(card) == ctx.dom_sig), "struct_sim": max(ss), "log_desc": math.log1p(desc) / 7,
         "desc_ratio": min(3.0, desc / max(1, ctx.med_desc)), "first": float(i == 0), "last": float(i == len(ctx.cards) - 1),
         "bad_tok": float(bool(toks & BAD_TOK)), "distinct_href": float(bool(h) and ctx.href_count.get(h[0], 0) == 1),
         "short": float(len(t) < 15), "no_link": float(not links), "img_only": float(len(t) < 3 and bool(card.xpath(".//img")))}
    return f


def vec(f):
    return np.array([f[k] for k in KEYS] + [1.0])


class Model:
    def __init__(self, path):
        m = C.jload(path)
        self.w, self.mu, self.sd = np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"])
        self._ctx = (None, None)

    def __call__(self, card, cards):
        if self._ctx[0] is not cards:
            self._ctx = (cards, Ctx(cards))
        z = (vec(features(card, self._ctx[1])) - self.mu) / self.sd
        return float(1 / (1 + math.exp(-float(z @ self.w))))


def load(path=None):
    return Model(path or os.path.join(C.OUT, "models", "validity.json"))


def build_rows(labs, sub):
    import groups as G
    import assemble2
    import rank
    from rank import same_item
    rk = rank.load(os.path.join(C.OUT, "models", os.environ.get("VALIDITY_RANKER", "ranker_train.json")))
    X, Y, P = [], [], []
    for lab in labs:
        raw, meta = C.load_page(lab["pid"], lab.get("sub") or sub)
        doc = C.parse_doc(raw)
        lm = C.by_lid(doc)
        gs = G.candidate_groups(doc, lab["url"])
        if not gs:
            continue
        for g in gs:
            g.score = rk(g.feats)
        gs.sort(key=lambda g: -g.score)
        cards = assemble2.main_cards(gs[0], gs)
        gold = [it["lid"] for it in lab["items"]]
        gset = set(gold)
        hit = [any(C.lid(c) == x or same_item(lm, C.lid(c), x) for x in gold[:400]) if C.lid(c) not in gset else True for c in cards]
        if not cards or sum(hit) / (len(cards) + len(gold) - sum(hit)) < 0.6:
            continue
        ctx = Ctx(cards)
        for c, y in zip(cards, hit):
            X.append(vec(features(c, ctx)))
            Y.append(float(y))
            P.append(lab["pid"])
    return np.array(X), np.array(Y), P


def fit(X, Y, iters=600, lr=0.5, lam=1e-3):
    mu, sd = X.mean(0), X.std(0) + 1e-6
    mu[-1], sd[-1] = 0.0, 1.0
    Z = (X - mu) / sd
    w = np.zeros(Z.shape[1])
    n_pos, n_neg = float(Y.sum()), float(Y.size - Y.sum())
    sw = np.where(Y > 0.5, 1.0, min(10.0, n_pos / max(1.0, n_neg)))  # invalid cards are rare: weight them up
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Z @ w)))
        w -= lr * (Z.T @ ((p - Y) * sw) / Y.size + lam * w)
    return w, mu, sd


def train():
    import random
    from c_train import is_dev
    d = os.path.join(C.OUT, os.environ.get("VALIDITY_LABELS", "labels"))
    labs = [C.jload(os.path.join(d, f)) for f in os.listdir(d) if f.endswith(".json") and not f.startswith("_")]
    tr = [l for l in labs if not is_dev(l["url"])]
    dv = [l for l in labs if is_dev(l["url"])]
    X, Y, _ = build_rows(tr, "train_pages")
    Xd, Yd, _ = build_rows(dv, "train_pages")
    w, mu, sd = fit(X, Y)
    pred = lambda A: 1 / (1 + np.exp(-(((A - mu) / sd) @ w)))
    def rep(A, B):
        p = pred(A) >= 0.5
        tp = float(((p == 1) & (B == 1)).sum()); fp = float(((p == 1) & (B == 0)).sum()); fn = float(((p == 0) & (B == 1)).sum())
        tn = float(((p == 0) & (B == 0)).sum())
        return {"cards": int(B.size), "invalid": int((B == 0).sum()), "acc": round((tp + tn) / max(1, B.size), 4),
                "invalid_recall": round(tn / max(1, tn + fp), 4), "valid_kept": round(tp / max(1, tp + fn), 4)}
    out = {"keys": KEYS, "w": w.tolist(), "mu": mu.tolist(), "sd": sd.tolist(), "train": rep(X, Y), "dev": rep(Xd, Yd),
           "weights": {k: round(float(x), 3) for k, x in zip(KEYS + ["bias"], w)}}
    C.jdump(out, os.path.join(C.OUT, "models", os.environ.get("VALIDITY_OUT", "validity.json")))
    print("train", out["train"], "\ndev", out["dev"], "\nweights", out["weights"])


if __name__ == "__main__":
    train()
