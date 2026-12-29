"""Process settings of the Laya endpoint (tier 1), read once from the environment at start. The two tokens are read
from the environment first, then from the .env file (minimal/.env, or AP_ENV_FILE), as .env.example lists them.

Import this module before torch: SDOAI_DEVICE=cpu hides every GPU from torch (CUDA_VISIBLE_DEVICES=-1; "-1", not "",
because on Windows an empty value deletes the variable and the GPU stays visible). The autoparser's own thresholds
(tier 2) live in core/settings.py (env AP_<NAME>).

  SDOAI_DEVICE         auto | cpu | cuda | cuda:N     where the models run (auto: the GPU when torch sees one)
  SDOAI_MODELS_DIR     <this folder>/models            the models contract root (models/manifest.json)
  SDOAI_PAGE_TYPES     (every page type in the manifest)  comma list: load only these in this process
  SDOAI_HOST / _PORT   127.0.0.1 / 8080
  SDOAI_ADMIN_TOKEN    (empty = admin routes refused)  Bearer token for every internal route (README "Security")
  SDOAI_ADMIN_LOCAL    0                               1 = without a token, admin routes answer loopback clients only
  SDOAI_API_TOKEN      (empty = no auth)               Bearer token for /v1/parse and /v1/scrape
  SDOAI_MAX_BODY_MB    20                              larger request bodies get 413
  SDOAI_AUTOPARSER     1                               0 = tier 1 only (no /v1/scrape, no SQLite, no parser builds)
  SDOAI_TORCH_THREADS  0                               torch intra-op threads on CPU (0 = torch default = cores)
  SDOAI_SMOKE          1                               0 = skip the smoke parse when a model loads (not advised)
  SDOAI_LISTING_ENGINE rules+laya                      listing pages: rules+laya loads Laya-listing (the rules answer when
                                                       it cannot load); rules = never load it (no model, CPU only)
  SDOAI_LISTING_BUDGET 24000                           tokens per model batch of a listing page (less = less VRAM, slower)
"""
import os

from . import secrets_env

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the minimal/ root


def _env(name, default=""):
    v = os.environ.get(name)
    return default if v is None or v.strip() == "" else v.strip()


def _token(name):
    """A token: the environment first, then the .env file (without the file, a token written only there would be
    ignored and /v1/parse would run without auth)."""
    v = secrets_env.secret(name)
    return "" if v is None else v.strip()


DEVICE = _env("SDOAI_DEVICE", "auto").lower()
if DEVICE not in ("auto", "cpu", "cuda", "mps") and not DEVICE.startswith("cuda:"):
    raise SystemExit(f"SDOAI_DEVICE must be auto, cpu, cuda or cuda:N (got {DEVICE!r})")
if DEVICE == "cpu":
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"

MODELS_DIR = os.path.abspath(_env("SDOAI_MODELS_DIR", os.path.join(HERE, "models")))
MANIFEST = os.path.join(MODELS_DIR, "manifest.json")
PAGE_TYPES = [x.strip() for x in _env("SDOAI_PAGE_TYPES").split(",") if x.strip()]  # [] = all
HOST = _env("SDOAI_HOST", "127.0.0.1")
PORT = int(_env("SDOAI_PORT", "8080"))
ADMIN_TOKEN = _token("SDOAI_ADMIN_TOKEN")
ADMIN_LOCAL = _env("SDOAI_ADMIN_LOCAL", "0") == "1"
API_TOKEN = _token("SDOAI_API_TOKEN")
MAX_BODY = int(float(_env("SDOAI_MAX_BODY_MB", "20")) * 1024 * 1024)
AUTOPARSER = _env("SDOAI_AUTOPARSER", "1") != "0"
TORCH_THREADS = int(_env("SDOAI_TORCH_THREADS", "0"))
SMOKE = _env("SDOAI_SMOKE", "1") != "0"
SMOKE_DIR = os.path.join(HERE, "smoke")
LISTING_ENGINE = _env("SDOAI_LISTING_ENGINE", "rules+laya").lower()
if LISTING_ENGINE not in ("rules", "rules+laya"):
    raise SystemExit(f"SDOAI_LISTING_ENGINE must be rules or rules+laya (got {LISTING_ENGINE!r})")
LISTING_BUDGET = int(_env("SDOAI_LISTING_BUDGET", "24000"))
