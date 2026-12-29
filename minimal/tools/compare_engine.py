"""Same pages, two engines: this service's /v1/parse against the full scrape-ai repo's Laya path, field by field.

  1 reference (full repo, its own venv):  python tools/compare_engine.py ref --repo <scrape-ai> --out ref.jsonl
                                          [--types ecommerce_product] [--n 20] [--device cuda|cpu]
  2 this service (running):               python tools/compare_engine.py svc --url http://127.0.0.1:8079 --out svc.jsonl
  3 compare:                              python tools/compare_engine.py diff ref.jsonl svc.jsonl

Pages: the held-out test sets the speed benchmark uses (<SCRAPE_AI_RUN>/data/product_test.jsonl, re_test.jsonl), the
first --n of each page type after the benchmark's fixed shuffle (random.Random(7)), so every run sees the same pages.
--run names that run folder; it defaults to SCRAPE_AI_RUN from the environment (pass --run when that is not set).
The reference imports scrape-ai/autoparser/core/laya.py (the autoparser's Laya path: same engine settings, same
confidence rules). Outputs hold page values: keep them local, real-estate pages carry agents' names and phones. The
diff prints counts and field names only, never values.
"""
import argparse
import json
import os
import random
import sys
import time

FILES = {"ecommerce_product": "product_test.jsonl", "real_estate_listing": "re_test.jsonl"}


def pages(data_dir, types, n):
    out = []
    for t in types:
        rows = [json.loads(line) for line in open(os.path.join(data_dir, FILES[t]), encoding="utf-8")]
        random.Random(7).shuffle(rows)
        out += [(t, r["url"], r["hidden"]) for r in rows[:n]]
    return out


def ref(a):
    """The full repo's autoparser Laya path, in process."""
    if a.device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    run = a.run
    want = {"ecommerce_product": os.path.join(run, "models", "prod-v5"),
            "real_estate_listing": os.path.join(run, "models", "re-elements")}
    os.environ["LAYA_MODEL_DIRS"] = ",".join(f"{t}={want[t]}" for t in a.types)  # only the types asked for (memory)
    sys.path.insert(0, os.path.join(a.repo, "autoparser"))
    from core import laya  # noqa: E402  (scrape-ai/autoparser/core/laya.py)
    t0 = time.time()
    laya.load()
    print(f"reference loaded in {time.time() - t0:.1f} s on "
          f"{sorted({str(next(m.agent.model.parameters()).device) for m in laya.engine._by_type.values()})}", flush=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for t, url, html in pages(os.path.join(run, "data"), a.types, a.n):
            r = laya.parse(html, url, t)
            f.write(json.dumps({"type": t, "url": url, "data": r["data"], "confidence": r["confidence"],
                                "source": r["source"], "locators": r["locators"], "ms": r["ms"]}, default=str) + "\n")
    print(f"reference: {a.out}")


def svc(a):
    """The running service, one POST /v1/parse per page (html in the body, as Scrape.do would send it)."""
    import httpx
    rows, ms = [], []
    hdr = {"Authorization": f"Bearer {a.token}"} if a.token else {}
    with httpx.Client(timeout=600, headers=hdr) as c, open(a.out, "w", encoding="utf-8") as f:
        t_all = time.time()
        for t, url, html in pages(os.path.join(a.run, "data"), a.types, a.n):
            t0 = time.perf_counter()
            r = c.post(a.url.rstrip("/") + "/v1/parse", json={"page_type": t, "url": url, "html": html})
            ms.append((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            b = r.json()
            m = b["metadata"]
            f.write(json.dumps({"type": t, "url": url, "data": b["data"], "confidence": m["fieldConfidence"],
                                "source": {n: v["source"] for n, v in b["fields"].items()},
                                "locators": m["elements"], "ms": m["ms"]["laya"], "model": m["model"]}, default=str) + "\n")
            rows.append(t)
        wall = time.time() - t_all
    ms.sort()
    print(json.dumps({"pages": len(rows), "wall_s": round(wall, 1), "pages_per_s": round(len(rows) / wall, 2),
                      "p50_ms": round(ms[len(ms) // 2]), "p95_ms": round(ms[min(len(ms) - 1, int(len(ms) * .95))])}))


def diff(a):
    A = {(r["type"], r["url"]): r for r in map(json.loads, open(a.a, encoding="utf-8"))}
    B = {(r["type"], r["url"]): r for r in map(json.loads, open(a.b, encoding="utf-8"))}
    keys = sorted(set(A) & set(B))
    out = {"pages": len(keys), "only_in_a": len(set(A) - set(B)), "only_in_b": len(set(B) - set(A)), "by_type": {}}
    bad = []
    for part in ("data", "confidence", "source", "locators"):
        same = total = 0
        for k in keys:
            ra, rb = A[k].get(part) or {}, B[k].get(part) or {}
            for n in sorted(set(ra) | set(rb)):
                total += 1
                if json.dumps(ra.get(n), sort_keys=True, default=str) == json.dumps(rb.get(n), sort_keys=True, default=str):
                    same += 1
                elif part == "data":
                    bad.append((k[0], k[1].split("/")[2], n))
        out[part] = f"{same}/{total}"
    for t in sorted({k[0] for k in keys}):
        ks = [k for k in keys if k[0] == t]
        tot = sum(len(set(A[k]["data"]) | set(B[k]["data"])) for k in ks)
        filled = sum(1 for k in ks for v in A[k]["data"].values() if v not in (None, "", [], {}))
        out["by_type"][t] = {"pages": len(ks), "fields": tot, "fields_filled": filled,
                             "values_differ": sum(1 for b in bad if b[0] == t)}
    out["differing_fields"] = [f"{t} {host} {n}" for t, host, n in bad[:30]]
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ref", "svc"):
        p = sub.add_parser(name)
        p.add_argument("--out", required=True)
        p.add_argument("--run", default=os.environ.get("SCRAPE_AI_RUN") or None, required=not os.environ.get("SCRAPE_AI_RUN"),
                       help="the run folder that holds data/product_test.jsonl and data/re_test.jsonl (default: SCRAPE_AI_RUN)")
        p.add_argument("--types", default="ecommerce_product,real_estate_listing")
        p.add_argument("--n", type=int, default=20)
    sub.choices["ref"].add_argument("--repo", required=True, help="the full scrape-ai checkout")
    sub.choices["ref"].add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    sub.choices["svc"].add_argument("--url", default="http://127.0.0.1:8079")
    sub.choices["svc"].add_argument("--token", default=os.environ.get("SDOAI_API_TOKEN", ""))
    p = sub.add_parser("diff")
    p.add_argument("a")
    p.add_argument("b")
    a = ap.parse_args()
    if a.cmd in ("ref", "svc"):
        a.types = a.types.split(",")
    {"ref": ref, "svc": svc, "diff": diff}[a.cmd](a)


if __name__ == "__main__":
    main()
