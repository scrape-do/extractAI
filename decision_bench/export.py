"""The questions of recorded traces as rows any model can answer: one line per model call, without the recorded answers
and without any answer key, so the file can go to a rented machine.

  python decision_bench/export.py --traces fresh2-m1.jsonl,ctb-m1.jsonl --out eval_rows.jsonl

  row      {"id": "<trace file name>:<page number>:<call number>", "state": {...}, "questions": {...}, "max_len": 512}
           (the Laya row format without "expected": state and questions are exactly what the engine sent)
  answers  what a predict script writes back, one line per row:
           {"id": ..., "answers": {"<question>": {"choice": "c3", "probabilities": {"c0": 0.01, ..., "none": 0.2}} | {"noul": 0.93}}}
decision_bench/score.py --preds name=<answers file> scores them against the key, which never leaves this PC.
"""
import argparse
import json
import os


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--traces", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    n = q = 0
    with open(a.out, "w", encoding="utf-8", newline="\n") as fo:
        for p in a.traces.split(","):
            tag = os.path.basename(p).replace(".jsonl", "")
            for pi, line in enumerate(open(p, encoding="utf-8")):
                rec = json.loads(line)
                for ci, c in enumerate(rec.get("calls") or []):
                    fo.write(json.dumps({"id": f"{tag}:{pi}:{ci}", "state": c["state"], "questions": c["questions"],
                                         "max_len": c.get("max_len") or 512}, ensure_ascii=False) + "\n")
                    n += 1
                    q += len(c["questions"])
    print(f"EXPORT-OK {n} rows, {q} questions -> {a.out}")


if __name__ == "__main__":
    main()
