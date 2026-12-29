"""Fetch pages with Scrape.do into RUN/<sub>/<page_id>.html.gz (+ .json meta), logging every credit to the ledger.

  python listing/fetch.py --urls seeds/eval_urls.jsonl --sub pages [--max-level render] [--workers 4]

Input lines: {"url", ...any meta (vertical, lang, set)}; meta is kept in the page's .json.
Levels tried in order until the page has content: plain (1 credit) -> render (5) -> super (10) -> super+render (25).
A page "has content" when it is not a block page and has >= 30 links and >= 1500 chars of visible text.
Stops before a call when the ledger's credits would pass the cap (common.CREDIT_CAP). Already-fetched pages are skipped.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import threading
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

API = "https://api.scrape.do/"
LEVELS = [("plain", {}), ("render", {"render": "true"}), ("super", {"super": "true"}),
          ("super+render", {"super": "true", "render": "true"})]
EST = {"plain": 1, "render": 5, "super": 10, "super+render": 25}
BLOCKED = re.compile(r"captcha|access denied|are you a robot|verify you are human|unusual traffic|cf-chl|challenge-platform|"
                     r"px-captcha|datadome|perimeterx|request unsuccessful|incapsula|pardon our interruption|"
                     r"bot detection|blocked|forbidden", re.I)
_lock = threading.Lock()


def content_ok(status, body):
    if status != 200 or len(body) < 3000:
        return False, f"status {status} len {len(body)}"
    doc = C.parse_doc(body)
    bodies = doc.xpath("//body")
    if not bodies:
        return False, "no body"
    text = C.text_of(bodies[0])
    links = len(doc.xpath("//body//a[@href]"))
    if len(text) < 1500 or links < 30:
        if BLOCKED.search(body[:200000]):
            return False, f"blocked text={len(text)} links={links}"
        return False, f"thin text={len(text)} links={links}"
    if len(text) < 6000 and BLOCKED.search(text[:6000]):
        return False, f"blocked-ish text={len(text)}"
    return True, f"text={len(text)} links={links}"


def call(url, params, timeout=90):
    token = C.secret("SCRAPE_DO_TOKEN")
    q = {"token": token, "url": url, **params}
    t0 = time.time()
    try:
        r = httpx.get(API, params=q, timeout=timeout, follow_redirects=True)
    except httpx.HTTPError as e:
        return None, "", 0, f"{type(e).__name__}", time.time() - t0
    cost = int(r.headers.get("scrape.do-request-cost", "0") or 0)
    return r.status_code, r.text, cost, None, time.time() - t0


def fetch_one(rec, sub, max_level, force_level=None):
    url = rec["url"]
    pid = rec.get("page_id") or C.page_id(url)
    if os.path.exists(C.page_path(pid, sub)) or os.path.exists(os.path.join(C.SAVE_ROOT, sub, pid + ".html.gz")):
        return pid, "cached", 0
    allowed = [l[0] for l in LEVELS][: [l[0] for l in LEVELS].index(max_level) + 1]
    tries = []
    name = force_level or "plain"
    while name:
        extra = dict(LEVELS)[name]
        params = dict(extra)
        if rec.get("geo"):
            params["geoCode"] = rec["geo"]
        with _lock:
            if C.ledger_totals()["credits"] + EST[name] > C.CREDIT_CAP:
                return pid, "cap reached", 0
            import shutil
            if shutil.disk_usage(C.SAVE_ROOT).free < 1.5 * 1024 ** 3:
                return pid, "disk under 1.5 GB free: stopped", 0
        status, body, cost, err, secs = call(url, params)
        with _lock:
            C.ledger_add("scrapedo", url, cost, level=name, status=status, err=err, secs=round(secs, 1), set=rec.get("set"))
        if rec.get("raw"):  # a data endpoint (products.json, RSS, store API): any 200 with a body
            ok, why = (status == 200 and len(body) > 200), f"raw status {status} len {len(body)}"
        else:
            ok, why = content_ok(status, body) if body else (False, err or "empty")
        tries.append({"level": name, "status": status, "cost": cost, "why": why})
        if ok:
            meta = {**rec, "page_id": pid, "level": name, "status": status, "fetched": time.strftime("%Y-%m-%d %H:%M"),
                    "tries": tries}
            C.save_page(pid, body, meta, sub)
            return pid, f"ok {name} ({why})", sum(t["cost"] for t in tries)
        if force_level:
            break
        # a thin page that is not a block page is a JavaScript shell -> render; a block -> super (residential)
        thin = why.startswith("thin")
        nxt = {"plain": "render" if thin else "super", "render": "super+render", "super": "super+render" if thin else None,
               "super+render": None}[name]
        name = nxt if nxt in allowed else None
    with _lock:
        os.makedirs(os.path.join(C.SAVE_ROOT, sub), exist_ok=True)
        with open(os.path.join(C.SAVE_ROOT, sub, "_failed.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({**rec, "page_id": pid, "tries": tries}) + "\n")
    return pid, "failed " + "; ".join(f"{t['level']}:{t['why']}" for t in tries), sum(t["cost"] for t in tries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True)
    ap.add_argument("--sub", default="pages")
    ap.add_argument("--max-level", default="super+render", choices=[l[0] for l in LEVELS])
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    recs = C.read_jsonl(a.urls)
    fp = os.path.join(C.SAVE_ROOT, a.sub, "_failed.jsonl")
    failed = {json.loads(l)["url"] for l in open(fp, encoding="utf-8")} if os.path.exists(fp) else set()
    recs = [r for r in recs if r["url"] not in failed or r.get("retry")]
    print(f"{len(recs)} urls; ledger before: {C.ledger_totals()}", flush=True)
    with cf.ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(fetch_one, r, a.sub, r.get("max_level") or a.max_level, r.get("level")): r for r in recs}
        for f in cf.as_completed(futs):
            pid, status, cost = f.result()
            print(f"{pid:60s} {cost:3d}  {status}", flush=True)
    print("ledger after:", C.ledger_totals(), flush=True)


if __name__ == "__main__":
    main()
