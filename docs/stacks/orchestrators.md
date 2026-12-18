# Orchestrators: Airflow, Prefect, Dagster

> **Tested here:** the shared batch function ([examples/batch.py](examples/batch.py)) over the made-up pages, against a
> local service (article model, CPU): three pages, one flagged for review. [prefect_flow.py](examples/orchestrators/prefect_flow.py)
> run with Prefect 3.9 (its temporary local API): the flow completed with "3 pages, 0 errors, 1 to review".
> [dagster_assets.py](examples/orchestrators/dagster_assets.py) materialized with Dagster 1.13: success, with the
> same counts as the asset's metadata.
> **Not run here:** Airflow (too heavy for this machine): [airflow_dag.py](examples/orchestrators/airflow_dag.py) was
> compiled, and the function its task calls is the tested `run_batch`.

The orchestrator schedules the work and keeps its history; the tasks stay light. Each task sends a list of stored
pages to the extractAI services and writes one JSON line per page. The models do not load inside the workers.

## What this setup looks like

```
 crawl task ──► pages stored per day: /data/pages/<day>/*.html + pages.tsv (url<TAB>file)
                     │
 parse task (Airflow @task / Prefect @task / Dagster @asset) ── run_batch() ── POST /v1/parse ──► extractAI
                     │                                                     (2 calls in flight per service process)
                     └──► /data/pages/<day>/<page_type>.jsonl ──► load task: database, warehouse, Parquet
```

## Prerequisites

| Need | Detail |
|---|---|
| The orchestrator | Airflow 2 or 3, Prefect 3, or Dagster |
| A running service per page type | [single-server.md](single-server.md), [docker.md](docker.md), [kubernetes.md](kubernetes.md) |
| Stored pages with a list | one `pages.tsv` (`url<TAB>file`) or JSON lines `{"url", "file"}` per batch, the format of `serve.py parse --list` |
| The files | [batch.py](examples/batch.py) and [scrape_ai_client.py](examples/scrape_ai_client.py) importable by the workers (the DAGs folder, the flow's package, the code location) |

## Steps

1. Make the crawl write a page list next to the pages (`url<TAB>file`, one line per page).
2. Copy `batch.py` and `scrape_ai_client.py` next to your DAG, flow or assets.
3. Set `SCRAPE_AI_URL` (or `SCRAPE_AI_ENDPOINTS`) on the workers.
4. Add the parse step from the examples below; give it retries.
5. Load the JSON lines into your store in the next step ([sql-databases.md](sql-databases.md), [warehouses.md](warehouses.md), [object-storage.md](object-storage.md)).

## Glue code

The function every orchestrator calls ([examples/batch.py](examples/batch.py)):

```python
def run_batch(list_path, page_type, out_path, workers=2, client=None):
    """-> {"pages", "ok", "errors", "review"}. Pages that fail get a record with "error"; the batch goes on."""
```

Airflow ([examples/orchestrators/airflow_dag.py](examples/orchestrators/airflow_dag.py)):

```python
@dag(schedule="@daily", start_date=datetime(2025, 1, 1), catchup=False, tags=["scrape-ai"])
def scrape_ai_daily():
    @task(retries=2)
    def parse_day(ds=None, page_type="news_article"):
        from batch import run_batch                 # imported in the task: keeps DAG parsing fast
        day = os.path.join(PAGES_ROOT, ds)
        return run_batch(os.path.join(day, "pages.tsv"), page_type, os.path.join(day, f"{page_type}.jsonl"))

    parse_day()
```

Prefect ([examples/orchestrators/prefect_flow.py](examples/orchestrators/prefect_flow.py)):

```python
@task(retries=2, retry_delay_seconds=30)
def parse_list(list_path, page_type, out_path):
    return run_batch(list_path, page_type, out_path)


@flow(log_prints=True)
def scrape_ai_batch(list_path: str, page_type: str, out_path: str):
    counts = parse_list(list_path, page_type, out_path)
    print(f"{counts['pages']} pages, {counts['errors']} errors, {counts['review']} to review")
    return counts
```

Dagster ([examples/orchestrators/dagster_assets.py](examples/orchestrators/dagster_assets.py)):

```python
@asset
def parsed_pages(config: ParseConfig) -> MaterializeResult:
    counts = run_batch(config.list_path, config.page_type, config.out_path)
    return MaterializeResult(metadata={**counts, "path": os.path.abspath(config.out_path)})
```

**Without a service:** a shell task (BashOperator, a Prefect shell task, a Dagster op) runs the batch CLI, which loads
the model itself: `python scripts/serve.py parse news_article --list pages.tsv --out news_article.jsonl --device cpu`.
It needs the repo, its venv and the packs on the worker, about 2.3 GB of RAM, and 5-23 s of model load per run.

## Configuration

| Variable | Default | What |
|---|---|---|
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN` | [client settings](README.md#three-ways-to-use-the-repo) | where the services are |
| `workers` (`run_batch`) | 2 | calls in flight: about one or two per service process |
| `PAGES_ROOT` (Airflow example) | `/data/pages` | one folder per day with its `pages.tsv` |
| task retries | 2 | for a service that was down; pages that failed for good are error records, not task failures |

## Scaling and cost

| Point | Detail |
|---|---|
| Light workers | the tasks only send HTML and write JSON lines; the model memory and CPU live in the services |
| Batch size | `run_batch` streams: memory is one page per worker; run one task per day, site or page type |
| Throughput | pages per second = service processes x their speed ([sizing](README.md#sizing)); a product batch on a CPU runs at 0.2 pages a second per process |
| Mapped tasks | Airflow dynamic task mapping, Prefect `.map()`, Dagster partitions: one task per page list, total `workers` still bounded by the service processes |

## Failure handling

| Case | What happens |
|---|---|
| The service is down | each page becomes an error record after the client's retries; the task succeeds with `errors` counted. Fail the task on `errors > 0` if you want the orchestrator to retry the whole list |
| A page list is missing | `run_batch` raises `FileNotFoundError`: the task fails and retries |
| `review` count above zero | records with low-confidence fields or a page-type mismatch: load them into a review table |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`python batch.py site/journal/pages.tsv news_article results.jsonl` (from `docs/stacks/examples`) prints
`{"pages": 3, "ok": 3, "errors": 0, "review": 1}`, and the orchestrator's run of the same list shows the same counts.
