"""Paired bootstrap over eval pages: 95% intervals per approach and for differences between approaches.

  python listing/bootstrap.py D+Alearn A-learn D [--n 10000]  ->  OUT/scores/bootstrap.json
Pages are resampled with replacement (the same resample for every approach, so differences are paired). Micro
metrics (item P/R/F1, type accuracy, sponsored P/R, core field F1) are recomputed from summed counts per resample.
"""
import argparse
import itertools
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

CORE = ["title", "url", "image", "price", "currency", "rating", "review_count", "badge"]
METRICS = ["boundary", "item_f1", "item_p", "item_r", "page_exact", "page_exact_typed", "type_acc", "sp_p", "sp_r", "core_f1"]


def arrays(a):
    rows = C.jload(os.path.join(C.OUT, "scores" if C.EVAL == "eval1" else "scores_" + C.EVAL, a + ".json"))["rows"]
    rows.sort(key=lambda r: r["pid"])
    f = lambda k: np.array([float(r[k]) for r in rows])
    core = np.array([[sum(r["fields"].get(c, [0, 0, 0])[i] for c in CORE) for i in range(3)] for r in rows], dtype=float)
    return [r["pid"] for r in rows], {"boundary": f("boundary"), "exact": f("exact_items"), "exact_t": f("exact_typed"),
                                      "tp": f("tp"), "np": f("n_pred"), "ng": f("n_gold"), "tok": f("type_ok"), "tn": f("type_n"),
                                      "stp": f("sp_tp"), "sp": f("sp_pred"), "sg": f("sp_gold"),
                                      "ctp": core[:, 0], "cfp": core[:, 1], "cfn": core[:, 2]}


def metrics(x, idx):
    s = lambda k: x[k][idx].sum(axis=-1)
    tp, npred, ngold = s("tp"), s("np"), s("ng")
    p, r = tp / np.maximum(npred, 1), tp / np.maximum(ngold, 1)
    ctp, cfp, cfn = s("ctp"), s("cfp"), s("cfn")
    cp, cr = ctp / np.maximum(ctp + cfp, 1), ctp / np.maximum(ctp + cfn, 1)
    return {"boundary": x["boundary"][idx].mean(axis=-1), "item_p": p, "item_r": r,
            "item_f1": 2 * p * r / np.maximum(p + r, 1e-9), "page_exact": x["exact"][idx].mean(axis=-1),
            "page_exact_typed": x["exact_t"][idx].mean(axis=-1), "type_acc": s("tok") / np.maximum(s("tn"), 1),
            "sp_p": s("stp") / np.maximum(s("sp"), 1), "sp_r": s("stp") / np.maximum(s("sg"), 1),
            "core_f1": 2 * cp * cr / np.maximum(cp + cr, 1e-9)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("approaches", nargs="+")
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--out", default="bootstrap.json")
    a = ap.parse_args()
    data = {}
    pids = None
    for x in a.approaches:
        p, arr = arrays(x)
        assert pids is None or p == pids, "approaches scored on different pages"
        pids = p
        data[x] = arr
    n = len(pids)
    rng = np.random.default_rng(20261111)
    idx = rng.integers(0, n, size=(a.n, n))
    full = np.arange(n)[None, :]
    out = {"pages": n, "resamples": a.n, "approaches": {}, "pairs": {}}
    boot = {}
    for x in a.approaches:
        point = {k: float(v[0]) for k, v in metrics(data[x], full).items()}
        b = metrics(data[x], idx)
        boot[x] = b
        out["approaches"][x] = {k: {"value": round(point[k], 4), "ci95": [round(float(np.percentile(b[k], 2.5)), 4),
                                                                          round(float(np.percentile(b[k], 97.5)), 4)]}
                                for k in METRICS}
    for x, y in itertools.combinations(a.approaches, 2):
        res = {}
        for k in METRICS:
            d = boot[x][k] - boot[y][k]
            pt = out["approaches"][x][k]["value"] - out["approaches"][y][k]["value"]
            res[k] = {"diff": round(pt, 4), "ci95": [round(float(np.percentile(d, 2.5)), 4), round(float(np.percentile(d, 97.5)), 4)],
                      "p_x_better": round(float((d > 0).mean()), 3)}
        for k, key in (("boundary", "boundary"), ("page_exact_typed", "exact_t")):
            wx = int(((data[x][key] == 1) & (data[y][key] == 0)).sum())
            wy = int(((data[y][key] == 1) & (data[x][key] == 0)).sum())
            res[k]["pages_won_lost"] = [wx, wy]
        out["pairs"][f"{x} vs {y}"] = res
    C.jdump(out, os.path.join(C.OUT, "scores", a.out))
    for x in a.approaches:
        print(x, {k: (v["value"], v["ci95"]) for k, v in out["approaches"][x].items()})
    for pr, res in out["pairs"].items():
        print(pr, {k: (v["diff"], v["ci95"], v.get("pages_won_lost")) for k, v in res.items()})


if __name__ == "__main__":
    main()
