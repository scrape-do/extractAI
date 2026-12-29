"""Load a domain list (e.g. the top 1,000 domains) into the running autoparser, one "Try any site" entry per row.

  python tools/import_domains.py domains.csv --dry-run          check the file, count rows per page type, write nothing
  python tools/import_domains.py domains.csv --limit 50 --delay 2 --server http://127.0.0.1:8077

CSV columns (header row, comma or semicolon): domain, page_type, url (optional: one product / listing URL of the site),
priority (optional, lower first). page_type: ecommerce_product | real_estate_listing; any other value is counted and
skipped (no specialist yet; docs/dev/models.md). Each row becomes POST /v1/custom: the server reads the site's sitemaps for
50 URLs of that type and runs them, so a site costs a few Scrape.do credits plus one parser build when it reaches 10 pages.
"""
import argparse
import collections
import csv
import json
import sys
import time
import urllib.request
from urllib.parse import urlparse

TYPES = ("ecommerce_product", "real_estate_listing")
ALIASES = {"product": "ecommerce_product", "ecommerce": "ecommerce_product", "e-commerce": "ecommerce_product",
           "real_estate": "real_estate_listing", "real estate": "real_estate_listing", "listing": "real_estate_listing",
           "emlak": "real_estate_listing", "eticaret": "ecommerce_product", "e-ticaret": "ecommerce_product"}


def rows_of(path):
    text = open(path, encoding="utf-8-sig").read()
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t")
    out = []
    for i, r in enumerate(csv.DictReader(text.splitlines(), dialect=dialect), start=2):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        dom = r.get("domain") or r.get("host") or urlparse(r.get("url", "")).netloc
        dom = urlparse(dom if "//" in dom else "//" + dom).netloc.lower().removeprefix("www.")
        pt = r.get("page_type", "").lower()
        pt = ALIASES.get(pt, pt)
        pr = r.get("priority") or ""
        out.append({"line": i, "domain": dom, "page_type": pt, "url": r.get("url") or "",
                    "priority": float(pr) if pr.replace(".", "", 1).isdigit() else 1e9})
    return out


def post(server, path, body):
    req = urllib.request.Request(server + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--server", default="http://127.0.0.1:8077")
    ap.add_argument("--limit", type=int, default=0, help="at most this many sites (0 = all)")
    ap.add_argument("--delay", type=float, default=2.0, help="seconds between sites")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    rows = rows_of(a.csv)
    seen, ok, skipped = set(), [], collections.Counter()
    for r in sorted(rows, key=lambda r: r["priority"]):
        if not r["domain"] or "." not in r["domain"]:
            skipped["no domain"] += 1
        elif r["page_type"] not in TYPES:
            skipped[f"type {r['page_type'] or '(empty)'}"] += 1
        elif (r["domain"], r["page_type"]) in seen:
            skipped["duplicate"] += 1
        else:
            seen.add((r["domain"], r["page_type"]))
            ok.append(r)
    by_type = collections.Counter(r["page_type"] for r in ok)
    print(f"{len(rows)} rows: {len(ok)} to load {dict(by_type)}; skipped {dict(skipped) or 0}")
    if a.limit:
        ok = ok[:a.limit]
    if a.dry_run:
        for r in ok[:10]:
            print(f"  {r['page_type']:20} {r['domain']}  {r['url']}")
        print(f"dry run: {len(ok)} sites would be added to {a.server}")
        return
    done = failed = 0
    for r in ok:
        try:
            res = post(a.server, "/v1/custom", {"input": r["url"] or r["domain"], "page_type": r["page_type"]})
            done += 1
            print(f"  added {r['domain']} ({r['page_type']}): {res.get('status')}")
        except Exception as e:  # one bad row must not stop the list
            failed += 1
            print(f"  FAILED {r['domain']}: {str(e)[:120]}", file=sys.stderr)
        time.sleep(a.delay)
    print(f"added {done}, failed {failed}; progress in the dashboard (Starred filter)")


if __name__ == "__main__":
    main()
