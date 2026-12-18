"""Raw HTML in S3, parsed in batches: every page under a prefix goes through scrape-ai, the records go back to S3.

    python s3_batch.py s3://my-bucket/pages/2025-01-09/ news_article s3://my-bucket/parsed/2025-01-09/news_article.jsonl

Store each page with its address as object metadata when you crawl: put_object(..., Metadata={"url": page_url}).
The address feeds the site's currency and a few readers. S3-compatible stores (MinIO, R2, ...) work through
AWS_ENDPOINT_URL. Needs boto3 and scrape_ai_client.py on the import path.
"""
import concurrent.futures as cf
import gzip
import json
import sys

import boto3

from scrape_ai_client import Client, ScrapeAIError, record

s3 = boto3.client("s3")
ai = Client()


def split(uri):
    bucket, _, key = uri.removeprefix("s3://").partition("/")
    return bucket, key


def pages(bucket, prefix):
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith((".html", ".htm", ".html.gz")):
                yield obj["Key"]


def parse_one(bucket, key, page_type):
    obj = s3.get_object(Bucket=bucket, Key=key)
    raw = obj["Body"].read()
    html = (gzip.decompress(raw) if key.endswith(".gz") else raw).decode("utf-8", "replace")
    url = obj.get("Metadata", {}).get("url") or f"https://unknown.invalid/{key}"
    try:
        return record(ai.parse(html, url, page_type), url) | {"s3_key": key}
    except ScrapeAIError as e:
        return {"url": url, "s3_key": key, "page_type": page_type, "error": str(e)}


def main(src, page_type, dst, workers=2):
    bucket, prefix = split(src)
    with cf.ThreadPoolExecutor(workers) as pool:     # about one or two calls per service process
        rows = list(pool.map(lambda k: parse_one(bucket, k, page_type), pages(bucket, prefix)))
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    out_bucket, out_key = split(dst)
    s3.put_object(Bucket=out_bucket, Key=out_key, Body=body, ContentType="application/x-ndjson")
    print(f"{len(rows)} pages, {sum('error' in r for r in rows)} errors -> {dst}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
