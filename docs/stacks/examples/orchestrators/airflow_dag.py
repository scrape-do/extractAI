"""Airflow: a daily DAG that parses the pages your crawl stored that day, through the scrape-ai service.

Put this file, batch.py and scrape_ai_client.py in the DAGs folder. Set SCRAPE_AI_URL on the workers (or an Airflow
Variable). PAGES_ROOT holds one folder per day with a pages.tsv list (url<TAB>file), as your crawl wrote it.
"""
import os
from datetime import datetime

try:
    from airflow.sdk import dag, task            # Airflow 3
except ImportError:
    from airflow.decorators import dag, task     # Airflow 2

PAGES_ROOT = os.environ.get("PAGES_ROOT", "/data/pages")


@dag(schedule="@daily", start_date=datetime(2025, 1, 1), catchup=False, tags=["scrape-ai"])
def scrape_ai_daily():
    @task(retries=2)
    def parse_day(ds=None, page_type="news_article"):
        from batch import run_batch                 # imported in the task: keeps DAG parsing fast
        day = os.path.join(PAGES_ROOT, ds)
        return run_batch(os.path.join(day, "pages.tsv"), page_type, os.path.join(day, f"{page_type}.jsonl"))

    parse_day()


scrape_ai_daily()
