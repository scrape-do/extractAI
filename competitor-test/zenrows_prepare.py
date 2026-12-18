"""ZenRows Extract needs each domain prepared first (free, 10 new domains per month on this account).

submit: POST /v1/extract/prepared-domains for the chosen domains, 3 example URLs each (other URLs the demo server has
        served for that site, never the test URLs). Records submit time.
poll:   GET /v1/extract/prepared-domains/{domain} until ready/failed; records time-to-ready.
Usage: python zenrows_prepare.py submit|poll|status
"""
import json
import os
import sqlite3
import sys
import time
import uuid

import httpx

import ctlib

CHOSEN = ["colorada.ro", "trendyol.com", "cecotec.es", "lucardi.nl", "reebok.com.ar", "odszewca.pl",
          "junehomes.com", "propertycayman.com", "alyxakers.com", "harbertcompany.com", "theriversteam.com"]
STATE = os.path.join(ctlib.DATA, "zenrows_prep.json")
API = "https://api.zenrows.com/v1/extract/prepared-domains"


def hdr():
    return {"X-API-Key": ctlib.env("ZENROWS_TOKEN"), "Content-Type": "application/json"}


def examples(host, test_urls, n=3):
    db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute("select distinct url from requests where key like ? and status='ok' order by id",
                       (host + "|%",)).fetchall()
    urls = [r[0] for r in rows if r[0] not in test_urls]
    step = max(1, len(urls) // n)
    return [urls[i * step] for i in range(n)]


def main():
    cmd = sys.argv[1]
    st = ctlib.load_json(STATE, {})
    t = ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))
    test_urls = {x["url"] for x in t}
    hosts = {x["host"].removeprefix("www."): x["host"] for x in t}
    if cmd == "submit":
        for d in CHOSEN:
            if d in st and st[d].get("submitted"):
                continue
            ex = examples(hosts[d], test_urls)
            body = {"domain": d, "example_urls": ex}
            r = httpx.post(API, headers={**hdr(), "Idempotency-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, "ct-" + d))},
                           json=body, timeout=60)
            st[d] = {"submitted": time.time(), "examples": ex, "submit_status": r.status_code,
                     "submit_body": r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:300]}
            print(d, r.status_code, json.dumps(st[d]["submit_body"])[:200])
            ctlib.save_json(STATE, st)
    elif cmd == "resubmit":  # a failed domain with slot_consumed false: new example URLs (offset), new idempotency key
        d = sys.argv[2]
        off = int(sys.argv[3]) if len(sys.argv) > 3 else 1
        db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = [r[0] for r in con.execute("select distinct url from requests where key like ? and status='ok' order by id",
                                          (hosts[d] + "|%",)).fetchall() if r[0] not in test_urls]
        ex = rows[off * 3 + 1: off * 3 + 4]
        r = httpx.post(API, headers={**hdr(), "Idempotency-Key": str(uuid.uuid4())}, json={"domain": d, "example_urls": ex},
                       timeout=60)
        st[d] = {"submitted": time.time(), "examples": ex, "submit_status": r.status_code, "resubmit_of": st.get(d),
                 "submit_body": r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:300]}
        print(d, r.status_code, json.dumps(st[d]["submit_body"])[:300])
        ctlib.save_json(STATE, st)
    elif cmd in ("poll", "status"):
        for d, v in st.items():
            if v.get("final"):
                print(d, "final", v["final"], v.get("ready_after_s"))
                continue
            r = httpx.get(f"{API}/{d}", headers=hdr(), timeout=60)
            b = r.json()
            v["last"] = b
            if b.get("status") in ("ready", "failed"):
                v["final"] = b["status"]
                v["ready_after_s"] = round(time.time() - v["submitted"])
            print(d, r.status_code, b.get("status"), b.get("state"), (b.get("failure") or ""), v.get("ready_after_s"))
        ctlib.save_json(STATE, st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
