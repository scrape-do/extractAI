#!/usr/bin/env bash
# pack_loop.sh <lo> <hi>: pack_html.py until every part is written. It stops by itself when D: is under its 3 GB floor;
# this loop then waits for uploads to free space (uploaded parts are deleted) and starts it again.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
PY=$REPO/.venv/Scripts/python.exe
cd $H || exit 1
for i in $(seq 1 120); do
  $PY -X utf8 pack_html.py --lo $1 --hi $2 --size 500 --procs 4 >> pack.log 2>&1 && { echo "PACK-LOOP-OK"; exit 0; }
  echo "$(date '+%H:%M:%S') packer stopped (disk floor?), waiting" >> pack.log
  sleep 30
done
echo "PACK-LOOP-GAVE-UP"; exit 1
