"""RQ: the same job for Redis Queue.

    rq worker scrape-ai --url redis://localhost:6379/0              # one or two workers per service process
    >>> from redis import Redis; from rq import Queue, Retry
    >>> q = Queue("scrape-ai", connection=Redis())
    >>> q.enqueue(parse_page, url, html, "news_article", retry=Retry(max=5, interval=[5, 15, 60, 120, 120]))

RQ retries a job that raises; parse_page raises only on errors worth retrying. Needs rq and scrape_ai_client.py.
"""
from scrape_ai_client import Client, ScrapeAIError, record

ai = Client(retries=0)          # RQ's Retry does the retrying


def parse_page(url, html, page_type):
    try:
        return record(ai.parse(html, url, page_type), url)
    except ScrapeAIError as e:
        if e.retryable:
            raise
        return {"url": url, "page_type": page_type, "error": str(e)}
