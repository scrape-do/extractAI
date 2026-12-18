# MongoDB, Elasticsearch and OpenSearch: one document per page

> **Tested here:** [examples/storage/mongo_search.py](examples/storage/mongo_search.py): the document id and the bulk
> body built from real records, sent to a stand-in client. **Not run here:** MongoDB, Elasticsearch and OpenSearch
> servers (none here); the calls are the drivers' documented bulk APIs (`bulk_write` with `ReplaceOne`, `bulk`).

A record from extractAI is already a JSON document: store it as it is. The id is built from the page's address and
page type, so a re-parse replaces the document instead of adding a second one.

## What this setup looks like

```
 scrapers / batch jobs / queue consumers ── record(answer, url) ──┬──► MongoDB   pages  {_id, url, page_type, data, ...}
                                                                   └──► Elasticsearch / OpenSearch index "pages"
                                                                          search: data.title, filter: page_type, review
```

## Prerequisites

| Need | Detail |
|---|---|
| A driver | `pymongo`, `elasticsearch` or `opensearch-py` |
| Records | from [scrape_ai_client.py](examples/scrape_ai_client.py)'s `record()`, or the JSON lines of a batch |
| An index mapping (search engines) | optional: dynamic mapping works; map `data.price` as a number and `data.published` as a date for range queries |

## Steps

1. Collect records in batches of a few hundred.
2. MongoDB: `to_mongo(MongoClient(uri)["scraping"]["pages"], rows)`.
3. Elasticsearch or OpenSearch: `to_search(client, "pages", rows)`.
4. Index `page_type` and `url` in MongoDB; filter on `review` to find the documents to check.

## Glue code

[examples/storage/mongo_search.py](examples/storage/mongo_search.py):

```python
def doc_id(row):
    return hashlib.sha256(f"{row['page_type']}|{row['url']}".encode("utf-8")).hexdigest()


def to_mongo(collection, rows):
    from pymongo import ReplaceOne
    ops = [ReplaceOne({"_id": doc_id(r)}, {"_id": doc_id(r), **r}, upsert=True) for r in rows]
    return collection.bulk_write(ops, ordered=False).upserted_count if ops else 0


def to_search(client, index, rows):
    """Elasticsearch and OpenSearch share the bulk format; the field values are searchable as data.<field>."""
    body = []
    for r in rows:
        body += [{"index": {"_index": index, "_id": doc_id(r)}}, r]
    return client.bulk(operations=body) if body else None   # opensearch-py: client.bulk(body=body)
```

## Configuration

| Setting | What |
|---|---|
| The connection | your driver's usual URI or cloud ID and API key, from the environment or a secret store |
| Collection or index name | `pages` in the examples; one per environment |
| `SCRAPE_AI_MIN_CONF` | 0.8: which fields `record()` lists in `review` |

## Scaling and cost

| Point | Detail |
|---|---|
| Bulk writes | one request per batch of records; `ordered=False` lets MongoDB continue past a bad document |
| Mixed page types in one index | the fields differ per type (`data.price` for products, `data.salary` for jobs): filter on `page_type`, or one index per type |
| The writer is not the bottleneck | the model is: a few pages a second per CPU process ([sizing](README.md#sizing)) |

## Failure handling

| Case | What happens |
|---|---|
| A page failed in extractAI | its error record (with `error`, no `data`) is stored too; a later re-parse replaces it under the same id |
| A bulk item fails | the bulk answer lists it (`errors: true` in Elasticsearch); log and retry those items |
| Mapping conflicts | a field holding a number on one site and text on another: map the field explicitly, or keep `data` unindexed and copy the fields you query |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`collection.count_documents({"page_type": "news_article"})` (or `GET pages/_count`) equals the pages sent, and a
second run of the same pages leaves the count unchanged.
