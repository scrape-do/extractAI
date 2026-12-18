"""The "it works" check for a running scrape-ai service: wait for /healthz, send one made-up page, check the answer.

    python docs/stacks/examples/check_service.py --url http://127.0.0.1:8080 --page-type news_article
    python docs/stacks/examples/check_service.py --page-type event --page my_event.html --page-url https://...

Exit code 0 when the service answered and the page's fields came out as expected (or, for a page you pass, when at
least one field has a value). Uses only the standard library and scrape_ai_client.py next to this file.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))   # docs/stacks/examples -> the repo root
sys.path.insert(0, HERE)
from scrape_ai_client import Client, ScrapeAIError, record  # noqa: E402

# made-up pages that ship with the repo, and what each model must read from them
PAGES = {
    "ecommerce_product": ("minimal/smoke/ecommerce_product.html", "https://shop.example.com/products/trailrunner-2",
                          {"title": "Trailrunner 2 Running Shoe", "price": 129, "currency": "USD"}),
    "real_estate_listing": ("minimal/smoke/real_estate_listing.html",
                            "https://homes.example.com/homedetails/123-example-street-springfield-il-62704/100001_zpid/",
                            {"price": 425000, "bedrooms": 3, "bathrooms": 2}),
    "news_article": ("docs/stacks/examples/site/journal/winter-running.html",
                     "https://shop.example.com/journal/winter-running.html",
                     {"title": "Winter running: layers that keep you warm and dry", "section": "Gear notes"}),
    "listing_page": ("minimal/smoke/listing_page.html", "https://shop.example.com/shoes/running",
                     {"first_title": "Trailrunner 2 Running Shoe"}),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default=os.environ.get("SCRAPE_AI_URL", "http://127.0.0.1:8080"))
    ap.add_argument("--page-type", required=True)
    ap.add_argument("--page", help="an HTML file of that page type (needed for types without a made-up page here)")
    ap.add_argument("--page-url", help="the page's address (with --page)")
    ap.add_argument("--wait", type=int, default=600, help="seconds to wait for /healthz")
    a = ap.parse_args()
    ai = Client(url=a.url, retries=0)
    t = time.time()
    health = ai.wait_ready(timeout=a.wait)
    print(f"healthz ok after {time.time() - t:.0f} s: {json.dumps(health)}")
    if a.page:
        path, url, expect = a.page, a.page_url or "https://unknown.invalid/page", None
    elif a.page_type in PAGES:
        rel, url, expect = PAGES[a.page_type]
        path = os.path.join(REPO, *rel.split("/"))
    else:
        sys.exit(f"no made-up {a.page_type} page here: pass --page <file> --page-url <address>")
    html = open(path, encoding="utf-8").read()
    extra = {"entity": "product"} if a.page_type == "listing_page" else {}
    t = time.time()
    try:
        answer = ai.parse(html, url, a.page_type, **extra)
    except ScrapeAIError as e:
        sys.exit(f"FAIL: {e}")
    ms = int((time.time() - t) * 1000)
    if a.page_type == "listing_page":
        items = (answer["data"].get("lists") or [{}])[0].get("items") or []
        got = {"first_title": items[0]["fields"].get("title") if items else None}
        print(f"engine {answer.get('engine')}, confidence {answer.get('confidence')}, {len(items)} entries in the main list")
    else:
        got = answer["data"]
        print(json.dumps(record(answer, url), ensure_ascii=False, indent=1))
    print(f"answered in {ms} ms (model {answer['metadata'].get('model')})")
    if expect:
        bad = {k: (got.get(k), v) for k, v in expect.items() if got.get(k) != v}
        if bad:
            sys.exit(f"FAIL: fields differ (got, expected): {bad}")
    elif not any(v not in (None, [], "") for v in got.values()):
        sys.exit("FAIL: every field is empty")
    print("OK")


if __name__ == "__main__":
    main()
