"""Every host Laya has seen in training, dev, test, calibration, gold or lockbox data, plus the demo's 52 sites.

Scans the top-level "url"/"host" keys of the split files (<run folder>/data, prod, gold, lockbox, fresh, pod_keep,
push, demo candidate lists, flywheel, models/*) and scrape-ai's own bench/tasks, data/train_local and corpus manifests.
Page HTML inside the records is not read for hosts (only top-level keys). Output: data/b/forbidden_hosts.json
(registrable-ish host: lowercase, no leading www.). Usage: python forbidden_hosts.py
"""
import gzip
import json
import os
import re
import sqlite3
import sys
import tarfile

import ctlib

RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run")
URL_KEY = re.compile(rb'"(?:url|page_url|source_url|start_url)"\s*:\s*"https?://([^/"\\]+)')
HOST_KEY = re.compile(rb'"(?:host|domain)"\s*:\s*"([a-z0-9.-]+\.[a-z]{2,})"')
LINE_START = re.compile(rb'^\{"url":\s*"https?://([^/"\\]+)')


def norm(h):
    h = h.lower().strip().strip(".")
    h = h.split(":")[0]
    return h[4:] if h.startswith("www.") else h


def scan_bytes_lines(fh, hosts, top_only):
    for line in fh:
        if top_only:
            m = LINE_START.match(line)
            if m:
                hosts.add(norm(m.group(1).decode("utf-8", "ignore")))
            # host key near the start of the record (prod/*_urls files)
            for m in HOST_KEY.finditer(line[:400]):
                hosts.add(norm(m.group(1).decode()))
        else:
            for m in URL_KEY.finditer(line):
                hosts.add(norm(m.group(1).decode("utf-8", "ignore")))
            for m in HOST_KEY.finditer(line):
                hosts.add(norm(m.group(1).decode()))


def scan_file(path, hosts):
    big = os.path.getsize(path) > 20_000_000
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rb") as fh:
            scan_bytes_lines(fh, hosts, top_only=big)
    except (OSError, EOFError) as e:
        print("  skip", path, type(e).__name__)


def main():
    hosts, per = set(), {}
    roots = [os.path.join(RUN, d) for d in ("data", "prod", "gold", "lockbox", "fresh", "pod_keep", "push", "flywheel")]
    files = [os.path.join(RUN, f) for f in os.listdir(RUN) if f.endswith(".json")]
    for r in roots:
        for dp, dn, fn in os.walk(r):
            for f in fn:
                if f.endswith((".jsonl", ".json", ".jsonl.gz")):
                    files.append(os.path.join(dp, f))
            if os.path.basename(dp) == "html" or os.path.basename(os.path.dirname(dp)) in ("flywheel",):
                for d in dn:
                    if "." in d:
                        hosts.add(norm(d))  # flywheel/html/<host>/
    for d in os.listdir(os.path.join(RUN, "models")):
        for dp, dn, fn in os.walk(os.path.join(RUN, "models", d)):
            for f in fn:
                if f.endswith((".jsonl", ".jsonl.gz")) or "split" in f or "domain" in f:
                    files.append(os.path.join(dp, f))
    sa = ctlib.SCRAPE_AI
    for sub in ("bench/tasks", "data/train_local", "corpus", "autoparser"):
        for dp, dn, fn in os.walk(os.path.join(sa, sub)):
            if "cache" in dp or "html" in dp or "shots" in dp:
                continue
            for f in fn:
                if f.endswith((".jsonl", ".jsonl.gz", "manifest.json", "demo_urls.json", ".lockbox.json", ".builder-test.json")):
                    files.append(os.path.join(dp, f))
    for p in sorted(set(files)):
        before = len(hosts)
        scan_file(p, hosts)
        per[p] = len(hosts) - before
        print(f"{len(hosts):>8}  +{per[p]:<7} {p}", flush=True)
    # tar archive in pod_keep: names only
    tgz = os.path.join(RUN, "pod_keep", "keep_oct24.tgz")
    if os.path.exists(tgz):
        try:
            with tarfile.open(tgz) as tf:
                for m in tf.getmembers():
                    if m.name.endswith((".jsonl", ".json")) and m.size < 300_000_000:
                        fh = tf.extractfile(m)
                        if fh:
                            scan_bytes_lines(fh, hosts, top_only=m.size > 20_000_000)
            print(f"{len(hosts):>8}  (after {tgz})")
        except (OSError, tarfile.TarError) as e:
            print("  skip tgz", type(e).__name__)
    # the demo's own sites (all 52 keys, from the DB)
    db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    for (h,) in con.execute("select distinct host from keys"):
        hosts.add(norm(h))
    hosts.discard("")
    ctlib.save_json(os.path.join(ctlib.DATA, "b", "forbidden_hosts.json"), sorted(hosts))
    print("forbidden hosts:", len(hosts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
