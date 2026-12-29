#!/usr/bin/env bash
# collect_model.sh <round folder> <pod and arm name> <results folder name>: bring a finished full training home and
# release its rented machine. Order matters: the machine is deleted only after every model file on your computer has the
# checksum it had on the machine. Safe to run again after a failure (nothing is deleted before the check).
#   bash decision_bench/round/collect_model.sh $SCRAPE_AI_RUN/training/my-round my-run my-run
# Leaves: <round>/models/<name>/ckpt (+ pod_sha256.txt, local_sha256.txt), <round>/results/<results>/{out,logs,freeze.txt}
set -o pipefail
V=${1:?round folder}; name=${2:?pod/arm name}; res=${3:?results folder}
cd "$(dirname "$0")/../.." || exit 1
T=$( (cygpath -m "${TMPDIR:-/tmp}" 2>/dev/null) || echo "${TMPDIR:-/tmp}")/collect-$name   # a Windows-style path on Windows: node and scp read TEMP
mkdir -p "$T" $V/logs; export TEMP="$T" TMP="$T" MSYS_NO_PATHCONV=1 PYTHONUTF8=1
PY=.venv/Scripts/python.exe; [ -x $PY ] || PY=.venv/bin/python
R=/workspace/job-bake/out/$name
M=$V/models/$name; mkdir -p $M
node runpod/pod.mjs run $name "grep -c ALL-ARMS-DONE /workspace/job-bake/logs/run.log; tail -n 2 /workspace/job-bake/logs/run.log" 2>/dev/null | tee $M/pod_runlog_tail.txt
grep -q "ARM-OK" $M/pod_runlog_tail.txt || { echo "COLLECT-STOP: the training has not ended with ARM-OK; the machine is left as it is"; exit 1; }
# the checkpoint folder holds a second, identical copy of the weights: set it aside so only one travels
node runpod/pod.mjs run $name "cd $R && if [ -d ckpt/checkpoint_latest ]; then a=\$(sha256sum ckpt/model.safetensors | cut -d' ' -f1); b=\$(sha256sum ckpt/checkpoint_latest/model.safetensors | cut -d' ' -f1); [ \"\$a\" = \"\$b\" ] && mv ckpt/checkpoint_latest /workspace/job-bake/dup_checkpoint_latest_$name; fi; cd ckpt && find . -type f | sort | xargs sha256sum" 2>/dev/null | sed 's/ \*/  /' > $M/pod_sha256.txt
[ "$(grep -c model.safetensors $M/pod_sha256.txt)" = 1 ] || { echo "COLLECT-STOP: no single model file listed on the machine"; cat $M/pod_sha256.txt; exit 1; }
for try in 1 2 3; do
  node runpod/pod.mjs pull $name $R/ckpt $M > $V/logs/pull_ckpt_$name.log 2>&1
  (cd $M/ckpt && find . -type f | sort | xargs sha256sum | sed 's/ \*/  /') > $M/local_sha256.txt
  diff -q $M/pod_sha256.txt $M/local_sha256.txt > /dev/null && break
  echo "pull $try: checksums differ, trying again"; sleep 20
done
diff $M/pod_sha256.txt $M/local_sha256.txt || { echo "COLLECT-STOP: the model on your computer does not match the machine; the machine is left running"; exit 1; }
echo "MODEL-OK $(wc -l < $M/local_sha256.txt) files, checksums equal"
$PY -X utf8 decision_bench/pod_bake.py collect --pod $name --out $V/results/$res 2>&1 | tee $V/logs/collect-$name.log | tail -n 4
grep -q "terminated $name" $V/logs/collect-$name.log && echo "COLLECT-DONE $name" || echo "COLLECT-CHECK: the machine may still be up; see $V/logs/collect-$name.log"
