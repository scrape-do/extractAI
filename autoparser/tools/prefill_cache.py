"""Pre-fill the replay cache for the demo lists (record mode, no Laya), then keep only URLs whose page declares the
expected type in its own markup, so the demo stacks hold real product / listing pages.
  ..\\.venv\\Scripts\\python.exe tools/prefill_cache.py --urls $SCRAPE_AI_RUN/demo_urls_product.json --out demo_urls_product.clean.json
"""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "..", "ai"))
from core import fetcher  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--urls", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--threads", type=int, default=8)
ap.add_argument("--min", type=int, default=20, help="drop a site with fewer usable pages")
a = ap.parse_args()
lists = json.load(open(a.urls, encoding="utf-8"))
import engine  # noqa: E402  (structured_type only; no model is loaded)
from candidates import Page  # noqa: E402


def one(url):
    try:
        r = fetcher.fetch(url, mode="replay" if fetcher.cached(url) else "record")
        st, why = engine.structured_type(Page(r["html"], url), url)
        return url, r.get("cost", 0), st
    except Exception as e:
        return url, 0, f"error: {str(e)[:80]}"


out, report = {}, {}
for ptype, sites in lists.items():
    out[ptype] = {}
    for host, urls in sites.items():
        with ThreadPoolExecutor(a.threads) as ex:
            res = list(ex.map(one, urls))
        good = [u for u, _, st in res if st == ptype]
        report[host] = {"urls": len(urls), "typed_ok": len(good), "credits": sum(c or 0 for _, c, _ in res),
                        "other_types": sorted({str(st) for _, _, st in res if st != ptype})[:5]}
        print(f"{ptype:20} {host:34} {len(good):>3}/{len(urls)} ok  credits {report[host]['credits']}", flush=True)
        if len(good) >= a.min:
            out[ptype][host] = good
json.dump(out, open(a.out, "w", encoding="utf-8"), indent=1)
json.dump(report, open(a.out.replace(".json", ".report.json"), "w", encoding="utf-8"), indent=1)
print({p: len(s) for p, s in out.items()}, "sites kept ->", a.out, "| credits", sum(r["credits"] for r in report.values()))
