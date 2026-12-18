#!/usr/bin/env bash
# after.sh <running group> <its last arm> <next group | ->: when the last arm of a running group has reported (or
# failed), end that group's runner and start the next group on the same machine.
# The runner is ended by its process id, on purpose: when run_arms.sh was replaced while it ran, bash goes on reading
# the new file from its old position after the group and would run whatever line it lands on.
J=/workspace/job-bake
OLD=$(pgrep -f "run_arms.sh $1\$")
echo "$(date -u +%H:%M:%S) waiting for $2 (runner of $1: ${OLD:-none})"
while [ ! -s $J/out/$2/report.json ] && ! grep -q "ARM-FAILED $2" $J/logs/run*.log 2>/dev/null; do sleep 10; done
sleep 20
[ -n "$OLD" ] && kill $OLD 2>/dev/null
sleep 2
echo "$(date -u +%H:%M:%S) $2 has finished; runner of $1 ended"
[ "$3" = "-" ] || bash $J/run_arms.sh $3
