"""Head-to-head run: for each URL, our Scrape.do fetch + parser and every chosen provider fire at the same moment.

Usage:
  python run.py --label smoke --uids a,b,c --providers zyte,scrapfly,...
  python run.py --label full --rest --providers ...      (every test URL not yet done for that provider)
Ours (row a): Scrape.do with the autoparser's fetch settings (core/fetcher.py: plain, then super=true when blocked;
SCRAPEDO_PARAMS {} as in the demo), HTML saved, then the key's active parser run offline (core/parser_runtime.run).
Caps: ctlib's CAP_PROVIDER_USD per provider and CAP_TOTAL_USD in total (at the rates of the plans held) and
CAP_SDO_CREDITS Scrape.do credits; a provider at its cap is skipped.
Results: data/results/<provider>.jsonl (one line per call, latest line per uid wins in the analysis).
"""
import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ["CUDA_VISIBLE_DEVICES"] = "-1"  # never touch the GPU: the demo server holds it
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["AP_DATA_DIR"] = os.path.join(HERE, "data", "ap_shadow")  # autoparser modules never write under autoparser/data
sys.path.insert(0, HERE)

import httpx  # noqa: E402

import ctlib  # noqa: E402
import providers  # noqa: E402
import providers_tuned  # noqa: E402,F401  (C2 tuned extractors register themselves)

sys.path.insert(0, ctlib.AUTOPARSER)
from core import parser_runtime  # noqa: E402
from core.fetcher import is_blocked, BLOCKED  # noqa: E402

RESULTS = os.path.join(ctlib.DATA, "results")
BC = bool(os.environ.get("CT_DATA"))  # a B/C rerun: the B/C caps of ctlib.CAPS_BC
LIMITS = {"zyte": 8, "zyte_http": 8, "scrapfly": 5, "zenrows": 8, "scrapingbee": 8, "firecrawl": 5,
          "scrapegraphai": 5, "scrapingant": 1, "apify": 2, "scraperapi": 3, "firecrawl_full": 5, "firecrawl_t": 4, "scrapegraphai_t": 4,
          "scrapingbee_t": 6, "scrapfly_p": 3, "zyte_t": 6, "scrapedo": 16}
SEM = {k: threading.Semaphore(v) for k, v in LIMITS.items()}
_lock = threading.Lock()


def write_result(provider, rec, label):
    os.makedirs(RESULTS, exist_ok=True)
    rec = {**rec, "label": label, "ts": round(time.time(), 3)}
    with _lock:
        with open(os.path.join(RESULTS, provider + ".jsonl"), "a", encoding="utf-8", newline="\n") as f:
            f.write(ctlib.redact(json.dumps(rec, ensure_ascii=False, default=str)) + "\n")


def done_uids(provider):
    p = os.path.join(RESULTS, provider + ".jsonl")
    out = set()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r.get("label") != "probe":
                        out.add(r["uid"])
                except (ValueError, KeyError):
                    pass
    return out


_client = httpx.Client(timeout=90, follow_redirects=True)


def scrapedo_get(url, extra=None):
    params = {"token": ctlib.env("SCRAPE_DO_TOKEN"), "url": url, **(extra or {})}
    t0 = time.time()
    r = _client.get("https://api.scrape.do/", params=params)
    cost = int(r.headers.get("scrape.do-request-cost", "0") or 0)
    return r.status_code, r.text, cost, int((time.time() - t0) * 1000)


def ours(item, label):
    """Row (a): Scrape.do fetch (autoparser levels) + the active parser on that HTML."""
    capped = (not ctlib.sdo_ok()) if BC else \
        ctlib.spend("scrapedo").get("scrapedo", {"credits": 0})["credits"] >= ctlib.CAP_SDO_CREDITS - 20
    if capped:
        rec = {"provider": "ours", "uid": item["uid"], "ok": False, "skipped": "Scrape.do credit cap", "data": {}}
        write_result("ours", rec, label)
        return rec
    t0 = time.time()
    levels = [("plain", None), ("super", {"super": "true"})]
    total, status, body, level, err = 0, None, "", None, None
    for name, extra in levels:
        try:
            status, body, cost, _ = scrapedo_get(item["url"], extra)
        except httpx.HTTPError as e:
            err = ctlib.redact(f"{type(e).__name__}: {e}")
            status, body, cost = None, "", 0
        total += cost
        if status is not None and not is_blocked(status, body):
            level = name
            break
        if status in (404, 410) and not BLOCKED.search(body or ""):
            break
    fetch_ms = int((time.time() - t0) * 1000)
    ctlib.log_call("scrapedo", {"uid": item["uid"], "credits": total, "usd": total * providers.HELD["scrapedo"],
                                "status": status, "level": level})
    rec = {"provider": "ours", "uid": item["uid"], "page_type": item["page_type"], "fetch_ms": fetch_ms,
           "credits": total, "usd": total * providers.HELD["scrapedo"], "level": level, "http": status,
           "t_start": round(t0, 3)}
    if level is None:
        rec.update(ok=False, error=err or f"blocked or failed (HTTP {status}, {len(body)} bytes)", ms=fetch_ms, data={})
        write_result("ours", rec, label)
        return rec
    ctlib.write_text(ctlib.html_path(item["uid"]), body)
    if item.get("spec") is None:  # C3 failed sites: the fetch is evidence only, ours = Laya's recorded snapshot
        rec.update(ok=False, evidence_only=True, ms=fetch_ms, data={}, html_bytes=len(body))
        write_result("ours", rec, label)
        return rec
    t1 = time.time()
    try:
        pres = parser_runtime.run(item["spec"], body, item["url"])
        data, missing, fb = pres["data"], pres["missing"], sorted(pres.get("fallback") or {})
        perr = None
    except Exception as e:  # a spec error is a parser failure, not a fetch failure
        data, missing, fb, perr = {}, [], [], f"{type(e).__name__}: {e}"
    parse_ms = round((time.time() - t1) * 1000, 1)
    ok = perr is None and any(v not in (None, "", []) for v in data.values())
    rec.update(ok=ok, parse_ms=parse_ms, ms=fetch_ms + int(parse_ms), data=data, missing=missing,
               laya_fallback_fields=fb, error=perr, html_bytes=len(body))
    write_result("ours", rec, label)
    return rec


def call_provider(name, item, label):
    sp = ctlib.spend(name).get(name, {"usd": 0})["usd"]
    over = (not ctlib.cap_ok(name)) if BC else (sp >= ctlib.CAP_PROVIDER_USD or ctlib.total_usd() >= ctlib.CAP_TOTAL_USD)
    if over:
        rec = {"provider": name, "uid": item["uid"], "ok": False, "skipped": "cap reached", "usd": 0}
        write_result(name, rec, label)
        return rec
    with SEM[name]:
        t0 = time.time()
        tries = 0
        while True:
            try:
                rec = providers.PROVIDERS[name](item)
            except Exception as e:
                rec = providers.result(name, item, error=ctlib.redact(f"{type(e).__name__}: {e}"))
            # C2 runs beside Part B on the same accounts: a 429 (plan concurrency or rate limit, not billed) is our
            # contention, not the provider failing the page, so wait and send it again
            if BC and rec.get("http") == 429 and tries < 6:
                tries += 1
                time.sleep(20)
                continue
            break
        if tries:
            rec["retries_429"] = tries
        rec["t_start"] = round(t0, 3)
    ctlib.log_call(name, {"uid": item["uid"], "usd": rec.get("usd") or 0, "credits": rec.get("credits"),
                          "http": rec.get("http"), "ok": rec.get("ok"), "config": rec.get("config")})
    write_result(name, rec, label)
    return rec


def zenrows_ready():
    """Hosts ZenRows Extract serves for us: our prepared domains that reached ready, plus amazon.com (prepared by others)."""
    st = ctlib.load_json(os.path.join(ctlib.DATA, "zenrows_prep.json"), {})
    return {d for d, v in st.items() if v.get("final") == "ready"} | {"amazon.com"}


ZR_READY = None


def run_url(item, provs, label, pool):
    global ZR_READY
    if BC:
        warned = False
        while not ctlib.disk_ok(1.0):  # disk guard: below 1 GB on C:, stop issuing new requests
            if not warned:
                print("DISK LOW: C: under 1 GB free, new requests paused", flush=True)
                warned = True
            time.sleep(60)
    futs = {"ours": pool.submit(ours, item, label)} if "ours" in provs else {}
    for p in provs:
        if p == "zenrows":
            if item["host"].removeprefix("www.") not in zenrows_ready():
                continue  # unprepared domain: Extract answers 403 REQS007 (probed separately)
        if p == "zyte_t" and item["page_type"] != "real_estate_listing":
            continue  # C2: Zyte's custom attributes are tuned for real estate only (its product model has no prompt)
        if p != "ours":
            futs[p] = pool.submit(call_provider, p, item, label)
    out = {p: f.result() for p, f in futs.items()}
    line = " ".join(f"{p}:{'ok' if r.get('ok') else 'X'}{'' if r.get('ms') is None else '/' + str(round(r['ms'] / 1000, 1)) + 's'}"
                    for p, r in out.items())
    print(f"{item['uid']:<18} {line}", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--providers", required=True)
    ap.add_argument("--uids", default="")
    ap.add_argument("--rest", action="store_true", help="every test URL not yet done for the first listed provider")
    ap.add_argument("--wave", type=int, default=3, help="URLs in flight at once")
    ap.add_argument("--no-ours", action="store_true")
    ap.add_argument("--redo-network", action="store_true", help="redo calls that failed on our side's network (DNS)")
    a = ap.parse_args()
    items = ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))
    provs = [p for p in a.providers.split(",") if p]
    if not a.no_ours:
        provs = ["ours"] + provs
    if a.uids:
        want = a.uids.split(",")
        items = [x for x in items if x["uid"] in want]
    elif a.rest:
        done = done_uids(provs[1] if provs[0] == "ours" and len(provs) > 1 else provs[0])
        items = [x for x in items if x["uid"] not in done]
    elif a.redo_network:
        # client-side network failures (DNS, connect, read timeout on our side) are not the provider's failure: redo them
        p = provs[1] if provs[0] == "ours" else provs[0]
        last = {}
        path = os.path.join(RESULTS, p + ".jsonl")
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            last[r["uid"]] = r
        bad = {u for u, r in last.items() if not r.get("ok") and r.get("http") is None and
               any(s in str(r.get("error")) for s in ("ConnectError", "getaddrinfo", "ConnectTimeout"))}
        items = [x for x in items if x["uid"] in bad]
    sdo = ctlib.spend("scrapedo").get("scrapedo", {"credits": 0})["credits"]
    print(f"{len(items)} URLs x {provs}  (Scrape.do credits so far {sdo:.0f}, provider $ so far {ctlib.total_usd():.3f})")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as pool, ThreadPoolExecutor(max_workers=a.wave) as outer:
        list(outer.map(lambda it: run_url(it, provs, a.label, pool), items))
    print(f"done in {time.time() - t0:.0f}s")
    sp = ctlib.spend()
    for p, v in sorted(sp.items()):
        print(f"  spend {p:<14} calls {v['calls']:>4}  credits {v['credits']:>8.1f}  ${v['usd']:.4f}")
    print(f"  provider total ${ctlib.total_usd():.3f} (cap ${ctlib.CAP_TOTAL_USD}); Scrape.do credits "
          f"{sp.get('scrapedo', {}).get('credits', 0):.0f} (cap {ctlib.CAP_SDO_CREDITS})")
    if BC:
        s = ctlib.spend_bc()
        print(f"  B+C so far: ${s['total']:.3f} of ${ctlib.CAPS_BC['total']} {s['by_provider']}; our Scrape.do credits "
              f"{s['sdo_credits']:.0f} (+ the server's own, read from /v1/state)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
