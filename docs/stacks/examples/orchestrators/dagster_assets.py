"""Dagster: an asset that holds the parsed records of a stored page list.

    dagster dev -f dagster_assets.py          # or materialize it from code, as in __main__ below

Needs dagster, batch.py and scrape_ai_client.py on the import path; SCRAPE_AI_URL in the run's environment.
"""
import os

from dagster import Config, Definitions, MaterializeResult, asset

from batch import run_batch


class ParseConfig(Config):
    list_path: str = "pages.tsv"
    page_type: str = "news_article"
    out_path: str = "results.jsonl"


@asset
def parsed_pages(config: ParseConfig) -> MaterializeResult:
    counts = run_batch(config.list_path, config.page_type, config.out_path)
    return MaterializeResult(metadata={**counts, "path": os.path.abspath(config.out_path)})


defs = Definitions(assets=[parsed_pages])

if __name__ == "__main__":
    import sys
    from dagster import RunConfig, materialize
    cfg = ParseConfig(list_path=sys.argv[1], page_type=sys.argv[2], out_path=sys.argv[3])
    result = materialize([parsed_pages], run_config=RunConfig({"parsed_pages": cfg}))
    print(result.success, result.asset_materializations_for_node("parsed_pages")[0].metadata)
