#!/usr/bin/env bash
# watch_phase.sh <lo> <hi> <pods...>: every 90 s ask each machine how far pages n = lo..hi are (phase_count.py). When
# none of them has such a page left to ask, pull all of them and print how many answers for that range are on this disk.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
lo=$1; hi=$2; shift 2
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
cd "$REPO" || exit 1
for i in $(seq 1 80); do
  all=1
  for pod in "$@"; do
    out=$(node runpod/pod.mjs run $pod "python3 /workspace/vt_fix/phase_count.py $lo $hi" 2>&1 | tail -1)
    echo "$(date '+%H:%M:%S') $pod $out" >> $H/watch_phase_$lo.log
    case "$out" in *"left=0"*) ;; *) all=0 ;; esac
    case "$out" in *"rendered=0 "*) all=0 ;; esac
  done
  [ $all = 1 ] && break
  sleep 90
done
[ $all = 1 ] || { echo "WATCH-TIMEOUT $lo..$hi"; exit 1; }
for pod in "$@"; do bash $H/pull_answers.sh $pod 2>&1 | tail -1; done
n=$(ls $H/answers | awk -v lo=$lo -v hi=$hi '{n = substr($0, 1, 6) + 0; if (n >= lo && n <= hi) c++} END {print c + 0}')
echo "PHASE-ON-DISK $lo..$hi: $n answers in $H/answers; $(tail -n $# $H/watch_phase_$lo.log | cut -c10- | tr '\n' ';')"
