"""Harvest page URLs that publish schema.org data, from Web Data Commons (Oct 2024 extraction).

Streams whole class-specific N-Quads files (never stored), keeps page URLs whose page declares the
class, counts entities per page (1 = detail page, >=3 = listing page), caps pages per host and
writes urls.jsonl: {url, host, tld, type, entities}.

  python corpus_tools/harvest_wdc.py --out urls.jsonl --per-host 6
  python corpus_tools/harvest_wdc.py --classes Recipe:2,Hotel:1 --out urls.jsonl
"""
import argparse
import gzip
import io
import json
import random
import re
import sys
import urllib.request
from collections import defaultdict
from urllib.parse import urlparse

BASE = "https://data.dws.informatik.uni-mannheim.de/structureddata/2024-12/quads/classspecific"
JSONLD_LIST = "https://webdatacommons.org/structureddata/2024-12/files/html-embedded-jsonld.list"
# class: number of whole part files to stream (each file = a set of whole domains)
DEFAULT = "Product:3,JobPosting:2,Movie:2,Recipe:2,Hotel:2,Event:2,LocalBusiness:2,Restaurant:1,Book:2"
# extra types pulled from the mixed JSON-LD dump (no class subsets exist for these)
EXTRA_TYPES = ["NewsArticle", "Article", "BlogPosting", "Course", "Car", "Vehicle", "SoftwareApplication", "VideoGame",
               "RealEstateListing", "Residence", "House", "Apartment", "SingleFamilyResidence", "Accommodation", "ItemList"]
TYPE_RE = re.compile(r'^(?:_:\S+|<[^>]+>) <http://www\.w3\.org/1999/02/22-rdf-syntax-ns#type> <https?://schema\.org/([A-Za-z]+)> <([^>]+)>')


def stream_lines(url):
    req = urllib.request.Request(url, headers={"User-Agent": "scrape-ai-corpus/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        for line in io.TextIOWrapper(gzip.GzipFile(fileobj=r), encoding="utf-8", errors="replace"):
            yield line


def count_parts(cls):
    """Number of part files for a class (probe part_N until 404, cheap HEADs)."""
    n = 0
    while True:
        try:
            urllib.request.urlopen(urllib.request.Request(f"{BASE}/{cls}/part_{n}.gz", method="HEAD"), timeout=30)
            n += 1
        except Exception:
            return n


def harvest(url, wanted, per_page, max_lines=None, tries=3):
    """Stream one file; retry on dropped connections; a file that keeps failing is skipped, never fatal."""
    import time
    for attempt in range(tries):
        found = {}
        try:
            for i, line in enumerate(stream_lines(url)):
                m = TYPE_RE.match(line)
                if m and m.group(1) in wanted:
                    k = (m.group(2), m.group(1))
                    found[k] = found.get(k, 0) + 1
                if max_lines and i >= max_lines:
                    break
            for k, v in found.items():
                per_page[k] += v
            print(f"  {len(found)} pages", file=sys.stderr, flush=True)
            return
        except Exception as e:
            print(f"  attempt {attempt + 1} failed: {e}", file=sys.stderr, flush=True)
            time.sleep(10 * (attempt + 1))
    print(f"  skipped {url}", file=sys.stderr, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--classes", default=DEFAULT)
    ap.add_argument("--extra-files", type=int, default=30, help="random files from the full JSON-LD dump for the missing types")
    ap.add_argument("--per-host", type=int, default=6)
    ap.add_argument("--out", default="urls.jsonl")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rnd = random.Random(args.seed)

    per_page = defaultdict(int)
    for spec in args.classes.split(","):
        cls, n = spec.split(":")
        total = count_parts(cls)
        picks = rnd.sample(range(total), min(int(n), total)) if total else []
        for k in picks:
            u = f"{BASE}/{cls}/part_{k}.gz"
            print(f"streaming {u}", file=sys.stderr, flush=True)
            harvest(u, {cls}, per_page)
    if args.extra_files:
        files = urllib.request.urlopen(JSONLD_LIST, timeout=60).read().decode().split()
        for u in rnd.sample(files, min(args.extra_files, len(files))):
            print(f"streaming {u}", file=sys.stderr, flush=True)
            harvest(u, set(EXTRA_TYPES), per_page)

    # one row per page: its main type and how many entities of it the page carries
    pages = {}
    for (url, typ), n in per_page.items():
        if url not in pages or n > pages[url]["entities"]:
            pages[url] = {"url": url, "type": typ, "entities": n}
    by_host = defaultdict(list)
    for p in pages.values():
        h = (urlparse(p["url"]).hostname or "").removeprefix("www.")
        if h:
            p["host"], p["tld"] = h, h.rsplit(".", 1)[-1]
            by_host[h].append(p)
    out = []
    for h, ps in by_host.items():
        rnd.shuffle(ps)
        # keep detail and listing pages of the same host when both exist
        ps.sort(key=lambda p: p["entities"] >= 3)
        out += ps[: args.per_host]
    rnd.shuffle(out)
    with open(args.out, "w", encoding="utf-8") as f:
        for p in out:
            f.write(json.dumps(p) + "\n")
    types = defaultdict(int)
    for p in out:
        types[p["type"]] += 1
    print(f"{len(out)} urls from {len(by_host)} hosts -> {args.out}", file=sys.stderr)
    print(json.dumps(dict(sorted(types.items(), key=lambda kv: -kv[1]))), file=sys.stderr)


if __name__ == "__main__":
    main()
