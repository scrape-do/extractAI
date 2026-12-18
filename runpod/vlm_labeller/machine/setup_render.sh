#!/usr/bin/env bash
# Rented machine only: Playwright + Chromium for render_pages.py, in a venv of its own (27 Nov 2026).
# Pinned from PyPI: playwright 1.64.1 (22 Oct 2026) and pillow 13.0.0 (16 Oct 2026), no advisory in OSV on 27 Nov.
# Chromium is the build that Playwright version downloads; its system libraries and fonts come from the image's own
# Ubuntu archive (playwright install --with-deps), plus Noto fonts so pages in Arabic, Korean, Thai, Hindi do not
# render as boxes. Versions are written to /workspace/vt/render_versions.txt.
set -euo pipefail
cd /workspace
command -v uv >/dev/null || pip install -q uv
export UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300 DEBIAN_FRONTEND=noninteractive
[ -d venv-render ] || uv venv -q venv-render --python 3.11
. venv-render/bin/activate
for i in 1 2 3; do uv pip install -q "playwright==1.64.1" "pillow==13.0.0" && break; echo "download failed (try $i)"; sleep 10; [ $i = 3 ] && exit 1; done
for i in 1 2 3; do python -m playwright install --with-deps chromium > /workspace/vt/playwright_install.log 2>&1 && break; echo "chromium install failed (try $i)"; sleep 10; [ $i = 3 ] && { tail -5 /workspace/vt/playwright_install.log; exit 1; }; done
apt-get install -y -q fonts-noto-core fonts-noto-cjk > /workspace/vt/fonts_install.log 2>&1 || echo "noto fonts not installed (rendering goes on with the fonts Playwright brought)"
{
  uv pip freeze
  python -m playwright --version
  ls ~/.cache/ms-playwright
  dpkg -l | grep -E "fonts-(noto|liberation|ipafont|wqy|tlwg|freefont|unifont)" | awk '{print $2, $3}'
  grep PRETTY_NAME /etc/os-release
} > /workspace/vt/render_versions.txt 2>&1
python - <<'PY'
import sys
sys.path.insert(0, "/workspace/vt")
from page_shot import Shooter
with Shooter(tile_h=1400, max_tiles=2, out_width=1024) as sh:
    shot = sh.shoot("<html><head></head><body><h1>Render test</h1><p>12,50 EUR</p></body></html>", "https://example.com/")
print("render test: tiles", len(shot["tiles"]), "bytes", len(shot["tiles"][0]) if shot["tiles"] else 0, "error", shot["error"])
assert shot["tiles"], "the test page did not render"
PY
echo RENDER-SETUP-OK
