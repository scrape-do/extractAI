"""Find candidate sites by footprint search (SerpAPI Google), before any provider call. Prints host + title per query.

python b_discover.py "<query>" ["<query>" ...]   -> data/b/discover.jsonl (appended). One SerpAPI search per query.
"""
import json
import os
import sys
import time
from urllib.parse import urlparse

import httpx

import ctlib


def main():
    out = os.path.join(ctlib.DATA, "b", "discover.jsonl")
    forb = set(ctlib.load_json(os.path.join(ctlib.DATA, "b", "forbidden_hosts.json"), []))
    for q in sys.argv[1:]:
        r = httpx.get("https://serpapi.com/search.json", params={"engine": "google", "q": q, "num": 30, "hl": "en",
                                                                 "api_key": ctlib.env("SERPAPI_TOKEN")}, timeout=90)
        d = r.json()
        rows = [{"q": q, "host": urlparse(x.get("link", "")).netloc, "link": x.get("link"), "title": x.get("title")}
                for x in d.get("organic_results", [])]
        ctlib.log_call("serpapi_b", {"uid": "q", "usd": 0.025, "credits": 1})
        with open(out, "a", encoding="utf-8") as f:
            for x in rows:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        print(f"== {q}  ({len(rows)})")
        seen = set()
        for x in rows:
            h = x["host"].removeprefix("www.")
            if h in seen:
                continue
            seen.add(h)
            print(f"   {'FORB ' if h in forb else ''}{x['host']:<40} {str(x['title'])[:70]}  {x['link'][:90]}")
        time.sleep(1)


if __name__ == "__main__":
    main()
