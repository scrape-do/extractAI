"""Laya, in process: one GPU, so every parse goes through one lock.

Environment is set before the engine is imported (it reads CAND_MODE, SPANS, LAYA_MODEL_DIRS at import time).
Both page types use the stand-in checkpoint until the specialists arrive; when two types point at the same
directory the checkpoint is loaded once and shared (the engine would load it twice).
"""
import os
import re
import sys
import threading
import time

from . import settings
from .secrets_env import secret

# SCRAPE_AI_RUN (environment or .env): the folder the add-on packs extract into (ADDONS.md); <run folder> on the
# PC that built them
RUN = secret("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "run")   # unset: <repo>/data/run (git-ignored)
STAND_IN = os.path.join(RUN, "laya-ml-r5b")
PAGE_TYPES = ("ecommerce_product", "real_estate_listing")
# the per-type specialists (24-25 Oct 2026), one per vertical; a type whose specialist is not on disk falls back to the
# stand-in. Product = v5 (every field trained; 77.7% vs B's 74.6% on held-out shops). B stays at models\prod-elements.
SPECIALISTS = {"ecommerce_product": os.path.join(RUN, "models", "prod-v5"),
               "real_estate_listing": os.path.join(RUN, "models", "re-elements")}

os.environ.setdefault("LAYA_MODEL_DIRS", ",".join(
    f"{t}={SPECIALISTS[t] if os.path.isdir(SPECIALISTS[t]) else STAND_IN}" for t in PAGE_TYPES))
os.environ.setdefault("CAND_MODE", "elements")
os.environ.setdefault("CAND_K", "10")  # 10 options were as accurate as 20 (24 Oct test)
os.environ.setdefault("SPANS", "0")
# both readers (25 Oct): Laya reads the visible page and the page's own markup is read too; agreement = a sure value.
# Needs USE_MARKUP on (settings); with it off, Laya alone reads the page as before
os.environ.setdefault("BOTH_READERS", "1")
os.environ.setdefault("PYTHONUTF8", "1")
if settings.AI_DIR not in sys.path:
    sys.path.insert(0, settings.AI_DIR)

import engine  # noqa: E402
from fields import FIELDS  # noqa: E402

LOCK = threading.Lock()
READY = threading.Event()
STATUS = {"state": "not loaded", "error": None, "load_s": None}


def model_dirs():
    return dict(engine._SPECIALISTS)


def load():
    """Load every specialist once (shared instance per directory). Safe to call from a background thread."""
    if READY.is_set():
        return
    STATUS["state"] = "loading"
    t0 = time.time()
    try:
        with LOCK:
            by_dir = {}
            for t, d in engine._SPECIALISTS.items():
                if t not in engine._by_type:
                    if d not in by_dir:
                        by_dir[d] = engine._Local(d)
                    engine._by_type[t] = by_dir[d]
            engine.preload_specialists()
        STATUS.update(state="ready", load_s=round(time.time() - t0, 1))
        READY.set()
    except Exception as e:  # pragma: no cover - surfaced in /v1/state
        STATUS.update(state="error", error=f"{type(e).__name__}: {e}")
        raise


def field_conf(source, value):
    """Confidence of one Laya field from its `source` string ("laya:0.87", "page", "only-candidate", ...)."""
    if source is None:
        return None
    # laya-fill: a required field filled from Laya's best option when it leaned to "none"; its probability is the confidence.
    # Both-readers tags (25 Oct) carry a calibrated confidence: agree:0.97, structured:0.95/0.84, brand-line:0.85, *-shopname:0.60
    m = re.match(r"([a-z]+(?:-[a-z]+)*):(\d(?:\.\d+)?)$", str(source))
    if m:
        tag, p = m.group(1), float(m.group(2))
        if tag in ("laya", "laya-fill") and isinstance(value, bool):
            return round(abs(2 * p - 1), 3)  # yes/no answers: p is a probability, 0.5 = no idea
        return p
    if str(source) in ("page", "only-candidate", "structured", "memory"):
        return 1.0
    return None


def parse(html, url, page_type):
    """-> {"data", "confidence": {field: float|None}, "source", "locators", "ms"}"""
    if not READY.wait(timeout=600):
        raise RuntimeError("Laya is not loaded")
    with LOCK:
        t0 = time.time()
        out = engine.parse(html, url, memory={"site_type": page_type}, hide_structured=not settings.get("USE_MARKUP"))
        ms = int((time.time() - t0) * 1000)
    data, source = out["data"], out["source"]
    conf = {}
    for f in FIELDS.get(page_type, []):
        n = f["name"]
        conf[n] = field_conf(source.get(n), data.get(n)) if data.get(n) is not None else None
    # currency is derived from the price text: it carries the price's confidence
    if data.get("currency") is not None and conf.get("currency") is None:
        conf["currency"] = conf.get("price") if data.get("price") is not None else 1.0
    return {"data": data, "confidence": conf, "source": source, "locators": out.get("locators", {}), "ms": ms}


def fields_for(page_type):
    return FIELDS.get(page_type, FIELDS["other"])
