#!/bin/bash
# Second real-traffic crawl for the training pool: new CrUX sites (the first sample's hosts excluded), homepage + 5 inner
# pages each, through Scrape.do. The token is read from the pod's 077 file and never printed.
set -e
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python -u corpus_tools/harvest_crux.py --out /workspace/sites2.jsonl --per-country 700 --seed 11 --exclude /workspace/sites.jsonl
SCRAPE_DO_TOKEN="$(cat /workspace/.sdo_token)" python -u corpus_tools/crawl_sites.py --sites /workspace/sites2.jsonl \
  --out /workspace/bigcorpus3 --per-site 5 --concurrency 60 --max-credits 260000
echo CRAWL3-DONE
