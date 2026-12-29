"""One comparison table from every bench/results/*.json (summary files).
  python bench/report.py [results_dir] [--md out.md]
Latency comes from the run with concurrency 1 (the "-latency" run for LLMs); throughput and cost from the
concurrent run. Targets: p50 < 400 ms, p95 < 800 ms, field accuracy >= 95%.
"""
import glob
import json
import os
import sys

d = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
rows = {}
for f in glob.glob(os.path.join(d, "*.json")):
    r = json.load(open(f))
    key = r["run"].replace("-latency", "")
    slot = rows.setdefault(key, {"run": key, "model": r.get("model"), "backend": r.get("backend")})
    if r.get("concurrency", 1) == 1:  # latency + accuracy from sequential runs
        for k in ("site_type_acc", "field_acc", "field_coverage", "latency_ms_p50", "latency_ms_p95", "errors", "pages"):
            slot.setdefault(k, r.get(k))
        slot["latency_ms_p50"], slot["latency_ms_p95"] = r.get("latency_ms_p50"), r.get("latency_ms_p95")
    if r.get("concurrency", 1) > 1 or r.get("backend") != "llm":
        for k in ("site_type_acc", "field_acc", "field_coverage", "pages", "errors"):
            slot[k] = r.get(k)  # the full concurrent run is the accuracy of record
        slot["throughput_pages_s"] = r.get("throughput_pages_s")
        slot["usd_per_1k_pages"] = r.get("usd_per_1k_pages")
        slot["gpu_peak_mib"] = r.get("gpu_peak_mib")

pct = lambda v: f"{100 * v:.1f}%" if isinstance(v, (int, float)) else "-"
num = lambda v, f="{:.0f}": f.format(v) if isinstance(v, (int, float)) else "-"
lines = ["| Model | Site type | Fields correct | Fields filled | p50 ms | p95 ms | pages/s | $ / 1k pages | GPU GB | errors | meets |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
for r in sorted(rows.values(), key=lambda r: -(r.get("field_acc") or 0)):
    meets = []
    if (r.get("latency_ms_p50") or 1e9) < 400: meets.append("p50")
    if (r.get("latency_ms_p95") or 1e9) < 800: meets.append("p95")
    if (r.get("field_acc") or 0) >= 0.95: meets.append("acc")
    lines.append(f"| {r['run']} | {pct(r.get('site_type_acc'))} | {pct(r.get('field_acc'))} | {pct(r.get('field_coverage'))} | "
                 f"{num(r.get('latency_ms_p50'))} | {num(r.get('latency_ms_p95'))} | {num(r.get('throughput_pages_s'), '{:.1f}')} | "
                 f"{num(r.get('usd_per_1k_pages'), '{:.4f}')} | {num((r.get('gpu_peak_mib') or 0) / 1024, '{:.1f}')} | {r.get('errors', '-')} | {' '.join(meets) or '-'} |")
out = "\n".join(lines)
print(out)
if "--md" in sys.argv:
    open(sys.argv[sys.argv.index("--md") + 1], "w", encoding="utf-8").write(out + "\n")
