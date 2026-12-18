"""ScraperAPI AI Parser: train one per-site parser (the account's first parser is free), time it, then parse test URLs.

create: POST https://aiparser.scraperapi.com/parsers {name, api_key, urls (3 other pages of the site), fields (our schema)}
poll:   GET /parsers/{id} until status FINISHED / FAILED; records time-to-parser.
Usage: python scraperapi_parser.py create <host> | poll
"""
import os
import sqlite3
import sys
import time

import httpx

import ctlib
import schemas

STATE = os.path.join(ctlib.DATA, "scraperapi_parser.json")
API = "https://aiparser.scraperapi.com"


def main():
    cmd = sys.argv[1]
    st = ctlib.load_json(STATE, {})
    key = ctlib.env("SCRAPERAPI_TOKEN")
    if cmd == "create":
        host = sys.argv[2]
        if st.get("id"):
            print("already created", st["id"])
            return 0
        t = ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))
        test_urls = {x["url"] for x in t}
        pt = next(x["page_type"] for x in t if x["host"] == host)
        db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        urls = [r[0] for r in con.execute("select distinct url from requests where key like ? and status='ok' order by id",
                                          (host + "|%",)).fetchall() if r[0] not in test_urls]
        ex = [urls[0], urls[len(urls) // 2], urls[-1]]
        # the API accepts string | number | array only (400 on boolean): in_stock goes as a string
        tmap = {"string": "string", "number": "number", "integer": "number", "boolean": "string", "array": "array"}
        fields = [{"name": k, "description": v["description"], "type": tmap[v["type"]]}
                  for k, v in schemas.PROPS[pt].items()]
        body = {"name": "ct_" + host.replace(".", "_"), "api_key": key, "urls": ex, "fields": fields}
        t0 = time.time()
        r = httpx.post(API + "/parsers", json=body, timeout=120)
        b = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text[:300]}
        st = {"host": host, "page_type": pt, "examples": ex, "created": t0, "create_ms": int((time.time() - t0) * 1000),
              "status_code": r.status_code, "resp": b, "id": b.get("id") or b.get("parser_id")}
        ctlib.save_json(STATE, st)
        print(r.status_code, ctlib.redact(str(b))[:400])
    elif cmd == "poll":
        r = httpx.get(f"{API}/parsers/{st['id']}", params={"api_key": key}, timeout=120)
        b = r.json()
        st["last_status"] = b.get("status")
        if b.get("status") in ("FINISHED", "FAILED") and not st.get("final"):
            st["final"] = b.get("status")
            st["ready_after_s"] = round(time.time() - st["created"])
            st["fields_learned"] = b.get("fields")
            st["error"] = b.get("error")
        ctlib.save_json(STATE, st)
        print(r.status_code, b.get("status"), st.get("ready_after_s"), ctlib.redact(str(b.get("error")))[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
