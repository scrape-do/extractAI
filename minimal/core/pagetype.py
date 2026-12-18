"""The page-type router, as the autoparser asks it (18 Dec 2026): only when a page's type cannot be decided cheaply
(core/templates.py), never on every request. On CPU the router takes about 1 s a page, on a GPU about 45 ms; a
parser answers in about 12 ms.

The router is the engine's (ROUTER_MODEL, engine.router_page_type); install() puts another one in its place (the
playground, tests, a replay with recorded answers). Its classes map to this service's page types: the same name, a
list page to the listing type the manifest has, "none" (or a type with no model here) to None, so the service's keys
only ever hold types it can read. named_type() keeps the name of a type with no model here, for the answer (an "auto"
request gets 503 "no model for X is installed here", a typed one page_type_mismatch.looks_like = X).

The engine's router loads at the server's start, after the models, when this process will ask it (plan(), load();
server.py), and /healthz says ready only once it has loaded: the first "auto" request never waits for it. A load that
fails leaves "auto" deciding without the router, as before; /healthz then answers 200 with "router": "error", as it
does for a listing model whose Laya-listing did not load ("degraded"), and /v1/models gives the reason.
"""
import threading
import time

from . import laya, settings

LIST_TYPES = ("listing_page", "ecommerce_listing", "real_estate_search", "job_search", "news_index")
_hook = [None]  # a callable (html, url) -> {"class": str|None, "score": float}
# the engine's router in this process: wanted = load it at start (and /healthz waits for it); state off | not loaded |
# loading | ready | error
ROUTER = {"wanted": False, "state": "off", "error": None, "load_s": None}
_LOAD_LOCK = threading.Lock()


def install(fn):
    """Use fn(html, url) -> {"class", "score"} as the router (None: back to the engine's)."""
    _hook[0] = fn


def available():
    if _hook[0] is not None:
        return True
    try:
        import engine  # minimal/engine, on sys.path through core.laya
    except Exception:
        return False
    return bool(getattr(engine, "ROUTER_MODEL", ""))


def plan(autoparser):
    """At the server's start, before anything loads: will this process ask the engine's router? Only with the
    autoparser tier on, ROUTER_MODEL set, no installed router in its place and the ROUTER setting not off. -> wanted"""
    wanted = False
    if autoparser and _hook[0] is None and settings.get().get("ROUTER", "auto") != "off":
        try:
            import engine  # minimal/engine, on sys.path through core.laya
            wanted = bool(getattr(engine, "ROUTER_MODEL", ""))
        except Exception:
            wanted = False
    ROUTER["wanted"] = wanted
    if wanted and ROUTER["state"] == "off":
        ROUTER["state"] = "not loaded"
    return wanted


def load():
    """Load the engine's router (ROUTER_MODEL) once. Any thread may call it: a second caller waits for the load in
    hand. It runs outside the model lock, so parses go on while it loads. A failed load is not tried again until the
    process restarts ("auto" decides without the router meanwhile, as with none installed). -> True when it is loaded."""
    with _LOAD_LOCK:
        if ROUTER["state"] in ("ready", "error"):
            return ROUTER["state"] == "ready"
        ROUTER.update(state="loading", error=None)
        t0 = time.time()
        try:
            import engine
            engine.load_page_router()
        except Exception as e:
            ROUTER.update(state="error", error=f"{type(e).__name__}: {e}"[:400])
            return False
        ROUTER.update(state="ready", load_s=round(time.time() - t0, 1))
        return True


def view():
    """The router's part of /v1/models."""
    try:
        import engine
        path = getattr(engine, "ROUTER_MODEL", "") or None
    except Exception:
        path = None
    return {**ROUTER, "path": path}


def _engine_router(html, url):
    import engine
    if not load():  # loaded at the start (a request sent before waits for it), never under the model lock
        raise RuntimeError(f"the page-type router did not load: {ROUTER['error']}")
    with laya.LOCK:
        cls, conf = engine.router_page_type(html, url)
    return {"class": cls, "score": conf}


def to_page_type(cls, known):
    if cls in (None, "", "none"):
        return None
    if cls == "list_page":
        return next((t for t in LIST_TYPES if t in known), None)
    return cls if cls in known else None


def named_type(cls):
    """The page type a router class names, whether this service has a model for it or not: the same name, a list page
    listing_page, "none" None."""
    if cls in (None, "", "none"):
        return None
    return LIST_TYPES[0] if cls == "list_page" else cls


def classify(html, url):
    """-> {"type": page type or None, "class": the router's class, "score": 0-1, "ms": int}"""
    t0 = time.perf_counter()
    raw = (_hook[0] or _engine_router)(html, url) or {}
    try:
        score = round(float(raw.get("score") or 0.0), 4)
    except (TypeError, ValueError):
        score = 0.0
    ms = raw.get("ms")
    return {"type": to_page_type(raw.get("class"), laya.page_types()), "class": raw.get("class"), "score": score,
            "ms": int(ms if ms is not None else (time.perf_counter() - t0) * 1000)}
