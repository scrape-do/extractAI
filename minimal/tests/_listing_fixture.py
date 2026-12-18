"""A listing model folder for the tests, made of invented numbers: no trained file is needed or shipped.

  scorecard()            a hand-set scorecard (repeated cards with links, images and prices win; navigation loses)
  make_folder(path)      ranker.json, scorecard.json, decode.json, gate.json, fnet.safetensors (random, seeded),
                         model_card.json, smoke.html, smoke.json; no Laya checkpoint
  entry(path)            the manifest entry of that folder (sha256 of every file; the weights' digest is invented,
                         as the folder has none)
  fake_predict(...)      stands in for ll_model.predict: a "Laya" that reads the card texts of the smoke page and
                         answers them correctly, so the whole rules+laya path runs without torch weights
"""
import hashlib
import json
import os
import shutil

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SMOKE_HTML = os.path.join(HERE, "smoke", "listing_page.html")
SMOKE_JSON = os.path.join(HERE, "smoke", "listing_page.json")
FNET_IN = 31  # the measurements net's input size (ll_feat's card measurements)
CHECKS = ["final=hidden", "types=rules", "net", "sib", "plain", "no-clash", "one-box"]
P = {"tq": 0.0, "te_in": 0.15, "te_out": 0.97, "te_diff": 0.0, "smooth": 0.6, "edge": 0.0, "mix": 0.3, "ta": 0.7,
     "types": "laya", "blocks": "laya", "ts": 0.5, "tcons": 0.9}


def quiet():
    """The copied research code reads its JSON files without closing them by hand; keep that out of the test output."""
    import warnings
    warnings.filterwarnings("ignore", category=ResourceWarning)


def scorecard():
    keys = ["log_n", "mean_len", "cv_len", "link_frac", "links_per_item", "distinct_href", "img_frac", "head_frac", "price_frac",
            "ad_frac", "struct_sim", "depth", "first_pos", "g2", "total_text", "role_words", "neg_words", "in_nav", "in_aside",
            "head_reco", "head_ad", "short_items"]
    w = dict(log_n=1.0, link_frac=1.0, distinct_href=0.5, img_frac=1.5, price_frac=1.0, struct_sim=1.0, in_nav=-2.0,
             in_aside=-1.0, head_reco=-1.0, short_items=-1.0)
    return {"keys": keys, "w": [w.get(k, 0.0) for k in keys] + [0.0] * 5, "mu": [0.0] * 27, "sd": [1.0] * 27}


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _dump(obj, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=1)


def make_folder(path, fnet_in=FNET_IN):
    import torch
    from safetensors.torch import save_file
    os.makedirs(path, exist_ok=True)
    _dump(scorecard(), os.path.join(path, "ranker.json"))
    _dump(scorecard(), os.path.join(path, "scorecard.json"))
    _dump({"P": P, "mode": "edit", "adrule_front": True, "round": "test", "max_len": 1536}, os.path.join(path, "decode.json"))
    _dump({"kind": "votes", "name": "test", "checks": CHECKS, "cut": 6, "cut_sure": 7,
           "conf": {str(i): (0.16 if i < 5 else 0.5 if i == 5 else 0.87 if i == 6 else 0.91) for i in range(8)}},
          os.path.join(path, "gate.json"))
    torch.manual_seed(7)
    net = torch.nn.Sequential(torch.nn.Linear(fnet_in, 96), torch.nn.GELU(), torch.nn.Dropout(0.1), torch.nn.Linear(96, 96),
                              torch.nn.GELU(), torch.nn.Linear(96, 3))
    t = {k: v.detach().contiguous() for k, v in net.state_dict().items()}
    t["mu"], t["sd"] = torch.zeros(fnet_in), torch.ones(fnet_in)
    save_file(t, os.path.join(path, "fnet.safetensors"))
    shutil.copyfile(SMOKE_HTML, os.path.join(path, "smoke.html"))
    with open(SMOKE_JSON, encoding="utf-8") as f:
        case = json.load(f)
    case["html_file"] = "smoke.html"
    _dump(case, os.path.join(path, "smoke.json"))
    _dump({"model_id": os.path.basename(path), "page_type": "listing_page", "kind": "listing", "sealed_test": None},
          os.path.join(path, "model_card.json"))
    return path


def entry(path, weights_sha="c" * 64):
    files = {}
    for root, _dirs, names in os.walk(path):
        for fn in names:
            rel = os.path.relpath(os.path.join(root, fn), path).replace(os.sep, "/")
            if rel != "model.safetensors":
                files[rel] = sha256_file(os.path.join(root, fn))
    w = os.path.join(path, "model.safetensors")
    return {"kind": "listing", "sha256": sha256_file(w) if os.path.exists(w) else weights_sha, "files": files,
            "trained": "2026-11-12"}


def smoke_page():
    with open(SMOKE_HTML, encoding="utf-8") as f:
        html = f.read()
    with open(SMOKE_JSON, encoding="utf-8") as f:
        case = json.load(f)
    return html, case


SEEN = []  # every sequence the fake model was shown (the tests read it for the masking checks)
MAIN_MARK = "Trailrunner 2"  # a text of the first card of the page's main list (the smoke page's first product)


def fake_predict(model, tok, rows, max_len, device, budget=24000, amp=True):
    """ll_model.predict's answer shape: per row, a probability list per set."""
    out = []
    for r in rows:
        SEEN.append(r)
        res = []
        if r["meta"]["kind"] == "g":   # the blocks question: the block holding MAIN_MARK is the main list; every block "other"
            for si, s in enumerate(r["sets"]):
                p = [0.01] * len(s)
                hit = next((i for i, o in enumerate(s) if MAIN_MARK in r["opts"][o]), len(s) - 1) if si == 0 else len(s) - 1
                p[hit] = 1 - 0.01 * (len(s) - 1)
                res.append(p)
        else:                          # a window of cards: [organic, ad, not] per card, then first and last
            nw = r["meta"]["b"] - r["meta"]["a"]
            texts = [r["opts"][s[0]] for s in r["sets"][:nw]]
            for t in texts:
                res.append([0.02, 0.97, 0.01] if "Sponsored" in t else [0.01, 0.01, 0.98] if "Free shipping" in t
                           else [0.97, 0.02, 0.01])
            for mark in ("Trailrunner 2", "Alder Night Runner"):
                p = [0.01] * (nw + 1)
                hit = next((i for i, t in enumerate(texts) if mark in t), nw)
                p[hit] = 1 - 0.01 * nw
                res.append(p)
        out.append(res)
    return out
