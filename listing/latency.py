"""Latency table from the dedicated reruns on the same 15 eval pages (OUT/latency_pages.txt).
  python listing/latency.py  ->  OUT/scores/latency.json
ms = wall time from raw HTML to output (parse + approach + model), one process, PC shared with other work.
"""
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

RUNS = ["A-learn-cpu", "D+Alearn-cpu", "E1-cpu", "C-cpu", "C-gpu", "B-cpu", "B-gpu"]


def main():
    pages = open(os.path.join(C.OUT, "latency_pages.txt")).read().strip().split(",")
    out = {}
    for r in RUNS:
        ms = [C.jload(os.path.join(C.PREDS, r, p + ".json"), {}).get("ms") for p in pages]
        ms = [m for m in ms if m is not None]
        if ms:
            out[r] = {"n": len(ms), "p50": round(statistics.median(ms)), "p95": round(sorted(ms)[int(0.95 * (len(ms) - 1))]),
                      "mean": round(sum(ms) / len(ms))}
    z = [C.jload(os.path.join(C.PREDS, "E2-zyte", p + ".json"), {}).get("ms") for p in os.listdir(os.path.join(C.PREDS, "E2-zyte"))
         and [f[:-5] for f in os.listdir(os.path.join(C.PREDS, "E2-zyte"))]]
    z = [m for m in z if m]
    out["E2-zyte (API, all pages)"] = {"n": len(z), "p50": round(statistics.median(z)), "p95": round(sorted(z)[int(0.95 * (len(z) - 1))])}
    C.jdump(out, os.path.join(C.OUT, "scores", "latency.json"))
    for k, v in out.items():
        print(f"{k:28s} {v}")


if __name__ == "__main__":
    main()
