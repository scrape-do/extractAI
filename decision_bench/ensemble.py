"""The answers two or more arms would give together: their probabilities averaged question by question. Nothing is
trained; it shows what serving several models side by side would be worth before paying for it.

  python decision_bench/ensemble.py --out <round>/results/ens/out/<name> a=<answers.jsonl> b=<answers.jsonl> [c=...]

Writes answers.jsonl and a report.json whose cost figures are the sums of the members' (every member answers every
question). Members must have answered the same questions with the same options.
"""
import argparse
import json
import os


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("members", nargs="+", help="name=answers.jsonl")
    a = ap.parse_args()
    names, files = zip(*(m.split("=", 1) for m in a.members))
    data = [{json.loads(l)["id"]: json.loads(l)["answers"] for l in open(f, encoding="utf-8")} for f in files]
    os.makedirs(a.out, exist_ok=True)
    n = 0
    with open(os.path.join(a.out, "answers.jsonl"), "w", encoding="utf-8", newline="\n") as fo:
        for rid, first in data[0].items():
            out = {}
            for q, v in first.items():
                others = [(d.get(rid) or {}).get(q) for d in data[1:]]
                if any(o is None for o in others):
                    continue
                if "noul" in v:
                    out[q] = {"noul": round(sum([v["noul"]] + [o["noul"] for o in others]) / len(data), 5)}
                else:
                    keys = list(v.get("probabilities") or {})
                    if not keys or any(set(o.get("probabilities") or {}) != set(keys) for o in others):
                        continue
                    p = {k: sum([v["probabilities"][k]] + [o["probabilities"][k] for o in others]) / len(data) for k in keys}
                    best = max(keys, key=lambda k: p[k])
                    out[q] = {"choice": best, "confidence": round(p[best], 5), "probabilities": {k: round(x, 5) for k, x in p.items()}}
                n += 1
            fo.write(json.dumps({"id": rid, "answers": out}, ensure_ascii=False) + "\n")
    reps = []
    for f in files:
        rp = os.path.join(os.path.dirname(f), "report.json")
        reps.append(json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {})
    rep = {"arm": os.path.basename(os.path.normpath(a.out)), "members": list(names),
           "eval_ms_per_row": round(sum(r.get("eval_ms_per_row") or 0 for r in reps), 1),
           "train_seconds": sum(r.get("train_seconds") or 0 for r in reps),
           "parameters_m": sum(r.get("parameters_m") or 0 for r in reps)}
    json.dump(rep, open(os.path.join(a.out, "report.json"), "w", encoding="utf-8"), indent=1)
    print(f"ENSEMBLE-OK {len(names)} members, {n} questions -> {a.out}")


if __name__ == "__main__":
    main()
