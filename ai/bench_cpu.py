"""Laya speed per page on CPU or GPU, the way the autoparser runs it (specialist per page type, both readers).

  python ai/bench_cpu.py --device cpu --threads 4 --n 40          one run -> one JSON line in bench/cpu/results.jsonl
  python ai/bench_cpu.py --device cuda --n 40                     same pages on the GPU, for comparison

Pages: the held-out test sets (data/product_test.jsonl, data/re_test.jsonl under SCRAPE_AI_RUN), first --n of each type
by a fixed shuffle, so every run times the same pages. Model time (the Laya forward passes) is timed apart from the CPU
work around it (page model, candidates, post-rules). Peak RSS is the process's own.
"""
import argparse
import json
import os
import random
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
ap.add_argument("--threads", type=int, default=0, help="torch intra-op threads (0 = torch default)")
ap.add_argument("--n", type=int, default=40, help="pages per page type")
ap.add_argument("--types", default="ecommerce_product,real_estate_listing")
ap.add_argument("--warmup", type=int, default=3)
ap.add_argument("--int8", action="store_true", help="int8 dynamic quantization of the Linear layers (CPU only)")
ap.add_argument("--values", default="", help="also write each page's parsed values here (to compare two runs)")
ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "bench", "cpu", "results.jsonl"))
a = ap.parse_args()

if a.device == "cpu":
    # torch must not see the GPU. "-1", not "": on Windows an empty value deletes the variable and the GPU stays visible
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "autoparser"))
from core.secrets_env import secret  # noqa: E402  environment first, then .env (as the server reads it)

RUN = secret("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run")  # where the add-on packs extract (ADDONS.md)
MODELS = os.path.join(RUN, "models")
DATA = os.path.join(RUN, "data")
os.environ["LAYA_MODEL_DIRS"] = (f"ecommerce_product={os.path.join(MODELS, 'prod-v5')},"
                                 f"real_estate_listing={os.path.join(MODELS, 're-elements')}")
# same engine settings as autoparser/core/laya.py
for k, v in (("CAND_MODE", "elements"), ("CAND_K", "10"), ("SPANS", "0"), ("BOTH_READERS", "1"), ("PYTHONUTF8", "1")):
    os.environ.setdefault(k, v)
sys.path.insert(0, os.path.dirname(__file__))

import psutil  # noqa: E402
import torch  # noqa: E402

if a.threads:
    torch.set_num_threads(a.threads)
import engine  # noqa: E402

FILES = {"ecommerce_product": "product_test.jsonl", "real_estate_listing": "re_test.jsonl"}
types = a.types.split(",")
pages = []
for t in types:
    rows = [json.loads(line) for line in open(os.path.join(DATA, FILES[t]), encoding="utf-8")]
    random.Random(7).shuffle(rows)
    pages += [(t, r["url"], r["hidden"]) for r in rows[:a.n]]

t0 = time.time()
engine.preload_specialists()
load_s = time.time() - t0
if a.int8:
    # only the ModernBERT encoder (306M of 321M weights): Laya's heads read their Linear weights' dtype
    for m in {id(x): x for x in engine._by_type.values()}.values():
        m.agent.model.encoder = torch.ao.quantization.quantize_dynamic(m.agent.model.encoder, {torch.nn.Linear},
                                                                       dtype=torch.qint8)
ran_on = sorted({str(next(m.agent.model.parameters()).device) for m in engine._by_type.values()})
if (a.device == "cpu") != (ran_on == ["cpu"]):
    sys.exit(f"asked for {a.device}, the model loaded on {ran_on}")

model_s = [0.0]
_ask = engine.ask


def timed_ask(*args, **kw):
    t = time.perf_counter()
    try:
        return _ask(*args, **kw)
    finally:
        model_s[0] += time.perf_counter() - t


engine.ask = timed_ask
proc = psutil.Process()
for t, url, html in pages[:a.warmup]:
    engine.parse(html, url, memory={"site_type": t})

rows = []
wall0 = time.time()
for t, url, html in pages:
    model_s[0] = 0.0
    s = time.perf_counter()
    res = engine.parse(html, url, memory={"site_type": t})
    total = time.perf_counter() - s
    rows.append({"type": t, "total": total, "model": model_s[0], "kb": len(html) // 1000, "url": url, "res": res})
wall = time.time() - wall0


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else None


def summary(rs):
    return {"pages": len(rs), "p50_ms": round(1000 * pct([r["total"] for r in rs], .5)),
            "p95_ms": round(1000 * pct([r["total"] for r in rs], .95)),
            "model_p50_ms": round(1000 * pct([r["model"] for r in rs], .5)),
            "cpu_side_p50_ms": round(1000 * pct([r["total"] - r["model"] for r in rs], .5))}


if a.values:
    with open(a.values, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({"url": r["url"], "type": r["type"], "res": r["res"]}, default=str) + "\n")
out = {"ts": time.strftime("%Y-%m-%d %H:%M"), "device": ",".join(ran_on), "threads": torch.get_num_threads(), "int8": a.int8,
       "cpu": os.environ.get("BENCH_CPU_NAME", ""), "load_s": round(load_s, 1),
       "pages_per_s": round(len(rows) / wall, 2), "peak_rss_mb": round(proc.memory_info().peak_wset / 1e6)
       if hasattr(proc.memory_info(), "peak_wset") else round(proc.memory_info().rss / 1e6),
       "all": summary(rows), **{t: summary([r for r in rows if r["type"] == t]) for t in types}}
os.makedirs(os.path.dirname(a.out), exist_ok=True)
with open(a.out, "a", encoding="utf-8") as f:
    f.write(json.dumps(out) + "\n")
print(json.dumps(out, indent=1))
