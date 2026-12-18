"""A scraping API as the fetcher: the API returns the page's HTML, scrape-ai reads the fields.

    SCRAPE_DO_TOKEN=... python scraping_api.py news_article https://shop.example.com/journal/winter-running.html

Scrape.do's API is one GET: https://api.scrape.do/?token=<token>&url=<page> (render=true renders the page in a
browser first). Any HTTP API that answers with the page's HTML works the same way: replace fetch_html().
Needs scrape_ai_client.py on the import path.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from scrape_ai_client import Client, record

API = "https://api.scrape.do/"
ai = Client()


class FetchError(Exception):
    pass


def fetch_html(url, render=False):
    q = {"token": os.environ["SCRAPE_DO_TOKEN"], "url": url}
    if render:
        q["render"] = "true"
    try:
        with urllib.request.urlopen(API + "?" + urllib.parse.urlencode(q), timeout=90) as r:
            return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:      # name the status only: the request URL carries the token
        raise FetchError(f"the API answered {e.code} for {url}") from None


def main(page_type, urls):
    for url in urls:
        try:
            answer = ai.parse(fetch_html(url), url, page_type)
            print(json.dumps(record(answer, url), ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"url": url, "error": str(e)}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
