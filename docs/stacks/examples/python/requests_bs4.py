"""A requests + BeautifulSoup scraper that keeps its own link-following and hands field reading to scrape-ai.

    python requests_bs4.py http://127.0.0.1:8777/journal/ > posts.jsonl

Before: one set of CSS selectors per site for title, author, date ... After: the selectors only find the links;
scrape-ai reads the fields of every post. Needs requests, beautifulsoup4 and scrape_ai_client.py on the import path.
"""
import json
import sys
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from scrape_ai_client import Client, ScrapeAIError, record

ai = Client()
http = requests.Session()


def fetch(url):
    r = http.get(url, timeout=30)
    r.raise_for_status()
    return r.text


def main(start):
    index = BeautifulSoup(fetch(start), "lxml")
    for a in index.select("a.post-link"):
        url = urljoin(start, a["href"])
        try:
            answer = ai.parse(fetch(url), url, "news_article")
            print(json.dumps(record(answer, url), ensure_ascii=False), flush=True)
        except (requests.RequestException, ScrapeAIError) as e:
            print(json.dumps({"url": url, "error": str(e)}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
