"""Strategy test: the customer chooses the page type. Runs the engine on every page of one type with that type forced
(memory={"site_type": ...}) instead of letting Laya classify it, and writes run.py-style rows for scoring.
  python bench/type_given.py --tasks tasks_crux_dev_v4.jsonl --type ecommerce_product --tag typegiven-dev"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ai"))
import engine  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", required=True)
ap.add_argument("--tag", required=True)
a = ap.parse_args()
tasks = [t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["site_type"] == a.type]
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", f"laya-laya-{a.tag}.jsonl")
engine.router()
engine.parse(tasks[0]["hidden"], tasks[0]["url"], memory={"site_type": a.type}, hide_structured=True)  # warm up
ms = []
with open(out, "w", encoding="utf-8") as f:
    for t in tasks:
        t0 = time.time()
        try:
            r = engine.parse(t["hidden"], t["url"], memory={"site_type": a.type}, hide_structured=True)
            pred = {"site_type": r["site_type"], "fields": r["data"], "source": r.get("source")}
        except Exception as e:
            pred = {"error": str(e)[:200]}
        ms.append(int((time.time() - t0) * 1000))
        pred["ms"] = ms[-1]
        f.write(json.dumps({"url": t["url"], "type": t["site_type"], "truth": t["truth"], "pred": pred}, ensure_ascii=False) + "\n")
ms.sort()
print(json.dumps({"tag": a.tag, "pages": len(tasks), "p50_ms": ms[len(ms) // 2], "p95_ms": ms[int(len(ms) * .95)], "out": out}))
