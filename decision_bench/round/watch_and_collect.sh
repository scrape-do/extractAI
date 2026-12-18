#!/usr/bin/env bash
# watch_and_collect.sh <round folder> <pod and arm name> <results folder> [max hours=4.9]: look at a full training
# every 5 minutes; when it has ended with ARM-OK, bring the model home with collect_model.sh (checksums first, then
# the machine is released). A failed arm is reported and the machine is left for a look. One line per look.
# Run it in the background right after `pod_bake.py up`: the model then comes home whether or not anyone is watching.
V=${1:?round folder}; name=${2:?pod/arm name}; res=${3:?results folder}; hours=${4:-4.9}
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../.." || exit 1
T=$( (cygpath -m "${TMPDIR:-/tmp}" 2>/dev/null) || echo "${TMPDIR:-/tmp}")/watch-$name
mkdir -p "$T"; export TEMP="$T" TMP="$T" MSYS_NO_PATHCONV=1
end=$(( $(date +%s) + $(awk "BEGIN{print int($hours*3600)}") ))
while [ $(date +%s) -lt $end ]; do
  out=$(node runpod/pod.mjs run $name "tail -n 2 /workspace/job-bake/logs/run.log | tr '\n' '|'; tail -c 300 /workspace/job-bake/logs/$name.log 2>/dev/null | tr '\r' '\n' | tail -n 1 | cut -c1-120" 2>/dev/null | tr '\n' '|')
  echo "$(date +%H:%M:%S) $out"
  case "$out" in
    *ARM-FAILED*) echo "WATCH-DONE ARM-FAILED: the machine is left running for a look (it deletes itself at its booked end)"; exit 2;;
    *ALL-ARMS-DONE*) echo "WATCH-DONE training ended; collecting"; bash "$HERE/collect_model.sh" $V $name $res; echo "WATCH-END collect exit $?"; exit 0;;
  esac
  sleep 285
done
echo "WATCH-END time is up without an end line"
