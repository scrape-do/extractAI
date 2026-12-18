#!/usr/bin/env bash
# US real-estate listing pages from the Web Data Commons JSON-LD dumps (Oct 2024 crawl), on the pod.
# Streams N random dump files in parallel (never stored), keeps only lines that type a page as a real-estate entity or
# carry a USD price / US address, then post-processes to one row per page: urls_re.jsonl {url, host, type, entities, us}.
#   N=600 P=32 bash runpod/harvest_re.sh
set -o pipefail
N=${N:-600}; P=${P:-32}
W=/workspace/re; mkdir -p $W/lines
cd $W
curl -s --retry 3 https://webdatacommons.org/structureddata/2024-12/files/html-embedded-jsonld.list -o jsonld.list
[ -s jsonld.list ] || { echo "MISSING jsonld.list"; exit 1; }
python3 - "$N" <<'PY' > files.txt
import random, sys
files = open("jsonld.list").read().split()
random.Random(26).shuffle(files)
print("\n".join(files[: int(sys.argv[1])]))
PY
echo "== $(date -u +%H:%M) streaming $(wc -l < files.txt) files, $P at a time"
xargs -P $P -n 1 bash /workspace/scrape-ai/runpod/stream_re_one.sh < files.txt
done_n=$(ls lines/*.done 2>/dev/null | wc -l)
[ "$done_n" -ge $((N * 9 / 10)) ] || { echo "MISSING: only $done_n of $N files streamed - stopping"; exit 1; }
echo "== $(date -u +%H:%M) streamed $(ls lines/*.done | wc -l) files"
python3 - <<'PY'
import json, re, glob, collections
from urllib.parse import urlparse
# WDC quads end with "<graph>   ." (several spaces before the dot)
TYPE = re.compile(r'schema\.org/(RealEstateListing|SingleFamilyResidence|House|Apartment|Residence|Accommodation)> <([^>]+)>\s+\.\s*$')
GRAPH = re.compile(r'<([^>]+)>\s+\.\s*$')
types, us = collections.defaultdict(collections.Counter), set()
for f in glob.glob("lines/*.txt"):
    for line in open(f, encoding="utf-8", errors="replace"):
        m = TYPE.search(line)
        if m:
            types[m.group(2)][m.group(1)] += 1
        elif ("priceCurrency" in line or "addressCountry" in line) and (g := GRAPH.search(line)):
            us.add(g.group(1))
rows = []
for url, c in types.items():
    host = (urlparse(url).hostname or "").removeprefix("www.")
    t, n = c.most_common(1)[0]
    rows.append({"url": url, "host": host, "type": t, "entities": sum(c.values()), "us": url in us or host.endswith(".us")})
with open("urls_re.jsonl", "w") as out:
    for r in rows:
        out.write(json.dumps(r) + "\n")
hosts = collections.Counter(r["host"] for r in rows)
us_hosts = {r["host"] for r in rows if r["us"]}
print("pages", len(rows), "hosts", len(hosts), "| US pages", sum(r["us"] for r in rows), "US hosts", len(us_hosts))
print("types", dict(collections.Counter(r["type"] for r in rows)))
print("US types", dict(collections.Counter(r["type"] for r in rows if r["us"])))
PY
n_pages=$(wc -l < urls_re.jsonl)
[ "$n_pages" -gt 0 ] || { echo "MISSING: 0 real-estate pages parsed from the streamed lines - stopping"; exit 1; }
echo "== $(date -u +%H:%M) HARVEST-RE-OK ($n_pages pages)"
