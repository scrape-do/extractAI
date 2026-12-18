"""Part B: 20 new sites, cold then steady, against the competitors in the same minute.

  CT_DATA=data/b python b_run.py [--sites host1,host2] [--stagger 150] [--only-held]
Per site (one thread, started --stagger seconds after the previous one):
  cold:  each cold URL -> POST http://127.0.0.1:8077/v1/scrape {url, page_type} (ours-cold: Laya while LEARNING),
         and in the same moment Zyte (browser, HTTP), Scrapfly, ScrapingBee, Firecrawl, ScrapeGraphAI, plus our own
         Scrape.do copy of the page (evidence for judging). A cold URL the server cannot fetch is replaced by a spare
         so the stack can reach N_LEARN (10) pages.
  build: the server starts a parser build by itself after the 10th page (an agent session answers the builder turns).
         GET /v1/keys/{key} every 30 s until ACTIVE, or the job ends without a parser, or 75 min after the 10th page.
  held:  the 8 held-out URLs the same way (ours-steady: whatever the server answers, parser or Laya).
Server calls: POST /v1/scrape for these sites' URLs only, and GETs. Nothing else.
Results: data/b/results/<provider>.jsonl (phase cold/held), data/b/sites_status.json (timings per site).
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.parse

os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("CT_DATA", os.path.join(HERE, "data", "b"))
sys.path.insert(0, HERE)

import httpx  # noqa: E402

import ctlib  # noqa: E402
import providers  # noqa: E402
import run  # noqa: E402  (write_result, semaphores, Scrape.do fetch levels)

SERVER = "http://127.0.0.1:8077"
COMPETITORS = ["zyte", "zyte_http", "scrapfly", "scrapingbee", "firecrawl_full", "scrapegraphai"]
OUTNAME = {"firecrawl_full": "firecrawl"}
STATUS = os.path.join(ctlib.DATA, "sites_status.json")
_slock = threading.Lock()
_srv = httpx.Client(timeout=320)


def status_update(host, **kw):
    with _slock:
        st = ctlib.load_json(STATUS, {})
        st.setdefault(host, {}).update(kw)
        ctlib.save_json(STATUS, st)


def server_scrape(item, phase):
    t0 = time.time()
    try:
        r = _srv.post(SERVER + "/v1/scrape", json={"url": item["url"], "page_type": item["page_type"]})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text[:300]}
        code = r.status_code
    except httpx.HTTPError as e:
        body, code = {"error": f"{type(e).__name__}: {e}"}, None
    ms = int((time.time() - t0) * 1000)
    md = body.get("metadata") or {}
    data = body.get("data") or {}
    rec = {"provider": "ours_server", "uid": item["uid"], "page_type": item["page_type"], "phase": phase,
           "ok": code == 200 and any(v not in (None, "", []) for v in data.values()), "http": code, "ms": ms,
           "route": md.get("route"), "state": md.get("state"), "key": md.get("key"),
           "server_ms": md.get("ms"), "fetch": md.get("fetch"), "credits": (md.get("fetch") or {}).get("credits"),
           "parser_version": md.get("parser_version"), "fieldConfidence": md.get("fieldConfidence"),
           "sources": md.get("sources"), "data": data, "error": body.get("error"), "t_start": round(t0, 3)}
    run.write_result("ours_server", rec, phase)
    return rec


def evidence(item, phase):
    """Our own Scrape.do copy of the page (autoparser fetch levels), saved for the judge. Not a scored row."""
    if not ctlib.sdo_ok():
        return {"ok": False, "skipped": "credit cap"}
    t0 = time.time()
    total, status, body, level = 0, None, "", None
    for name, extra in (("plain", None), ("super", {"super": "true"})):
        try:
            status, body, cost, _ = run.scrapedo_get(item["url"], extra)
        except httpx.HTTPError:
            status, body, cost = None, "", 0
        total += cost
        if status is not None and not run.is_blocked(status, body):
            level = name
            break
        if status in (404, 410):
            break
    ctlib.log_call("scrapedo", {"uid": item["uid"], "credits": total, "usd": total * providers.HELD["scrapedo"],
                                "status": status, "level": level, "phase": phase})
    if level:
        ctlib.write_text(ctlib.html_path(item["uid"]), body)
    rec = {"provider": "scrapedo_copy", "uid": item["uid"], "phase": phase, "ok": bool(level), "http": status,
           "credits": total, "ms": int((time.time() - t0) * 1000), "t_start": round(t0, 3)}
    run.write_result("scrapedo_copy", rec, phase)
    return rec


def competitor(name, item, phase):
    out = OUTNAME.get(name, name)
    if not ctlib.cap_ok(out):
        rec = {"provider": out, "uid": item["uid"], "ok": False, "skipped": "cap reached", "usd": 0, "phase": phase}
        run.write_result(out, rec, phase)
        return rec
    with run.SEM[name]:
        t0 = time.time()
        try:
            rec = providers.PROVIDERS[name](item)
        except Exception as e:
            rec = providers.result(out, item, error=ctlib.redact(f"{type(e).__name__}: {e}"))
        rec["t_start"] = round(t0, 3)
    rec["provider"], rec["phase"] = out, phase
    ctlib.log_call(out, {"uid": item["uid"], "usd": rec.get("usd") or 0, "credits": rec.get("credits"),
                         "http": rec.get("http"), "ok": rec.get("ok"), "config": rec.get("config"), "phase": phase})
    run.write_result(out, rec, phase)
    return rec


def wait_for_disk():
    """Disk guard (28 Oct): if C: drops below 1 GB, stop issuing new requests (and report). Pauses until it recovers."""
    warned = False
    while not ctlib.disk_ok(1.0):
        if not warned:
            print("DISK LOW: C: under 1 GB free, new requests paused", flush=True)
            warned = True
        time.sleep(60)
    if warned:
        print("DISK OK again: resuming", flush=True)


def one_url(item, phase, pool):
    wait_for_disk()
    futs = {"ours_server": pool.submit(server_scrape, item, phase), "copy": pool.submit(evidence, item, phase)}
    for c in COMPETITORS:
        futs[c] = pool.submit(competitor, c, item, phase)
    res = {k: f.result() for k, f in futs.items()}
    line = " ".join(f"{OUTNAME.get(k, k)[:9]}:{'ok' if r.get('ok') else 'X'}" for k, r in res.items())
    o = res["ours_server"]
    print(f"[{phase}] {item['uid']:<18} route={o.get('route')} state={o.get('state')} {line}", flush=True)
    return res


def key_detail(key):
    try:
        r = _srv.get(SERVER + "/v1/keys/" + urllib.parse.quote(key, safe=""), timeout=60)
        return r.json()
    except (httpx.HTTPError, ValueError):
        return None


def site_thread(site, delay, pool, only_held=False):
    time.sleep(delay)
    host, pt = site["host"], site["page_type"]
    short = site["short"]
    t_first = time.time()
    status_update(host, started=t_first, page_type=pt)
    key = None
    n_ok = 0
    if not only_held:
        queue = [(u, f"{short}-c{i}") for i, u in enumerate(site["cold"])]
        spares = [(u, f"{short}-s{i}") for i, u in enumerate(site["spares"])]
        sent = 0
        while queue and n_ok < 10:
            u, uid = queue.pop(0)
            item = {"uid": uid, "url": u, "page_type": pt, "host": host}
            res = one_url(item, "cold", pool)
            sent += 1
            o = res["ours_server"]
            key = key or o.get("key")
            if o.get("http") == 200:
                n_ok += 1
            elif spares:
                queue.append(spares.pop(0))  # the stack needs 10 fetched pages
        status_update(host, cold_sent=sent, cold_ok=n_ok, t_tenth=time.time(), key=key)
    else:
        key = ctlib.load_json(STATUS, {}).get(host, {}).get("key")
    # wait for the build
    t10 = ctlib.load_json(STATUS, {}).get(host, {}).get("t_tenth", time.time())
    outcome, detail = "timeout", None
    while time.time() - t10 < 75 * 60 and key:
        d = key_detail(key)
        if d:
            jobs = d.get("jobs") or []
            last = jobs[-1] if jobs else None  # ORDER BY id: newest last
            if d.get("state") in ("ACTIVE", "DEGRADED"):
                outcome, detail = "active", {"state": d.get("state"), "version": d.get("parser_version"),
                                             "job": last and {k: last.get(k) for k in ("id", "status", "started_ts", "ended_ts", "error")}}
                break
            if last and last.get("status") not in ("running", "queued", None) and not d.get("job") and \
                    d.get("state") in ("LEARNING", "LAYA_ONLY"):
                outcome, detail = "failed", {"state": d.get("state"), "note": d.get("note"),
                                             "job": {k: last.get(k) for k in ("id", "status", "started_ts", "ended_ts", "error")}}
                break
            status_update(host, waiting_state=d.get("state"), waiting_job=(last or {}).get("status"))
        time.sleep(30)
    t_ready = time.time()
    status_update(host, build=outcome, build_detail=detail, t_ready=t_ready,
                  minutes_first_to_ready=round((t_ready - t_first) / 60, 1),
                  minutes_tenth_to_ready=round((t_ready - t10) / 60, 1))
    print(f"### {host}: build {outcome} after {(t_ready - t_first) / 60:.1f} min from the first request", flush=True)
    for i, u in enumerate(site["held"]):
        one_url({"uid": f"{short}-h{i}", "url": u, "page_type": pt, "host": host}, "held", pool)
    status_update(host, done=time.time())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sites", default="")
    ap.add_argument("--stagger", type=int, default=150)
    ap.add_argument("--only-held", action="store_true")
    a = ap.parse_args()
    sites = ctlib.load_json(os.path.join(ctlib.ROOT_DATA, "b", "sites.json"))
    if a.sites:
        want = a.sites.split(",")
        sites = [s for s in sites if s["host"] in want]
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=96)
    threads = []
    for i, s in enumerate(sites):
        t = threading.Thread(target=site_thread, args=(s, i * a.stagger, pool, a.only_held), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    s = ctlib.spend_bc()
    print(f"B+C spend so far ${s['total']:.3f} {s['by_provider']}; our Scrape.do credits {s['sdo_credits']:.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
