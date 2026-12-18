#!/usr/bin/env bash
# finish_pod.sh <pod> [sample]: wait until the machine's label client has asked every rendered page (LABEL-DONE), have
# it ask the refused pages once more (retry_refused.sh), then bring everything to this disk (pull_answers.sh).
# Every 6 minutes while waiting it also pulls what is there, so a machine that dies takes little with it.
# It does NOT delete the machine: that is done by hand after the counts on this disk are checked.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
pod=$1; sample=${2:-}
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
cd "$REPO" || exit 1
L=$H/finish_$pod.log
for i in $(seq 1 60); do
  out=$(node runpod/pod.mjs run $pod "cd /workspace/vt; ls LABEL-DONE 2>/dev/null; echo answers=\$(ls answers | wc -l) index=\$(wc -l < index.jsonl) flags=\$(ls RENDER-DONE 2>/dev/null)" 2>&1 | tail -2 | tr '\n' ' ')
  echo "$(date '+%H:%M:%S') $out" >> $L
  case "$out" in *LABEL-DONE*) break ;; esac
  if [ $((i % 3)) = 0 ]; then bash $H/pull_answers.sh $pod >> $L 2>&1; fi
  sleep 120
done
case "$out" in *LABEL-DONE*) ;; *) echo "FINISH-TIMEOUT $pod: $out"; exit 1 ;; esac
node runpod/pod.mjs run $pod "bash /workspace/vt_fix/retry_refused.sh" 2>&1 | tail -1 | tee -a $L
bash $H/pull_answers.sh $pod $sample 2>&1 | tail -3 | tee -a $L
echo "FINISH-OK $pod"
