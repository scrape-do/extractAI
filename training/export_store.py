"""Step 1 of the quarterly loop: export what the live store captured into one JSONL of capture records.

Reads the autoparser store read-only (autoparser/core/store.py schema: keys, requests, outputs, comparisons, parsers,
samples, jobs) plus the page HTML it kept (replay cache, sample HTML, failure store). One record per served request
(and per failure-store page the requests table does not hold), with Laya's answer, the parser's answer, the live check
and a pointer to the HTML. Labels are NOT decided here: build_dataset.py does that, under training/policy.json.

  python training/export_store.py --db autoparser/data/autoparser.db --out $SCRAPE_AI_RUN/training/2027Q1/export
  python training/export_store.py --since 2026-10-01 --until 2027-01-01 --page-type ecommerce_product --dry-run

Sampling: every Laya-routed request (learning phase, repairs), every check request and every failure-site page is
kept; parser-routed requests are kept at --sample-rate (stable hash of the URL, so a re-run keeps the same pages).
"""
import argparse
import collections
import datetime as dt
import gzip
import json
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402


def ts_of(day):
    return dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc).timestamp() if day else None


def loads(s):
    try:
        return json.loads(s) if s else None
    except (TypeError, ValueError):
        return None


def html_index(data_dir):
    """url -> (path, origin) for every page HTML the store kept. Later entries win."""
    idx = {}
    cache = os.path.join(data_dir, "cache")
    ip = os.path.join(cache, "index.jsonl")
    if os.path.exists(ip):
        for r in lib.read_jsonl(ip):
            if r.get("status") == 200 and r.get("file") and os.path.exists(os.path.join(cache, r["file"])):
                idx[r["url"]] = (os.path.join(cache, r["file"]), "replay-cache")
    return idx


def failure_store(data_dir):
    """key -> meta, url -> page row (+ html path) from data/failures/<host>__<page_type>/."""
    root = os.path.join(data_dir, "failures")
    metas, pages = {}, {}
    if not os.path.isdir(root):
        return metas, pages
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        mp, pp = os.path.join(d, "meta.json"), os.path.join(d, "pages.jsonl")
        if not (os.path.exists(mp) and os.path.exists(pp)):
            continue
        meta = json.load(open(mp, encoding="utf-8"))
        metas[meta["key"]] = meta
        for row in lib.read_jsonl(pp):
            hp = os.path.join(d, "html", row["html"]) if row.get("html") else None
            pages[row["url"]] = {**row, "key": meta["key"], "page_type": meta["page_type"],
                                 "html_path": hp if hp and os.path.exists(hp) else None}
    return metas, pages


def key_verdicts(c):
    """Per key: the latest accepted parser build and what the referees said about it."""
    out = {}
    for r in c.execute("SELECT key, status, version, visual, backend, checks, validated_on FROM jobs ORDER BY id"):
        if r["status"] != "ok":
            continue
        vis = (loads(r["visual"]) or {}).get("summary") or {}
        be = loads(r["backend"]) or {}
        ch = loads(r["checks"]) or {}
        out[r["key"]] = {"parser_version": r["version"], "validated_on": r["validated_on"],
                         "screenshots_ok": vis.get("ok"), "screenshots_judged": vis.get("judged"),
                         "screenshot_verified": bool(vis.get("judged")) and vis.get("ok") == vis.get("judged"),
                         "backend_recipe": (be.get("recipe") or {}).get("name"),
                         "backend_pages_ok": sum(1 for x in be.get("checked") or [] if x.get("ok")),
                         "by_ref": ch.get("by_ref")}
    return out


def mask_values(d):
    if not isinstance(d, dict):
        return d, 0
    n = 0
    out = {}
    for k, v in d.items():
        if isinstance(v, str):
            v, cnt = lib.mask_text(v)
            n += sum(cnt.values())
        out[k] = v
    return out, n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.path.join(lib.AUTOPARSER, "data", "autoparser.db"))
    ap.add_argument("--data-dir", default="", help="the store's data folder (default: the db's folder)")
    ap.add_argument("--out", default="", help="export folder (records.jsonl, export_report.json); required unless --dry-run")
    ap.add_argument("--since", default="", help="UTC date, inclusive (YYYY-MM-DD)")
    ap.add_argument("--until", default="", help="UTC date, exclusive")
    ap.add_argument("--page-type", default=",".join(lib.PAGE_TYPES))
    ap.add_argument("--sample-rate", type=float, default=0.05, help="share of parser-routed requests kept (0-1)")
    ap.add_argument("--max-records", type=int, default=0, help="stop after this many records (0 = all)")
    ap.add_argument("--no-failure-store", action="store_true")
    ap.add_argument("--copy-html", action="store_true",
                    help="copy each page's HTML into <out>/html/ (real-estate copies masked); default: pointers only")
    ap.add_argument("--dry-run", action="store_true", help="count and report, write nothing")
    a = ap.parse_args()
    if not a.dry_run and not a.out:
        ap.error("--out is required unless --dry-run")
    data_dir = a.data_dir or os.path.dirname(os.path.abspath(a.db))
    want = set(a.page_type.split(","))
    t0, t1 = ts_of(a.since), ts_of(a.until)

    c = sqlite3.connect(f"file:{os.path.abspath(a.db)}?mode=ro", uri=True)  # never writes to the live store
    c.row_factory = sqlite3.Row
    keys = {r["key"]: dict(r) for r in c.execute("SELECT key, host, page_type, state, parser_version FROM keys")}
    verdicts = key_verdicts(c)
    html_by_url = html_index(data_dir)
    sample_html = {r["url"]: r["html_path"] for r in c.execute("SELECT url, html_path FROM samples WHERE html_path IS NOT NULL")
                   if r["html_path"] and os.path.exists(r["html_path"])}
    fmetas, fpages = ({}, {}) if a.no_failure_store else failure_store(data_dir)

    where, args = ["status = 'ok'"], []
    if t0:
        where.append("ts >= ?"); args.append(t0)
    if t1:
        where.append("ts < ?"); args.append(t1)
    reqs = c.execute(f"SELECT * FROM requests WHERE {' AND '.join(where)} ORDER BY id", args).fetchall()

    st = collections.Counter()
    by_route, by_type, html_by_route = collections.Counter(), collections.Counter(), collections.Counter()
    records, seen_urls = [], set()
    rate = max(0.0, min(1.0, a.sample_rate))
    html_out = os.path.join(a.out, "html") if a.out else ""

    def attach_html(rec, url, page_type):
        path, origin = None, None
        if url in sample_html:
            path, origin = sample_html[url], "sample"
        elif url in fpages and fpages[url]["html_path"]:
            path, origin = fpages[url]["html_path"], "failure-store"
        elif url in html_by_url:
            path, origin = html_by_url[url]
        if not path:
            rec["html"] = None
            return
        if a.copy_html and not a.dry_run:
            os.makedirs(html_out, exist_ok=True)
            dst = os.path.join(html_out, os.path.basename(path))
            if not os.path.exists(dst):
                if page_type == "real_estate_listing":
                    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
                        masked, _ = lib.mask_pii(f.read())
                    with gzip.open(dst, "wt", encoding="utf-8") as f:
                        f.write(masked)
                else:
                    shutil.copyfile(path, dst)
            path = dst
        rec["html"] = {"path": os.path.abspath(path), "from": origin}

    chunk = 5000
    for i in range(0, len(reqs), chunk):
        part = reqs[i:i + chunk]
        ids = [r["id"] for r in part]
        marks = ",".join("?" * len(ids))
        outs = collections.defaultdict(dict)
        for o in c.execute(f"SELECT request_id, source, data, confidence, meta FROM outputs WHERE request_id IN ({marks})", ids):
            outs[o["request_id"]][o["source"]] = o
        comps = {r["request_id"]: r for r in c.execute(f"SELECT * FROM comparisons WHERE request_id IN ({marks})", ids)}
        for r in part:
            k = keys.get(r["key"]) or {}
            pt = k.get("page_type") or (r["key"] or "|").split("|")[1]
            if pt not in want:
                continue
            st["requests in window"] += 1
            route = r["route"] or "unknown"
            comp = comps.get(r["id"])
            per_field = (loads(comp["per_field"]) if comp else None) or {}
            disagree = any(v.get("ok") is False for v in per_field.values() if isinstance(v, dict))
            failure = r["key"] in fmetas
            keep = route in ("laya", "both") or failure or disagree or lib.stable_bucket(lib.norm_url(r["url"]), 10000) < rate * 10000
            if not keep:
                st["parser-routed, not sampled"] += 1
                continue
            o = outs.get(r["id"], {})
            lay, par = o.get("laya"), o.get("parser")
            rec = {"request_id": r["id"], "ts": r["ts"],
                   "date": dt.datetime.fromtimestamp(r["ts"], dt.timezone.utc).strftime("%Y-%m-%d"),
                   "key": r["key"], "page_type": pt, "host": lib.host(r["url"]), "domain": lib.domain(r["url"]),
                   "url": lib.strip_query_for_export(r["url"]), "route": route, "parser_version": r["parser_version"],
                   "k": r["k"], "credits": r["credits"],
                   "laya": {"data": loads(lay["data"]), "conf": loads(lay["confidence"])} if lay else None,
                   "parser": {"data": loads(par["data"]), "conf": loads(par["confidence"]),
                              "missing": (loads(par["meta"]) or {}).get("missing")} if par else None,
                   "check": {"overlap": comp["overlap"], "fields": {f: v.get("ok") for f, v in per_field.items()
                                                                     if isinstance(v, dict)}} if comp else None,
                   "key_verdict": verdicts.get(r["key"]),
                   "failure_site": ({"acc": (fmetas[r["key"]].get("grade") or {}).get("acc"),
                                     "proven_wrong": (fmetas[r["key"]].get("grade") or {}).get("proven_wrong")}
                                    if failure else None),
                   "tags": sorted({"learning" if route == "laya" else "check" if route == "both" else "parser",
                                   *(["failure-site"] if failure else []), *(["disagreement"] if disagree else [])})}
            if pt == "real_estate_listing":
                for side in ("laya", "parser"):
                    if rec[side]:
                        rec[side]["data"], n = mask_values(rec[side]["data"])
                        st["real-estate values masked"] += n
            attach_html(rec, r["url"], pt)
            seen_urls.add(r["url"])
            records.append(rec)
            by_route[route] += 1
            by_type[pt] += 1
            html_by_route[route] += rec["html"] is not None
            if a.max_records and len(records) >= a.max_records:
                break
        if a.max_records and len(records) >= a.max_records:
            break

    # failure-store pages that never were a request (sitemap harvest): still labelled pages of hard sites
    for url, p in fpages.items():
        if url in seen_urls or p["page_type"] not in want or (a.max_records and len(records) >= a.max_records):
            continue
        ts = p.get("ts") or 0
        if (t0 and ts < t0) or (t1 and ts >= t1):
            continue
        meta = fmetas[p["key"]]
        rec = {"request_id": p.get("request_id"), "ts": ts, "date": dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d") if ts else None,
               "key": p["key"], "page_type": p["page_type"], "host": lib.host(url), "domain": lib.domain(url),
               "url": lib.strip_query_for_export(url), "route": f"failure-store:{(p.get('provenance') or {}).get('source', '?')}",
               "parser_version": (p.get("provenance") or {}).get("parser_version"), "k": None, "credits": None,
               "laya": {"data": p.get("laya"), "conf": p.get("laya_conf")} if p.get("laya") else None,
               "parser": {"data": p.get("labels"), "conf": None, "missing": None} if p.get("labels") else None,
               "check": None, "key_verdict": verdicts.get(p["key"]),
               "failure_site": {"acc": (meta.get("grade") or {}).get("acc"), "proven_wrong": (meta.get("grade") or {}).get("proven_wrong")},
               "tags": ["failure-site", "failure-store"]}
        attach_html(rec, url, p["page_type"])
        records.append(rec)
        by_route[rec["route"]] += 1
        by_type[p["page_type"]] += 1
        html_by_route[rec["route"]] += rec["html"] is not None

    n = len(records)
    with_html = sum(1 for r in records if r["html"])
    report = {
        "db": os.path.abspath(a.db), "window": [a.since or None, a.until or None], "page_types": sorted(want),
        "sample_rate_parser_route": rate, "requests_in_window": st["requests in window"], "records": n,
        "records_by_route": dict(by_route), "records_by_page_type": dict(by_type),
        "with_html": with_html, "html_coverage": round(with_html / n, 4) if n else 0.0,
        "html_coverage_by_route": {k: round(html_by_route[k] / v, 3) for k, v in by_route.items()},
        "disagreement_records": sum("disagreement" in r["tags"] for r in records),
        "failure_site_records": sum("failure-site" in r["tags"] for r in records),
        "keys_with_screenshot_verified_parser": sum(1 for v in verdicts.values() if v["screenshot_verified"]),
        "keys_total": len(keys),
        "real_estate_values_masked": st["real-estate values masked"],
        "not_captured_by_this_store": [
            "page HTML of most served requests (STORE_HTML is off; the replay cache only fills in record mode)",
            "which Laya model and settings answered each request (needed to compare models on live traffic)",
            "the customer (tenant) of each request (needed for the customer-data decision and deletion on request)",
            "per-page backend referee values (only per build, in jobs.backend)"],
        "dry_run": a.dry_run,
    }
    # the screenshot-verified parser of each exported key (AI-written: build_dataset.py uses it only when
    # policy.json grants ai_written_labels, and otherwise only counts what it would add)
    specs = []
    for key in sorted({r["key"] for r in records}):
        v = verdicts.get(key)
        if v and v["screenshot_verified"]:
            row = c.execute("SELECT spec FROM parsers WHERE key=? AND version=?", (key, v["parser_version"])).fetchone()
            if row:
                specs.append({"key": key, "version": v["parser_version"], "spec": loads(row["spec"])})
    report["verified_parser_specs"] = len(specs)
    if not a.dry_run:
        lib.write_jsonl(os.path.join(a.out, "parsers.jsonl"), specs)
        lib.write_jsonl(os.path.join(a.out, "records.jsonl"), records)
        lib.write_json(os.path.join(a.out, "export_report.json"), report)
    print(json.dumps({k: v for k, v in report.items() if k != "not_captured_by_this_store"}, indent=1))
    print(("DRY-RUN: nothing written" if a.dry_run else f"EXPORT-OK {n} records -> {os.path.join(a.out, 'records.jsonl')}"))


if __name__ == "__main__":
    main()
