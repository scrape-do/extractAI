"""The listing model's promotion gate on a sealed set: candidate against live, the rules of training/listing/gates.json.

  python training/listing/listing_gate.py --live-scores <score.py json of the live model> --cand-scores <same, candidate>
      --gated <the candidate's laya-listing-gated prediction folder for the set> --live-id r1 --cand-id r2-2027q1
      [--gates training/listing/gates.json] --out <round>/gate_<cand-id>.json

Inputs are score.py's per-page rows (`OUT/scores_<set>/<approach>.json`: exact_typed, boundary, tp, n_pred, n_gold,
sp_tp, sp_pred, sp_gold per page) and the gated predictions (`gate_level` per page). Only pages both models were scored
on count. Prints PROMOTE, DO NOT PROMOTE (with the failed rules) and writes a report that
`training/package_model.py promote --gate-report` accepts (decision, live, candidate, sets).
"""
import argparse
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def rows_of(path):
    d = json.load(open(path, encoding="utf-8"))
    return {r["pid"]: r for r in d["rows"]}


def metrics(rows, levels=None):
    n = len(rows)
    tp = sum(r["tp"] for r in rows)
    npred, ngold = sum(r["n_pred"] for r in rows), sum(r["n_gold"] for r in rows)
    p, rc = tp / max(1, npred), tp / max(1, ngold)
    spt, spp, spg = (sum(r[k] for r in rows) for k in ("sp_tp", "sp_pred", "sp_gold"))
    m = {"pages": n, "pages_fully_right": sum(bool(r["exact_typed"]) for r in rows) / max(1, n),
         "first_last_right": sum(bool(r["boundary"]) for r in rows) / max(1, n),
         "entries_f1": 2 * p * rc / max(1e-9, p + rc), "ad_precision": spt / spp if spp else None,
         "ad_recall": spt / spg if spg else None, "ads_flagged": spp}
    if levels is not None:
        ok = [r for r in rows if levels.get(r["pid"]) in ("sure", "likely")]
        m["sure_or_likely_share"] = len(ok) / max(1, n)
        m["sure_or_likely_fully_right"] = sum(bool(r["exact_typed"]) for r in ok) / len(ok) if ok else None
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()}


def paired_ci(a, b, key, n_boot, seed):
    """95% interval of mean(b) - mean(a) over pages resampled together (a, b: rows in the same page order)."""
    rnd = random.Random(seed)
    xs = [int(bool(y[key])) - int(bool(x[key])) for x, y in zip(a, b)]
    n = len(xs)
    boots = sorted(sum(xs[rnd.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return round(sum(xs) / n, 4), round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot) - 1], 4)


def levels_of(folder):
    out = {}
    for f in os.listdir(folder):
        if f.endswith(".json"):
            d = json.load(open(os.path.join(folder, f), encoding="utf-8"))
            out[f[:-5]] = d.get("gate_level") or ("flagged" if d.get("flagged") else None)
    return out


def decide(live, cand, levels, gates):
    R = gates["rules"]
    pids = sorted(set(live) & set(cand))
    a, b = [live[p] for p in pids], [cand[p] for p in pids]
    ml, mc = metrics(a, None), metrics(b, levels)
    fails, sets = [], []
    d, lo, hi = paired_ci(a, b, "exact_typed", R.get("bootstrap", 10000), R.get("seed", 0))
    g = R["pages_fully_right"]
    if not (d > g.get("min_gain", 0.0) and lo > g.get("ci_low_gt", 0.0)):
        fails.append(f"pages fully right: {mc['pages_fully_right']:.3f} vs live {ml['pages_fully_right']:.3f}, "
                     f"delta {d:+.3f}, 95% interval {lo:+.3f} to {hi:+.3f} (must be above 0)")
    sets.append({"set": "pages_fully_right", "cand_pct": round(100 * mc["pages_fully_right"], 2),
                 "live_pct": round(100 * ml["pages_fully_right"], 2), "delta_pts": round(100 * d, 2),
                 "values": {"ci95": [lo, hi], "pages": len(pids)}, "key": "exact_typed"})
    for k in ("first_last_right", "entries_f1", "ad_precision", "ad_recall"):
        r = R.get(k) or {}
        c, l_ = mc.get(k), ml.get(k)
        if c is None or l_ is None or (k == "ad_precision" and (mc["ads_flagged"] or 0) < r.get("min_flagged", 0)):
            sets.append({"set": k, "cand_pct": None, "live_pct": None, "delta_pts": None, "values": {"skipped": "not enough data"}, "key": k})
            continue
        if "min" in r and c < r["min"]:
            fails.append(f"{k}: {c:.3f} under the floor {r['min']}")
        if r.get("vs_live") == "not_below" and c < l_ - r.get("max_drop", 0.0):
            fails.append(f"{k}: {c:.3f} below live {l_:.3f} by more than {r.get('max_drop', 0.0)}")
        sets.append({"set": k, "cand_pct": round(100 * c, 2), "live_pct": round(100 * l_, 2), "delta_pts": round(100 * (c - l_), 2),
                     "values": {}, "key": k})
    for k in ("sure_or_likely_fully_right", "sure_or_likely_share"):
        r, c = R.get(k) or {}, mc.get(k)
        if c is None:
            fails.append(f"{k}: no gated predictions")
            continue
        if "min" in r and c < r["min"]:
            fails.append(f"{k}: {c:.3f} under the floor {r['min']}")
        sets.append({"set": k, "cand_pct": round(100 * c, 2), "live_pct": None, "delta_pts": None, "values": {}, "key": k})
    return ("PROMOTE" if not fails else "DO NOT PROMOTE"), fails, sets, ml, mc


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live-scores", required=True)
    ap.add_argument("--cand-scores", required=True)
    ap.add_argument("--gated", required=True, help="the candidate's laya-listing-gated prediction folder for the set")
    ap.add_argument("--live-id", required=True)
    ap.add_argument("--cand-id", required=True)
    ap.add_argument("--gates", default=os.path.join(HERE, "gates.json"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    gates = json.load(open(a.gates, encoding="utf-8"))
    decision, fails, sets, ml, mc = decide(rows_of(a.live_scores), rows_of(a.cand_scores), levels_of(a.gated), gates)
    rep = {"page_type": gates.get("page_type", "listing_page"), "decision": decision, "live": a.live_id, "candidate": a.cand_id,
           "failed": fails, "sets": sets, "live_metrics": ml, "cand_metrics": mc, "gates": os.path.abspath(a.gates)}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(rep, open(a.out, "w", encoding="utf-8"), indent=1)
    print(json.dumps({"live": ml, "candidate": mc}, indent=1))
    for f in fails:
        print("  FAIL:", f)
    print(f"DECISION: {decision}")
    sys.exit(0 if decision == "PROMOTE" else 1)


if __name__ == "__main__":
    main()
