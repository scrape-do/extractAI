"""Grade Laya on parsers accepted before failure capture existed, and keep the failure sites' pages (core/failures.py).
Reads the database (active parsers' check reports, Laya's stored outputs per request) and the fetch cache (page HTML);
writes only data/failures/. Safe while the server runs. No harvest here (it spends credits): the server harvests
failure sites when they get a new build or repair.
  ..\\.venv\\Scripts\\python.exe tools/backfill_failures.py [--dry-run]
"""
import argparse
import gzip
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from core import failures, fetcher, settings, store  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    s = settings.get()
    types = [x.strip() for x in s["FAILURE_PAGE_TYPES"].split(",")]
    rows = []
    for p in store.q("SELECT key, version, spec FROM parsers WHERE active=1"):
        spec = json.loads(p["spec"])
        rep = spec.get("checks") or {}
        if spec.get("format") != 2 or not rep.get("outputs"):
            continue  # an old-agent parser: no verified outputs to grade against
        page_type = p["key"].split("|")[1]
        urls = {o["url"] for o in rep["outputs"]}
        rids = spec.get("validated_requests") or []
        samples = []
        if rids:
            marks = ",".join("?" * len(rids))
            for r in store.q(f"SELECT r.id, r.url, o.data, o.confidence FROM requests r JOIN outputs o ON o.request_id = r.id "
                             f"AND o.source = 'laya' WHERE r.id IN ({marks})", tuple(rids)):
                if r["url"] in urls:
                    samples.append({"rid": r["id"], "url": r["url"], "laya": json.loads(r["data"]), "conf": json.loads(r["confidence"] or "{}")})
        by_url = {x["url"]: x for x in samples}
        g = failures.grade(spec, rep, list(by_url.values()), page_type)
        fail = page_type in types and failures.is_failure(g, s)
        kept = 0
        if fail and not a.dry_run:
            failures.mark(p["key"], page_type, p["version"], g, rep)
            outs = {o["url"]: o["data"] for o in rep["outputs"]}
            for u, smp in by_url.items():
                path = fetcher.cache_file(u)
                if not os.path.exists(path):
                    continue
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    html = f.read()
                kept += failures.save_page(p["key"], u, html, outs[u], p["version"], "build", laya=smp["laya"],
                                           laya_conf=smp["conf"], rid=smp["rid"], s=s)
        rows.append((p["key"].split("|")[0], page_type, g["acc"], g["judged"], g["proven_wrong"], fail, kept))
    rows.sort(key=lambda r: (r[2] is None, r[2] if r[2] is not None else 1))
    print(f"{'site':34} {'type':20} {'Laya':>6} {'values':>7}  proven wrong          failure  kept")
    for host, t, acc, n, wrong, fail, kept in rows:
        print(f"{host[:34]:34} {t:20} {('%.0f%%' % (100 * acc)) if acc is not None else '-':>6} {n:7}  {','.join(wrong)[:20]:20}  {'YES' if fail else '':7}  {kept}")
    print(f"{len(rows)} graded, {sum(1 for r in rows if r[5])} failure sites, {sum(r[6] for r in rows)} pages kept"
          + (" (dry run: nothing written)" if a.dry_run else ""))


if __name__ == "__main__":
    main()
