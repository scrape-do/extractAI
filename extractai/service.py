"""The HTTP service: `extractai serve`, or the Docker image.

    POST /v1/parse    a url, or html, in; JSON out
    GET  /v1/types    the page types and their fields, and which are installed
    GET  /healthz     200 when the service can read pages, 503 while it is still loading
    GET  /docs        the same API as a page to click through
"""
from __future__ import annotations

import hmac
import logging
import threading
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from . import __version__, config, packs, reader
from .fetch import FetchError
from .page_types import NAMES, ROUTER, TYPES
from .pool import Pool, ReadError

log = logging.getLogger("extractai")
MAX_BODY = 30 * 1024 ** 2
LOCAL = ("127.0.0.1", "localhost", "::1")
STATUS = {"bad_url": 400, "bad_request": 400, "private_address": 400, "no_token": 400, "unauthorized": 401,
          "no_credits": 402, "not_found": 404, "model_not_installed": 409, "too_large": 413, "not_html": 415,
          "blocked": 502, "fetch_failed": 502, "busy": 503, "start_failed": 503, "timeout": 504}


class PageIn(BaseModel):
    url: Optional[str] = Field(None, description="The page to open. With `html`, only used to complete relative links.",
                               examples=["https://aiwebscraping.com/samples/product/"])
    html: Optional[str] = Field(None, description="The page's HTML, when you already have it. Nothing is downloaded then.")
    type: str = Field("auto", description="auto, or one of: " + ", ".join(NAMES), examples=["auto"])
    fetch: str = Field("auto", description="auto (Scrape.do when there is a token), scrapedo or direct")
    render: bool = Field(False, description="Scrape.do: open the page in a real browser first, for pages built by JavaScript")
    residential: Optional[bool] = Field(None, description="Scrape.do: use a residential or mobile address. "
                                                          "Left out: only when the first try is blocked")
    country: Optional[str] = Field(None, description="Scrape.do: open the page from this country, two letters", examples=["us"])
    details: bool = Field(False, description="Also say where each value came from")

    model_config = {"extra": "forbid", "json_schema_extra": {"examples": [{"url": "https://aiwebscraping.com/samples/product/"}]}}


class PageOut(BaseModel):
    url: Optional[str]
    type: Optional[str] = Field(description="The page type, or null when the page is none of them")
    data: Dict[str, Any]
    confidence: Dict[str, float] = Field(description="0 to 1 for each field")
    meta: Dict[str, Any]
    source: Optional[Dict[str, str]] = Field(None, description="With `details`, where each value came from: page data (JSON-LD, "
                                                               "microdata, meta tags), model, both, or rule")


class Loading:
    """What happens between the start and the first page: missing models are downloaded, then loaded."""

    def __init__(self) -> None:
        self.state, self.detail, self.hint = "starting", "", ""

    def run(self, pool: Pool, want: List[str]) -> None:
        try:
            todo = packs.missing(packs.with_router(want))
            for i, name in enumerate(todo, 1):
                self.state, self.detail = "downloading", "%s model, %d of %d" % (packs.label(name), i, len(todo))
                log.info("Downloading the %s model (%d of %d, %d MB)", packs.label(name), i, len(todo), packs.size_mb(name))
                shown = [-1]

                def progress(what: str, done: int, total: int) -> None:
                    step = int(10 * done / total) if total else -1
                    if step > shown[0]:
                        shown[0] = step
                        log.info("  %s %d%%", what, step * 10)
                packs.install(name, progress)
            have = packs.installed()
            if not have:
                raise config.SetupError("no model is installed", "Run: extractai setup (Docker: set EXTRACTAI_TYPES)")
            self.state, self.detail = "loading", ", ".join(have)
            pool.preload([ROUTER] * packs.is_installed(ROUTER) + (want or have))
            self.state, self.detail = "ready", ""
            log.info("Ready. Page types: %s. Runs on: %s", ", ".join(have), pool.device_in_use() or "cpu")
        except (config.SetupError, ReadError) as e:
            self.state, self.detail, self.hint = "failed", e.message, e.hint
            log.error("%s %s", e.message, e.hint)
        except Exception as e:                      # noqa: BLE001 (a dead thread would leave "starting" forever)
            self.state, self.detail = "failed", ("%s: %s" % (type(e).__name__, e))[:300]
            log.exception("The start failed")


class Guard:
    """Three small checks before a request reaches the app: its size, the host it asked for, its content type.

    The host check and the JSON-only rule keep web pages in your browser from using a service on your own machine.
    """

    def __init__(self, app: Any, local_only: bool):
        self.app, self.local_only = app, local_only

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers") or []}
        host = headers.get("host", "")
        name = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if ":" in host else host
        if self.local_only and name.lower() not in LOCAL:
            return await _fail(400, "bad_request", "this service only answers on this computer",
                               "Start it with: extractai serve --host 0.0.0.0")(scope, receive, send)
        if scope["method"] == "POST" and "json" not in headers.get("content-type", ""):
            return await _fail(415, "bad_request", "send JSON, with the header Content-Type: application/json")(scope, receive, send)
        if int(headers.get("content-length") or 0) > MAX_BODY:
            if headers.get("expect", "").lower() != "100-continue":     # with it, the sender waits for this answer
                await _let_finish(receive)
            return await _fail(413, "too_large", "the request is larger than %d MB" % (MAX_BODY // 1024 ** 2))(scope, receive, send)
        seen = 0

        async def counted() -> Any:
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > MAX_BODY:
                if message.get("more_body"):
                    await _let_finish(receive)
                raise HTTPException(413)
            return message
        await self.app(scope, counted, send)


async def _let_finish(receive: Any) -> None:
    """Takes in the rest of a request that is too large, up to four times the limit, and drops it. A sender that is cut off
    in the middle sees a broken connection instead of the reason."""
    left = 4 * MAX_BODY
    while left > 0:
        message = await receive()
        left -= len(message.get("body", b""))
        if not message.get("more_body"):
            return


def _fail(status: int, code: str, message: str, hint: str = "", credits: int = 0) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **({"hint": hint} if hint else {}),
                                   **({"credits": credits} if credits else {})}}, status)


def create(want: Optional[List[str]] = None, api_key: Optional[str] = None, local_only: bool = True,
           allow_private: bool = False, pool: Optional[Pool] = None) -> FastAPI:
    """The app. want: page types to download when missing, and to load first."""
    cfg = config.load()
    pool = pool or Pool()
    loading = Loading()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = 100    # a waiting page holds a thread
        threading.Thread(target=loading.run, args=(pool, want or []), daemon=True).start()
        yield
        pool.close()

    app = FastAPI(title="extractAI", version=__version__, lifespan=lifespan, redoc_url=None,
                  description="Web pages in, JSON out. Send a `url` (or the `html`) to **POST /v1/parse**.\n\n"
                              "Guides: https://github.com/scrape-do/extractAI/tree/main/docs")
    app.add_middleware(Guard, local_only=local_only)

    def allowed(request: Request) -> None:
        if api_key:
            sent = request.headers.get("authorization", "")
            if not hmac.compare_digest(sent.encode(), ("Bearer " + api_key).encode()):
                raise ReadError("unauthorized", "this service needs its API key", "Send the header Authorization: Bearer <key>")

    @app.exception_handler(ReadError)
    @app.exception_handler(FetchError)
    def refused(_: Request, e: Any) -> JSONResponse:
        return _fail(STATUS.get(e.code, 500), e.code, e.message, e.hint, getattr(e, "credits", 0))

    @app.exception_handler(Exception)
    def unexpected(_: Request, e: Exception) -> JSONResponse:       # the traceback goes to the log
        return _fail(500, "unexpected", config.hide_token("%s: %s" % (type(e).__name__, e)), config.REPORT)

    @app.exception_handler(HTTPException)
    def unknown(request: Request, e: HTTPException) -> JSONResponse:
        if e.status_code == 413:
            return _fail(413, "too_large", "the request is larger than %d MB" % (MAX_BODY // 1024 ** 2))
        return _fail(e.status_code, "bad_request", "this service has no %s %s" % (request.method, request.url.path),
                     "Pages are read with POST /v1/parse. All requests: /docs")

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        first = e.errors()[0]
        if first["type"] == "json_invalid":
            return _fail(400, "bad_request", "the request is not valid JSON")
        where = ".".join(str(x) for x in first["loc"][1:])
        if first["type"] == "extra_forbidden":
            return _fail(400, "bad_request", "there is no setting called %r" % where, "Use: " + ", ".join(PageIn.model_fields))
        return _fail(400, "bad_request", "%s: %s" % (where, first["msg"]) if where else first["msg"])

    @app.post("/v1/parse", response_model=PageOut, response_model_exclude_unset=True, dependencies=[Depends(allowed)],
              summary="Read a page", tags=["pages"])
    def parse(page: PageIn) -> Dict[str, Any]:
        if loading.state == "failed":
            raise ReadError("start_failed", "the service could not start: " + loading.detail, loading.hint)
        if loading.state not in ("loading", "ready"):       # while the other models load, a page needs only its own
            raise ReadError("busy", "the service is %s%s" % (loading.state, ": " + loading.detail if loading.detail else ""),
                            "Try again in a moment. GET /healthz says when it is ready.")
        fetch = config.load()["fetch"] if page.fetch == "auto" else page.fetch
        try:
            return reader.read(pool, page.url, page.html, page.type, fetch, page.render, page.residential, page.country,
                               page.details, cfg["timeout"], allow_private)
        except ValueError as e:                     # an unknown page type
            raise ReadError("bad_request", str(e)) from None

    @app.get("/v1/types", summary="Page types and their fields", tags=["pages"], dependencies=[Depends(allowed)])
    def types() -> Dict[str, Any]:
        return {"types": [{"type": t.name, "title": t.title, "fields": [*t.fields, *config.own_fields(t.name)],
                           "installed": packs.is_installed(t.name)}
                          for t in TYPES], "auto": packs.is_installed(ROUTER) or len(packs.installed()) == 1}

    @app.get("/healthz", summary="Is it ready?", tags=["service"])
    def health() -> JSONResponse:
        body = {"status": loading.state, "version": __version__, "loaded": pool.loaded(), "device": pool.device_in_use()}
        if loading.detail:
            body["detail"] = loading.detail
        return JSONResponse(body, 200 if loading.state == "ready" else 503)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/docs")

    return app
