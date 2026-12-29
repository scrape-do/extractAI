"""Tier 2 end to end without spending: a new site's pages through POST /v1/scrape until a parser build starts.

  python tools/builder_dry_run.py --url http://127.0.0.1:8079 --plan plan.json --key "<key from the plan>"

Run it against a service whose writer cannot be reached (WRITER_BASE_URL=http://127.0.0.1:9/v1, a port nothing
listens on; and, to stay offline, AP_BACKEND_CHECK=off, AP_VISUAL_CHECK=false). Each page goes in with its HTML, so
nothing is fetched. Expected: Laya answers the first N_LEARN pages (route laya, state LEARNING), the N_LEARN-th sample
starts a create job (BUILDING), the job builds the prompt and stops at the writer call ("writer server unreachable"),
the key returns to LEARNING with that note, and nothing is spent. With a writer server running this same run would
build a real parser.
"""
import argparse
import os
import gzip
import json
import time
import urllib.parse

import httpx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8079")
    ap.add_argument("--plan", required=True, help="tier2_compare.py pick output (cached pages per site)")
    ap.add_argument("--key", required=True)
    ap.add_argument("--token", default=os.environ.get("SDOAI_ADMIN_TOKEN", ""), help="admin token (state, settings)")
    ap.add_argument("--api-token", default=os.environ.get("SDOAI_API_TOKEN", ""), help="API token (/v1/scrape)")
    a = ap.parse_args()
    base = a.url.rstrip("/")
    hdr = {"Authorization": f"Bearer {a.token}"} if a.token else {}
    site = next(p for p in json.load(open(a.plan, encoding="utf-8")) if p["key"] == a.key)
    pt = a.key.split("|")[1]
    routes = []
    with httpx.Client(timeout=300, headers=hdr) as c:
        n_learn = c.get(base + "/v1/settings").json()["settings"]["N_LEARN"]
        for u in site["urls"][:n_learn]:
            with gzip.open(site["files"][u], "rt", encoding="utf-8") as fh:
                html = fh.read()
            r = c.post(base + "/v1/scrape", json={"url": u, "page_type": pt, "html": html},
                       headers={"Authorization": f"Bearer {a.api_token}"} if a.api_token else {})
            m = r.json().get("metadata", {})
            filled = sum(1 for v in (r.json().get("data") or {}).values() if v not in (None, "", [], {}))
            routes.append({"http": r.status_code, "route": m.get("route"), "state": m.get("state"),
                           "fetch": (m.get("fetch") or {}).get("source"), "fields_filled": filled})
        key = None
        for _ in range(60):  # the job runs in a worker thread: wait for it to end
            st = c.get(base + "/v1/state").json()
            ks = [k for k in st["keys"] if k["host"] == a.key.split("|")[0] and k["page_type"] == pt]
            key = ks[0] if ks else None
            if key and not key.get("job") and st["totals"]["writer_running"] == 0 and key["jobs"] >= 1:
                break
            time.sleep(1)
        detail = c.get(base + "/v1/keys/" + urllib.parse.quote(key["key"], safe="")).json()
        tot = c.get(base + "/v1/state").json()["totals"]
    jobs = [{k: j.get(k) for k in ("reason", "status", "n_samples", "cost_usd", "error")} for j in detail["jobs"]]
    out = {"requests": routes, "key": key["key"], "state_after": key["state"], "stack": key["stack"],
           "note": key["note"], "jobs": jobs, "writer_cost_usd": tot["writer_cost_usd"],
           "laya_calls": tot["laya_calls"], "parser_calls": tot["parser_calls"]}
    out["pass"] = (all(r["http"] == 200 and r["route"] == "laya" and r["fetch"] == "request" for r in routes)
                   and len(jobs) == 1 and jobs[0]["status"] == "failed" and "writer server unreachable" in (jobs[0]["error"] or "")
                   and key["state"] == "LEARNING" and tot["writer_cost_usd"] == 0)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
