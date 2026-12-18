# Object storage: raw HTML in S3, GCS or Azure Blob, parsed in batches; results as JSON lines or Parquet

> **Tested here:** [examples/storage/s3_batch.py](examples/storage/s3_batch.py) against a local S3 stand-in (moto):
> three pages with their address as object metadata, parsed by a local service (article model, CPU), the JSON lines
> written back to the bucket; [to_parquet.py](examples/storage/to_parquet.py) (DuckDB) turning those records into a
> Parquet file with one column per field, with and without error records in the input. **Not run here:** real S3,
> Google Cloud Storage and Azure Blob (their client calls are below, from the vendors' SDK docs).

Keep the HTML your crawl fetched, in a bucket, and parse it in batches: nothing is fetched twice, and a newer model
can re-read the same pages later.

## What this setup looks like

```
 crawl ──► s3://crawl/pages/<day>/<page>.html      (object metadata: url = the page's address)
                     │
 batch job (cron, Airflow, a container task) ── list ─ get ─► POST /v1/parse ──► extractAI
                     │
           s3://crawl/parsed/<day>/<page_type>.jsonl ──► to_parquet.py ──► s3://lake/<page_type>/day=<day>/part.parquet
                                                                                │
                                                          Athena, BigQuery, Snowflake, DuckDB read the lake
```

## Prerequisites

| Need | Detail |
|---|---|
| Pages stored with their address | S3/GCS/Blob object metadata `url`, or a `pages.tsv` list next to them; the address feeds the site's currency and a few readers |
| A running service per page type | [single-server.md](single-server.md), [docker.md](docker.md), [aws.md](aws.md), [google-cloud.md](google-cloud.md), [azure.md](azure.md) |
| SDKs | `boto3` (S3 and S3-compatible stores), `google-cloud-storage`, `azure-storage-blob`; `duckdb` for Parquet |
| The client | [scrape_ai_client.py](examples/scrape_ai_client.py) next to the job |

## Steps

1. In the crawler, store each page with its address: `s3.put_object(Bucket=..., Key=..., Body=html, Metadata={"url": url})`.
2. Run the batch per prefix and page type: `python s3_batch.py s3://crawl/pages/2025-01-09/ news_article s3://crawl/parsed/2025-01-09/news_article.jsonl`.
3. Turn the records into Parquet for the lake: `python to_parquet.py news_article.jsonl news_article part.parquet`.
4. Schedule both ([orchestrators.md](orchestrators.md), [single-server.md](single-server.md)).
5. Re-parse a day with a newer model by running step 2 again on the same prefix: no new fetch.

Alternative without Python glue: copy the prefix down (`aws s3 sync`, `gcloud storage rsync`, `azcopy sync`), write
a `pages.tsv`, and run `python scripts/serve.py parse news_article --list pages.tsv --out news_article.jsonl`, which
loads the model in the job itself.

## Glue code

[examples/storage/s3_batch.py](examples/storage/s3_batch.py):

```python
def parse_one(bucket, key, page_type):
    obj = s3.get_object(Bucket=bucket, Key=key)
    raw = obj["Body"].read()
    html = (gzip.decompress(raw) if key.endswith(".gz") else raw).decode("utf-8", "replace")
    url = obj.get("Metadata", {}).get("url") or f"https://unknown.invalid/{key}"
    try:
        return record(ai.parse(html, url, page_type), url) | {"s3_key": key}
    except ScrapeAIError as e:
        return {"url": url, "s3_key": key, "page_type": page_type, "error": str(e)}
```

The same read with the other two SDKs:

```python
# Google Cloud Storage
blob = storage.Client().bucket(bucket).get_blob(name)          # get_blob also loads the metadata
html, url = blob.download_as_bytes().decode("utf-8", "replace"), (blob.metadata or {}).get("url")

# Azure Blob Storage
blob = BlobServiceClient.from_connection_string(conn).get_blob_client(container, name)
html, url = blob.download_blob().readall().decode("utf-8", "replace"), blob.get_blob_properties().metadata.get("url")
```

Records to Parquet ([examples/storage/to_parquet.py](examples/storage/to_parquet.py)), one column per field:

```python
    con.execute(f"""
        COPY (
          SELECT url, page_type, model, unnest(data), to_json(confidence) AS confidence, to_json(review) AS review, ms
          FROM read_json_auto(?, union_by_name = true)
          WHERE page_type = ? AND data IS NOT NULL
        ) TO '{target}' (FORMAT PARQUET)""", [jsonl, page_type])
```

## Configuration

| Variable | What |
|---|---|
| AWS credentials, `AWS_ENDPOINT_URL` | the usual boto3 settings; `AWS_ENDPOINT_URL` points boto3 at an S3-compatible store |
| `GOOGLE_APPLICATION_CREDENTIALS`, Azure connection string | the other SDKs' usual settings |
| `workers` (`s3_batch.main`) | 2 calls in flight: about one or two per service process |
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN` | [client settings](README.md#three-ways-to-use-the-repo) |

## Scaling and cost

| Point | Detail |
|---|---|
| Storage is cheap next to fetching | a page stored once can be parsed again by every new model without new fetch credits |
| One job per prefix and page type | run them in parallel up to the number of service processes |
| Compress | store pages as `.html.gz`: `s3_batch.py` and `serve.py parse` read them |
| Lake layout | one Parquet file per day and page type (`<page_type>/day=<day>/`), so queries read only what they need |

## Failure handling

| Case | What happens |
|---|---|
| A page has no `url` metadata | it is parsed with a placeholder address (`https://unknown.invalid/<key>`): values that depend on the site (currency) can be missing |
| The service fails on a page | an error record with `s3_key`; the batch goes on; re-run the prefix or only the error keys |
| Records with errors in the Parquet step | left out (`data IS NOT NULL`); keep the JSON lines as the full log |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

The batch prints `3 pages, 0 errors -> s3://.../news_article.jsonl` for three stored pages, and
`to_parquet.py` reports `3 rows`, with `title`, `author` and `published` as columns of the Parquet file.
