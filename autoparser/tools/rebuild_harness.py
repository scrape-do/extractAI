"""Offline harness: rebuild parsers for chosen keys with the new writer job, without the server and without Laya.

  python tools/rebuild_harness.py --data <scratch>\\ap-harness --hosts belleandbloom.com,colorada.ro [--parallel 3]
         [--budget 12] [--set NAME=VALUE ...] [--compare-only]

1 copies what each key needs into the harness data dir (AP_DATA_DIR): the pages' HTML from autoparser/data/cache
  (<sha1(url)>.html.gz + its index.jsonl lines) and Laya's outputs from autoparser/data/autoparser.db (outputs table,
  opened read-only) as <data>/harness/<host>-laya.json
2 runs the job like the service would: samples = the first N_LEARN distinct pages with a Laya output (the stack when
  the job starts); samples_fn = every distinct page the site received (all its requests), validated at the end
3 prints per key: fields and sources, validation (pages, agreement, required fields), visual verdicts, attempts, cost;
  and the same checks for the key's current parser (DB) against the new job's references
Writes <data>/harness/<host>.json. MODE defaults to record here (endpoint checks fetch live once, then come from the
harness's endpoint cache). Nothing is written under autoparser/data.
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # autoparser/
SRC = os.path.join(HERE, "data")


def copy_inputs(host, dst):
    """Copy the key's pages and Laya outputs into the harness dir. -> (key, page_type, rows [{url, laya, conf, rid}])"""
    con = sqlite3.connect(f"file:{os.path.join(SRC, 'autoparser.db')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    reqs = con.execute("SELECT id, key, url FROM requests WHERE key LIKE ? AND status='ok' ORDER BY id", (host + "|%",)).fetchall()
    if not reqs:
        raise SystemExit(f"no requests for {host}")
    key = reqs[0]["key"]
    laya = {}
    for r in con.execute("SELECT r.url, o.data, o.confidence FROM outputs o JOIN requests r ON r.id=o.request_id "
                         "WHERE r.key=? AND o.source='laya' ORDER BY r.id", (key,)):
        laya.setdefault(r["url"], {"laya": json.loads(r["data"]), "conf": json.loads(r["confidence"] or "{}")})
    old = con.execute("SELECT version, spec, agreement, cost_usd FROM parsers WHERE key=? AND active=1", (key,)).fetchone()
    con.close()
    idx = {}
    with open(os.path.join(SRC, "cache", "index.jsonl"), encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                idx[rec["url"]] = rec
            except (ValueError, KeyError):
                pass
    cache = os.path.join(dst, "cache")
    os.makedirs(cache, exist_ok=True)
    os.makedirs(os.path.join(dst, "harness"), exist_ok=True)
    rows, seen, lines = [], set(), []
    for r in reqs:
        u = r["url"]
        if u in seen:
            continue
        seen.add(u)
        fn = hashlib.sha1(u.encode("utf-8")).hexdigest() + ".html.gz"
        src = os.path.join(SRC, "cache", fn)
        if not os.path.exists(src):
            continue
        if not os.path.exists(os.path.join(cache, fn)):
            shutil.copyfile(src, os.path.join(cache, fn))
        lines.append(json.dumps(idx.get(u) or {"url": u, "file": fn, "status": 200, "cost": 0, "ts": time.time()}))
        rows.append({"url": u, "rid": r["id"], **(laya.get(u) or {"laya": {}, "conf": {}})})
    with open(os.path.join(cache, "index.jsonl"), "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(dst, "harness", f"{host}-laya.json"), "w", encoding="utf-8") as f:
        json.dump({"key": key, "rows": rows, "old": dict(old) if old else None}, f, ensure_ascii=False)
    return key, key.split("|")[1], rows, (dict(old) if old else None)


def derive_verdicts(outputs, verdicts, kinds, checks):
    """Verdicts for another parser's values on the screenshot pages, deduced from the new job's verdicts: the same
    value inherits the verdict; a value judged ok (or the value shown) settles a different value as wrong/ok."""
    out = {}
    by = {o["url"]: o for o in outputs}
    for (u, f), v in verdicts.items():
        o = by.get(u)
        if not o:
            continue
        a, kind = o["data"].get(f), kinds.get(f, "text")
        if checks._vkey(a) == checks._vkey(v.get("value")):
            out[(u, f)] = dict(v)
            continue
        truth = v.get("value") if v.get("verdict") == "ok" else v.get("shown_value")
        if v.get("verdict") == "not_shown":
            continue
        if checks.empty(truth):
            out[(u, f)] = {"verdict": "ok" if checks.empty(a) else "wrong", "value": a, "shown_value": None}
        elif checks.empty(a):
            out[(u, f)] = {"verdict": "missing", "value": a, "shown_value": truth}
        else:
            ok = checks.agree(kind, a, truth) or (isinstance(truth, str) and checks.agree_laya(kind, a, truth))
            out[(u, f)] = {"verdict": "ok" if ok else "wrong", "value": a, "shown_value": truth}
    return out


def sources_line(spec):
    from core import parser_runtime
    out = []
    for f, r in sorted(spec.get("fields", {}).items()):
        ts = [x.get("type") or "dom" for x in parser_runtime.sources_of(r)]
        out.append(f"{f}[{'>'.join(ts)}]")
    return " ".join(out)


def run_key(host, a, s):
    from core import checks, writer
    from core.laya import fields_for
    from core.fetcher import read_cache
    key, page_type, rows, old = copy_inputs(host, a.data)
    pages = []
    for r in rows:
        try:
            pages.append({**r, "html": read_cache(r["url"]), "locators": {}})
        except OSError:
            pass
    with_laya = [p for p in pages if p["laya"]]
    job_samples = with_laya[: s["N_LEARN"]]
    t0 = time.time()
    res_path = os.path.join(a.data, "harness", f"{host}.json")
    if a.compare_only and os.path.exists(res_path):
        res = json.load(open(res_path, encoding="utf-8"))["job"]
        verdicts = {(v["url"], v["field"]): v for att in res["attempt_log"] for v in att.get("verdicts", [])}
    else:
        events = []
        res = writer.run_job(key, page_type, job_samples, s, samples_fn=lambda: pages, tag=f"h{int(t0)}",
                           on_event=lambda t, **f: events.append((round(time.time() - t0, 1), t, {k: v for k, v in f.items() if k not in ("fields", "visual")})))
        res["events"] = events
        verdicts = {}
        for att in res["attempt_log"]:
            for v in att.get("verdicts", []):
                verdicts[(v["url"], v["field"])] = v
    kinds = {f["name"]: f["kind"] for f in fields_for(page_type)}
    visual_pages = [p["url"] for p in res["visual"]["pages"]]
    excluded = res.get("excluded") or {}
    endpoint = {}
    # endpoint values from the harness's endpoint cache (no new requests)
    from core import backend
    if (res.get("backend") or {}).get("recipe"):
        s2 = {**s, "BACKEND_CHECK": "auto", "MODE": "replay"}
        endpoint = backend.check(pages, page_type, s2, [c["url"] for c in res["backend"].get("checked", [])])["values"]
    new_rep = checks.validate(res["spec"], pages, page_type, s, endpoint=endpoint, verdicts=verdicts, excluded=excluded,
                              visual_pages=visual_pages)
    cmp_ = {}
    if old:
        old_spec = json.loads(old["spec"])
        old_rep0 = checks.validate(old_spec, pages, page_type, s, endpoint=endpoint, excluded=excluded)
        dv = derive_verdicts(old_rep0["outputs"], verdicts, kinds, checks)
        old_rep = checks.validate(old_spec, pages, page_type, s, endpoint=endpoint, verdicts=dv, excluded=excluded,
                                  visual_pages=visual_pages)
        cmp_ = {"version": old["version"], "fields": sorted(old_spec["fields"]), "sources": sources_line(old_spec),
                "report": checks.summary(old_rep), "build_cost_usd": old["cost_usd"]}
    out = {"host": host, "key": key, "page_type": page_type, "pages": len(pages), "job_samples": len(job_samples),
           "secs": round(time.time() - t0, 1), "job": res, "new": {"fields": sorted(res["spec"]["fields"]),
           "sources": sources_line(res["spec"]), "report": checks.summary(new_rep)}, "old": cmp_}
    with open(res_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    return out


def _req(rep):
    return " ".join(f"{f} {x}/{t}" for f, (x, t) in sorted((rep.get("required") or {}).items()))


def show(o):
    j, n, d = o["job"], o["new"], o.get("old") or {}
    r = n["report"]
    v = r["visual"] or {}
    print(f"\n=== {o['host']} ({o['page_type']}) pages {o['pages']}, job samples {o['job_samples']}, {o['secs']} s")
    print(f"  NEW ok={j['ok']} attempts={j['attempts']} calls={len(j.get('calls', []))} cost=${j['cost_usd']:.2f} "
          f"backend={j['backend'].get('platform')}/{(j['backend'].get('recipe') or {}).get('name')} "
          f"ep-pages={len((j['backend'] or {}).get('checked') or [])} credits={j['backend'].get('credits')}")
    print(f"      fields: {n['sources']}")
    print(f"      validated on {r['n']} (+{r['n_excluded']} set aside) agreement {r['agreement']:.1%} of {r['judged']} "
          f"{r['by_ref']} conflicts {r['conflicts']}/{r['multi_source_values']}")
    print(f"      required: {_req(r)}")
    print(f"      visual: pages {v.get('pages')} ok {v.get('ok')} wrong {v.get('wrong')} missing {v.get('missing')} "
          f"not_shown {v.get('not_shown')} stale {v.get('stale')}  why: {r['why']}")
    if d:
        r2 = d["report"]
        v2 = r2["visual"] or {}
        print(f"  OLD v{d['version']} fields: {d['sources']}")
        print(f"      agreement {r2['agreement']:.1%} of {r2['judged']} {r2['by_ref']}; required: {_req(r2)}")
        print(f"      visual (deduced): ok {v2.get('ok')} wrong {v2.get('wrong')} missing {v2.get('missing')} "
              f"undecided {v2.get('stale')}  why: {r2['why'][:4]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(tempfile.gettempdir(), "ap-harness"))
    ap.add_argument("--hosts", required=True)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--budget", type=float, default=12.0, help="stop starting keys when the harness ledger passes this ($)")
    ap.add_argument("--set", action="append", default=[], help="NAME=VALUE setting override")
    ap.add_argument("--compare-only", action="store_true", help="reuse saved job results, recompute the comparison")
    a = ap.parse_args()
    os.environ["AP_DATA_DIR"] = a.data
    os.makedirs(a.data, exist_ok=True)
    sys.path.insert(0, HERE)
    from core import writer, settings
    s = settings.get()
    s["MODE"] = "record"
    for kv in a.set:
        n, v = kv.split("=", 1)
        s[n] = settings._coerce(n, v)
    hosts = [h.strip() for h in a.hosts.split(",") if h.strip()]
    start = writer.ledger_total()
    outs = []

    def one(h):
        if writer.ledger_total() - start >= a.budget:
            return {"host": h, "skipped": "budget"}
        try:
            return run_key(h, a, s)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"host": h, "error": f"{type(e).__name__}: {e}"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.parallel)) as ex:
        for o in ex.map(one, hosts):
            outs.append(o)
            if "job" in o:
                show(o)
            else:
                print(f"\n=== {o['host']}: {o.get('error') or o.get('skipped')}")
    print(f"\nWriter spend this run: ${writer.ledger_total() - start:.2f} (harness ledger total ${writer.ledger_total():.2f})")
    from core import fetcher
    print("Scrape.do credits (harness):", fetcher.credits_used())


if __name__ == "__main__":
    main()
