"""Read each provider's usage/balance endpoint (free calls) so spend can be measured before and after the runs.

Prints only plan/usage numbers, never keys or account emails. Saves a snapshot to data/accounts-<label>.json.
Usage: python probe_accounts.py <label>
"""
import base64
import json
import os
import sys
import time

import httpx

import ctlib

KEEP = ("credit", "usage", "used", "limit", "remaining", "max", "plan", "concurr", "balance", "request", "quota",
        "period", "renew", "cost", "remain", "total", "count", "allow", "prepar", "subscription", "monthly", "current")


def pick(obj, depth=0):
    """Keep numeric/plan-ish fields only (drops emails, names, ids)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(s in kl for s in ("email", "name", "token", "key", "secret", "user", "id", "address", "phone")):
                if not any(s in kl for s in ("plan", "credit")):
                    continue
            if isinstance(v, (dict, list)):
                pv = pick(v, depth + 1)
                if pv not in ({}, [], None):
                    out[k] = pv
            elif any(s in kl for s in KEEP) or isinstance(v, (int, float)):
                out[k] = v
        return out
    if isinstance(obj, list):
        return [pick(x, depth + 1) for x in obj[:5]]
    return obj


def call(name, method, url, **kw):
    t0 = time.time()
    try:
        r = httpx.request(method, url, timeout=60, follow_redirects=True, **kw)
        try:
            body = r.json()
        except ValueError:
            body = {"text": r.text[:200]}
        return {"status": r.status_code, "ms": int((time.time() - t0) * 1000), "data": pick(body)}
    except httpx.HTTPError as e:
        return {"status": None, "error": ctlib.redact(f"{type(e).__name__}: {e}")}


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "before"
    E = ctlib.env
    res = {}
    res["scrapedo"] = call("scrapedo", "GET", "https://api.scrape.do/info", params={"token": E("SCRAPE_DO_TOKEN")})
    res["zenrows"] = call("zenrows", "GET", "https://api.zenrows.com/v1/subscriptions/self/details",
                          headers={"X-API-Key": E("ZENROWS_TOKEN")})
    res["scrapingbee"] = call("scrapingbee", "GET", "https://app.scrapingbee.com/api/v1/usage",
                              params={"api_key": E("SCRAPINGBEE_TOKEN")})
    res["firecrawl"] = call("firecrawl", "GET", "https://api.firecrawl.dev/v2/team/credit-usage",
                            headers={"Authorization": "Bearer " + E("FIRECRAWL_TOKEN")})
    res["scrapegraphai"] = call("scrapegraphai", "GET", "https://api.scrapegraphai.com/v1/credits",
                                headers={"SGAI-APIKEY": E("SCRAPEGRAPHAI_TOKEN")})
    res["scrapfly"] = call("scrapfly", "GET", "https://api.scrapfly.io/account", params={"key": E("SCRAPFLY_TOKEN")})
    res["apify"] = call("apify", "GET", "https://api.apify.com/v2/users/me/limits",
                        headers={"Authorization": "Bearer " + E("APIFY_TOKEN")})
    res["scrapingant"] = call("scrapingant", "GET", "https://api.scrapingant.com/v2/usage",
                              params={"x-api-key": E("SCRAPINGANT_TOKEN")})
    res["scraperapi"] = call("scraperapi", "GET", "https://api.scraperapi.com/account",
                             params={"api_key": E("SCRAPERAPI_TOKEN")})
    path = os.path.join(ctlib.DATA, f"accounts-{label}.json")
    ctlib.save_json(path, {"ts": time.time(), "label": label, "res": res})
    for k, v in res.items():
        print(k, json.dumps(v, ensure_ascii=False)[:700])
    return 0


if __name__ == "__main__":
    sys.exit(main())
