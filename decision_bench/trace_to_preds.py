"""The final values of a recorded trace (decision_bench/record.py) in the bench's result format, so the existing
scorers read them: bench/score_gold.py (screenshot keys) and competitor-test/v10_score.py (the competitor run's truth).

  python decision_bench/trace_to_preds.py --trace fresh2-m1.jsonl --out preds_fresh2-m1.jsonl [--tasks fresh2_raw.jsonl]

--tasks: the task file the trace was recorded from. Its markup labels (the page's own data) go into "truth", as
bench/run.py writes them, so the offline threshold scripts of round v10 (work/cmp_runs.py, the page-data table) read
these files too.

One line per page, in the trace's order (which is the task file's order):
  {"url", "type", "truth": {}, "pred": {"site_type", "fields": <the engine's final data>, "source", "ms"} | {"error", "ms"}}
"""
import argparse
import json


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tasks", default="")
    a = ap.parse_args()
    truth = {}
    if a.tasks:
        for line in open(a.tasks, encoding="utf-8"):
            t = json.loads(line)
            truth[t["url"]] = t.get("truth") or {}
    n = err = 0
    with open(a.trace, encoding="utf-8") as fi, open(a.out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            if r.get("error"):
                pred = {"error": r["error"], "ms": r.get("ms")}
                err += 1
            else:
                pred = {"site_type": r.get("site_type"), "fields": r.get("data") or {}, "source": r.get("source"), "ms": r.get("ms")}
            fo.write(json.dumps({"url": r["url"], "type": "ecommerce_product", "truth": truth.get(r["url"], {}), "pred": pred}, ensure_ascii=False) + "\n")
            n += 1
    print(f"PREDS-OK {n} pages, {err} errors -> {a.out}")


if __name__ == "__main__":
    main()
