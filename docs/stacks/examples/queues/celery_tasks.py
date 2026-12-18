"""Celery: a task that sends one page to scrape-ai, with retries for the errors worth retrying.

    celery -A celery_tasks worker --concurrency 2 --prefetch-multiplier 1      # one worker per service process
    >>> from celery_tasks import parse_page
    >>> parse_page.delay("https://shop.example.com/journal/winter-running.html", html, "news_article").get()

Broker and result store: CELERY_BROKER_URL and CELERY_RESULT_BACKEND (Redis or RabbitMQ). Large pages: put the HTML
in object storage and pass its key instead of the HTML. Needs celery and scrape_ai_client.py on the import path.
"""
import os

from celery import Celery

from scrape_ai_client import Client, ScrapeAIError, record

app = Celery("scrape_ai_tasks",
             broker=os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0"),
             backend=os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"))
app.conf.update(task_acks_late=True, worker_prefetch_multiplier=1, task_serializer="json", result_serializer="json")
ai = Client(retries=0)          # Celery does the retrying, with the task's own backoff


class Retryable(Exception):
    pass


@app.task(bind=True, autoretry_for=(Retryable,), retry_backoff=5, retry_backoff_max=120, max_retries=5)
def parse_page(self, url, html, page_type):
    try:
        return record(ai.parse(html, url, page_type), url)
    except ScrapeAIError as e:
        if e.retryable:          # service loading, busy gateway, connection refused
            raise Retryable(str(e)) from e
        return {"url": url, "page_type": page_type, "error": str(e)}    # 400, 413, 500: retrying will not help
