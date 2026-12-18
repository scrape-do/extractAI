"""A fixed share of training rows, the same rows for every arm of a comparison.

  python decision_bench/subset.py --rows a.jsonl,b.jsonl,names.jsonl --share 0.25 --out train_25.jsonl [--drop-hosts hosts.txt]

A row is kept when the hash of its page address (state.url, else the whole line) falls under the share, so the choice
does not depend on file order and a page keeps all its rows. --drop-hosts: one host per line; rows of these shops are
left out whatever their hash (the shops of every evaluation set). Prints rows, questions and the answers' make-up.
"""
import argparse
import collections
import json
import zlib
from urllib.parse import urlparse


def host(url):
    return (urlparse(url).hostname or "").removeprefix("www.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows", required=True)
    ap.add_argument("--share", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--drop-hosts", default="")
    a = ap.parse_args()
    drop = set()
    if a.drop_hosts:
        drop = {l.strip().removeprefix("www.") for l in open(a.drop_hosts, encoding="utf-8") if l.strip()}
    kept = collections.Counter()
    seen = collections.Counter()
    dropped = 0
    fields = collections.Counter()
    none = collections.Counter()
    hosts = set()
    with open(a.out, "w", encoding="utf-8", newline="\n") as fo:
        for p in a.rows.split(","):
            for line in open(p, encoding="utf-8"):
                seen[p] += 1
                r = json.loads(line)
                url = (r.get("state") or {}).get("url") if isinstance(r.get("state"), dict) else None
                if url and host(url) in drop:
                    dropped += 1
                    continue
                key = (url or line).encode("utf-8")
                if (zlib.crc32(key) % 100000) / 100000.0 >= a.share:
                    continue
                fo.write(line if line.endswith("\n") else line + "\n")
                kept[p] += 1
                if url:
                    hosts.add(host(url))
                for f, e in r["expected"].items():
                    fields[f] += 1
                    none[f] += e == "none"
    print(f"SUBSET-OK share {a.share}: {sum(kept.values())} rows of {sum(seen.values())}, {sum(fields.values())} questions, "
          f"{len(hosts)} shops, {dropped} rows of evaluation shops left out -> {a.out}")
    for p in seen:
        print(f"  {p}: {kept[p]} of {seen[p]}")
    print("  questions by field (answer 'none'):", ", ".join(f"{f} {n} ({none[f]})" for f, n in fields.most_common()))


if __name__ == "__main__":
    main()
