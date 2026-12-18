#!/usr/bin/env bash
# Phase 3 (pages_addon.jsonl, n = 47,659..81,444): pack into html3/part_095 .. part_162, never more than 12 packed
# parts waiting for upload (about 0.4 GB) and never under the 3 GB floor on D:. Before "go" it packs 12 parts and
# waits; once uploads delete parts it goes on by itself. Stop it with: touch html3/STOP-PACK (checked between runs).
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
PY=$REPO/.venv/Scripts/python.exe
cd $H || exit 1
mkdir -p html3
for i in $(seq 1 400); do
  [ -e html3/STOP-PACK ] && { echo "PACK3-STOPPED"; exit 0; }
  $PY -X utf8 pack_html.py --list pages_addon.jsonl --out html3 --lo 47659 --hi 81444 --size 500 --procs 4 --max-waiting 12 >> pack3.log 2>&1 && { echo "PACK3-OK"; exit 0; }
  echo "$(date '+%H:%M:%S') packer stopped (disk floor?), waiting" >> pack3.log
  sleep 30
done
echo "PACK3-GAVE-UP"; exit 1
