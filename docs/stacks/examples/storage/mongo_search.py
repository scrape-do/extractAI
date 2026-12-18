"""Records into MongoDB or Elasticsearch / OpenSearch: one document per page and page type, upserted.

    from pymongo import MongoClient
    to_mongo(MongoClient(uri)["scraping"]["pages"], rows)

    from elasticsearch import Elasticsearch            # opensearch-py: from opensearchpy import OpenSearch
    to_search(Elasticsearch(url, api_key=key), "pages", rows)

rows are scrape_ai_client.record() dicts. The document id is url + page type, so a re-parse replaces the document.
"""
import hashlib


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
