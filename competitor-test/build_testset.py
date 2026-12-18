"""Build the test set from the demo server's own data, read-only.

- Keys: the ACTIVE keys (47: 22 product, 25 real estate). 3 URLs per product site, 2 per real-estate site.
- URLs: only ones the server has already served (requests.status = ok), spread evenly over each key's URLs.
- Spec: the key's active parser from the parsers table, cross-checked against GET /v1/keys/{key}.
- Laya row (b): the latest recorded Laya output for that URL in the demo run (earlier snapshot), with its laya_ms.
The DB is opened with sqlite `mode=ro`; the server only gets GETs.
Writes data/testset.json.
"""
import json
import os
import sqlite3
import sys
import urllib.parse
import urllib.request

import ctlib

PER_TYPE = {"ecommerce_product": 3, "real_estate_listing": 2}
SERVER = "http://127.0.0.1:8077"


def get_json(path):
    with urllib.request.urlopen(SERVER + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cur = con.cursor()
    keys = cur.execute("select key, host, page_type from keys where state='ACTIVE' order by page_type, key").fetchall()
    out, mismatch = [], []
    for key, host, ptype in keys:
        prow = cur.execute("select version, spec from parsers where key=? and active=1 order by version desc limit 1",
                           (key,)).fetchone()
        if not prow:
            print("no active parser row for", key)
            continue
        spec = json.loads(prow[1])
        live = get_json("/v1/keys/" + urllib.parse.quote(key, safe=""))
        lp = [p for p in live.get("parsers", []) if p.get("version") == prow[0]]
        if not lp or json.dumps(lp[0].get("spec"), sort_keys=True) != json.dumps(spec, sort_keys=True):
            mismatch.append(key)
        urls = [r[0] for r in cur.execute(
            "select url, min(id) from requests where key=? and status='ok' group by url order by min(id)", (key,))]
        n = PER_TYPE[ptype]
        step = len(urls) / n
        picks = [urls[int(step * i + step / 2)] for i in range(n)]
        for j, url in enumerate(picks):
            req = cur.execute("select id, laya_ms, fetch_ms, total_ms, credits from requests where key=? and url=? "
                              "and status='ok' order by id desc limit 1", (key, url)).fetchone()
            o = cur.execute("select data, confidence from outputs where request_id=? and source='laya'", (req[0],)).fetchone()
            out.append({"uid": f"{host.split('.')[0][:14]}-{j}", "url": url, "key": key, "host": host, "page_type": ptype,
                        "parser_version": prow[0], "spec": spec,
                        "laya": {"request_id": req[0], "laya_ms": req[1], "fetch_ms": req[2], "total_ms": req[3],
                                 "credits": req[4], "data": json.loads(o[0]) if o else None,
                                 "confidence": json.loads(o[1]) if o and o[1] else None}})
    uids = [x["uid"] for x in out]
    assert len(uids) == len(set(uids)), "uid collision"
    ctlib.save_json(os.path.join(ctlib.DATA, "testset.json"), out)
    by = {}
    for x in out:
        by[x["page_type"]] = by.get(x["page_type"], 0) + 1
    print(f"keys {len(keys)}  urls {len(out)}  {by}  spec mismatches vs /v1/keys: {mismatch or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
