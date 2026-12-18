"""Answer exported questions with a Laya checkpoint, using whichever `laya` package the interpreter finds first
(PYTHONPATH can put another version in front of the installed one). The serving stack is part of what is measured.

  python decision_bench/answer_laya.py --model <checkpoint dir> --eval eval_rows.jsonl --out answers.jsonl [--only ctb-m1,fresh2-m1]

Writes the answers file decision_bench/score.py --preds reads, and prints the versions in use and the time per call.
Run it through listing/guard.py gpu-run.
"""
import argparse
import json
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--eval", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma list of trace names: answer only their rows")
    ap.add_argument("--max-len", type=int, default=0, help="answer every row with this token budget instead of the row's own")
    a = ap.parse_args()
    import importlib.metadata as md
    import torch
    import transformers
    import laya
    only = tuple(x + ":" for x in a.only.split(",") if x)
    rows = [json.loads(l) for l in open(a.eval, encoding="utf-8")]
    if only:
        rows = [r for r in rows if r["id"].startswith(only)]
    agent = laya.load(a.model)
    if rows:
        agent.predict(rows[0]["state"], rows[0]["questions"], max_len=a.max_len or rows[0].get("max_len") or 512)
    t0 = time.time()
    with open(a.out, "w", encoding="utf-8", newline="\n") as fo:
        for r in rows:
            res = agent.predict(r["state"], r["questions"], max_len=a.max_len or r.get("max_len") or 512)
            ans = res.get("answers", res)
            out = {}
            for q, v in ans.items():
                if not isinstance(v, dict):
                    continue
                if "noul" in v:
                    out[q] = {"noul": float(v["noul"])}
                else:
                    out[q] = {"choice": v.get("choice"), "confidence": v.get("confidence"),
                              "probabilities": {k: round(float(p), 5) for k, p in (v.get("probabilities") or {}).items()}}
            fo.write(json.dumps({"id": r["id"], "answers": out}, ensure_ascii=False) + "\n")
    dt = time.time() - t0
    try:
        ver = md.version("laya")
    except md.PackageNotFoundError:
        ver = "?"
    print("ANSWER-OK " + json.dumps({"rows": len(rows), "ms_per_call": round(1000 * dt / max(1, len(rows)), 1),
                                     "laya_file": laya.__file__, "laya_version_installed": ver,
                                     "laya_version_module": getattr(laya, "__version__", None),
                                     "transformers": transformers.__version__, "torch": torch.__version__,
                                     "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"}))


if __name__ == "__main__":
    main()
