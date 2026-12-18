#!/bin/bash
# Move this pod's in-container self-destruct to a new total lifetime, without setting off the old one.
#   extend_selfdestruct.sh <total-hours> <pod-id>
# The launch timer is "(sleep N; runpodctl remove pod $ID) &": killing the sleep first would run the removal at once,
# so the subshell is killed first, then its orphaned sleep. Update plannedHours in runpod/ledger.json too (the watchdog).
set -e
HOURS="$1"; POD_ID="$2"
[ -n "$HOURS" ] && [ -n "$POD_ID" ] || { echo "usage: extend_selfdestruct.sh <total-hours> <pod-id>"; exit 1; }
SLEEP_PID=$(ps -eo pid,args | awk '$2=="sleep" && $3 ~ /^[0-9]+$/ && $3+0 >= 3600 {print $1}' | head -1)
[ -n "$SLEEP_PID" ] || { echo "no self-destruct sleep found"; exit 1; }
SUB_PID=$(ps -o ppid= -p "$SLEEP_PID" | tr -d ' ')
[ "$SUB_PID" != "1" ] || { echo "sleep has no subshell parent"; exit 1; }
ps -o args= -p "$SUB_PID" | grep -q "runpodctl remove pod" || { echo "parent $SUB_PID of sleep $SLEEP_PID is not the self-destruct subshell"; exit 1; }
kill -9 "$SUB_PID"
sleep 1
kill "$SLEEP_PID" 2>/dev/null || true
UP=$(ps -o etimes= -p 1 | tr -d ' ')
REM=$(( HOURS * 3600 - UP ))
[ "$REM" -gt 600 ] || { echo "remaining $REM s is too short"; exit 1; }
(setsid nohup bash -c "set -a; . /etc/rp_environment 2>/dev/null; set +a; sleep $REM; runpodctl remove pod $POD_ID" > /workspace/selfdestruct.log 2>&1 &)
sleep 1
echo "self-destruct moved: pod $POD_ID removes itself in $REM s (total $HOURS h)"
ps -eo pid,ppid,args | grep -E "sleep $REM|runpodctl" | grep -v grep
