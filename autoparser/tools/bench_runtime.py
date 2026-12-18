"""Parser runtime speed: run each harness-built spec (format 2: JSON-LD + meta + DOM sources) on its key's cached pages.

  python tools/bench_runtime.py --data <scratch>\\ap-harness [--rounds 3]

Prints per key and overall: ms per page (page parse + every field's first source with a value), p50 / p90 / max, and
the same with all_sources=True (what the build's cross-check costs). Reads <data>/harness/<host>.json + <data>/cache.
"""
import argparse
import glob
import json
import os
import statistics
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(p * len(v)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(tempfile.gettempdir(), "ap-harness"))
    ap.add_argument("--rounds", type=int, default=3)
    a = ap.parse_args()
    os.environ["AP_DATA_DIR"] = a.data
    sys.path.insert(0, HERE)
    from core import fetcher, parser_runtime
    every, every_all = [], []
    for path in sorted(glob.glob(os.path.join(a.data, "harness", "*.json"))):
        if path.endswith("-laya.json") or path.count(".json") != 1 or ".run" in path:
            continue
        o = json.load(open(path, encoding="utf-8"))
        spec = o["job"]["spec"]
        laya = json.load(open(path.replace(".json", "-laya.json"), encoding="utf-8"))
        pages = [(r["url"], fetcher.read_cache(r["url"])) for r in laya["rows"] if fetcher.cached(r["url"])]
        for u, h in pages[:3]:
            parser_runtime.run(spec, h, u)  # warm the selector cache
        ms, ms_all = [], []
        for _ in range(a.rounds):
            for u, h in pages:
                t0 = time.perf_counter()
                parser_runtime.run(spec, h, u)
                ms.append((time.perf_counter() - t0) * 1000)
                t0 = time.perf_counter()
                parser_runtime.run(spec, h, u, all_sources=True)
                ms_all.append((time.perf_counter() - t0) * 1000)
        every += ms
        every_all += ms_all
        kb = statistics.mean(len(h) for _, h in pages) / 1000
        print(f"{o['host']:30} {len(pages):3} pages {kb:6.0f} kB avg  p50 {statistics.median(ms):5.1f}  p90 {pct(ms, .9):5.1f}"
              f"  max {max(ms):5.1f} ms   all sources p50 {statistics.median(ms_all):5.1f}")
    if every:
        print(f"{'ALL':30} {len(every)} runs  p50 {statistics.median(every):.1f}  p90 {pct(every, .9):.1f}  max {max(every):.1f} ms"
              f"   all sources p50 {statistics.median(every_all):.1f}")


if __name__ == "__main__":
    main()
