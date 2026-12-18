"""Laya, in process: one specialist model per page type, from the models contract, one parse at a time (one lock).

Rewritten from autoparser/core/laya.py. Kept as they were: the engine settings (set before the engine is imported,
because it reads them at import time), the call into the engine, and the per-field confidence rules (field_conf and
the currency rule). Changed: the models come from models/manifest.json through core/models.py instead of fixed
folders, they can be swapped while serving (POST /v1/admin/reload), and a page type without a model is refused
(the engine would otherwise fall back to the October generalist and download it).
"""
import os
import re
import sys
import threading
import time

from . import config  # noqa: F401  (SDOAI_DEVICE=cpu hides the GPU before torch is imported)
from . import settings

# the same engine settings as autoparser/core/laya.py (24-25 Oct 2026): element candidates, 10 options per question,
# no span model, both readers (Laya reads the visible page, the page's own markup is read too; needs USE_MARKUP on)
os.environ.setdefault("CAND_MODE", "elements")
os.environ.setdefault("CAND_K", "10")  # 10 options were as accurate as 20 (24 Oct test)
os.environ.setdefault("SPANS", "0")
os.environ.setdefault("BOTH_READERS", "1")
os.environ.setdefault("PYTHONUTF8", "1")
os.environ["LAYA_MODEL_DIRS"] = ""  # the registry installs the models; nothing comes from fixed folders
if settings.AI_DIR not in sys.path:
    sys.path.insert(0, settings.AI_DIR)

import engine  # noqa: E402
from fields import FIELDS  # noqa: E402

BASE_FIELDS = {k: list(v) for k, v in FIELDS.items()}  # the engine's own field lists, before any model's fields.json

class PriorityLock:
    """One holder at a time; a priority acquirer (a reload's smoke parse) goes ahead of every queued normal one, so a
    reload waits for at most the parse in hand, never for the whole request queue."""

    def __init__(self):
        self._c = threading.Condition(threading.Lock())
        self._held = False
        self._prio_waiting = 0

    def acquire(self, priority=False):
        with self._c:
            if priority:
                self._prio_waiting += 1
                try:
                    while self._held:
                        self._c.wait()
                finally:
                    self._prio_waiting -= 1
            else:
                while self._held or self._prio_waiting:
                    self._c.wait()
            self._held = True

    def release(self):
        with self._c:
            self._held = False
            self._c.notify_all()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()

    def priority(self):
        lock = self

        class _P:
            def __enter__(self_):
                lock.acquire(priority=True)

            def __exit__(self_, *exc):
                lock.release()
        return _P()


LOCK = PriorityLock()  # one model forward at a time per process (one GPU; on CPU torch uses every core per parse)
READY = threading.Event()
STATUS = {"state": "not loaded", "error": None, "load_s": None}


class NotInstalled(RuntimeError):
    """The page type has no model loaded in this process (not in the manifest, no active model, or not loaded yet)."""


def _registry():
    from . import models
    return models.REGISTRY


def page_types():
    """Every page type the manifest names (with or without a model)."""
    return _registry().page_types()


def model_dirs():
    return {pt: m.path for pt, m in _registry().active.items()}


def load():
    """Load the manifest's active models (and shadows). Safe to call from a background thread."""
    _registry().load_all()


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


def fields_of(model, page_type):
    """The field list a model is parsed with: its own fields.json, else the engine's list for the page type."""
    f = getattr(model, "fields", None) if model is not None else None
    return f if f is not None else BASE_FIELDS.get(page_type)


def install_fields(page_type, fields):
    """Make `fields` the page type's list in the engine (call with LOCK held)."""
    if fields is None:
        FIELDS.pop(page_type, None)
    else:
        FIELDS[page_type] = fields


def run_model(model, html, url, page_type, hide_structured, only=None):
    """One engine parse with `model` answering every question about this page type. Call with LOCK held: the engine
    keeps its specialists and field lists in module globals, so the model and its fields are installed for the page
    type right before the parse; afterwards the serving model's fields are put back (a smoke or shadow parse of
    another model never leaves its fields behind)."""
    engine._SPECIALISTS[page_type] = model.path
    engine._by_type[page_type] = model.obj
    fl = fields_of(model, page_type)
    if only is not None and fl is not None:  # LAYA_RULES: only the fields the rules left open are asked
        fl = [f for f in fl if f["name"] in only or (f["kind"] == "currency" and "price" in only)]
    install_fields(page_type, fl)
    try:
        return engine.parse(html, url, memory={"site_type": page_type}, hide_structured=hide_structured)
    finally:
        install_fields(page_type, fields_of(_registry().active.get(page_type), page_type))


def shape(out, page_type, ms):
    """Engine output -> {"data", "confidence", "source", "locators", "ms"} (the autoparser's Laya result)."""
    data, source = out["data"], out["source"]
    conf = {}
    for f in FIELDS.get(page_type, []):
        n = f["name"]
        conf[n] = field_conf(source.get(n), data.get(n)) if data.get(n) is not None else None
    # currency is derived from the price text: it carries the price's confidence
    if data.get("currency") is not None and conf.get("currency") is None:
        conf["currency"] = conf.get("price") if data.get("price") is not None else 1.0
    return {"data": data, "confidence": conf, "source": source, "locators": out.get("locators", {}), "ms": ms}


def hide_markup(use_markup=None):
    return not (settings.get("USE_MARKUP") if use_markup is None else bool(use_markup))


def parse(html, url, page_type, use_markup=None, only=None):
    """-> {"data", "confidence": {field: float|None}, "source", "locators", "ms", "model", "model_sha256"}
    only: field names to ask (LAYA_RULES' partial read); None = every field of the page type."""
    if not READY.wait(timeout=600):
        raise RuntimeError("Laya is not loaded")
    reg = _registry()
    reg.get(page_type)  # fail fast (NotInstalled) before queueing
    hide = hide_markup(use_markup)
    with LOCK:
        m = reg.get(page_type)  # taken under the lock: a request queued across a swap parses with the new model
        if getattr(m, "kind", "fields") == "listing":  # a listing model has no field questions (core/listing.py)
            raise NotInstalled(f"{page_type} is answered by the listing engine (core/listing.py), not by a field parse")
        t0 = time.time()
        out = run_model(m, html, url, page_type, hide, only=only) if only is not None else run_model(m, html, url, page_type, hide)
        ms = int((time.time() - t0) * 1000)
        res = shape(out, page_type, ms)  # under the lock: the field list cannot change under it
    res["model"], res["model_sha256"] = m.model_id, m.sha256
    if only is None:
        reg.after_parse(page_type, html, url, hide, res)  # shadow model on a sample of requests (off the request path)
    return res


def fields_for(page_type):
    return FIELDS.get(page_type, FIELDS["other"])
