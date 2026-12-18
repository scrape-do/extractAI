# Warehouses: BigQuery, Snowflake, Redshift, ClickHouse

> **Tested here:** the Parquet files the loads read, made by [examples/storage/to_parquet.py](examples/storage/to_parquet.py)
> (DuckDB) from real records: one column per field, plus `confidence` and `review` as JSON text; DuckDB read them
> back. **Not run here:** the four warehouses (no accounts used). The load statements below were written from their
> docs: [BigQuery Parquet loads](https://docs.cloud.google.com/bigquery/docs/loading-data-cloud-storage-parquet),
> [Snowflake COPY INTO](https://docs.snowflake.com/en/sql-reference/sql/copy-into-table),
> [Redshift COPY from Parquet](https://docs.aws.amazon.com/redshift/latest/dg/copy-usage_notes-copy-from-columnar.html),
> [ClickHouse and S3](https://clickhouse.com/docs/integrations/s3).

Parse in batches, write one Parquet file per page type and day to object storage, and let the warehouse load it.
Parquet keeps one typed column per field and loads the same way everywhere.

## What this setup looks like

```
 batch job ──► records (JSON lines) ──► to_parquet.py ──► s3:// or gs:// lake/<page_type>/day=<day>/part.parquet
                                                                  │
                    bq load · COPY INTO · COPY ... FORMAT PARQUET · INSERT ... FROM s3(...)
                                                                  ▼
                                  one table per page type: url, title, price, ..., confidence, review
```

## Prerequisites

| Need | Detail |
|---|---|
| Records | from a batch ([object-storage.md](object-storage.md), [orchestrators.md](orchestrators.md)) |
| `duckdb` | for [to_parquet.py](examples/storage/to_parquet.py) |
| A bucket the warehouse can read | GCS for BigQuery; S3 for Redshift; any of the three for Snowflake (a stage) and ClickHouse |

## Steps

1. Turn each batch into Parquet: `python to_parquet.py news_article.jsonl news_article part.parquet`.
2. Upload it under `lake/<page_type>/day=<day>/` (or let DuckDB write there directly with its httpfs extension).
3. Load it with the statement for your warehouse (below), once per day and page type.
4. Keep records with a non-empty `review` out of reports, or flag them: `review` is a JSON array in text.

## Glue code

BigQuery:

```
bq load --source_format=PARQUET scraping.news_article "gs://lake/news_article/day=2025-01-09/*.parquet"
```

Snowflake (an external stage `@lake` on the bucket):

```sql
COPY INTO news_article FROM @lake/news_article/day=2025-01-09/
  FILE_FORMAT = (TYPE = PARQUET) MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE;
```

Redshift:

```sql
COPY news_article FROM 's3://lake/news_article/day=2025-01-09/'
  IAM_ROLE 'arn:aws:iam::111122223333:role/redshift-load' FORMAT AS PARQUET;
```

ClickHouse:

```sql
INSERT INTO news_article
SELECT * FROM s3('https://lake.s3.amazonaws.com/news_article/day=2025-01-09/*.parquet', 'Parquet');
```

The Parquet columns for article pages, as `to_parquet.py` writes them: `url, page_type, model, section, description,
image, title, author, published, confidence, review, ms`. Other page types carry their own fields
([the 12 models](../../README.md#the-12-models)).

## Configuration

| Setting | What |
|---|---|
| One table per page type | the fields differ per type; a single table would be mostly empty columns |
| `confidence`, `review` | JSON text: `JSON_VALUE(confidence, '$.price')` (BigQuery), `PARSE_JSON(confidence):price` (Snowflake), `JSON_EXTRACT_PATH_TEXT(confidence, 'price')` (Redshift), `JSONExtractFloat(confidence, 'price')` (ClickHouse) |
| Dates and prices | values are as the model read them (`published` may hold a date or a date-time); cast them in a view |

## Scaling and cost

| Point | Detail |
|---|---|
| Load in batches | one file per day and page type: warehouses charge or slow down on many small loads |
| Re-parse | a newer model's output for the same day replaces that day's partition |
| Volume | the warehouse is never the limit: a CPU model process gives 0.2-25 pages a second by type ([sizing](README.md#sizing)) |

## Failure handling

| Case | What happens |
|---|---|
| Records with an error | left out of the Parquet file by `to_parquet.py`; keep the JSON lines as the full log and re-parse those pages |
| A column type changes between days | a field read as a number on one day and text on another: cast to text in the load, then convert in a view |
| `review` not empty | low-confidence fields or a page-type mismatch: filter or flag them before reporting |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`SELECT count(*) FROM news_article` equals the `rows` that `to_parquet.py` printed, and `SELECT title, published
FROM news_article LIMIT 5` shows the fields.
