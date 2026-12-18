"""Batch over stored pages through the HTTP service: a list of pages in, one JSON line per page out.

    python batch.py pages.tsv news_article results.jsonl [--workers 2]

The list has the format of `serve.py parse --list`: `url<TAB>file` lines or {"url", "file"} JSON lines; relative
paths are read from the list's folder; .html.gz files are read too. --workers is the number of calls in flight:
about one or two per service process behind SCRAPE_AI_URL. The orchestrator examples call run_batch().
To run the models inside the batch process instead (no service), use `python scripts/serve.py parse` (docs/USE.md).
"""
import argparse
import concurrent.futures as cf
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scrape_ai_client import Client, ScrapeAIError, record  # noqa: E402


def read_list(path):
    base = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("{"):
                r = json.loads(line)
                url, p = r.get("url"), r.get("file")
            else:
                url, _, p = line.partition("\t")
            yield url, p if os.path.isabs(p) else os.path.join(base, p)


def read_html(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def run_batch(list_path, page_type, out_path, workers=2, client=None):
    """-> {"pages", "ok", "errors", "review"}. Pages that fail get a record with "error"; the batch goes on."""
    ai = client or Client()
    counts = {"pages": 0, "ok": 0, "errors": 0, "review": 0}

    def one(item):
        url, path = item
        try:
            return record(ai.parse(read_html(path), url, page_type), url)
        except (OSError, ScrapeAIError) as e:
            return {"url": url, "page_type": page_type, "file": path, "error": str(e)}

    with open(out_path, "w", encoding="utf-8") as out, cf.ThreadPoolExecutor(workers) as pool:
        for rec in pool.map(one, read_list(list_path)):
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            counts["pages"] += 1
            counts["errors" if "error" in rec else "ok"] += 1
            counts["review"] += bool(rec.get("review"))
    return counts


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("list")
    ap.add_argument("page_type")
    ap.add_argument("out")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    print(json.dumps(run_batch(a.list, a.page_type, a.out, a.workers)))
