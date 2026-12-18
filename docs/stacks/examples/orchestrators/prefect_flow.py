"""Prefect: a flow that parses one or more stored page lists through the scrape-ai service.

    python prefect_flow.py ../site/journal/pages.tsv news_article results.jsonl

Deploy it like any flow (`flow.serve(...)` or a deployment with a schedule). Needs prefect, batch.py and
scrape_ai_client.py on the import path; SCRAPE_AI_URL in the worker's environment.
"""
import sys

from prefect import flow, task

from batch import run_batch


@task(retries=2, retry_delay_seconds=30)
def parse_list(list_path, page_type, out_path):
    return run_batch(list_path, page_type, out_path)


@flow(log_prints=True)
def scrape_ai_batch(list_path: str, page_type: str, out_path: str):
    counts = parse_list(list_path, page_type, out_path)
    print(f"{counts['pages']} pages, {counts['errors']} errors, {counts['review']} to review")
    return counts


if __name__ == "__main__":
    scrape_ai_batch(*sys.argv[1:4])
