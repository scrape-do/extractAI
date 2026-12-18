"""scrape-ai minimal service: the Laya endpoint (tier 1) and the autoparser core (tier 2) in one FastAPI app.

  python server.py [--host 0.0.0.0] [--port 8080]        settings: core/config.py (SDOAI_*), core/settings.py (AP_*)

Public (SDOAI_API_TOKEN when set):
         POST /v1/parse {page_type, url, html?, use_markup?}  -> every field with value, confidence, source, element
              page_type listing_page {url, html?, entity?, engine?, confidence?, include_lids?}
                                                              -> every list of the page, the engine, the page confidence
         POST /v1/scrape {url, page_type, html?}              tier 2: Laya first, a per-site parser after ~10 pages
                                                              (a listing page: the listing engine, as /v1/parse;
                                                              page_type "auto": the service decides the type)
         GET  /healthz                                        200 when every wanted model is loaded, else 503 (no auth)
Internal (SDOAI_ADMIN_TOKEN; refused without one unless SDOAI_ADMIN_LOCAL=1 and the client is on loopback):
         GET  /v1/models   POST /v1/admin/reload   GET /v1/metrics
         GET  /v1/state   GET /v1/keys/{key}   POST /v1/keys/{key}/retry   GET /v1/requests?key=   GET /v1/requests/{id}
         GET|POST /v1/settings
Models load in a background thread at start (10-50 s on a GPU), then the page-type router when this process asks it
(ROUTER_MODEL set, tier 2 on, ROUTER not off); /healthz says when they are ready ("router": its state).
Every error body carries its message twice, under "error" and under "detail".
"""
import argparse
import hmac
import json
import os
import sys
import threading
import time
from contextlib import asynccontextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import config  # noqa: E402  (first: SDOAI_DEVICE=cpu must hide the GPU before torch is imported)
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request  # noqa: E402
from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import JSONResponse, PlainTextResponse, Response  # noqa: E402
from fastapi.utils import is_body_allowed_for_status_code  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from core import laya, metrics, models, pagetype, settings  # noqa: E402
from core.secrets_env import redact  # noqa: E402

VERSION = "1.2.0"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host")


@asynccontextmanager
async def lifespan(app):
    import anyio.to_thread
    # sync routes run in anyio's thread pool: requests waiting on the one model lock or on a fetch hold a thread each
    anyio.to_thread.current_default_thread_limiter().total_tokens = 128
    if config.AUTOPARSER:
        from core import service, store
        store.conn()
        service.load_from_db()
    pagetype.plan(config.AUTOPARSER)  # decided before the load starts: /healthz never says ready ahead of the router
    threading.Thread(target=_load_models, daemon=True, name="models-load").start()
    yield


def _load_models():
    """The manifest's models, then the page-type router when this process asks it (core/pagetype.py). The router
    loads at the start, not on the first "auto" request (82 s on a slow disk, with that request waiting)."""
    laya.load()
    if pagetype.ROUTER["wanted"]:
        pagetype.load()


app = FastAPI(title="scrape-ai minimal", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url=None)


class BodyLimit:
    """413 for a request body over SDOAI_MAX_BODY_MB, by Content-Length or while it streams in (chunked)."""

    def __init__(self, app, limit):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cl = dict(scope.get("headers") or []).get(b"content-length")
        if cl is not None and cl.isdigit() and int(cl) > self.limit:
            return await self._too_big(send)
        seen = 0

        async def counted():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    raise _TooBig()
            return msg
        try:
            await self.app(scope, counted, send)
        except _TooBig:
            await self._too_big(send)

    async def _too_big(self, send):
        body = json.dumps(_error_body(f"request body over {self.limit // (1024 * 1024)} MB (SDOAI_MAX_BODY_MB)")).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class _TooBig(Exception):
    pass


app.add_middleware(BodyLimit, limit=config.MAX_BODY)


def _bearer_ok(authorization, token):
    return bool(token) and hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode())


def admin(request: Request, authorization: str | None = Header(default=None)):
    """Internal routes: the admin token, or (opt-in, no token set) a loopback client."""
    if config.ADMIN_TOKEN:
        if not _bearer_ok(authorization, config.ADMIN_TOKEN):
            raise HTTPException(401, "admin token required (Authorization: Bearer <SDOAI_ADMIN_TOKEN>)")
        return
    # a reverse proxy on the same host makes every client look like loopback: a forwarded request never gets the bypass
    forwarded = any(h in request.headers for h in PROXY_HEADERS)
    if config.ADMIN_LOCAL and not forwarded and request.client and request.client.host in LOOPBACK:
        return
    raise HTTPException(403, "internal route: set SDOAI_ADMIN_TOKEN (or SDOAI_ADMIN_LOCAL=1 for loopback clients only)")


def api(authorization: str | None = Header(default=None)):
    if config.API_TOKEN and not _bearer_ok(authorization, config.API_TOKEN):
        raise HTTPException(401, "API token required (Authorization: Bearer <SDOAI_API_TOKEN>)")


def _error_body(message, body=None):
    """One error shape on every route: the message under "error" (as /v1/scrape had it) and under "detail" (as
    /v1/parse and FastAPI had it), then the rest of the body."""
    return {"error": message, "detail": message,
            **{k: v for k, v in (body or {}).items() if k not in ("error", "detail")}}


def _json(obj, status=200):
    if status >= 400 and isinstance(obj, dict):
        msg = obj.get("error") if obj.get("error") is not None else obj.get("detail")
        if msg is None:  # a report without one message (a reload that kept a model): its page types' errors
            msg = "; ".join(f"{pt}: {r['error']}" for pt, r in (obj.get("page_types") or {}).items()
                            if isinstance(r, dict) and r.get("error")) or None
        if msg is not None:
            obj = _error_body(msg, obj)
    return JSONResponse(json.loads(json.dumps(obj, default=str)), status_code=status)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request, exc):
    """FastAPI's own handler, with the message under both keys (HTTPException here, 404 and 405 from routing)."""
    headers = getattr(exc, "headers", None)
    if not is_body_allowed_for_status_code(exc.status_code):
        return Response(status_code=exc.status_code, headers=headers)
    return JSONResponse(_error_body(exc.detail), status_code=exc.status_code, headers=headers)


@app.exception_handler(RequestValidationError)
async def _bad_body(request, exc):
    """A body that is not a JSON object: "detail" stays FastAPI's list of problems (its documented shape), "error"
    says the same in one line."""
    errs = jsonable_encoder(exc.errors())
    msg = "invalid request: " + "; ".join(f"{'.'.join(str(x) for x in (e.get('loc') or ()))}: {e.get('msg')}"
                                          for e in errs)
    return JSONResponse({"error": msg[:500], "detail": errs}, status_code=422)


@app.exception_handler(Exception)
async def _unexpected(request, exc):
    """A bug: the client still gets the error shape; the traceback goes to the server's log (Starlette re-raises)."""
    return JSONResponse(_error_body(f"internal error ({type(exc).__name__}): see the service's log"), status_code=500)


def _why_not(page_type):
    st = models.REGISTRY.state.get(page_type)
    if st is None:
        return "not loaded in this process (SDOAI_PAGE_TYPES)"
    return st.get("error") or st.get("note") or st.get("state")


def _gpu():
    try:
        import torch
        if torch.cuda.is_available():
            return {"name": torch.cuda.get_device_name(0), "vram_mb": round(torch.cuda.memory_allocated() / 1e6),
                    "vram_peak_mb": round(torch.cuda.max_memory_allocated() / 1e6),
                    "vram_reserved_peak_mb": round(torch.cuda.max_memory_reserved() / 1e6)}
    except Exception:
        pass
    return None


def _rss():
    try:
        import psutil
        mi = psutil.Process().memory_info()
        return {"rss_mb": round(mi.rss / 1e6), "peak_mb": round(getattr(mi, "peak_wset", mi.rss) / 1e6)}
    except Exception:
        return None


# ---------------------------------------------------------------- tier 1: the Laya endpoint

@app.get("/healthz")
def healthz():
    reg = models.REGISTRY
    states = {pt: s.get("state") for pt, s in reg.state.items()}
    wanted = [pt for pt, s in states.items() if s != "no model"]
    # a process that asks the router ("auto") is ready once its load has ended; a failed load ("error") serves on
    # without it, as a listing model does without Laya-listing, and /v1/models says why
    router = pagetype.ROUTER
    ready = (laya.READY.is_set() and laya.STATUS["state"] == "ready" and all(states[pt] == "ready" for pt in wanted)
             and (not router["wanted"] or router["state"] in ("ready", "error")))
    body = {"ok": ready, "load": laya.STATUS["state"], "page_types": states, "router": router["state"],
            "version": VERSION}
    degraded = {pt: s["degraded"] for pt, s in reg.state.items() if s.get("degraded")}
    if degraded:  # serving, but below its setting (a listing page type on the rules alone)
        body["degraded"] = degraded
    return _json(body, 200 if ready else 503)


@app.get("/v1/models", dependencies=[Depends(admin)])
def list_models():
    return _json({**models.REGISTRY.view(), "router": pagetype.view(), "gpu": _gpu(), "memory": _rss()})


@app.get("/v1/metrics", dependencies=[Depends(admin)])
def get_metrics(format: str = "json"):
    reg = models.REGISTRY
    if format == "prometheus":
        extra = {f'sdoai_model_loaded{{page_type="{pt}",model="{m.model_id}"}}': 1 for pt, m in reg.active.items()}
        g = _gpu() or {}
        if g:
            extra["sdoai_vram_allocated_mb"] = g["vram_mb"]
        r = _rss() or {}
        if r:
            extra["sdoai_rss_mb"] = r["rss_mb"]
        return PlainTextResponse(metrics.prometheus(extra), media_type="text/plain; version=0.0.4")
    from core import listing
    return _json({**metrics.snapshot(), "models": {pt: m.model_id for pt, m in reg.active.items()},
                  "listing": listing.stats(), "gpu": _gpu(), "memory": _rss()})


@app.post("/v1/admin/reload", dependencies=[Depends(admin)])
def reload():
    if not laya.READY.is_set():
        raise HTTPException(503, "models are still loading")
    rep = models.REGISTRY.reload()
    return _json(rep, 200 if rep.get("ok") else 409)


@app.post("/v1/parse", dependencies=[Depends(api)])
def parse(body: dict = Body(...)):
    t0 = time.time()
    page_type = body.get("page_type")
    try:
        out = _parse(body, t0)
        metrics.record("parse", page_type, 200, int((time.time() - t0) * 1000), route=out.get("engine") or "laya",
                       model=out["metadata"]["model"])
        return _json(out)
    except HTTPException as e:
        metrics.record("parse", page_type if page_type in models.REGISTRY.page_types() else "-", e.status_code,
                       int((time.time() - t0) * 1000))
        raise


def _parse(body, t0):
    page_type, url, html = body.get("page_type"), body.get("url"), body.get("html")
    if not page_type or not url:
        raise HTTPException(400, "page_type and url are required (html too, unless this service should fetch the page)")
    if html is not None and not isinstance(html, str):
        raise HTTPException(400, "html must be a string")
    if page_type not in models.REGISTRY.page_types():
        raise HTTPException(400, f"unknown page_type {page_type!r}; known: {models.REGISTRY.page_types()}")
    if not laya.READY.is_set():
        raise HTTPException(503, "models are still loading")
    if page_type not in models.REGISTRY.active:
        raise HTTPException(503, f"no model serves {page_type} here: {_why_not(page_type)}")
    fetch = None
    if html is None:
        from core import fetcher
        try:
            f = fetcher.fetch(url)
        except fetcher.FetchError as e:
            raise HTTPException(502, str(e))
        html, fetch = f["html"], {"ms": f["ms"], "credits": f["cost"], "level": f["level"]}
    if _is_listing(page_type):
        return _parse_listing(body, page_type, url, html, fetch, t0)
    try:
        res = laya.parse(html, url, page_type, use_markup=body.get("use_markup"))
    except laya.NotInstalled as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, f"Laya failed: {redact(f'{type(e).__name__}: {e}')}"[:500])
    data, conf, src, loc = res["data"], res["confidence"], res["source"], res["locators"]
    names = [f["name"] for f in laya.fields_for(page_type)]
    fields = {n: {"value": data.get(n), "confidence": conf.get(n), "source": src.get(n), "element": loc.get(n)}
              for n in names}
    meta = {"page_type": page_type, "model": res["model"], "model_sha256": res["model_sha256"][:16],
            "fieldConfidence": conf,
            "sources": {n: str(v) for n, v in src.items() if v is not None and data.get(n) is not None},
            "elements": loc, "ms": {"laya": res["ms"], "total": int((time.time() - t0) * 1000)},
            "fetch": fetch}
    return {"data": data, "fields": fields, "metadata": meta}


def _is_listing(page_type):
    m = models.REGISTRY.active.get(page_type)
    return m is not None and getattr(m, "kind", "fields") == "listing"


def _parse_listing(body, page_type, url, html, fetch, t0):
    """A listing page: every list on it, the engine that answered and the page's confidence."""
    from core import listing
    try:
        res = listing.parse(html, url, page_type, entity=body.get("entity"), engine=body.get("engine"),
                            confidence=body.get("confidence", True), include_lids=bool(body.get("include_lids")))
    except listing.BadRequest as e:
        raise HTTPException(400, str(e))
    except (listing.EngineUnavailable, laya.NotInstalled) as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, f"the listing engine failed: {redact(f'{type(e).__name__}: {e}')}"[:500])
    meta = {"page_type": page_type, "model": res["model"], "model_sha256": res["model_sha256"][:16],
            "engine": res["engine"], "engine_note": res["note"], "confidence": res["detail"],
            "list_source": res["list_source"],
            "ms": {"listing": res["ms"]["total"], "model": res["ms"]["model"], "total": int((time.time() - t0) * 1000)},
            "fetch": fetch}
    return {"page_type": page_type, "engine": res["engine"], "confidence": res["confidence"], "data": res["data"],
            "metadata": meta}


# ---------------------------------------------------------------- tier 2: the autoparser core

if config.AUTOPARSER:
    from core import service  # noqa: E402

    @app.post("/v1/scrape", dependencies=[Depends(api)])
    def scrape(body: dict = Body(...)):
        t0 = time.time()
        url, page_type, html = body.get("url"), body.get("page_type"), body.get("html")
        if not url or not page_type:
            raise HTTPException(400, "url and page_type are required")
        if html is not None and not isinstance(html, str):
            raise HTTPException(400, "html must be a string")
        if page_type in models.REGISTRY.page_types() and laya.READY.is_set() and page_type not in models.REGISTRY.active:
            metrics.record("scrape", page_type, 503, int((time.time() - t0) * 1000))
            raise HTTPException(503, f"no model serves {page_type} here: {_why_not(page_type)}")
        if _is_listing(page_type):
            # a listing page is answered by the listing engine on every request: no per-site parser is built
            # automatically. A site whose pages come back flagged is the one to hand to the parser builder.
            try:
                out = _parse(body, t0)
            except HTTPException as e:
                metrics.record("scrape", page_type, e.status_code, int((time.time() - t0) * 1000), route="listing")
                raise
            out["metadata"]["route"] = "listing"
            metrics.record("scrape", page_type, 200, int((time.time() - t0) * 1000), route=out["engine"],
                           model=out["metadata"]["model"])
            return _json(out)
        if page_type == "auto":
            status, out = service.scrape(url, "auto", html=html, listing=_is_listing,
                                         served=lambda pt: pt in models.REGISTRY.active)
            if status == 200 and out.get("listing"):  # resolved to a listing type: the listing engine answers
                lt, page, meta = out["listing"], out.pop("_html"), out["metadata"]
                out = _parse({**body, "page_type": lt, "html": page}, t0)
                out["metadata"].update(route="listing", resolution=meta["resolution"], page_type_mismatch=None)
                metrics.record("scrape", lt, 200, int((time.time() - t0) * 1000), route=out.get("engine"),
                               model=out["metadata"].get("model"))
                return _json(out)
            page_type = ((out or {}).get("metadata") or {}).get("page_type") or page_type
        else:
            status, out = service.scrape(url, page_type, html=html)
        route = ((out or {}).get("metadata") or {}).get("route")
        active = models.REGISTRY.active.get(page_type)
        model = f"parser v{out['metadata'].get('parser_version')}" if route == "parser" else (active.model_id if active else None)
        metrics.record("scrape", page_type if page_type in models.REGISTRY.page_types() else "-", status,
                       int((time.time() - t0) * 1000), route=route, model=model)
        return _json(out, status)

    @app.get("/v1/state", dependencies=[Depends(admin)])
    def state():
        return _json(service.state())

    @app.get("/v1/keys/{key:path}", dependencies=[Depends(admin)])
    def key(key: str):
        d = service.key_detail(key)
        if d is None:
            raise HTTPException(404, "unknown key")
        return _json(d)

    @app.post("/v1/keys/{key:path}/retry", dependencies=[Depends(admin)])
    def retry_key(key: str):
        return service.retry_key(key)

    @app.get("/v1/requests", dependencies=[Depends(admin)])
    def requests_list(key: str, limit: int = 300, offset: int = 0):
        return _json(service.requests_for(key, min(limit, 1000), offset))

    @app.get("/v1/requests/{rid}", dependencies=[Depends(admin)])
    def request_one(rid: int):
        d = service.request_detail(rid)
        if d is None:
            raise HTTPException(404, "unknown request")
        return _json(d)

    @app.get("/v1/settings", dependencies=[Depends(admin)])
    def get_settings():
        return {"settings": settings.get(), "defaults": settings.DEFAULTS, "descriptions": settings.DESCRIPTIONS}

    @app.post("/v1/settings", dependencies=[Depends(admin)])
    def post_settings(body: dict = Body(...)):
        try:
            new = settings.reset_to_defaults() if body.get("reset") else settings.update(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"settings": new}


def main():
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=config.HOST)
    ap.add_argument("--port", type=int, default=config.PORT)
    a = ap.parse_args()
    os.makedirs(settings.DATA, exist_ok=True)
    with open(os.path.join(settings.DATA, "server.pid"), "w") as f:
        f.write(str(os.getpid()))
    if a.host not in LOOPBACK and not config.API_TOKEN:
        print("WARNING: listening beyond loopback with no SDOAI_API_TOKEN: /v1/parse and /v1/scrape are open to anyone "
              "who can reach this port. Put the service behind the company gateway (README, Security).", flush=True)
    if not config.ADMIN_TOKEN:
        print("note: no SDOAI_ADMIN_TOKEN: internal routes are " + ("loopback-only" if config.ADMIN_LOCAL else "refused"),
              flush=True)
    if not os.environ.get("PYTHONHASHSEED", "").strip().isdigit():
        print("note: PYTHONHASHSEED is not set: listing pages read by rules+laya can differ slightly from one start of "
              "this process to the next. Start with PYTHONHASHSEED=0 for repeatable answers (README, Listing pages).",
              flush=True)
    print(f"scrape-ai minimal on http://{a.host}:{a.port}  (pid {os.getpid()}, device {config.DEVICE}, "
          f"models {config.MODELS_DIR})", flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=5, server_header=False)


if __name__ == "__main__":
    main()
