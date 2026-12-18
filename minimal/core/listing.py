"""Listing pages in the service: the glue between the models contract (core/models.py) and listing/lserve.py.

A listing model is a manifest entry with "kind": "listing" and a folder built by tools/package_listing.py. One of two
engines answers a page (listing/lserve.py):
  rules        the rule system alone: no model, CPU only
  rules+laya   the rules, then Laya-listing reads the page; the default whenever Laya-listing is loaded
SDOAI_LISTING_ENGINE chooses: rules+laya (default) loads Laya-listing, rules never loads it. When Laya-listing cannot
load (no memory, missing or changed weights, a failed smoke parse) the rules serve, and the response and /v1/models
say so.

Locks: one listing parse at a time per process (LOCK: the copied research code keeps the scorecard and the input format
in module globals). Inside it every model forward takes core.laya.LOCK, the lock all models of the process share, so a
listing page is never on the GPU at the same moment as a product page. Order: LOCK, then core.laya.LOCK; never the
other way round.
"""
import collections
import os
import sys
import threading
import time
from urllib.parse import urlparse

from . import config, laya

LDIR = os.path.join(config.HERE, "listing")
LOCK = laya.PriorityLock()
CHECKPOINT_FILES = ("model.safetensors", "rl_agent_config.json")  # with encoder/ and tokenizer/: the Laya-listing checkpoint
STATS_MAX = 5000  # (host, level) pairs kept for /v1/metrics; pages of further hosts count under "(other)"
_stats = collections.Counter()
_stats_lock = threading.Lock()


class BadRequest(ValueError):
    pass


class EngineUnavailable(RuntimeError):
    pass


def lserve():
    """listing/lserve.py (flat imports, as in the research folder it is copied from)."""
    if LDIR not in sys.path:
        sys.path.insert(0, LDIR)
    import lserve as m
    return m


def _is_checkpoint(rel):
    return rel in CHECKPOINT_FILES or rel.startswith(("encoder/", "tokenizer/"))


def verify(path, entry, want_laya):
    """sha256 of every file the manifest lists, before any of them is read. A rules file that is missing or changed
    refuses the model (raises). A checkpoint file that is missing or changed only keeps Laya-listing from loading:
    -> the reason, or None when all is well. The checkpoint is not hashed when Laya-listing is not wanted."""
    from .models import sha256_file
    files = {"model.safetensors": entry["sha256"], **(entry.get("files") or {})}
    problem = None
    for rel, want in sorted(files.items()):
        if os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"):
            raise RuntimeError(f"listing model refused: bad file path in the manifest: {rel!r}")
        ck = _is_checkpoint(rel)
        if ck and (not want_laya or problem):
            continue
        p = os.path.join(path, *rel.split("/"))
        if not os.path.exists(p):
            why = f"{rel} is missing"
        elif sha256_file(p) != want:
            why = f"{rel} does not match its sha256 in the manifest"
        else:
            continue
        if not ck:
            raise RuntimeError(f"listing model refused: {why}")
        problem = why
    return problem


def load_model(model):
    """core.models.Model.load for a listing model: digests first, then the rules files, then Laya-listing if wanted."""
    L = lserve()
    if not os.path.isdir(model.path):
        raise FileNotFoundError(f"model folder missing: {model.path}")
    want_laya = config.LISTING_ENGINE != "rules"
    t0 = time.time()
    problem = verify(model.path, model.entry, want_laya)
    lm = L.ListingModel(model.path)
    lm.load(device=config.DEVICE, want_laya=want_laya and problem is None, budget=config.LISTING_BUDGET)
    if problem:
        lm.laya_error = problem
    model.obj, model.fields = lm, None
    model.device = lm.device or "cpu"
    model.load_s = round(time.time() - t0, 1)
    model.loaded_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    return model


def smoke(model):
    """The model folder's made-up listing page through every loaded engine (ahead of queued requests).
    The rules engine wrong: the model does not serve. Only rules+laya wrong: Laya-listing is unloaded, the rules serve."""
    L = lserve()
    lm = model.obj
    t0 = time.time()
    try:
        with LOCK.priority():
            r = L.smoke_check(lm, fwd_lock=laya.LOCK.priority())
    except Exception as e:
        return {"ok": False, "why": f"smoke parse failed: {type(e).__name__}: {e}"[:300], "ms": int((time.time() - t0) * 1000)}
    r["ms"] = int((time.time() - t0) * 1000)
    eng = r.get("engines") or {}
    if r.get("ok") is False and (eng.get("rules") or {}).get("ok") and lm.laya is not None:
        lm.unload()
        lm.laya_error = "smoke parse failed: " + str((eng.get("rules+laya") or {}).get("why"))[:200]
        r.update(ok=True, why=None, laya_dropped=lm.laya_error)
    return r


def lost_engine(cur, new):
    """A reload never takes rules+laya away: -> why, when the serving model has it and the new one could not load it."""
    if cur is None or getattr(cur, "kind", None) != "listing" or config.LISTING_ENGINE == "rules":
        return None
    if cur.obj.laya is not None and new.obj.laya is None:
        return f"the new model's Laya-listing did not load ({new.obj.laya_error}); the serving model keeps rules+laya"
    return None


def hash_seed_fixed():
    """Is Python's string hashing fixed for this process (PYTHONHASHSEED=<number>)? The copied research code picks the
    "usual card" class names of a list in set order, which follows the hash seed: with a random seed (Python's default)
    the same page can read slightly differently after a restart. README, Listing pages, "Same answers"."""
    return os.environ.get("PYTHONHASHSEED", "").strip().isdigit()


def info(model):
    lm = model.obj
    return {"kind": "listing", "engines": lm.engines(), "default_engine": lm.engines()[-1],
            "engine_setting": config.LISTING_ENGINE, "hash_seed_fixed": hash_seed_fixed(),
            "laya_listing": {"loaded": lm.laya is not None, "device": lm.device,
                             "why_not": None if lm.laya is not None else lm.laya_error}}


def degraded(model):
    """Why the page type runs on the rules alone although rules+laya is the setting; None when it is as configured."""
    lm = model.obj
    if lm.laya is None and config.LISTING_ENGINE != "rules":
        return f"rules only: Laya-listing is not loaded ({lm.laya_error})"
    return None


def parse(html, url, page_type, entity=None, engine=None, confidence=True, include_lids=False):
    """One listing page. -> {"engine", "confidence": sure|likely|flagged|unrated, "data": {entity, lists, pagination},
    "detail": the confidence checks, "note": why the rules answered when Laya-listing should have, "list_source", "ms",
    "model", "model_sha256"}"""
    from . import models
    L = lserve()
    entity = entity or "generic"
    if entity not in L.ENTITIES:
        raise BadRequest(f"entity must be one of {list(L.ENTITIES)}")
    if engine is not None and engine not in L.ENGINES:
        raise BadRequest(f"engine must be one of {list(L.ENGINES)}")
    if not laya.READY.wait(timeout=600):
        raise RuntimeError("models are not loaded")
    reg = models.REGISTRY
    reg.get(page_type)  # fail fast (NotInstalled) before queueing
    with LOCK:
        m = reg.get(page_type)  # taken under the lock: a request queued across a swap is parsed by the new model
        if getattr(m, "kind", None) != "listing":
            raise RuntimeError(f"{page_type} is not served by a listing model")
        lm = m.obj
        eng = engine or lm.engines()[-1]
        if eng == "rules+laya" and lm.laya is None:
            raise EngineUnavailable(f"the rules+laya engine is not loaded here ({lm.laya_error}); "
                                    "ask for engine 'rules' or leave engine out")
        res = lm.parse(html, url, entity, engine=eng, confidence=bool(confidence), fwd_lock=laya.LOCK)
        note = degraded(m) if engine is None else None
    _count(url, res["confidence"])
    reg.after_parse(page_type, None, None, None, None)  # the request counter (listing models have no shadow)
    return {"engine": res["engine"], "confidence": res["confidence"], "data": L.contract(res, include_lids),
            "detail": res["gate"], "note": note, "list_source": {"ship": "rules"}.get(res["src"], res["src"]),
            "ms": res["ms"],
            "model": m.model_id, "model_sha256": m.sha256}


def _count(url, level):
    host = (urlparse(url).hostname or "-").lower()
    with _stats_lock:
        key = (host, level)
        if key not in _stats and len(_stats) >= STATS_MAX:
            key = ("(other)", level)
        _stats[key] += 1


def stats():
    """Pages per confidence level since start, and the hosts with the most flagged pages: the sites to hand to the
    per-site parser builder (README, listing pages)."""
    with _stats_lock:
        items = list(_stats.items())
    levels, hosts = collections.Counter(), {}
    for (h, lv), n in items:
        levels[lv] += n
        d = hosts.setdefault(h, {"pages": 0, "flagged": 0})
        d["pages"] += n
        if lv == "flagged":
            d["flagged"] += n
    top = sorted(((h, d) for h, d in hosts.items() if d["flagged"]), key=lambda x: (-x[1]["flagged"], x[0]))[:50]
    return {"pages_by_confidence": dict(levels), "flagged_hosts": [{"host": h, **d} for h, d in top]}
