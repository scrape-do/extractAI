"""The two providers on the product gate set (60 unseen shops, 180 pages; competitor-test/gate_set.py made it).

  python competitor-test/gate_run.py probe <label>      credit balance of the two accounts (free calls), saved
  python competitor-test/gate_run.py run [--limit N] [--providers scrapfly,firecrawl] [--workers 3]
  python competitor-test/gate_run.py status

Each provider is called as on 28 Oct (providers.py, from its own docs): Scrapfly's scrape API with
extraction_model=product and its one documented escalation (asp=true) when the first call returns nothing; Firecrawl's
v2 scrape with the json format, our schema and prompt, maxAge 0. One call per page and provider: a page that has a
stored result is never called again, failed or not (--retry-failed asks again for pages whose call did not return
HTTP 200). Every call is logged with the credits it cost. A provider stops when its credits in this run reach
--max-credits.

Only these two providers are called. Keys never leave ctlib.env(); nothing here prints or stores one.

Output (CT_DATA is set here to data/gate; raw answers and provider page copies go gzipped to
<run folder>/competitor-test/gate): data/gate/results.jsonl, one line per provider and page with the answer
mapped to our field names, credits, http status, time; data/gate/accounts-<label>.json.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("CT_DATA", os.path.join(HERE, "data", "gate"))
sys.path.insert(0, HERE)
import ctlib  # noqa: E402
import providers  # noqa: E402

GATE = os.environ.get("GATE_DIR") or os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run"), "gate_product_2026-12")   # GATE_DIR: a later gate set, same layout
OUT = os.path.join(ctlib.DATA, "results.jsonl")
CAPS = {"scrapfly": float(os.environ.get("CT_GATE_CAP_SCRAPFLY", "") or 0.0),   # credit caps; unset: 0
        "firecrawl": float(os.environ.get("CT_GATE_CAP_FIRECRAWL", "") or 0.0)}
LOCK = threading.Lock()


def pages():
    return [json.loads(l) for l in open(os.path.join(GATE, "pages.jsonl"), encoding="utf-8")]


def done():
    d = {}
    if os.path.exists(OUT):
        for l in open(OUT, encoding="utf-8"):
            r = json.loads(l)
            d[(r["provider"], r["uid"])] = r
    return d


def cmd_probe(a):
    import probe_accounts as P
    E = ctlib.env
    res = {"firecrawl": P.call("firecrawl", "GET", "https://api.firecrawl.dev/v2/team/credit-usage", headers={"Authorization": "Bearer " + (E("FIRECRAWL_TOKEN") or "")}),
           "scrapfly": P.call("scrapfly", "GET", "https://api.scrapfly.io/account", params={"key": E("SCRAPFLY_TOKEN")})}
    os.makedirs(ctlib.DATA, exist_ok=True)
    json.dump({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "res": res}, open(os.path.join(ctlib.DATA, f"accounts-{a.label}.json"), "w", encoding="utf-8"), indent=1)
    print(ctlib.redact(json.dumps(res, ensure_ascii=False))[:1800])


def cmd_run(a):
    os.makedirs(ctlib.DATA, exist_ok=True)
    names = [p for p in a.providers.split(",") if p]
    assert all(p in ("scrapfly", "firecrawl") for p in names), "only these two providers are called"
    have = done()
    todo = []
    for p in pages()[: a.limit or None]:
        for name in names:
            old = have.get((name, p["uid"]))
            if old is None or (a.retry_failed and old.get("http") != 200):
                todo.append((name, {"uid": p["uid"], "url": p["url"], "page_type": "ecommerce_product"}))
    spent = collections.Counter()
    for (name, _), r in have.items():
        spent[name] += r.get("credits") or 0
    caps = {n: (a.max_credits or CAPS[n]) for n in names}
    print(f"to call: {len(todo)} ({', '.join(f'{n} {sum(1 for x in todo if x[0] == n)}' for n in names)}); credits so far {dict(spent)}; caps {caps}", flush=True)
    stop = set()

    def one(job):
        name, item = job
        with LOCK:
            if name in stop or spent[name] >= caps[name]:
                stop.add(name)
                return None
        r = providers.PROVIDERS[name](item)
        r["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        r["error"] = ctlib.redact(r["error"])[:300] if r.get("error") else None
        with LOCK:
            spent[name] += r.get("credits") or 0
            with open(OUT, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if r.get("http") in (401, 402, 403, 429) and not r.get("ok"):
                stop.add(name)   # the account says no: stop this provider, do not hammer it
        return r

    n = collections.Counter()
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r in ex.map(one, todo):
            if r is None:
                continue
            n[(r["provider"], "ok" if r["ok"] else f"failed http {r.get('http')}")] += 1
            if sum(n.values()) % 30 == 0:
                print(f"  {sum(n.values())} calls; credits {dict(spent)}", flush=True)
    print("done:", dict(n), "| credits in all:", dict(spent), "| stopped:", sorted(stop) or "none")


def cmd_tls(a):
    """Firecrawl's own fix for its SCRAPE_SSL_ERROR ("try skipTlsVerification: true"): one more call, with that option,
    for the pages whose last Firecrawl result carries that error. The rule of the October run: a failed call is fixed
    once from the provider's own documentation, and the config that produced the data is recorded."""
    import schemas
    have = done()
    todo = [r for (name, _), r in have.items() if name == "firecrawl" and not r["ok"] and "SCRAPE_SSL_ERROR" in str(r.get("error"))]
    url_of = {p["uid"]: p["url"] for p in pages()}
    print(f"pages with Firecrawl's SSL error: {len(todo)}")
    for old in todo:
        item = {"uid": old["uid"], "url": url_of[old["uid"]], "page_type": "ecommerce_product"}
        fmt = {"type": "json", "schema": schemas.json_schema(item["page_type"]), "prompt": schemas.PROMPT[item["page_type"]]}
        body = {"url": item["url"], "formats": [fmt, "rawHtml"], "maxAge": 0, "skipTlsVerification": True}
        resp, ms, err = providers.timed("POST", "https://api.firecrawl.dev/v2/scrape", timeout=200, json=body,
                                        headers={"Authorization": "Bearer " + ctlib.env("FIRECRAWL_TOKEN")})
        if resp is None:
            r = providers.result("firecrawl", item, ms=ms, error=err, config="json+rawHtml,maxAge=0,skipTlsVerification=true")
        else:
            b = providers.jbody(resp)
            d = (b.get("data") or {}) if isinstance(b, dict) else {}
            html = d.pop("rawHtml", None)
            cost = (d.get("metadata") or {}).get("creditsUsed")
            providers.save_raw("firecrawl", item["uid"] + ".tls", {"status": resp.status_code, "body": b}, html)
            data = d.get("json") or {}
            ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
            credits = cost if cost is not None else (5 if resp.status_code == 200 else 0)
            r = providers.result("firecrawl", item, ok=ok, http=resp.status_code, ms=ms, config="json+rawHtml,maxAge=0,skipTlsVerification=true",
                                 credits=credits, usd=credits * providers.HELD["firecrawl"], data=data, error=None if ok else str(b)[:300])
        r["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        r["attempts"] = 3
        r["error"] = ctlib.redact(r["error"])[:300] if r.get("error") else None
        with open(OUT, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"  {item['uid']}: {'ok' if r['ok'] else 'failed'} http {r.get('http')} credits {r.get('credits')}")


def cmd_status(a):
    have = done()
    c = collections.Counter()
    cr = collections.Counter()
    ms = collections.defaultdict(list)
    for (name, _), r in have.items():
        c[(name, "ok" if r["ok"] else f"failed http {r.get('http')}")] += 1
        cr[name] += r.get("credits") or 0
        if r.get("ok") and r.get("ms"):
            ms[name].append(r["ms"])
    print("pages in the set:", len(pages()))
    for k in sorted(c):
        print(f"  {k[0]:<10} {k[1]:<22} {c[k]:>4}")
    for name in sorted(cr):
        m = sorted(ms[name])
        print(f"  {name:<10} credits {cr[name]:.0f}; median response {m[len(m) // 2] / 1000:.1f} s" if m else f"  {name:<10} credits {cr[name]:.0f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("label")
    p = sub.add_parser("run")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--providers", default="scrapfly,firecrawl")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--max-credits", type=float, default=0)
    p.add_argument("--retry-failed", action="store_true")
    sub.add_parser("status")
    sub.add_parser("tls")
    a = ap.parse_args()
    {"probe": cmd_probe, "run": cmd_run, "status": cmd_status, "tls": cmd_tls}[a.cmd](a)


if __name__ == "__main__":
    main()
