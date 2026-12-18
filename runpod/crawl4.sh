#!/bin/bash
# Third real-traffic crawl for the training pool: new CrUX sites (both earlier samples excluded), homepage + 5 inner
# pages each, through Scrape.do. The token is read from the pod's 077 file and never printed.
set -e
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python -u corpus_tools/harvest_crux.py --out /workspace/sites3.jsonl --per-country 700 --seed 13 --exclude /workspace/sites.jsonl,/workspace/sites2.jsonl
SCRAPE_DO_TOKEN="$(cat /workspace/.sdo_token)" python -u corpus_tools/crawl_sites.py --sites /workspace/sites3.jsonl \
  --out /workspace/bigcorpus4 --per-site 5 --concurrency 60 --max-credits 260000
echo CRAWL4-DONE
