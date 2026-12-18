"""Parser runtime check: the same stored parser specs on the same cached pages, this copy against the full repo.

  python tools/tier2_compare.py pick --db <autoparser.db> --cache <cache dir> --sites 5 --pages 10 --out plan.json
  python tools/tier2_compare.py run --plan plan.json --impl minimal --out a.jsonl
  python tools/tier2_compare.py run --plan plan.json --impl repo --repo <scrape-ai> --out b.jsonl
  python tools/tier2_compare.py diff a.jsonl b.jsonl

pick: the active parser of N sites (distinct hosts, both page types when there are some) from the demo database
(opened read-only) and up to --pages of each site's pages from the demo's replay cache. run: core/parser_runtime.run()
of this folder or of scrape-ai/autoparser on every page (separate processes: both copies import modules of the same
name). No model, no network. Outputs hold page values: keep them local; the diff prints counts only.
"""
import argparse
import gzip
import hashlib
import json
import os
import sqlite3
import sys
from urllib.parse import urlparse


def host(u):
    h = (urlparse(u).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def pick(a):
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute("SELECT key, version, spec FROM parsers WHERE active=1 ORDER BY key")]
    index = {}
    for line in open(os.path.join(a.cache, "index.jsonl"), encoding="utf-8"):
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if os.path.exists(os.path.join(a.cache, r["file"])):
            index.setdefault(host(r["url"]), []).append(r["url"])
    plan, seen = [], set()
    by_type = {}
    for r in rows:
        h, pt = r["key"].split("|")[0], r["key"].split("|")[1]
        spec = json.loads(r["spec"])
        if h in seen or spec.get("broken") or len(index.get(h, [])) < 3:
            continue
        by_type.setdefault(pt, []).append((r, spec, sorted(set(index[h]))[:a.pages]))
        seen.add(h)
    # round-robin over page types so both show up when the database has both
    while len(plan) < a.sites and any(by_type.values()):
        for pt in sorted(by_type):
            if by_type[pt] and len(plan) < a.sites:
                r, spec, urls = by_type[pt].pop(0)
                plan.append({"key": r["key"], "version": r["version"], "spec": spec, "urls": urls})
    for p in plan:
        p["files"] = {u: os.path.join(a.cache, hashlib.sha1(u.encode("utf-8")).hexdigest() + ".html.gz") for u in p["urls"]}
    json.dump(plan, open(a.out, "w", encoding="utf-8"))
    print(json.dumps([{"key": p["key"], "version": p["version"], "pages": len(p["urls"]),
                       "fields": len(p["spec"]["fields"]), "format": p["spec"].get("format", 1)} for p in plan], indent=1))


def run(a):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) if a.impl == "minimal" else os.path.join(a.repo, "autoparser")
    sys.path.insert(0, root)
    from core import parser_runtime  # noqa: E402
    print("parser_runtime from", parser_runtime.__file__)
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        for p in json.load(open(a.plan, encoding="utf-8")):
            for u in p["urls"]:
                with gzip.open(p["files"][u], "rt", encoding="utf-8") as fh:
                    html = fh.read()
                r = parser_runtime.run(p["spec"], html, u, all_sources=True)
                f.write(json.dumps({"key": p["key"], "url": u, "data": r["data"], "used": r["used"],
                                    "missing": r["missing"], "per_source": r.get("per_source")}, default=str) + "\n")
                n += 1
    print(f"{n} pages -> {a.out}")


def diff(a):
    A = {(r["key"], r["url"]): r for r in map(json.loads, open(a.a, encoding="utf-8"))}
    B = {(r["key"], r["url"]): r for r in map(json.loads, open(a.b, encoding="utf-8"))}
    keys = sorted(set(A) & set(B))
    out = {"pages": len(keys), "only_in_one": len(set(A) ^ set(B)), "sites": {}}
    for part in ("data", "used", "per_source"):
        same = total = 0
        for k in keys:
            ra, rb = A[k].get(part) or {}, B[k].get(part) or {}
            for n in set(ra) | set(rb):
                total += 1
                same += json.dumps(ra.get(n), sort_keys=True, default=str) == json.dumps(rb.get(n), sort_keys=True, default=str)
        out[part] = f"{same}/{total}"
    for k in keys:
        s = out["sites"].setdefault(k[0], {"pages": 0, "values": 0, "filled": 0, "differ": 0})
        s["pages"] += 1
        for n in set(A[k]["data"]) | set(B[k]["data"]):
            s["values"] += 1
            s["filled"] += A[k]["data"].get(n) not in (None, "", [], {})
            s["differ"] += json.dumps(A[k]["data"].get(n), sort_keys=True, default=str) != json.dumps(B[k]["data"].get(n), sort_keys=True, default=str)
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pick")
    p.add_argument("--db", required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--sites", type=int, default=5)
    p.add_argument("--pages", type=int, default=10)
    p.add_argument("--out", required=True)
    p = sub.add_parser("run")
    p.add_argument("--plan", required=True)
    p.add_argument("--impl", choices=("minimal", "repo"), required=True)
    p.add_argument("--repo", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("diff")
    p.add_argument("a")
    p.add_argument("b")
    a = ap.parse_args()
    {"pick": pick, "run": run, "diff": diff}[a.cmd](a)


if __name__ == "__main__":
    main()
