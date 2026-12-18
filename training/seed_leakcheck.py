"""Leak check for a seed round, written apart from the tooling: it shares no code with build_dataset.py, lib.py or
seed_round.py. It reads what the round actually holds (dev/test task files, the train manifest and every rows file),
recomputes registrable domains with its own tldextract instance, and asserts:

  1 no shop (registrable domain) and no host in two of train / dev / test
  2 no holdout-marked shop (ecommerce_domains.csv `holdout`) in any split
  3 no shop from any eval or never-train file in train, dev or test: every gates.json set and never_train(_optional)
    file, plus product_dev/test/fresh_raw/wdc, tasks_crux_*, the lockbox files, the answer-key URL lists (gold/*,
    except gold_train), the fresh corpus, and the seed run's own holdouts.json
  4 dev and test hold no shop prod-v5 saw (its train rows and the three crawl lists)

  python training/seed_leakcheck.py --round <R> --seeds <seed folder>      exit 0 = clean, 1 = a leak (printed)

--run-root (the run folder the eval files sit in) defaults to SCRAPE_AI_RUN from the environment, else <repo>/data/run.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
from urllib.parse import urlparse

csv.field_size_limit(1 << 24)
URL_HEAD = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')
ANY_URL = re.compile(r'https?://([A-Za-z0-9.\-]+)')
_ext = None


def reg(host_or_url):
    global _ext
    if _ext is None:
        import tldextract
        _ext = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)
    h = host_or_url
    if "/" in h:
        h = urlparse(h).hostname or ""
    h = h.lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    r = _ext(h)
    d = getattr(r, "top_domain_under_public_suffix", None) or r.registered_domain
    return d or h


def host(url):
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def task_urls(path):
    """The page URL of each line of a tasks / rows / url-list JSONL file."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = URL_HEAD.match(line)
            if m:
                out.append(json.loads('"' + m.group(1) + '"'))
                continue
            if not line.strip():
                continue
            r = json.loads(line)
            u = r.get("url") or (r.get("state") or {}).get("url")
            if u:
                out.append(u)
    return out


def text_hosts(path):
    """Every URL host in a small JSON file, plus dict keys that look like domains (lockbox urls.json, holdouts.json)."""
    txt = open(path, encoding="utf-8", errors="replace").read()
    hs = {m.lower() for m in ANY_URL.findall(txt)}
    try:
        obj = json.loads(txt)
    except ValueError:
        obj = None

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if re.fullmatch(r"[a-z0-9\-]+(\.[a-z0-9\-]+)+", str(k).lower()):
                    hs.add(str(k).lower())
                if k in ("host", "domain") and isinstance(v, str):
                    hs.add(v.lower())
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return hs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--round", required=True)
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--run-root", default=os.environ.get("SCRAPE_AI_RUN") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run"),
        help="the run folder (default: SCRAPE_AI_RUN from the environment, else <repo>/data/run)")
    ap.add_argument("--gates", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates.json"))
    a = ap.parse_args()
    R, RR = a.round, a.run_root
    fails = []

    # ---- what the round holds
    splits = {"train": set(), "dev": set(), "test": set()}
    hosts = {"train": set(), "dev": set(), "test": set()}
    for s in ("dev", "test"):
        for u in task_urls(os.path.join(R, "tasks", f"{s}.jsonl")):
            splits[s].add(reg(u)); hosts[s].add(host(u))
    man = os.path.join(R, "work", "split.jsonl")
    for line in open(man, encoding="utf-8"):
        p = json.loads(line)
        if p["split"] in splits:  # "excluded" = left out of every split on purpose
            splits[p["split"]].add(reg(p["url"])); hosts[p["split"]].add(host(p["url"]))
    rows_seen, per_file = {}, {}
    for name, s in (("train.jsonl", "train"), ("train_half.jsonl", "train"), ("old_rebuilt.jsonl", "train"),
                    ("new_only.jsonl", "train"), ("new_only_half.jsonl", "train"), ("old_rebuilt_bf.jsonl", "train"),
                    ("new_only_bf.jsonl", "train"), ("new_only_half_bf.jsonl", "train"), ("dev.jsonl", "dev"), ("test.jsonl", "test")):
        p = os.path.join(R, "rows", name)
        if os.path.exists(p):
            us = task_urls(p)
            rows_seen[name] = len(us)
            per_file[name] = (s, {reg(u) for u in us}, {host(u) for u in us})
            for u in us:
                splits[s].add(reg(u)); hosts[s].add(host(u))
    for p in sorted(glob.glob(os.path.join(R, "rows", "shards", "*.jsonl"))):
        for u in task_urls(p):
            splits["train"].add(reg(u)); hosts["train"].add(host(u))
    print("| split | shops | hosts |\n|---|---:|---:|")
    for s in splits:
        print(f"| {s} | {len(splits[s])} | {len(hosts[s])} |")
    print(f"rows files read: {rows_seen}")

    # 1 pairwise
    print("\n| check | overlap |\n|---|---:|")
    for x, y in (("train", "dev"), ("train", "test"), ("dev", "test")):
        o, oh = splits[x] & splits[y], hosts[x] & hosts[y]
        print(f"| shops in {x} and {y} | {len(o)} |\n| hosts in {x} and {y} | {len(oh)} |")
        if o or oh:
            fails.append(f"{x}/{y}: {sorted(o | oh)[:5]}")

    # 2 holdout-marked shops
    hold = set()
    for r in csv.DictReader(open(os.path.join(a.seeds, "ecommerce_domains.csv"), encoding="utf-8")):
        if (r.get("holdout") or "").strip():
            hold.add(reg(r["domain"]))
    # 3 eval and never-train files
    g = json.load(open(a.gates, encoding="utf-8"))["ecommerce_product"]
    ex = lambda p: p.replace("${SCRAPE_AI_RUN}", RR)  # noqa: E731
    files = [ex(s["tasks"]) for s in g["sets"] if "${ROUND}" not in s["tasks"]]
    files += [ex(p) for p in g.get("never_train", []) + g.get("never_train_optional", [])]
    files += [os.path.join(RR, "data", f) for f in ("product_dev.jsonl", "product_test.jsonl", "product_fresh_raw.jsonl",
                                                     "product_wdc.jsonl", "product_demo_v5.jsonl", "product_demo_v5_raw.jsonl")]
    files += glob.glob(os.path.join(RR, "data", "tasks_crux_*.jsonl"))
    files += [os.path.join(RR, "lockbox", "product_lockbox_raw.jsonl"), os.path.join(RR, "lockbox", "corpus", "manifest.jsonl"),
              os.path.join(RR, "fresh", "corpus", "manifest.jsonl"), os.path.join(RR, "gold", "fresh_urls.jsonl")]
    files += [p for p in glob.glob(os.path.join(RR, "gold", "gold_*.jsonl")) if not p.endswith("gold_train.jsonl")]
    small = [os.path.join(RR, "lockbox", f) for f in ("lockbox_urls.json", "urls.json", "urls2.json", "candidates.json",
                                                       "candidates2.json")]
    small += [os.path.join(a.seeds, "work", "holdouts.json")]
    sources = {"holdout column (ecommerce_domains.csv)": hold}
    for p in sorted(set(files)):
        if os.path.exists(p):
            sources[os.path.relpath(p, RR) if p.startswith(RR) else p] = {reg(u) for u in task_urls(p) if u}
        else:
            print(f"note: not present, skipped: {p}")
    for p in small:
        if os.path.exists(p):
            sources[os.path.relpath(p, RR) if p.startswith(RR) else p] = {reg(h) for h in text_hosts(p)}
    print("\n| forbidden source | shops in it | in train | in dev | in test |\n|---|---:|---:|---:|---:|")
    for name, ds in sources.items():
        c = {s: len(splits[s] & ds) for s in splits}
        print(f"| {name} | {len(ds)} | {c['train']} | {c['dev']} | {c['test']} |")
        for s, n in c.items():
            if n:
                fails.append(f"{name} -> {s}: {sorted(splits[s] & ds)[:5]}")

    # 4 dev/test shops prod-v5 never saw
    v5 = set()
    for u in task_urls(os.path.join(RR, "pod_keep", "rows", "prod-v5", "train.jsonl")):
        v5.add(reg(u))
    for p in (os.path.join(RR, "prod", "urls_wdc_product.jsonl"), os.path.join(RR, "prod", "fetch_urls.jsonl"),
              os.path.join(RR, "pod_keep", "prod2", "urls.jsonl")):
        v5 |= {reg(u) for u in task_urls(p) if u}
    print(f"\n| prod-v5 saw (rows + crawl lists) | {len(v5)} shops | train {len(splits['train'] & v5)} | "
          f"dev {len(splits['dev'] & v5)} | test {len(splits['test'] & v5)} |")
    for s in ("dev", "test"):
        if splits[s] & v5:
            fails.append(f"v5-seen shops in {s}: {sorted(splits[s] & v5)[:5]}")

    # 5 per training file: none of its shops or hosts in dev, test or any forbidden source
    print("\n| rows file | shops | in dev | in test | in a forbidden source |\n|---|---:|---:|---:|---:|")
    forb = set().union(*sources.values())
    for name, (role, ds, hs) in per_file.items():
        if role != "train":
            continue
        nd = len((ds & splits["dev"]) | (hs & hosts["dev"]))
        nt = len((ds & splits["test"]) | (hs & hosts["test"]))
        nf = len(ds & forb)
        print(f"| {name} | {len(ds)} | {nd} | {nt} | {nf} |")
        if nd or nt or nf:
            fails.append(f"{name}: dev {nd}, test {nt}, forbidden {nf}")
    if fails:
        print("\nLEAK:\n  " + "\n  ".join(fails))
        sys.exit(1)
    print("\nLEAK-CHECK-OK")


if __name__ == "__main__":
    main()
