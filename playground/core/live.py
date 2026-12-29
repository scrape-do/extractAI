"""Live mode: the real router and page-type models over minimal/, without editing ai/, listing/ or minimal/engine.

- minimal's core package is imported as `mcore` (the playground's own package is `core`); its data (SQLite, events,
  writer ledger) goes to playground/data/minimal/, never to minimal/data/.
- The models and their serving lines come from models/serving.json (read through scripts/serve.py, the repo's own
  reader); the weights from the folder the packs were installed into: SCRAPE_AI_MODELS (the environment, else the
  repo's .env; PG_MODELS_ROOT overrides it for the playground alone). There is no built-in folder.
- Models load lazily on first use, at most PG_MAX_MODELS (3) at once, least recently used out first; a load is refused
  while a guarded drive (PG_DISK_GUARD, e.g. "D:=6") has less free space, or when the process would pass
  PG_MAX_RSS_MB (3800). Each model's model.safetensors is checked against its folder's SHA256SUMS when it loads.
- Each model's serving line is applied around its own parse (core/switches.py: the engine globals its line changes,
  measured once in a child process, plus its environment for the switches read at call time); parses run one at a
  time under PARSE_LOCK.
- A model that is not installed, or that has no live path in the playground (list pages: minimal's listing engine;
  reviews), answers in mock mode only, and /pg/models and /pg/health say why.
- The options per field and their scores: engine.pick_many / engine.ask wrapped at runtime (the engine's own trace of
  the question it asked and the probabilities it got); the router's scores: engine.load_page_router().predict().
- /pg/run: each request goes through minimal's tier-2 path (service.scrape: key, route, Laya, stack, writer, checks, K)
  with the page fetched here (plain HTTP from this machine, never our Scrape.do token); minimal's events are forwarded
  to /pg/events under the playground's names.
"""
import gzip
import hashlib
import importlib.util
import os
import shutil
import sys
import threading
import time
import urllib.parse

from . import state

ROOT = os.path.dirname(state.HERE)  # scrape-ai/
MIN = os.path.join(ROOT, "minimal")
MAX_MODELS = int(os.environ.get("PG_MAX_MODELS", "3"))
MAX_RSS_MB = int(os.environ.get("PG_MAX_RSS_MB", "3800"))
EST_MODEL_MB = int(os.environ.get("PG_EST_MODEL_MB", "700"))  # RAM a model adds when its weights go to the GPU
REPLAY_CACHE = os.environ.get("PG_REPLAY_DIR") or os.path.join(ROOT, "autoparser", "data", "cache")  # stored pages
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 "
      "LayaPlayground/0.1")


def _load_serve():
    """scripts/serve.py, the repo's reader of models/serving.json, loaded from its file (scripts/ stays off sys.path)."""
    spec = importlib.util.spec_from_file_location("pg_serve", os.path.join(ROOT, "scripts", "serve.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SERVE = _load_serve()
SERVING = SERVE.config()
SID = {}  # playground model id (the page type; "router") -> its id in models/serving.json
for _sid, _m in SERVING["models"].items():
    SID["router" if _m["kind"] == "router" else _m.get("page_type")] = _sid
NOT_LIVE = {  # model id -> why it has no live path in the playground, whatever is installed
    "reviews": "the reviews reader (listing/reviews.py) is not called by minimal's service yet: mock mode only",
}
for _m in SERVING["models"].values():  # list models are read by minimal's listing engine, not by a field parse
    if _m.get("kind") == "list" and _m.get("page_type"):
        NOT_LIVE[_m["page_type"]] = ("list pages are read by minimal's listing engine (core/listing.py), which the "
                                     "playground does not call yet: mock mode only")


def _disk_guard():
    raw = os.environ.get("PG_DISK_GUARD", "")
    out = []
    for part in [x for x in raw.split(",") if x.strip()]:
        drive, _, gb = part.partition("=")
        out.append((drive.strip(), float(gb or 6)))
    return out


DISK_GUARD = _disk_guard()
# Remote mode (public mode only, core/public.py): the module that reads pages on a remote Laya endpoint
# (core/remote_laya.py: parse, router, listing). None = the models load in this process, as always.
REMOTE = None


def models_root():
    """The folder the model packs were installed into, or None: PG_MODELS_ROOT (the playground alone), else
    SCRAPE_AI_MODELS (the environment, else the repo's .env), as docs/dev/engine.md sets it up."""
    v = os.environ.get("PG_MODELS_ROOT") or SERVE.setting("SCRAPE_AI_MODELS")
    return os.path.abspath(os.path.expanduser(v)) if v else None


def entry(mid):
    return SERVING["models"].get(SID.get(mid))


def ptype(mid):
    """The engine page type of a playground model id (None for the router)."""
    e = entry(mid)
    return e.get("page_type") if e and e["kind"] != "router" else None


def folder(mid):
    root, e = models_root(), entry(mid)
    return os.path.join(root, *e["folder"].split("/")) if root and e else None


def why_not_live(mid):
    """None when model `mid` can load; else one sentence for the UI (no folder paths)."""
    if mid in NOT_LIVE:
        return NOT_LIVE[mid]
    e = entry(mid)
    if e is None:
        return "not in models/serving.json"
    if not e.get("pack"):
        return "no pack yet: the model is still being improved (models/serving.json), so mock mode only"
    if REMOTE is not None:  # remote mode (public mode only): the models answer on the Laya endpoint, none load here
        return None
    root = models_root()
    if not root:
        return "no models folder: set SCRAPE_AI_MODELS (docs/dev/engine.md) and restart the server"
    if not os.path.isdir(root):
        return "the models folder named by SCRAPE_AI_MODELS does not exist: install the packs (docs/dev/model-packs.md)"
    if not os.path.exists(os.path.join(folder(mid), "SHA256SUMS")):
        return f"not installed: python scripts/addons.py install, with the pack {e['pack']}"
    return None


def boot_switch_env():
    """The environment every model shares, set before the engine is imported: the common line of the field models
    and the router's line (its weights folder and its state)."""
    env = {k: str(v) for k, v in (SERVING.get("common_env") or {}).items()}
    r = entry("router")
    if r:
        env.update({k: str(v) for k, v in (r.get("env") or {}).items()})
        if folder("router"):
            env["ROUTER_MODEL"] = folder("router")
    return env


def model_env(mid):
    """The model's serving line on top of the boot environment (scripts/serve.py's own reading of serving.json)."""
    e = entry(mid)
    env = dict(boot_switch_env())
    if e["kind"] == "fields":
        env.update({k: str(v) for k, v in (e.get("env") or {}).items()})
    elif e["kind"] != "router":
        env.update({k: str(v) for k, v in (e.get("env") or {}).items()})
    return env


SWITCH_LOCK = threading.Lock()
SWITCHES = {}  # model id -> {"globals": {"module.NAME": value}, "env": {...}, "skipped": [...]}


def switches(mid):
    """The engine globals and environment of model mid's serving line (measured once per serving.json and engine
    version, cached in playground/data/switches/)."""
    from . import switches as sw
    import json
    with SWITCH_LOCK:
        if mid in SWITCHES:
            return SWITCHES[mid]
        sig = sw.signature(os.path.join(ROOT, "models", "serving.json"))
        d = os.path.join(state.DATA, "switches")
        os.makedirs(d, exist_ok=True)
        cache = os.path.join(d, f"{mid}-{sig}.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as f:
                raw = json.load(f)
        else:
            base_p = os.path.join(d, f"_base-{sig}.json")
            if os.path.exists(base_p):
                with open(base_p, encoding="utf-8") as f:
                    base = json.load(f)
            else:
                base = sw.snapshot(boot_switch_env())
                with open(base_p, "w", encoding="utf-8") as f:
                    json.dump(base, f)
            raw = {"base": base, "model": sw.snapshot(model_env(mid))}
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(raw, f)
        vals, skipped = sw.diff(raw["base"], raw["model"])
        e = entry(mid) or {}
        env = {k: str(v) for k, v in (e.get("env") or {}).items()} if e.get("kind") != "router" else {}
        SWITCHES[mid] = {"globals": vals, "env": env, "skipped": skipped}
        return SWITCHES[mid]


class Refused(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


# ---------------------------------------------------------------- minimal, imported as mcore

_boot_lock = threading.Lock()
M = None  # the mcore namespace once booted


def boot():
    """Import minimal's core as `mcore` with the playground's environment (once)."""
    global M
    with _boot_lock:
        if M is not None:
            return M
        data = os.path.join(state.DATA, "minimal")
        os.makedirs(data, exist_ok=True)
        env = {
            "AP_DATA_DIR": data, "SDOAI_MODELS_DIR": os.path.join(state.DATA, "models"), "SDOAI_SMOKE": "0",
            "SDOAI_DEVICE": os.environ.get("PG_DEVICE", "auto"), "AP_STORE_HTML": "0", "AP_EVENTS_LOG": "1",
            "PYTHONUTF8": "1",
        }
        for k, v in env.items():
            os.environ.setdefault(k, v)
        os.environ.update(boot_switch_env())  # models/serving.json is the authority for the serving switches
        spec = importlib.util.spec_from_file_location("mcore", os.path.join(MIN, "core", "__init__.py"),
                                                      submodule_search_locations=[os.path.join(MIN, "core")])
        pkg = importlib.util.module_from_spec(spec)
        sys.modules["mcore"] = pkg
        spec.loader.exec_module(pkg)
        import importlib as il
        mods = {n: il.import_module(f"mcore.{n}") for n in
                ("config", "settings", "laya", "models", "events", "service", "fetcher", "writer", "routing",
                 "pagetype")}
        _patch(mods)
        mods["laya"].READY.set()
        mods["laya"].STATUS.update(state="ready", error=None)
        reg = mods["models"].REGISTRY
        reg.manifest = {"schema": 1, "page_types": {ptype(m): {"active": m, "models": {}} for m in SID if ptype(m)}}
        from . import switches as sw
        for name in sw.MODULES:  # imported now, so a model's switch globals land on the modules the engine uses
            if os.path.exists(os.path.join(MIN, "engine", name + ".py")):
                il.import_module(name)
        from types import SimpleNamespace
        M = SimpleNamespace(**mods)
        _wrap_laya_parse(M)
        M.pagetype.install(_router_hook)  # minimal asks the router only when URL words and structure cannot decide
        return M


def _patch(m):
    """No Scrape.do token and no writer key from our .env: pages come from this machine, the writer from the user's
    provider. The engine's option questions are recorded for /pg/parse and the model.options events."""
    fetcher = m["fetcher"]
    fetcher._pg_scrapedo_get = fetcher.scrapedo_get  # the original call, kept for public mode (core/public.py)

    def direct_get(url, extra=None):
        import httpx
        try:
            with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": UA}) as c:
                r = c.get(url)
            return r.status_code, r.text, 0
        except httpx.HTTPError as e:
            raise fetcher.FetchError(f"fetch failed: {type(e).__name__}") from None
    fetcher.scrapedo_get = direct_get
    fetcher.secret = lambda name: None
    m["writer"].secret = lambda name: None
    import engine as eng  # minimal/engine, on sys.path through mcore.laya
    _wrap_engine(eng)
    _bridge_events(m["events"])


# ---------------------------------------------------------------- options capture (engine wrapped at runtime)

CAP = threading.local()


def _wrap_engine(eng):
    if getattr(eng, "_pg_wrapped", False):
        return
    orig_pick, orig_ask = eng.pick_many, eng.ask

    def ask(st, questions, model=None, max_len=None):
        ans = orig_ask(st, questions, model=model, max_len=max_len)
        rec = getattr(CAP, "rec", None)
        if rec is not None:
            for name, q in (questions or {}).items():
                a = ans.get(name) or {}
                rec.setdefault("answers", {})[name] = {"probabilities": a.get("probabilities") or {},
                                                       "choice": a.get("choice"), "confidence": a.get("confidence"),
                                                       "type": (q or {}).get("type")}
        return ans

    def pick_many(page, url, asks):
        rec = getattr(CAP, "rec", None)
        if rec is not None:
            rec.setdefault("cands", {}).update({n: [c.get("value") for c in cands] for n, (_f, cands) in asks.items()})
        return orig_pick(page, url, asks)

    eng.ask, eng.pick_many = ask, pick_many
    eng._pg_wrapped = True


def _options(rec, name, value, conf):
    """[{value, score}] best first for one field, from the recorded question; else the pick alone."""
    ans = (rec.get("answers") or {}).get(name)
    cands = (rec.get("cands") or {}).get(name)
    out = []
    if ans and ans.get("probabilities"):
        probs = ans["probabilities"]
        if cands is not None:
            for k, p in probs.items():
                if k.startswith("c") and k[1:].isdigit() and int(k[1:]) < len(cands):
                    out.append({"value": _short(cands[int(k[1:])]), "score": round(float(p), 4)})
                elif k == "none":
                    out.append({"value": None, "score": round(float(p), 4)})
        else:  # a yes/no/unknown question
            for k, p in probs.items():
                v = {"yes": True, "no": False}.get(str(k).lower(), None)
                out.append({"value": v, "score": round(float(p), 4), "answer": k})
        out.sort(key=lambda o: -o["score"])
    if not out and value is not None:
        out = [{"value": _short(value), "score": conf if conf is not None else None}]
    return out[:10]


def _short(v):
    if isinstance(v, dict) and "value" in v:  # a price candidate: {"value", "currency", "text"...}
        v = v.get("text") or " ".join(str(x) for x in (v.get("value"), v.get("currency")) if x is not None)
    if isinstance(v, str) and len(v) > 400:
        return v[:397] + "..."
    return v


def _source(tag, value):
    if value is None:
        return None
    t = str(tag or "")
    if t.startswith(("laya", "agree")):
        return "laya"
    if t.startswith(("structured", "page", "memory", "brand-line")) or t in ("only-candidate",):
        return "markup" if t.startswith("structured") else "laya"
    return "laya"


# ---------------------------------------------------------------- the models (lazy, LRU, guarded)

_load_lock = threading.Lock()
LOADED = {}      # model id -> {"model": mcore Model (or the router's agent), "used": ts, "load_s"}
STATES = {}      # model id -> "loading" | "error: ..."


def _sha_expected(folder):
    p = os.path.join(folder, "SHA256SUMS")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        for line in f:
            parts = line.strip().split()
            name = parts[-1].lstrip("*").replace("\\", "/") if len(parts) >= 2 else ""
            while name.startswith("./"):
                name = name[2:]
            if name == "model.safetensors":
                return parts[0].lower()
    return None


def _rss_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e6
    except Exception:
        return 0.0


def guard_reason():
    """Why no model may load right now (None = it may)."""
    for drive, gb in DISK_GUARD:
        try:
            free = shutil.disk_usage(drive + ("/" if drive.endswith(":") else "")).free / 1e9
        except OSError:
            continue
        if free < gb:
            return f"{drive} has {free:.1f} GB free; models load only with {gb:g} GB or more (PG_DISK_GUARD)"
    return None


def ensure(mid):
    """Load model `mid` (LRU out first). -> the loaded entry. Raises Refused."""
    m = boot()
    with _load_lock:
        e = LOADED.get(mid)
        if e:
            e["used"] = time.time()
            return e
        why = why_not_live(mid)
        if why:
            raise Refused(501 if (mid in NOT_LIVE or not (entry(mid) or {}).get("pack")) else 503, f"{mid}: {why}")
        if REMOTE is not None:  # remote mode: nothing loads here
            return {"model": None, "used": time.time(), "load_s": 0.0, "skipped": [], "remote": True}
        why = guard_reason()
        if why:
            raise Refused(503, why)
        fold = folder(mid)
        sw = switches(mid)  # measured before the weights load: a failure here leaves nothing half-loaded
        while LOADED and (len(LOADED) >= MAX_MODELS or _rss_mb() + EST_MODEL_MB > MAX_RSS_MB):
            _unload(min(LOADED, key=lambda k: LOADED[k]["used"]))
        STATES[mid] = "loading"
        state.BUS.emit("model.loading", {"model": mid})
        t0 = time.time()
        try:
            if mid == "router":
                import engine as eng
                eng.ROUTER_MODEL = fold
                obj = eng.load_page_router()
            elif (entry(mid) or {}).get("kind") == "list":
                # list pages (public mode only: private mode keeps them in NOT_LIVE, so this branch is not reached):
                # minimal's listing engine on the installed pack, every file's sha256 checked first (core/listing.py)
                import importlib as il
                il.import_module("mcore.listing")
                sums = SERVE._sums(fold)
                if "model.safetensors" not in sums:
                    raise Refused(503, f"{mid}: no model.safetensors line in its SHA256SUMS: install its pack again")
                files = {n: h for n, h in sums.items() if n != "model.safetensors" and not n.endswith(".md")}
                mdl = m.models.Model(ptype(mid), (entry(mid) or {}).get("arm") or os.path.basename(fold),
                                     {"kind": "listing", "sha256": sums["model.safetensors"], "files": files})
                mdl.path = fold
                obj = mdl.load()
                m.models.REGISTRY._activate(ptype(mid), obj)
                m.models.REGISTRY.state[ptype(mid)] = m.models.REGISTRY._ready(ptype(mid))
            else:
                pt = ptype(mid)
                sha = _sha_expected(fold)
                if not sha:
                    raise Refused(503, f"{mid}: no model.safetensors line in its SHA256SUMS: install its pack again")
                want = (entry(mid) or {}).get("model_sha256")
                if want and want != sha:
                    raise Refused(503, f"{mid}: the installed weights are not the ones models/serving.json names: "
                                       "install its pack again")
                mdl = m.models.Model(pt, (entry(mid) or {}).get("arm") or os.path.basename(fold), {"sha256": sha})
                mdl.path = fold
                obj = mdl.load()
                m.models.REGISTRY._activate(pt, obj)
                m.models.REGISTRY.state[pt] = {"state": "ready"}
        except Refused:
            STATES.pop(mid, None)
            raise
        except Exception as ex:
            STATES[mid] = f"error: {type(ex).__name__}: {ex}"[:300]
            raise Refused(500, f"{mid} failed to load: {type(ex).__name__}: {ex}"[:300]) from None
        LOADED[mid] = {"model": obj, "used": time.time(), "load_s": round(time.time() - t0, 1),
                       "skipped": sw["skipped"]}
        STATES.pop(mid, None)
        state.BUS.emit("model.loaded", {"model": mid, "load_s": LOADED[mid]["load_s"], "rss_mb": int(_rss_mb())})
        return LOADED[mid]


def _unload(mid):
    m = boot()
    LOADED.pop(mid, None)
    if mid == "router":
        import engine as eng
        eng._page_router = None
    else:
        pt = ptype(mid)
        m.models.REGISTRY._activate(pt, None)
        m.models.REGISTRY.state.pop(pt, None)
    m.models.REGISTRY._free()
    state.BUS.emit("model.unloaded", {"model": mid, "why": "at most %d models at once" % MAX_MODELS})


def loaded():
    return list(LOADED)


def model_info(mid):
    e = entry(mid) or {}
    info = {"weights": e.get("folder"), "pack": e.get("pack"), "serving": SID.get(mid)}
    why = why_not_live(mid)
    if why:
        return {**info, "state": "not live", "note": why, "installed": False}
    if REMOTE is not None:
        return {**info, "state": "ready", "installed": True, "note": "answers on the remote Laya endpoint"}
    st = "ready" if mid in LOADED else STATES.get(mid, "not loaded")
    out = {**info, "state": st, "installed": True}
    if mid in LOADED and LOADED[mid].get("skipped"):
        out["note"] = "switches not applied in this process: " + ", ".join(LOADED[mid]["skipped"][:4])
    return out


def live_status():
    """What live mode needs and whether it is here, without folder paths (shown in /pg/health, mock mode too)."""
    root = models_root()
    ids = [m for m in SID if m]
    why = {m: why_not_live(m) for m in ids}
    problems = []
    if REMOTE is not None:
        root = "remote"
    elif not root:
        problems.append("no models folder: set SCRAPE_AI_MODELS (docs/dev/engine.md) and restart the server")
    elif not os.path.isdir(root):
        problems.append("the models folder named by SCRAPE_AI_MODELS does not exist: install the packs (docs/dev/model-packs.md)")
    return {"models_folder": "set" if root else "not set", "ready": [m for m in ids if not why[m]],
            "not_live": {m: why[m] for m in ids if why[m]}, "problems": problems,
            "how": "Install the model packs (docs/dev/model-packs.md), set SCRAPE_AI_MODELS to their folder, then start "
                   "playground/server.py without --mock."}


def health():
    dev = os.environ.get("PG_DEVICE", "auto")
    try:
        if REMOTE is not None:
            raise RuntimeError("remote")  # remote mode: the GPU is the endpoint's
        import torch
        dev = f"cuda ({torch.cuda.get_device_name(0)})" if torch.cuda.is_available() and dev != "cpu" else "cpu"
    except Exception:
        if REMOTE is not None:
            dev = "remote GPU endpoint"
    ls = live_status()
    note = guard_reason() or (ls["problems"][0] if ls["problems"] else None)
    if not note and ls["not_live"]:
        note = "mock mode only for " + ", ".join(sorted(ls["not_live"])) + " (see Settings, Pipeline)"
    return {"ready": True, "models_loaded": loaded(), "loading": [k for k, v in STATES.items() if v == "loading"],
            "device": dev, "memory_mb": int(_rss_mb()), "max_loaded": MAX_MODELS, "note": note, "live": ls}


# ---------------------------------------------------------------- serving switches around one parse

PARSE_LOCK = threading.RLock()  # one parse at a time: the switches are process-wide


def _switch(mid):
    """Context manager: model mid's serving line (engine globals and environment) for one parse."""
    import contextlib

    @contextlib.contextmanager
    def cm():
        with PARSE_LOCK:
            sw = switches(mid) if mid in SID and mid != "router" and not why_not_live(mid) else {"globals": {}, "env": {}}
            saved, saved_env = [], {}
            for dotted, val in sw["globals"].items():
                mod_name, _, attr = dotted.partition(".")
                mod = sys.modules.get(mod_name)
                if mod is None:
                    continue
                saved.append((mod, attr, getattr(mod, attr, None)))
                setattr(mod, attr, val)
            for k, v in sw["env"].items():
                saved_env[k] = os.environ.get(k)
                os.environ[k] = v
            try:
                yield
            finally:
                for mod, attr, old in reversed(saved):
                    setattr(mod, attr, old)
                for k, old in saved_env.items():
                    if old is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = old
    return cm()


def _laya_parse(mid, html, url, use_markup):
    """minimal's laya.parse with this model's switches and the options recorded. -> (res, rec)"""
    m = boot()
    ensure(mid)
    pt = ptype(mid)
    CAP.rec = {}
    try:
        with _switch(mid):
            res = m.laya.parse(html, url, pt, use_markup=use_markup)
        return res, CAP.rec
    finally:
        CAP.rec = None


def router_scores(html, url):
    boot()
    t0 = time.time()
    if REMOTE is not None:  # remote mode: the router answers on the Laya endpoint
        a = REMOTE.router(html, url) or {}
        probs = {k: round(float(v), 4) for k, v in (a.get("scores") or {}).items()}
        pick = a.get("pick") or (max(probs, key=probs.get) if probs else None)
        return {"used": True, "pick": pick, "confidence": a.get("confidence"), "scores": probs,
                "ms": int(a.get("ms") or (time.time() - t0) * 1000), "model": state.ROUTER_TO_MODEL.get(pick),
                "remote": True}
    ensure("router")
    import engine as eng
    with PARSE_LOCK, boot().laya.LOCK:
        a = eng.load_page_router().predict(eng.router_state(html, url), eng.router_question(), max_len=1024)
    a = a.get("answers", a).get("page_type") or {}
    probs = {k: round(float(v), 4) for k, v in (a.get("probabilities") or {}).items()}
    pick = a.get("choice") or (max(probs, key=probs.get) if probs else None)
    return {"used": True, "pick": pick, "confidence": a.get("confidence"), "scores": probs,
            "ms": int((time.time() - t0) * 1000), "model": state.ROUTER_TO_MODEL.get(pick)}


# ---------------------------------------------------------------- fetching (this machine, no token)

def fetch(url, cfg, html=None):
    """-> {"html", "source", "ms", "bytes", "level"}; raises Refused."""
    t0 = time.time()
    if html is not None:
        return {"html": html, "source": "request", "ms": 0, "bytes": len(html), "level": "request"}
    mode = cfg["fetch"]["mode"]
    if mode == "html":
        raise Refused(400, "fetch.mode is html: send the page's HTML with the request")
    if mode == "replay":
        p = os.path.join(REPLAY_CACHE, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".html.gz")
        if not os.path.exists(p):
            raise Refused(404, "this page is not in the stored pages (fetch.mode replay)")
        with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
            body = f.read()
        return {"html": body, "source": "replay", "ms": int((time.time() - t0) * 1000), "bytes": len(body),
                "level": "replay"}
    import httpx
    try:
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = c.get(url)
    except httpx.HTTPError as e:
        raise Refused(502, f"fetch failed: {type(e).__name__}") from None
    if r.status_code >= 400:
        raise Refused(502, f"the site answered HTTP {r.status_code}")
    return {"html": r.text, "source": "live", "ms": int((time.time() - t0) * 1000), "bytes": len(r.content),
            "level": "plain"}


# ---------------------------------------------------------------- /pg/parse

def _router_on(cfg):
    return bool(cfg["router"]["enabled"] and cfg["models"].get("router", True))


def _router_hook(html, url):
    """minimal's page-type router (core/pagetype.install): the playground's own loaded router. minimal calls it only when
    the site's URL words and the page's structure cannot decide the key; its full scores go to the page's event."""
    r = router_scores(html, url)
    REQ.router = r
    score = r["confidence"] if r["confidence"] is not None else (r["scores"].get(r["pick"]) or 0.0)
    return {"class": r["pick"], "score": score, "ms": r["ms"]}


def _pick_model(page_type, cfg, html, url):
    """-> (model id, router dict)"""
    if page_type not in (None, "auto"):
        return page_type, {"used": False, "pick": None, "confidence": None, "scores": {},
                           "note": "a page type was given: the router was not asked"}
    if not _router_on(cfg):
        raise Refused(400, "the router is off: choose a page type (page_type)")
    r = router_scores(html, url)
    if r["model"] is None:
        return None, r
    return r["model"], r


def _check_model(mid, cfg):
    why = why_not_live(mid)
    if why:
        raise Refused(501 if (mid in NOT_LIVE or not (entry(mid) or {}).get("pack")) else 503, f"{mid}: {why}")
    if not cfg["models"].get(mid, True):
        raise Refused(409, f"the {mid} model is disabled in the settings")


def parse(url, html=None, page_type="auto", cfg=None):
    cfg = cfg or state.get_config()
    t0 = time.time()
    f = fetch(url, cfg, html)
    mid, router = _pick_model(page_type, cfg, f["html"], url)
    rid = f"p-{int(time.time() * 1000) % 10**9}"
    base = {"request_id": rid, "url": url, "router": router, "route": "laya", "mock": False}
    if mid is None:
        return {**base, "page_type": None, "model": None, "fields": [], "route": "none",
                "notes": ["the router says this page is none of the 11 types"],
                "timings_ms": {"fetch": f["ms"], "router": router.get("ms"), "laya": None,
                               "total": int((time.time() - t0) * 1000)}}
    _check_model(mid, cfg)
    res, rec = _laya_parse(mid, f["html"], url, cfg["use_markup"])
    m = boot()
    fields = []
    for fd in m.laya.fields_for(ptype(mid)):
        n = fd["name"]
        v, c = res["data"].get(n), res["confidence"].get(n)
        fields.append({"name": n, "value": _short(v), "confidence": c, "source": _source(res["source"].get(n), v),
                       "source_tag": res["source"].get(n), "options": _options(rec, n, v, c)})
    name = next((x["name"] for x in state.MODELS if x["id"] == mid), mid)
    return {**base, "page_type": mid, "model": {"id": mid, "name": name, "weights": res.get("model")},
            "fields": fields,
            "timings_ms": {"fetch": f["ms"], "router": router.get("ms"), "laya": res["ms"], "parser": None,
                           "total": int((time.time() - t0) * 1000)}}


# ---------------------------------------------------------------- /pg/run through minimal's tier-2 path

RUN = {"thread": None, "stop": threading.Event(), "run_id": None}
REQ = threading.local()


def _settings_from(cfg):
    ap = cfg["autoparser"]
    lad = list(ap["k_ladder"])
    k_start = ap["k_start"] if ap["k_start"] in lad else min(lad, key=lambda x: abs(x - ap["k_start"]))
    dc = ap["double_check"]
    return {"N_LEARN": ap["n_learn"], "K_START": k_start, "K_LADDER": lad, "K_AFTER_REPAIR": lad[0],
            "VISUAL_CHECK": bool(ap["screenshots"]["enabled"]), "VISUAL_PAGES": int(ap["screenshots"]["pages"] or 1),
            "USE_MARKUP": bool(cfg["use_markup"]),
            "BACKEND_CHECK": "live" if dc["enabled"] and dc["method"] in ("backend", "both") else "off",
            "WRITER_MODEL": cfg["llm"]["models"].get(cfg["llm"]["provider"]) or "qwen3.5-27b",
            "WRITER_EFFORT": cfg["llm"].get("effort") or "high",
            "WRITER_MAX_TOKENS": int(cfg["llm"].get("max_output_tokens") or 32000), "STORE_HTML": False,
            "ROUTER": "auto" if _router_on(cfg) else "off",
            # a local model has a small context (64k on the reference pod): fewer and shorter HTML samples in the prompt
            **({"WRITER_HTML_SAMPLES": 3, "WRITER_HTML_CHARS": 20000} if cfg["llm"]["provider"] == "local" else
               {"WRITER_HTML_SAMPLES": 5, "WRITER_HTML_CHARS": 30000})}


def on_config(cfg):
    if M is not None:
        try:
            M.settings.update(_settings_from(cfg), persist=False)
        except ValueError as e:
            state.BUS.emit("error", {"stage": "config", "message": str(e)})
        from . import providers
        providers.install(cfg, on_call=_on_writer_call)


def _on_writer_call(provider, msg, usage, phase, secs):
    state.BUS.emit("writer.call", {"provider": provider, "model": getattr(msg, "model", None), "phase": phase,
                                   "secs": secs, **usage}, key=getattr(REQ, "key", None))


def running():
    return bool(RUN["thread"] and RUN["thread"].is_alive())


def current_run():
    return RUN["run_id"]


def stop_run():
    if not running():
        return False
    RUN["stop"].set()
    return True


def start_run(run_id, urls, page_type, repeat, cfg):
    if running():
        raise Refused(409, "a run is going: stop it first (POST /pg/run/stop)")
    boot()
    on_config(cfg)
    jobs = [u for _ in range(repeat) for u in urls]
    RUN.update(stop=threading.Event(), run_id=run_id)
    RUN["thread"] = threading.Thread(target=_run, args=(run_id, jobs, page_type, cfg), daemon=True, name="pg-run")
    RUN["thread"].start()
    return len(jobs)


def _template_of(key):
    tail = (key or "").rsplit("|", 1)[-1]
    return int(tail[1:]) if tail[:1] == "t" and tail[1:].isdigit() else 1


def _resolution_view(meta):
    """What the page's key came from (minimal's metadata.resolution), for the events."""
    res = meta.get("resolution") or {}
    rt = res.get("router") or None
    mm = meta.get("page_type_mismatch")
    return {"key": meta.get("key"), "template": _template_of(meta.get("key")), "page_type": meta.get("page_type"),
            "chosen_by": res.get("chosen_by"), "type_from": res.get("type_from"), "similarity": res.get("similarity"),
            "router": {"type": rt.get("type"), "score": rt.get("score"), "ms": rt.get("ms")} if rt else None,
            "guard": res.get("guard"), "mismatch": mm}


def _run(run_id, jobs, page_type, cfg):
    """Each URL through minimal's service. With the router on, the page type is "auto": minimal picks the key from the
    site's URL words, then the page's structure, and asks the router (the playground's, through the hook) only when
    those cannot decide. A given page type goes to minimal as it is (and minimal may flag a mismatch)."""
    m = boot()
    auto = page_type in (None, "auto")
    state.BUS.emit("run.start", {"urls": jobs[:200], "requests": len(jobs), "page_type": page_type,
                                 "config": cfg["autoparser"]}, run_id=run_id)
    RUN["n_by_key"] = n_by_key = {}
    RUN["cfg"] = cfg

    def served(pt):  # an auto request resolved to a type with no live model here gets minimal's 503 with the reason
        return pt in SID and why_not_live(pt) is None and bool(cfg["models"].get(pt, True))
    done = 0
    for i, url in enumerate(jobs):
        if RUN["stop"].is_set():
            state.BUS.emit("run.stopped", {"by": "user", "done": done}, run_id=run_id)
            return
        rq = f"{run_id}:r{i + 1:03d}"
        REQ.run_id, REQ.rid, REQ.key, REQ.mid, REQ.router, REQ.auto = run_id, rq, None, None, None, auto
        host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
        try:
            state.BUS.emit("request.start", {"url": url, "host": host, "page_type": page_type}, run_id=run_id,
                           request_id=rq)
            f = fetch(url, cfg)
            state.BUS.emit("fetch.done", {k: f[k] for k in ("source", "ms", "bytes", "level")}, run_id=run_id,
                           request_id=rq)
            if auto:
                CAP.emit = (run_id, rq, None, None)  # the key and the model come with minimal's key.resolved
                try:
                    status, body = m.service.scrape(url, "auto", html=f["html"], served=served)
                finally:
                    CAP.rec, CAP.emit = None, None
            else:
                mid = page_type
                state.BUS.emit("router.scores", {"used": False, "pick": None, "confidence": None, "scores": {},
                                                 "note": "a page type was given: the router was not asked",
                                                 "page_type": mid}, run_id=run_id, request_id=rq)
                _check_model(mid, cfg)
                ensure(mid)
                CAP.emit = (run_id, rq, None, mid)
                try:
                    status, body = m.service.scrape(url, ptype(mid), html=f["html"])
                finally:
                    CAP.rec, CAP.emit = None, None
            meta = (body or {}).get("metadata") or {}
            key = meta.get("key") or getattr(REQ, "key", None)
            view = _resolution_view(meta)
            if status == 422:  # the router is sure the page is none of the page types
                state.BUS.emit("result", {"route": "none", "data": {}, "note": "not one of the 11 page types", "url": url,
                                          **view}, run_id=run_id, request_id=rq)
                continue
            if status != 200:
                state.BUS.emit("error", {"stage": "scrape", "message": (body or {}).get("error"), "status": status,
                                         "url": url, **view}, run_id=run_id, request_id=rq, key=key)
                continue
            n_by_key[key] = n_by_key.get(key, 0) + 1
            state.BUS.emit("result", {"route": meta.get("route"), "version": meta.get("parser_version"),
                                      "data": body.get("data"), "confidence": meta.get("fieldConfidence"),
                                      "source": meta.get("sources"), "ms": meta.get("ms"), "state": meta.get("state"),
                                      "k": meta.get("K"), "overlap": meta.get("overlap"), "n": n_by_key[key], "url": url,
                                      **view}, run_id=run_id, request_id=rq, key=key)
            done += 1
        except Refused as e:
            state.BUS.emit("error", {"stage": "request", "message": str(e), "status": e.status, "url": url},
                           run_id=run_id, request_id=rq, key=REQ.key)
        except Exception as e:
            state.BUS.emit("error", {"stage": "request", "message": state.scrub(f"{type(e).__name__}: {e}")[:300],
                                     "url": url}, run_id=run_id, request_id=rq, key=REQ.key)
    state.BUS.emit("run.done", {"requests": len(jobs), "ok": done, **state.TALLY.view()["counters"]}, run_id=run_id)


def _force_check(m, key, n, cfg):
    """Double check at request n of a site: this request, if a parser serves it, goes to both (Laya beside the parser).
    key is the key minimal resolved for the page (metadata.key: it may end in |t2, |t3 for a site's other templates);
    called from minimal's key.resolved event, before minimal routes the request."""
    dc = cfg["autoparser"]["double_check"]
    if not (dc["enabled"] and dc.get("at_request") == n and dc["method"] in ("laya", "both")):
        return
    with m.service.LOCK:
        k = m.service.KEYS.get(key)
        if k is not None and k.spec:
            k.ks.n_since_check = max(0, k.ks.k - 1)


# ---------------------------------------------------------------- minimal's events -> /pg/events

MAP = {"sample": "stack.update", "writer.started": "writer.start", "writer.validated": "writer.attempt",
       "parser.activated": "parser.active", "writer.failed": "writer.done", "parser.kept": "writer.done",
       "check": "laya.check", "k.changed": "k.change", "repair.triggered": "repair.start",
       "backend.checked": "check.result", "visual.rendered": "check.result", "visual.pages": "check.result",
       "writer.revalidated": "check.result", "fetch.failed": "error", "laya.error": "error", "parser.error": "error",
       "state.changed": "state.change", "route": "route", "parser.rolled_back": "parser.rollback",
       "writer.call": "writer.call.start"}


def _bridge_events(events_mod):
    orig = events_mod.emit

    def emit(type_, **fields):
        ev = orig(type_, **fields)
        try:
            _forward(type_, fields)
        except Exception:
            pass
        return ev
    events_mod.emit = emit
    # modules that did `from . import events` call events.emit through the module: patched above


def _on_key_resolved(f, run_id, rq):
    """minimal picked the page's key (before it routes the request): the double check, and in auto mode the page's
    router.scores event (the router's scores when it ran, else how the key was chosen)."""
    key, pt = f.get("key"), f.get("page_type")
    REQ.key, REQ.mid = key, pt
    ctx = getattr(CAP, "emit", None)
    if ctx is not None:
        CAP.emit = (ctx[0], ctx[1], key, ctx[3] or pt)
    cfg = RUN.get("cfg") or state.get_config()
    _force_check(M, key, (RUN.get("n_by_key") or {}).get(key, 0) + 1, cfg)
    if getattr(REQ, "auto", False):
        r = getattr(REQ, "router", None)
        state.BUS.emit("router.scores", {
            "used": bool(r), "pick": pt, "page_type": pt, "confidence": (f.get("router") or {}).get("score") if r else None,
            "scores": r["scores"] if r else {}, "ms": r["ms"] if r else None, "chosen_by": f.get("chosen_by"),
            "type_from": f.get("type_from"), "similarity": f.get("similarity"), "key": key,
            "template": _template_of(key)}, run_id=run_id, request_id=rq, key=key)


EXTRA = {"page_type.mismatch": "mismatch", "guard.blocked": "guard", "key.new": "key.new", "key.split": "key.split",
         "sample.skipped": "sample.skipped", "router.error": "error"}


def _forward(type_, f):
    run_id, rq = getattr(REQ, "run_id", None), getattr(REQ, "rid", None)
    if type_ == "key.resolved":
        if rq is not None:
            _on_key_resolved(f, run_id, rq)
        return
    if type_ in EXTRA:
        d = {k: v for k, v in f.items() if k not in ("key", "rid")}
        if type_ == "router.error":
            d = {"stage": "router", "message": f.get("error"), **d}
        request_level = type_ in ("page_type.mismatch", "guard.blocked", "sample.skipped", "router.error")
        state.BUS.emit(EXTRA[type_], d, run_id=run_id, request_id=rq if request_level else None, key=f.get("key"))
        return
    t = MAP.get(type_)
    if not t:
        return
    key = f.get("key")
    site_level = t in ("writer.start", "writer.attempt", "parser.active", "writer.done", "check.result",
                       "repair.start", "k.change", "parser.rollback", "writer.call.start")
    d = {k: v for k, v in f.items() if k not in ("key", "rid")}
    if type_ == "sample":
        d = {"n": f.get("stack"), "n_learn": f.get("n_learn"), "state": f.get("state")}
    elif type_ == "writer.started":
        cfg = state.get_config()
        d.update(provider=cfg["llm"]["provider"], model=cfg["llm"]["models"].get(cfg["llm"]["provider"]),
                 skill="parser-writer")
    elif type_ == "parser.activated":
        state.BUS.emit("writer.done", {"ok": True, **{k: f.get(k) for k in ("reason", "version", "agreement",
                                                                             "cost_usd", "secs", "fields",
                                                                             "validated_on")}},
                       run_id=run_id, key=key)
    elif type_ in ("writer.failed",):
        d = {"ok": False, **d}
    elif type_ == "parser.kept":
        d = {"ok": True, "kept": True, **d}
    elif type_ == "backend.checked":
        d = {"check": "backend", "ok": bool(f.get("recipe")) or None, **d}
    elif type_ in ("visual.rendered", "visual.pages"):
        d = {"check": "screenshots", "ok": None, **d}
    elif type_ == "writer.revalidated":
        d = {"check": "samples", **d}
    elif t == "error":
        d = {"stage": type_.split(".")[0], "message": f.get("error"), **d}
    state.BUS.emit(t, d, run_id=run_id, request_id=None if site_level else rq, key=key)


def remote_rec(res):
    """Remote mode: the endpoint's options per field ({field: [{value, score}]}) in the shape _options() reads."""
    rec = {}
    for name, opts in (res.get("options") or {}).items():
        opts = [o for o in (opts or []) if isinstance(o, dict)]
        probs, cands = {}, []
        for o in opts:
            if o.get("value") is None:
                probs["none"] = float(o.get("score") or 0)
                continue
            probs[f"c{len(cands)}"] = float(o.get("score") or 0)
            cands.append(o.get("value"))
        rec.setdefault("cands", {})[name] = cands
        rec.setdefault("answers", {})[name] = {"probabilities": probs}
    return rec


def emit_options(res, rec):
    """model.options + model.pick for a Laya read inside a run (called by the laya.parse wrapper)."""
    ctx = getattr(CAP, "emit", None)
    if not ctx:
        return
    run_id, rq, key, mid = ctx
    names = list(res["data"])
    state.BUS.emit("model.options", {"model": mid, "fields": [{"name": n, "options": _options(
        rec, n, res["data"].get(n), res["confidence"].get(n))} for n in names]}, run_id=run_id, request_id=rq, key=key)
    state.BUS.emit("model.pick", {"model": mid, "ms": res.get("ms"), "fields": [
        {"name": n, "value": _short(res["data"].get(n)), "confidence": res["confidence"].get(n),
         "source": _source(res["source"].get(n), res["data"].get(n))} for n in names]},
        run_id=run_id, request_id=rq, key=key)


def _wrap_laya_parse(m):
    """service.scrape calls laya.parse: record its options and emit model.options / model.pick for each read."""
    if getattr(m.laya, "_pg_wrapped", False):
        return
    orig = m.laya.parse

    def parse(html, url, page_type, use_markup=None):
        # minimal names the page type here (in auto mode the playground learns it only now): load that model and read
        # with its own serving line
        inside = getattr(CAP, "emit", None) is not None
        if inside:
            ctx = CAP.emit
            CAP.emit = (ctx[0], ctx[1], ctx[2] or getattr(REQ, "key", None), ctx[3] or page_type)
            CAP.rec = {}
        if REMOTE is not None:  # remote mode: the Laya endpoint reads the page with the model's own serving line
            res = REMOTE.parse(html, url, page_type, use_markup=use_markup)
            if inside:
                emit_options(res, remote_rec(res))
            return res
        if page_type in SID and page_type != "router":
            ensure(page_type)
            with _switch(page_type):
                res = orig(html, url, page_type, use_markup=use_markup)
        else:
            res = orig(html, url, page_type, use_markup=use_markup)
        if inside:
            emit_options(res, CAP.rec or {})
        return res
    m.laya.parse = parse
    m.laya._pg_wrapped = True


def state_extra():
    if M is None:
        return {}
    try:
        st = M.service.state()
        return {"minimal": {"totals": st["totals"], "keys": [{k: x.get(k) for k in (
            "key", "state", "k", "parser_version", "stack", "n_learn", "n_laya", "n_parser", "n_checks", "overlaps",
            "note", "agreement")} for x in st["keys"]]}}
    except Exception as e:
        return {"minimal_error": state.scrub(str(e))[:200]}


def reset():
    stop_run()
    if M is None:
        return
    with M.service.LOCK:
        M.service.GEN[0] += 1
        M.service.KEYS.clear()
