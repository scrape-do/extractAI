"""Playwright (Python): render a page in a browser, then hand the rendered HTML to scrape-ai.

    python playwright_sync.py http://127.0.0.1:8777/journal/winter-running.html news_article

BROWSER_CHANNEL=chrome uses an installed Chrome instead of Playwright's own Chromium (`playwright install chromium`).
Needs playwright and scrape_ai_client.py on the import path.
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

from scrape_ai_client import Client, record

ai = Client()


def main(url, page_type):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL") or None)
        page = browser.new_page()
        page.goto(url, wait_until="networkidle", timeout=60_000)
        html, final_url = page.content(), page.url     # the DOM after scripts ran, and the address after redirects
        browser.close()
    print(json.dumps(record(ai.parse(html, final_url, page_type), final_url), ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
