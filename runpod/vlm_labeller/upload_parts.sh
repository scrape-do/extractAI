#!/usr/bin/env bash
# upload_parts.sh <pod> <parts...>: send packed parts (html/part_<k>/) to one labelling machine, one upload at a time,
# and delete each part from this disk once the machine has unpacked it. At the end the machine is told how many parts
# to expect (ALL-UPLOADED), which lets its renderer finish. Waits for a part the packer has not written yet.
#   bash upload_parts.sh vlm-a 000 002 004
# Log: upload_<pod>.log
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
pod=$1; shift
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
cd "$REPO" || exit 1
L=$H/upload_$pod.log
n=0
for k in "$@"; do
  # HTML=html3 for parts packed into another folder under work/vlm_train; STAGE=<absolute folder> when the parts are
  # staged on another drive (27 Nov 12:50: D: had 0.7 GB free, the parts were staged in the scratchpad on C:)
  d=${STAGE:-$H/${HTML:-html}}/part_$k
  if [ -e $d.uploaded ]; then n=$((n+1)); continue; fi
  for i in $(seq 1 360); do [ -s $d/part_$k.jsonl.gz ] && break; sleep 5; done
  [ -s $d/part_$k.jsonl.gz ] || { echo "$(date '+%H:%M:%S') part $k was never packed" >> $L; continue; }
  ok=0
  for try in 1 2 3; do
    out=$(MSYS_NO_PATHCONV=1 node runpod/pod.mjs push $pod $d /workspace/vt/html_in 2>&1 | tail -1)
    case "$out" in pushed*) ok=1; break ;; esac
    echo "$(date '+%H:%M:%S') part $k try $try: $out" >> $L
    sleep 10
  done
  if [ $ok = 1 ]; then
    size=$(du -k $d/part_$k.jsonl.gz | cut -f1)
    rm -rf $d && touch $d.uploaded
    n=$((n+1))
    echo "$(date '+%H:%M:%S') part $k uploaded (${size} KB), local copy deleted" >> $L
  else
    echo "$(date '+%H:%M:%S') part $k NOT uploaded after 3 tries" >> $L
  fi
done
n=$((n + ${BASE:-0}))   # BASE = parts this machine already holds from an earlier call (its renderer counts them too)
out=$(node runpod/pod.mjs run $pod "echo $n > /workspace/vt/ALL-UPLOADED; cat /workspace/vt/ALL-UPLOADED" 2>&1 | tail -1)
echo "$(date '+%H:%M:%S') UPLOADS-DONE $pod: $n parts, machine says $out" >> $L
echo "UPLOADS-DONE $pod $n"
