"""Part C3: the 5 product sites whose parser builds failed, 3 URLs each the demo has served (read-only DB).

Ours for these is Laya's recorded output from the demo run (a snapshot): the site never got a parser, so in steady state
Laya keeps answering. Writes data/c3/testset.json (same shape as the main test set; spec = None).
"""
import json
import os
import sqlite3
import sys

import ctlib

HOSTS = ["belleandbloom.com", "glerups.eu", "escolapediatria.pt", "paperpieces.com", "lepage.ca"]


def main():
    db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = []
    for host in HOSTS:
        key, state = con.execute("select key, state from keys where host=?", (host,)).fetchone()
        urls = [r[0] for r in con.execute(
            "select url, min(id) from requests where key=? and status='ok' group by url order by min(id)", (key,))]
        step = len(urls) / 3
        for j, url in enumerate(urls[int(step * i + step / 2)] for i in range(3)):
            req = con.execute("select id, laya_ms from requests where key=? and url=? and status='ok' order by id desc limit 1",
                              (key, url)).fetchone()
            o = con.execute("select data, confidence from outputs where request_id=? and source='laya'", (req[0],)).fetchone()
            out.append({"uid": f"{host.split('.')[0][:14]}-{j}", "url": url, "key": key, "host": host,
                        "page_type": "ecommerce_product", "parser_version": None, "spec": None, "key_state": state,
                        "laya": {"request_id": req[0], "laya_ms": req[1], "data": json.loads(o[0]) if o else None,
                                 "confidence": json.loads(o[1]) if o and o[1] else None}})
    ctlib.save_json(os.path.join(ctlib.ROOT_DATA, "c3", "testset.json"), out)
    for x in out:
        print(x["uid"], x["key_state"], x["url"][:100], "laya" if x["laya"]["data"] else "NO LAYA")
    return 0


if __name__ == "__main__":
    sys.exit(main())
