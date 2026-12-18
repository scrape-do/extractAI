"""Send stored listing pages to a running service and compare its answers with reference outputs, page by page.

  python tools/compare_listing.py --base http://127.0.0.1:8080 --pages <folder> [<folder> ...] --ref <folder>
      [--engine rules+laya|rules] [--n 20] [--save <folder>] [--skip-saved] [--out report.json] [--token <api token>]
      [--warm 2] [--no-confidence]
  python tools/compare_listing.py --from-saved <folder> --ref <folder>      compare two sets of saved answers, no service

Pages: <pid>.html.gz with <pid>.json next to it ({"url", "entity"}), read as the research code reads them (UTF-8 text).
Reference: <pid>.json per page, either an output of the research path (scrape-ai/listing: lists with lids, gate_level)
or an answer saved earlier by this tool (--save). The pages compared are the ones the reference folder names.

What must be equal, per page:
  entries   the main list: the same elements in the same order (lid = the element's preorder index in the parsed page)
  types     organic / sponsored of every entry
  blocks    every other list (sponsored blocks, recommendations): role, container and members
  level     the page confidence: sure / likely / flagged (rules+laya only)
Reported too, not part of the verdict: the confidence checks passed (votes), the fields of every entry.
Uses: the bundle against the research path (the hand-over's equality test); one model against another, or one start of
the service against another (save the first answers with --save, then compare with --ref). --skip-saved resumes an
interrupted run. The last line gives the latency of the requests sent: p50 and p95 of the listing engine's own time and
of the whole request.
"""
import argparse
import glob
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request

SRC = {"ship": "rules"}  # the research run's name for "the rules' list was kept"


def post(base, body, token, timeout=900):
    req = urllib.request.Request(base.rstrip("/") + "/v1/parse", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", **({"authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "replace")[:300]}


def find_page(pid, folders):
    for d in folders:
        p = os.path.join(d, pid + ".html.gz")
        if os.path.exists(p):
            return p
    return None


def load_page(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        html = f.read()
    mp = path[:-len(".html.gz")] + ".json"
    meta = {}
    if os.path.exists(mp):
        with open(mp, encoding="utf-8") as f:
            meta = json.load(f)
    return html, meta


def jload(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm(lists):
    """-> (main entries [(lid, type)], blocks {(role, container lid): [(lid, type)]}, fields {lid: fields})"""
    main, blocks, fields = [], {}, {}
    for L in lists or []:
        items = [(it.get("lid"), it.get("type")) for it in L.get("items") or []]
        if L.get("role") == "main" and not main:
            main = items
            fields = {it.get("lid"): it.get("fields") or {} for it in L.get("items") or []}
        else:
            blocks[(L.get("role"), (L.get("container") or {}).get("lid"))] = items
    return main, blocks, fields


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else None


def answer(out):
    """The part of a service response that is kept and compared (the shape of a research output file)."""
    md = out["metadata"]
    conf = md.get("confidence") or {}
    return {"lists": out["data"]["lists"], "gate_level": out["confidence"], "gate_votes": conf.get("checks_passed"),
            "gate_failed": conf.get("failed"), "src": md.get("list_source"), "engine": out["engine"], "model": md["model"],
            "ms": md.get("ms")}


def compare(pid, got, ref, with_level):
    got_main, got_blocks, got_fields = norm(got.get("lists"))
    ref_main, ref_blocks, ref_fields = norm(ref.get("lists"))
    got_type = dict(got_main)
    row = {"page": pid, "entries": [x for x, _ in got_main] == [x for x, _ in ref_main],
           "types": all(got_type[l] == t for l, t in ref_main if l in got_type),  # of the entries both have
           "blocks": got_blocks == ref_blocks}
    if with_level and ref.get("gate_level") not in (None, "unrated") and got.get("gate_level") not in (None, "unrated"):
        row["level"] = got["gate_level"] == ref["gate_level"]
        row["votes"] = (got.get("gate_votes") == ref.get("gate_votes")
                        and sorted(got.get("gate_failed") or []) == sorted(ref.get("gate_failed") or []))
    row["fields"] = got_fields == ref_fields
    verdict = [k for k in ("entries", "types", "blocks", "level") if row.get(k) is False]
    row["equal"] = not verdict
    if verdict or row.get("votes") is False or not row["fields"]:
        g, r = {x for x, _ in got_main}, {x for x, _ in ref_main}
        row["detail"] = {"entries_ref": len(ref_main), "entries_got": len(got_main), "only_ref": len(r - g), "only_got": len(g - r),
                         "types_differ": sum(1 for l, t in ref_main if l in got_type and got_type[l] != t),
                         "blocks_ref": sorted(f"{k[0]}@{k[1]}:{len(v)}" for k, v in ref_blocks.items()),
                         "blocks_got": sorted(f"{k[0]}@{k[1]}:{len(v)}" for k, v in got_blocks.items()),
                         "level_ref": ref.get("gate_level"), "level_got": got.get("gate_level"),
                         "votes_ref": ref.get("gate_votes"), "votes_got": got.get("gate_votes"),
                         "failed_ref": ref.get("gate_failed"), "failed_got": got.get("gate_failed"),
                         "src_ref": SRC.get(ref.get("src"), ref.get("src")), "src_got": SRC.get(got.get("src"), got.get("src"))}
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--pages", nargs="+", default=[], help="folders holding <pid>.html.gz and <pid>.json")
    ap.add_argument("--ref", default="", help="folder of reference outputs <pid>.json (research outputs or --save files)")
    ap.add_argument("--engine", default="rules+laya", choices=("rules", "rules+laya"))
    ap.add_argument("--n", type=int, default=0, help="only the first n pages (by page id)")
    ap.add_argument("--save", default="", help="save the service's answers here, as reference files for a later run")
    ap.add_argument("--skip-saved", action="store_true", help="with --save: a page whose answer is already saved is not asked again")
    ap.add_argument("--from-saved", default="", help="compare the answers saved in this folder; no service is called")
    ap.add_argument("--out", default="", help="write the full report (JSON) here")
    ap.add_argument("--token", default=os.environ.get("SDOAI_API_TOKEN", ""))
    ap.add_argument("--warm", type=int, default=2, help="requests sent before the clock starts (first-call set-up)")
    ap.add_argument("--no-confidence", action="store_true", help="ask for one reading only (the level is then not compared)")
    a = ap.parse_args()
    if not a.ref and not a.save:
        sys.exit("give --ref (compare) or --save (keep the answers), or both")
    if a.from_saved and not a.ref:
        sys.exit("--from-saved needs --ref")
    if not a.from_saved and not a.pages:
        sys.exit("give --pages (or --from-saved)")
    if a.ref:
        pids = sorted(os.path.basename(f)[:-5] for f in glob.glob(os.path.join(a.ref, "*.json")))
    else:
        pids = sorted({os.path.basename(f)[:-len(".html.gz")] for d in a.pages for f in glob.glob(os.path.join(d, "*.html.gz"))})
    if a.n:
        pids = pids[:a.n]
    if a.save:
        os.makedirs(a.save, exist_ok=True)
    rows, lat, lat_model, lat_wall, missing, failed, reused, warmed = [], [], [], [], [], [], 0, False
    for pid in pids:
        saved = os.path.join(a.from_saved or a.save, pid + ".json") if (a.from_saved or a.save) else ""
        if a.from_saved or (a.skip_saved and saved and os.path.exists(saved)):
            if not os.path.exists(saved):
                missing.append(pid)
                continue
            got = jload(saved)
            reused += 1
        else:
            path = find_page(pid, a.pages)
            if path is None:
                missing.append(pid)
                continue
            html, meta = load_page(path)
            body = {"page_type": "listing_page", "url": meta.get("url") or "https://unknown.invalid/", "html": html,
                    "entity": meta.get("entity") or "generic", "engine": a.engine, "include_lids": True,
                    "confidence": not a.no_confidence}
            if not warmed:
                for _ in range(a.warm):
                    post(a.base, body, a.token)
                warmed = True
            t0 = time.perf_counter()
            status, out = post(a.base, body, a.token)
            wall = (time.perf_counter() - t0) * 1000
            if status != 200:
                failed.append({"page": pid, "status": status, "error": out.get("error") or out.get("detail")})
                continue
            got = answer(out)
            lat_wall.append(wall)
            if a.save:
                with open(saved, "w", encoding="utf-8") as f:
                    json.dump(got, f, ensure_ascii=False)
        if got.get("ms"):
            lat.append(got["ms"]["listing"])
            lat_model.append(got["ms"]["model"])
        if a.ref:
            rows.append(compare(pid, got, jload(os.path.join(a.ref, pid + ".json")), with_level=not a.no_confidence))
    rep = {"base": None if a.from_saved else a.base, "engine": a.engine, "pages_asked": len(lat_wall), "answers_reused": reused,
           "pages_missing": missing, "failed": failed,
           "latency_ms": {"pages": len(lat), "listing_p50": pct(lat, .5), "listing_p95": pct(lat, .95), "model_p50": pct(lat_model, .5),
                          "model_p95": pct(lat_model, .95), "listing_mean": round(sum(lat) / len(lat)) if lat else None,
                          "request_p50": round(pct(lat_wall, .5)) if lat_wall else None,
                          "request_p95": round(pct(lat_wall, .95)) if lat_wall else None}}
    if a.ref:
        keys = [k for k in ("entries", "types", "blocks", "level") if any(k in r for r in rows)]
        rep["compared"] = len(rows)
        rep["equal"] = sum(1 for r in rows if r["equal"])
        rep["equal_by_check"] = {k: sum(1 for r in rows if r.get(k)) for k in keys + ["votes", "fields"] if any(k in r for r in rows)}
        rep["mismatches"] = [r for r in rows if not r["equal"]]
        rep["other_differences"] = [r for r in rows if r["equal"] and "detail" in r]
        print(f"{a.engine}: {rep['equal']} of {rep['compared']} pages equal on " + ", ".join(keys))
        for k, v in rep["equal_by_check"].items():
            print(f"  {k:8s} {v} of {sum(1 for r in rows if k in r)}")
        for r in rep["mismatches"]:
            d = r["detail"]
            print(f"  MISMATCH {r['page']}: " + ", ".join(k for k in keys if r.get(k) is False)
                  + f" | entries {d['entries_ref']} -> {d['entries_got']} (-{d['only_ref']} +{d['only_got']}), types differ {d['types_differ']}, "
                  f"level {d['level_ref']} -> {d['level_got']}, checks {d['votes_ref']} -> {d['votes_got']}, src {d['src_ref']} -> {d['src_got']}")
        for r in rep["other_differences"]:
            what = [k for k in ("votes", "fields") if r.get(k) is False]
            print(f"  note {r['page']}: equal on the verdict; differs in {', '.join(what)}")
    if missing:
        print(f"pages without a page file or a saved answer: {len(missing)}")
    for f in failed:
        print(f"  FAILED {f['page']}: HTTP {f['status']} {f['error']}")
    L = rep["latency_ms"]
    if lat:
        print(f"latency over {len(lat)} pages: listing engine p50 {L['listing_p50']} ms, p95 {L['listing_p95']} ms "
              f"(of which the model p50 {L['model_p50']} ms, p95 {L['model_p95']} ms)"
              + (f"; whole request p50 {L['request_p50']} ms, p95 {L['request_p95']} ms over the {len(lat_wall)} pages asked now" if lat_wall else ""))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1, ensure_ascii=False)
    sys.exit(1 if (a.ref and rep["equal"] != rep["compared"]) or failed or missing else 0)


if __name__ == "__main__":
    main()
