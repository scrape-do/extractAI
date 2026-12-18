#!/usr/bin/env bash
# start.sh gpu|cpu [port]: the public demo, detached, under a restart loop; stop.sh stops it.
#   gpu  in-process: the 12 models on this pod's GPU (SCRAPE_AI_MODELS = the installed packs)
#   cpu  remote mode: Laya and the writer on their endpoints (PG_REMOTE=1); no GPU, no model here
# The loop restarts the server 5 s after it exits; a watchdog asks /healthz every 30 s and restarts the server after 3
# failures in a row. Output goes to $ROOT/logs/demo.log (the server scrubs its secrets; the log is rotated at 50 MB);
# the request log (time, host, page type, timings, outcome; no content, no IPs) is $ROOT/data/public/requests.log.
# Settings: $ROOT/demo.env (NAME=value lines, no secrets: PG_LLM_BASE_URL, PG_LLM_MODEL, PG_TRUST_PROXY, ...), then
# the environment. Secrets: $ROOT/secrets.env (mode 600, push_secrets.py).
set -uo pipefail
ROOT="${ROOT:-/workspace/extractai}"
APP="$ROOT/app"
VENV="${VENV:-$ROOT/venv}"
RUN="$ROOT/run"
LOGS="$ROOT/logs"
SELF="$APP/playground/deploy/runpod/start.sh"
mkdir -p "$RUN" "$LOGS" "$ROOT/data"

if [ "${1:-}" != "__loop" ]; then
  MODE="${1:?usage: start.sh gpu|cpu [port]}"
  PORT="${2:-8888}"
  case "$MODE" in gpu|cpu) ;; *) echo "usage: start.sh gpu|cpu [port]"; exit 2 ;; esac
  if [ -f "$RUN/loop.pid" ] && kill -0 "$(cat "$RUN/loop.pid")" 2>/dev/null; then
    echo "start.sh: already running (loop pid $(cat "$RUN/loop.pid")); stop.sh first"; exit 0
  fi
  [ -f "$ROOT/secrets.env" ] || { echo "start.sh: no $ROOT/secrets.env (push_secrets.py)"; exit 2; }
  rm -f "$RUN/stopping" "$RUN/loop.pid"
  nohup setsid bash "$SELF" __loop "$MODE" "$PORT" >/dev/null 2>&1 < /dev/null &
  for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$RUN/loop.pid" ] && break; sleep 0.5; done
  echo "started: loop pid $(cat "$RUN/loop.pid" 2>/dev/null), port $PORT, log $LOGS/demo.log"
  exit 0
fi

MODE="$2"
PORT="$3"
echo $$ > "$RUN/loop.pid"   # the loop leads its own process group (setsid): stop.sh stops the whole group
set -a
[ -f "$ROOT/demo.env" ] && . "$ROOT/demo.env"
set +a
export PG_PUBLIC=1 PG_DATA_DIR="$ROOT/data" PG_SECRETS_FILE="${PG_SECRETS_FILE:-$ROOT/secrets.env}" PYTHONHASHSEED=0
export PYTHONUTF8=1 PYTHONUNBUFFERED=1 AP_ENV_FILE=/dev/null
[ -d "$ROOT/ms-playwright" ] && export PLAYWRIGHT_BROWSERS_PATH="$ROOT/ms-playwright"  # setup.sh's Chromium, else the default
if [ "$MODE" = gpu ]; then
  export PG_DEVICE="${PG_DEVICE:-cuda}" PG_MAX_MODELS="${PG_MAX_MODELS:-12}" PG_MAX_RSS_MB="${PG_MAX_RSS_MB:-48000}"
  export SCRAPE_AI_MODELS="${SCRAPE_AI_MODELS:-$ROOT/models}"
else
  export PG_REMOTE=1 PG_DEVICE=cpu CUDA_VISIBLE_DEVICES=-1
fi
log() { echo "$(date -u +%FT%TZ) start.sh: $*" >> "$LOGS/demo.log"; }
while true; do
  if [ -f "$LOGS/demo.log" ] && [ "$(stat -c %s "$LOGS/demo.log")" -gt 52428800 ]; then mv -f "$LOGS/demo.log" "$LOGS/demo.log.1"; fi
  "$VENV/bin/python" "$APP/playground/server.py" --public --host 0.0.0.0 --port "$PORT" >> "$LOGS/demo.log" 2>&1 &
  SPID=$!
  echo "$SPID" > "$RUN/server.pid"
  log "server pid $SPID ($MODE, port $PORT)"
  (
    fails=0
    sleep 120
    while kill -0 "$SPID" 2>/dev/null; do
      if curl -fsS -m 10 -o /dev/null "http://127.0.0.1:$PORT/healthz"; then fails=0; else fails=$((fails + 1)); fi
      if [ "$fails" -ge 3 ]; then log "watchdog: /healthz failed 3 times, restarting pid $SPID"; kill "$SPID"; break; fi
      sleep 30
    done
  ) &
  WPID=$!
  wait "$SPID"
  code=$?
  kill "$WPID" 2>/dev/null
  log "server pid $SPID exited ($code)"
  [ -f "$RUN/stopping" ] && break
  sleep 5
done
rm -f "$RUN/server.pid"
