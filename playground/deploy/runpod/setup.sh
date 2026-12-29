#!/usr/bin/env bash
# setup.sh gpu|cpu: once on the demo host, as root, after push_files.py has put the serving files in $ROOT/app.
#   gpu  the Laya GPU pod (in-process mode): torch with CUDA 13; the 12 models load in the demo's own process
#   cpu  the CPU front (remote mode, PG_REMOTE=1): torch for CPU (minimal imports it); no model loads here
# Both: a Python 3.13 venv ($VENV; uv provides 3.13 when the host has none), minimal/requirements.txt and
# requirements-builder.txt with --require-hashes (pip checks every file's sha256), then Chromium for the parser
# writer's screenshots (Playwright downloads its own build). Re-running it is safe (already-installed packages stay).
#   VENV=<an existing 3.13 venv> setup.sh gpu     reuses that venv (a Laya runtime you already have, say)
set -euo pipefail
MODE="${1:?usage: setup.sh gpu|cpu}"
ROOT="${ROOT:-/workspace/extractai}"
APP="$ROOT/app"
VENV="${VENV:-$ROOT/venv}"
export PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300
export PLAYWRIGHT_BROWSERS_PATH="$ROOT/ms-playwright"
[ -f "$APP/minimal/requirements.txt" ] || { echo "setup.sh: no serving files in $APP (run push_files.py first)"; exit 2; }
if [ ! -x "$VENV/bin/python" ]; then
  if command -v python3.13 >/dev/null; then
    python3.13 -m venv "$VENV"
  else
    command -v uv >/dev/null || python3 -m pip install -q uv
    uv venv -q --seed --python 3.13 "$VENV"
  fi
fi
PY="$VENV/bin/python"
"$PY" -c 'import sys; assert sys.version_info[:2] == (3, 13), sys.version' || { echo "setup.sh: $VENV is not Python 3.13"; exit 2; }
"$PY" -m pip --version >/dev/null 2>&1 || "$PY" -m ensurepip -q
retry() { for i in 1 2 3 4; do "$@" && return 0; echo "setup.sh: try $i failed: $*"; sleep 15; done; return 1; }
if [ "$MODE" = gpu ]; then
  # minimal/README.md, Linux GPU: the CUDA runtime wheels come from the same index (sha256 from the index)
  retry "$PY" -m pip install -q --index-url https://download.pytorch.org/whl/cu130 "torch==2.14.1+cu130"
elif [ "$MODE" = cpu ]; then
  retry "$PY" -m pip install -q --no-deps --require-hashes --index-url https://download.pytorch.org/whl/cpu \
    -r "$APP/minimal/requirements-cpu.txt"
else
  echo "usage: setup.sh gpu|cpu"; exit 2
fi
retry "$PY" -m pip install -q --require-hashes -r "$APP/minimal/requirements.txt"
retry "$PY" -m pip install -q --require-hashes -r "$APP/minimal/requirements-builder.txt"
retry "$PY" -m playwright install --with-deps chromium
"$PY" - <<'EOF'
import importlib.metadata as m, torch, laya, fastapi, playwright  # noqa: F401
print("torch", torch.__version__, "cuda", torch.cuda.is_available(), "laya", m.version("laya"),
      "fastapi", fastapi.__version__, "playwright", m.version("playwright"))
EOF
mkdir -p "$ROOT/data" "$ROOT/logs" "$ROOT/run"
echo SETUP-OK
