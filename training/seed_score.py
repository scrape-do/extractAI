"""Score a bench/run.py output against a round's task labels, with the noise from a bootstrap over SHOPS.

The gate (eval_gate.py) scores the 9 fields of bench/score_gold.FIELDS with score_gold.match and puts a paired bootstrap
over pages on deltas. This adds what a single model's yardstick needs: right / wrong / empty overall and per field, and
the half-width of the 90% interval when whole shops are resampled (pages of one shop are not independent).

  python training/seed_score.py --tasks <R>/tasks/test.jsonl --preds bench/results/laya-laya-<tag>.jsonl \
      [--out <R>/baseline/test.json] [--b 2000] [--target 1.0]
"""
import argparse
import collections
import json
import math
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

lib.add_paths()
import score_gold  # noqa: E402

URL_HEAD = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')


def load_truth(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        t = json.loads(line)
        out[t["url"]] = t["truth"]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--preds", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--b", type=int, default=2000)
    ap.add_argument("--target", type=float, default=1.0, help="wanted 90%% half-width, points")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--truth-fix", default="", help="json {url: {field: new value or null}}: corrected labels applied "
                                                     "before scoring (null removes the field from the page's truth)")
    a = ap.parse_args()
    truth = load_truth(a.tasks)
    fixed = 0
    if a.truth_fix:
        for u, fields in json.load(open(a.truth_fix, encoding="utf-8")).items():
            if u not in truth:
                continue
            for f, v in fields.items():
                if v is None:
                    truth[u].pop(f, None)
                else:
                    truth[u][f] = v
                fixed += 1
    preds = {r["url"]: (r.get("pred") or {}) for r in lib.read_jsonl(a.preds)}
    gate_fields = score_gold.FIELDS_BY_TYPE["ecommerce_product"]
    extra_fields = sorted({f for t in truth.values() for f in t} - set(gate_fields))
    per_field = {f: collections.Counter() for f in gate_fields + extra_fields}
    shop = collections.defaultdict(lambda: [0, 0])   # gate fields: right, shown
    missing_pred = errors = 0
    for u, t in truth.items():
        p = preds.get(u)
        if p is None:
            missing_pred += 1
            p = {}
        if p.get("error"):
            errors += 1
        got_all = p.get("fields") or {}
        d = lib.domain(u)
        for f in gate_fields + extra_fields:
            want = t.get(f)
            if want is None:
                continue
            m = score_gold.match(f, got_all.get(f), want, {})
            per_field[f]["shown"] += 1
            per_field[f]["right" if m else "empty" if m is None else "wrong"] += 1
            if f in gate_fields:
                shop[d][1] += 1
                shop[d][0] += bool(m)
    tot = collections.Counter()
    for f in gate_fields:
        tot.update(per_field[f])
    acc = 100.0 * tot["right"] / (tot["shown"] or 1)
    shops = sorted(shop)
    rnd = random.Random(a.seed)
    sims = []
    for _ in range(a.b):
        s = [shops[rnd.randrange(len(shops))] for _ in shops]
        r = sum(shop[x][0] for x in s)
        n = sum(shop[x][1] for x in s) or 1
        sims.append(100.0 * r / n)
    sims.sort()
    lo, hi = sims[int(0.05 * a.b)], sims[int(0.95 * a.b) - 1]
    hw = (hi - lo) / 2
    need = math.ceil(len(shops) * (hw / a.target) ** 2) if hw > a.target else None
    res = {"tasks": a.tasks, "preds": a.preds, "truth_fix": a.truth_fix or None, "labels_fixed": fixed, "pages": len(truth), "shops": len(shops), "missing_predictions": missing_pred,
           "errors": errors, "gate_fields": gate_fields, "values": tot["shown"],
           "right_pct": round(acc, 2), "wrong_pct": round(100.0 * tot["wrong"] / (tot["shown"] or 1), 2),
           "empty_pct": round(100.0 * tot["empty"] / (tot["shown"] or 1), 2),
           "ci90_by_shop": [round(lo, 2), round(hi, 2)], "half_width_pts": round(hw, 2), "bootstrap": a.b,
           "target_half_width": a.target, "shops_needed_for_target": need,
           "per_field": {f: {"shown": c["shown"], "right_pct": round(100.0 * c["right"] / (c["shown"] or 1), 1),
                             "wrong_pct": round(100.0 * c["wrong"] / (c["shown"] or 1), 1),
                             "empty_pct": round(100.0 * c["empty"] / (c["shown"] or 1), 1),
                             "in_gate": f in gate_fields} for f, c in per_field.items() if c["shown"]}}
    print(f"{res['pages']} pages, {res['shops']} shops, {res['values']} labelled values (gate fields)")
    print(f"right {res['right_pct']}%  wrong {res['wrong_pct']}%  empty {res['empty_pct']}%  "
          f"90% interval by shop [{lo:.2f}, {hi:.2f}] = +/- {hw:.2f} pts" + (f"; ~{need} shops for +/- {a.target}" if need else ""))
    print("| field | in gate | shown | right | wrong | empty |\n|---|---|---:|---:|---:|---:|")
    for f, v in res["per_field"].items():
        print(f"| {f} | {'yes' if v['in_gate'] else 'no'} | {v['shown']} | {v['right_pct']}% | {v['wrong_pct']}% | {v['empty_pct']}% |")
    if a.out:
        lib.write_json(a.out, res)


if __name__ == "__main__":
    main()
