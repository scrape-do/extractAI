"""The models contract: models/<page_type>/<model_id>/ + models/manifest.json, loaded, hot-swapped and shadowed.

manifest.json (schema 1; README.md "Models contract" is the reference):
  {"schema": 1, "updated": "...",
   "page_types": {
     "<page_type>": {"active": "<model_id>" | null, "shadow": "<model_id>" | null, "shadow_sample": 0.0-1.0,
                     "note": "...",
                     "models": {"<model_id>": {"sha256": "<model.safetensors>", "files": {"<relpath>": "<sha256>"},
                                               "trained": "YYYY-MM-DD", "eval": {...}, "base": "...", "source": "...",
                                               "kind": "fields" (default) | "listing"}}}}}
kind: "fields" is a Laya field specialist (one value per field of a detail page); "listing" is a listing model folder
(tools/package_listing.py), served by core/listing.py with its two engines. A listing model takes no shadow.

Start: every page type's active model (and shadow) is loaded, its sha256 checked before the weights are read, then a
smoke parse must pass before it serves. Reload (POST /v1/admin/reload): the manifest is read again; a page type whose
active model changed gets the new one loaded next to the old one (the old keeps serving), smoke-parsed, then swapped in
one assignment; on any failure the old one stays. Shadow: on `shadow_sample` of the requests the shadow model parses
the same page after the response is ready, and the field differences go to <AP_DATA_DIR>/shadow/<page_type>.jsonl.
"""
import concurrent.futures
import gc
import hashlib
import json
import os
import random
import re
import threading
import time
from urllib.parse import urlparse

from . import config, laya, settings

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# kinds whose values are numbers, codes or flags: logged in shadow diffs; text kinds (title, description, address,
# brand ...) are logged as "differs" only, because real-estate pages carry agents' names and phones
SHADOW_VALUE_KINDS = {"price", "currency", "bool", "rating", "count", "beds", "baths", "area", "code", "year", "mileage"}


class ManifestError(ValueError):
    pass


def read_manifest(path=None):
    """Parse and check models/manifest.json. -> dict. Raises ManifestError with every problem found."""
    path = path or config.MANIFEST
    try:
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
    except FileNotFoundError:
        raise ManifestError(f"no manifest at {path}") from None
    except json.JSONDecodeError as e:
        raise ManifestError(f"manifest is not JSON: {e}") from None
    errs = []
    if man.get("schema") != 1:
        errs.append("schema must be 1")
    pts = man.get("page_types")
    if not isinstance(pts, dict) or not pts:
        errs.append("page_types must be a non-empty object")
        pts = {}
    for pt, e in pts.items():
        if not ID_RE.match(pt):
            errs.append(f"{pt}: bad page type name")
            continue
        if not isinstance(e, dict):
            errs.append(f"{pt}: must be an object")
            continue
        ms = e.get("models") or {}
        if not isinstance(ms, dict):
            errs.append(f"{pt}.models must be an object")
            ms = {}
        for mid, m in ms.items():
            if not ID_RE.match(mid):
                errs.append(f"{pt}.models.{mid}: bad model id")
            if not isinstance(m, dict) or not SHA_RE.match(str(m.get("sha256", ""))):
                errs.append(f"{pt}.models.{mid}: sha256 (64 lowercase hex, of model.safetensors) is required")
            elif m.get("files") is not None and not all(SHA_RE.match(str(v)) for v in (m.get("files") or {}).values()):
                errs.append(f"{pt}.models.{mid}: files must map paths to sha256 values")
            if isinstance(m, dict) and m.get("kind") not in (None, "fields", "listing"):
                errs.append(f"{pt}.models.{mid}: kind must be fields or listing")
        for role in ("active", "shadow"):
            mid = e.get(role)
            if mid is not None and mid not in ms:
                errs.append(f"{pt}.{role} = {mid!r} is not in {pt}.models")
            elif role == "shadow" and mid is not None and isinstance(ms[mid], dict) and ms[mid].get("kind") == "listing":
                errs.append(f"{pt}.shadow: a listing model cannot be a shadow (compare two with tools/compare_listing.py)")
        rate = e.get("shadow_sample", 0.0)
        if not isinstance(rate, (int, float)) or not 0 <= rate <= 1:
            errs.append(f"{pt}.shadow_sample must be a number from 0 to 1")
    if errs:
        raise ManifestError("; ".join(errs))
    return man


def sha256_file(path, chunk=4 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


class Model:
    """One loaded model. kind "fields": `obj` has the engine's predictor interface (engine._Local).
    kind "listing": `obj` is a listing/lserve.py ListingModel (core/listing.py)."""

    def __init__(self, page_type, model_id, entry):
        self.page_type, self.model_id, self.entry = page_type, model_id, entry
        self.kind = entry.get("kind") or "fields"
        self.fields = None
        self.path = os.path.join(config.MODELS_DIR, page_type, model_id)
        self.sha256 = entry["sha256"]
        self.obj = None
        self.load_s = None
        self.loaded_at = None
        self.device = None
        self.smoke = None

    def load(self):
        if self.kind == "listing":
            from . import listing
            return listing.load_model(self)
        import laya as laya_pkg  # the pip package (core/laya.py is this service's wrapper)
        if not os.path.isdir(self.path):
            raise FileNotFoundError(f"model folder missing: {self.path}")
        expected = {"model.safetensors": self.sha256, **(self.entry.get("files") or {})}
        t0 = time.time()
        agent = laya_pkg.load(self.path, device=None if config.DEVICE == "auto" else config.DEVICE,
                              expected_sha256=expected)  # digests checked before any weight is parsed
        obj = laya.engine._Local.__new__(laya.engine._Local)
        obj.agent = agent
        self.obj = obj
        self.device = str(next(agent.model.parameters()).device)
        self.load_s = round(time.time() - t0, 1)
        self.loaded_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        fields_file = os.path.join(self.path, "fields.json")  # optional: the field list this model was trained for
        if os.path.exists(fields_file):
            with open(fields_file, encoding="utf-8") as f:
                self.fields = json.load(f)
        else:
            self.fields = None
        return self

    def info(self):
        e = self.entry
        d = {"model_id": self.model_id, "sha256": self.sha256, "trained": e.get("trained"), "eval": e.get("eval"),
             "base": e.get("base"), "path": self.path, "device": self.device, "load_s": self.load_s,
             "loaded_at": self.loaded_at, "smoke": self.smoke}
        if self.kind == "listing" and self.obj is not None:
            from . import listing
            d.update(listing.info(self))
        return d

    def same_as(self, model_id, entry):
        """Is this loaded model the one the manifest entry describes? (a listing model: every file, not only the weights)"""
        if self.model_id != model_id or self.sha256 != entry["sha256"]:
            return False
        return self.kind != "listing" or (self.entry.get("files") or {}) == (entry.get("files") or {})


def _smoke_case(model):
    """(url, html, expect) for a smoke parse: the model folder's smoke.json first, then smoke/<page_type>.json."""
    for d in (model.path, config.SMOKE_DIR):
        p = os.path.join(d, "smoke.json" if d == model.path else f"{model.page_type}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                case = json.load(f)
            with open(os.path.join(d, case["html_file"]), encoding="utf-8") as f:
                html = f.read()
            return case["url"], html, case.get("expect") or {}
    return None


def smoke(model):
    """Parse the smoke page with this model (LOCK held only for the parse). -> {"ok", "ms", "why"}.
    Passes when the parse runs and every expected field equals the output (eval.same); without a smoke page for the
    page type, when the parse runs and fills at least one field."""
    if model.kind == "listing":
        from . import listing
        return listing.smoke(model)
    case = _smoke_case(model)
    if case is None:
        return {"ok": None, "why": "no smoke page for this page type: load accepted without one"}
    url, html, expect = case
    from evalsame import same  # engine/ is on sys.path (core.laya)
    t0 = time.time()
    try:
        with laya.LOCK.priority():  # ahead of queued requests: a reload never waits for the whole queue
            out = laya.run_model(model, html, url, model.page_type, laya.hide_markup())
    except Exception as e:  # a model that cannot parse never serves
        return {"ok": False, "why": f"parse failed: {type(e).__name__}: {e}"[:300], "ms": int((time.time() - t0) * 1000)}
    data = out["data"]
    bad = [f for f, v in expect.items() if data.get(f) is None or not same(data.get(f), v)]
    filled = sum(1 for v in data.values() if v not in (None, "", [], {}))
    ok = not bad and filled > 0
    return {"ok": ok, "ms": int((time.time() - t0) * 1000), "filled": filled,
            "why": None if ok else (f"expected fields wrong or empty: {', '.join(bad)}" if bad else "no field filled")}


class Registry:
    def __init__(self):
        self.active = {}        # page_type -> Model (serving)
        self.shadow = {}        # page_type -> (Model, sample rate)
        self.manifest = None
        self.manifest_sha256 = None
        self.state = {}         # page_type -> {"state", "error", ...}
        self.reload_lock = threading.Lock()
        self.last_reload = None
        self.counts = {}        # page_type -> requests parsed since start
        self._shadow_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="shadow")
        self._shadow_pending = 0
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- lookups

    def page_types(self):
        return list(((self.manifest or {}).get("page_types") or {}).keys())

    def wanted(self, man):
        pts = list(man["page_types"])
        return [p for p in pts if p in config.PAGE_TYPES] if config.PAGE_TYPES else pts

    def get(self, page_type):
        m = self.active.get(page_type)
        if m is None:
            st = self.state.get(page_type, {}).get("state")
            if page_type not in self.page_types():
                raise laya.NotInstalled(f"unknown page_type {page_type!r}; known: {self.page_types()}")
            raise laya.NotInstalled(f"no model serves {page_type} in this process ({st or 'not loaded'})")
        return m

    # ---------------------------------------------------------------- loading

    def _load_checked(self, pt, mid, entry):
        m = Model(pt, mid, entry).load()
        # a model's own fields.json is used for its smoke parse only (run_model); the page type's list changes only
        # when the model is swapped in (_activate), so a failed reload leaves the old model with its old fields
        if config.SMOKE:
            m.smoke = smoke(m)
            if m.smoke["ok"] is False:
                raise RuntimeError(f"smoke parse failed: {m.smoke['why']}")
        return m

    def load_all(self):
        """Start-up load. Sets core.laya STATUS/READY when done (also when some page types failed)."""
        laya.STATUS["state"] = "loading"
        t0 = time.time()
        try:
            man = read_manifest()
            self.manifest, self.manifest_sha256 = man, sha256_file(config.MANIFEST)
            self._apply_threads()
            for pt in self.wanted(man):
                e = man["page_types"][pt]
                self.counts.setdefault(pt, 0)
                if not e.get("active"):
                    self.state[pt] = {"state": "no model", "note": e.get("note")}
                    continue
                self.state[pt] = {"state": "loading"}
                try:
                    self._activate(pt, self._load_checked(pt, e["active"], e["models"][e["active"]]))
                    self.state[pt] = self._ready(pt)
                except Exception as ex:
                    self.state[pt] = {"state": "error", "error": f"{type(ex).__name__}: {ex}"[:400]}
                    continue
                self._load_shadow(pt, e)
            laya.STATUS.update(state="ready", load_s=round(time.time() - t0, 1),
                               error="; ".join(f"{p}: {s['error']}" for p, s in self.state.items() if s.get("error")) or None)
        except Exception as ex:
            laya.STATUS.update(state="error", error=f"{type(ex).__name__}: {ex}"[:400])
        finally:
            laya.READY.set()

    def _load_shadow(self, pt, e):
        sid = e.get("shadow")
        if not sid or not e.get("shadow_sample"):
            self.shadow.pop(pt, None)
            return
        cur = self.shadow.get(pt)
        if cur and cur[0].model_id == sid and cur[0].sha256 == e["models"][sid]["sha256"]:
            self.shadow[pt] = (cur[0], float(e["shadow_sample"]))
            return
        try:
            self.shadow[pt] = (self._load_checked(pt, sid, e["models"][sid]), float(e["shadow_sample"]))
            self.state[pt]["shadow"] = "ready"
        except Exception as ex:
            self.shadow.pop(pt, None)
            self.state[pt]["shadow"] = f"error: {type(ex).__name__}: {ex}"[:300]

    def _apply_threads(self):
        if config.TORCH_THREADS:
            import torch
            torch.set_num_threads(config.TORCH_THREADS)

    def reload(self):
        """Re-read the manifest and swap what changed. Serving never stops: a page type keeps its old model until the
        new one is loaded and passes the smoke parse. -> report {"ok", "page_types": {pt: {...}}}"""
        if not self.reload_lock.acquire(blocking=False):
            return {"ok": False, "error": "a reload is already running"}
        try:
            t0 = time.time()
            try:
                man = read_manifest()
            except ManifestError as e:
                return {"ok": False, "error": str(e), "serving": {p: m.model_id for p, m in self.active.items()}}
            report, ok = {}, True
            for pt in self.wanted(man):
                e = man["page_types"][pt]
                self.counts.setdefault(pt, 0)
                cur = self.active.get(pt)
                want = e.get("active")
                if not want:
                    if cur is not None:
                        self._activate(pt, None)  # the manifest took the model away: the page type stops serving
                        report[pt] = {"action": "unloaded", "was": cur.model_id}
                    self.state[pt] = {"state": "no model", "note": e.get("note")}
                    self._load_shadow(pt, e)
                    continue
                entry = e["models"][want]
                if cur is not None and cur.same_as(want, entry):
                    cur.entry = entry  # eval numbers or notes may have changed
                    report[pt] = {"action": "unchanged", "model_id": want}
                    self._load_shadow(pt, e)
                    continue
                t1 = time.time()
                self._free()  # hand cached activation blocks back first: the new model needs room next to the old one
                try:
                    new = self._load_checked(pt, want, entry)
                    if new.kind == "listing":
                        from . import listing
                        lost = listing.lost_engine(cur, new)
                        if lost:
                            raise RuntimeError(lost)
                except Exception as ex:
                    ok = False
                    report[pt] = {"action": "kept", "model_id": cur.model_id if cur else None, "wanted": want,
                                  "error": f"{type(ex).__name__}: {ex}"[:400]}
                    continue
                self._activate(pt, new)  # the swap; requests that take the lock after it parse with the new model
                self.state[pt] = self._ready(pt)
                report[pt] = {"action": "swapped", "from": cur.model_id if cur else None, "to": want,
                              "load_s": new.load_s, "smoke": new.smoke, "secs": round(time.time() - t1, 1)}
                self._load_shadow(pt, e)
                del cur
                self._free()
            self.manifest, self.manifest_sha256 = man, sha256_file(config.MANIFEST)
            self.last_reload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": ok, "secs": round(time.time() - t0, 1),
                                "page_types": report}
            return {"ok": ok, "page_types": report, "secs": round(time.time() - t0, 1)}
        finally:
            self.reload_lock.release()

    def _ready(self, pt):
        """The state of a page type that serves: "ready", with why it runs below its setting when it does."""
        m = self.active.get(pt)
        if m is not None and m.kind == "listing":
            from . import listing
            why = listing.degraded(m)
            if why:
                return {"state": "ready", "degraded": why}
        return {"state": "ready"}

    def _activate(self, pt, model):
        """Swap the serving model and its field list together, under the model lock (ahead of queued requests).
        A listing model swaps under the listing lock: between two listing parses, never inside one."""
        ref = model if model is not None else self.active.get(pt)
        if ref is not None and ref.kind == "listing":
            from . import listing
            with listing.LOCK.priority():
                if model is None:
                    self.active.pop(pt, None)
                else:
                    self.active[pt] = model
            return
        with laya.LOCK.priority():
            if model is None:
                self.active.pop(pt, None)
            else:
                self.active[pt] = model
            laya.install_fields(pt, laya.fields_of(model, pt))

    def _free(self):
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    # ---------------------------------------------------------------- shadow

    def after_parse(self, page_type, html, url, hide, res):
        with self._lock:
            self.counts[page_type] = self.counts.get(page_type, 0) + 1
        sh = self.shadow.get(page_type)
        if not sh or random.random() >= sh[1]:
            return
        with self._lock:
            if self._shadow_pending >= 50:
                return  # the shadow queue is full: skip rather than build a backlog
            self._shadow_pending += 1
        self._shadow_pool.submit(self._shadow_run, sh[0], page_type, html, url, hide, res)

    def _shadow_run(self, model, page_type, html, url, hide, res):
        try:
            t0 = time.time()
            with laya.LOCK:
                out = laya.run_model(model, html, url, page_type, hide)
            ms = int((time.time() - t0) * 1000)
            kinds = {f["name"]: f["kind"] for f in laya.fields_for(page_type)}
            from evalsame import same
            diff = []
            for n in kinds:
                a, b = res["data"].get(n), out["data"].get(n)
                if (a in (None, "", [], {})) and (b in (None, "", [], {})):
                    continue
                eq = a is not None and b is not None and bool(same(a, b))
                if not eq:
                    d = {"field": n}
                    if kinds[n] in SHADOW_VALUE_KINDS:
                        d.update(active=a, shadow=b)
                    else:
                        d.update(active_empty=a in (None, "", [], {}), shadow_empty=b in (None, "", [], {}))
                    diff.append(d)
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "page_type": page_type, "host": urlparse(url).hostname,
                   "active": res.get("model"), "shadow": model.model_id, "fields": len(kinds), "differ": len(diff),
                   "diff": diff, "ms": ms}
            folder = os.path.join(settings.DATA, "shadow")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{page_type}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        except Exception:
            pass  # the shadow never affects serving
        finally:
            with self._lock:
                self._shadow_pending -= 1

    # ---------------------------------------------------------------- views

    def view(self):
        man = self.manifest or {}
        out = {}
        for pt, e in (man.get("page_types") or {}).items():
            m = self.active.get(pt)
            sh = self.shadow.get(pt)
            out[pt] = {**self.state.get(pt, {"state": "not loaded in this process"}),
                       "active": m.info() if m else None, "manifest_active": e.get("active"),
                       "shadow": {**sh[0].info(), "sample": sh[1]} if sh else None,
                       "requests": self.counts.get(pt, 0), "note": e.get("note")}
        return {"manifest": config.MANIFEST, "manifest_sha256": self.manifest_sha256, "device": config.DEVICE,
                "load": laya.STATUS, "last_reload": self.last_reload, "page_types": out}


REGISTRY = Registry()
