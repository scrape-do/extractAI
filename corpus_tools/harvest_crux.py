"""Real-traffic site sample from Chrome UX Report top lists (zakird/crux-top-lists), per country.
Mixes popularity buckets (top 1k, 10k, 100k) so the sample has both big sites and the long tail.
  python corpus_tools/harvest_crux.py --out sites.jsonl --per-country 700
"""
import argparse
import csv
import gzip
import io
import json
import random
import re
import urllib.request

BASE = "https://raw.githubusercontent.com/zakird/crux-top-lists/main/data/country/{cc}/{month}.csv.gz"
COUNTRIES = ["us", "gb", "de", "fr", "es", "it", "nl", "tr", "br", "mx", "ar", "in", "id", "jp", "kr", "pl", "se", "ca",
             "au", "za", "ng", "eg", "sa", "ae", "ru", "ua", "vn", "th", "ph", "pt", "cz", "ro", "gr", "il"]
# research release: keep adult/explicit domains out of the sample
BLOCK = re.compile(r"porn|xxx|sex|nude|naked|hentai|escort|onlyfans|xvideo|xnxx|redtube|brazzers|cam4|chaturbate|adult", re.I)
SHARE = {1000: 0.3, 10000: 0.35, 100000: 0.35}  # popularity mix per country


def load(cc, month):
    raw = urllib.request.urlopen(BASE.format(cc=cc, month=month), timeout=60).read()
    rows = list(csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)), encoding="utf-8")))
    return [(r["origin"], int(r["rank"])) for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="sites.jsonl")
    ap.add_argument("--per-country", type=int, default=700)
    ap.add_argument("--month", default="202608")
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--exclude", default="", help="sites.jsonl files of earlier samples: their hosts are not drawn again")
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    seen = {json.loads(l)["host"] for p in a.exclude.split(",") if p for l in open(p, encoding="utf-8") if l.strip()}
    print(f"{len(seen)} hosts excluded (earlier samples)")
    out = []
    for cc in COUNTRIES:
        try:
            rows = load(cc, a.month)
        except Exception as e:
            print(f"{cc}: skip ({e})")
            continue
        n_cc = 0
        for bucket, share in SHARE.items():
            pool = [o for o, r in rows if r == bucket and not BLOCK.search(o)]
            rnd.shuffle(pool)
            for o in pool[: int(a.per_country * share)]:
                host = re.sub(r"^https?://(www\.)?", "", o).split("/")[0]
                if host in seen:
                    continue
                seen.add(host)
                out.append({"origin": o, "host": host, "country": cc, "rank": bucket})
                n_cc += 1
        print(f"{cc}: {n_cc} sites")
    rnd.shuffle(out)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r) + "\n")
    print(f"{len(out)} sites -> {a.out}")


if __name__ == "__main__":
    main()
