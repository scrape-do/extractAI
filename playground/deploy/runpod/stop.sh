#!/usr/bin/env bash
# stop.sh: stops the demo started by start.sh: the loop's process group (the loop, its watchdog and the server), by
# the loop's recorded PID only.
set -uo pipefail
ROOT="${ROOT:-/workspace/extractai}"
RUN="$ROOT/run"
touch "$RUN/stopping"
if [ -f "$RUN/loop.pid" ]; then
  pid="$(cat "$RUN/loop.pid")"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill -- "-$pid" 2>/dev/null || kill "$pid"
    echo "stopped the demo (process group $pid)"
  fi
fi
if [ -f "$RUN/server.pid" ]; then
  spid="$(cat "$RUN/server.pid")"
  kill -0 "$spid" 2>/dev/null && kill "$spid" && echo "stopped server pid $spid"
fi
sleep 2
rm -f "$RUN/stopping" "$RUN/loop.pid" "$RUN/server.pid"
