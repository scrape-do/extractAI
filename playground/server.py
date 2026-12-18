"""Laya playground: a local server over minimal/ (the models, the autoparser path) for the page UIs in playground/ui/.

  python playground/server.py [--port 8765] [--mock] [--host 127.0.0.1] [--ui <name>]

--mock: no models, no keys, no network. /pg/run plays a fixture run (core/mock.py: three made-up shops by default,
PG_FIXTURE=real for the run assembled from stored pages of three real shops), /pg/parse answers from the fixture's
samples, /pg/llm/test answers without calling anyone (marked "simulated": true).
Live (no --mock): the router and the 12 models load on first use (core/live.py), /pg/run goes through minimal's tier-2
autoparser path, the parser writer calls the provider chosen in the config with the key the user pasted.

Pages: every folder playground/ui/<name>/ with an index.html is served at /<name>/ (core/uis.py); / opens the default
UI (env PLAYGROUND_UI or --ui, else a ui.json that says "default": true), else the repo's page playground/ui/play/
(the 2D map and the 3D scene, ?view=2d|3d), served at / itself.

The contract: playground/API.md. Fields may be added, never renamed.
"""
import argparse
import asyncio
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fastapi import Body, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse  # noqa: E402,E501

from core import mock, state  # noqa: E402

VERSION = "0.1.0"
MOCK = os.environ.get("PG_MOCK", "0") == "1"
LIVE = None  # core.live, imported only in live mode (it pulls in minimal/ and torch)
PUBLIC = False  # public mode (--public or PG_PUBLIC=1): core/public.py, behind the gate below; off = private mode

app = FastAPI(title="Laya playground", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def public_gate(request: Request, call_next):
    """Public mode only: the password, the route allowlist, one visitor's view, the security headers
    (core/public_routes.py). Private mode passes straight through."""
    if not PUBLIC:
        return await call_next(request)
    from core import public_routes
    return await public_routes.handle(request, call_next)


def _json(obj, status=200):
    return JSONResponse(json.loads(state.scrub(json.dumps(obj, ensure_ascii=False, default=str))), status_code=status)


def _live():
    global LIVE
    if LIVE is None:
        from core import live
        LIVE = live
    return LIVE


# ---------------------------------------------------------------- health, models, config, keys

@app.get("/pg/health")
def health():
    if MOCK:
        try:
            live_info = _live().live_status()  # what live mode would need (light: no engine, no torch)
        except Exception as e:  # noqa: BLE001 - a broken serving.json must not take mock mode down
            live_info = {"problems": [state.scrub(f"live mode cannot read models/serving.json: {e}")[:200]]}
        return _json({"ready": True, "mock": True, "models_loaded": [], "device": "none (mock)", "version": VERSION,
                      "fixtures": [os.path.basename(p) for p in mock.fixture_runs()], "live": live_info})
    return _json({**_live().health(), "mock": False, "version": VERSION})


@app.get("/pg/models")
def models():
    cfg = state.get_config()
    loaded = set() if MOCK else set(_live().loaded())
    out = []
    for m in state.MODELS:
        enabled = cfg["router"]["enabled"] if m["id"] == "router" else cfg["models"].get(m["id"], True)
        if m["id"] == "router":
            enabled = enabled and cfg["models"].get("router", True)
        row = {**m, "enabled": bool(enabled), "loaded": m["id"] in loaded}
        if not MOCK:
            row.update(_live().model_info(m["id"]))
        out.append(row)
    return _json(out)


@app.get("/pg/config")
def get_config():
    return _json(state.public_config())


@app.post("/pg/config")
def post_config(body: dict = Body(...)):
    try:
        if body.get("reset") is True:
            state.reset_config()
        else:
            state.update_config({k: v for k, v in body.items() if k != "reset"})
    except state.ConfigError as e:
        raise HTTPException(400, str(e))
    if not MOCK:
        _live().on_config(state.get_config())
    return _json(state.public_config())


@app.post("/pg/keys")
def post_key(body: dict = Body(...)):
    provider, key = body.get("provider"), body.get("key")
    try:
        masked = state.set_key(provider, key)
    except state.ConfigError as e:
        raise HTTPException(400, str(e))
    return _json({"provider": provider, "masked": masked})


@app.delete("/pg/keys/{provider}")
def delete_key(provider: str):
    try:
        state.delete_key(provider)
    except state.ConfigError as e:
        raise HTTPException(400, str(e))
    return _json({"provider": provider, "masked": None})


@app.post("/pg/llm/test")
def llm_test(body: dict = Body(default={})):
    cfg = state.get_config()
    provider = body.get("provider") or cfg["llm"]["provider"]
    if provider not in state.PROVIDERS:
        raise HTTPException(400, f"provider must be one of {list(state.PROVIDERS)}")
    model = body.get("model") or cfg["llm"]["models"].get(provider)
    if MOCK:
        has = provider == "local" or bool(state.read_key(provider))
        return _json({"ok": has, "provider": provider, "model": model, "latency_ms": 412 if has else None,
                      "error": None if has else f"no {provider} key stored (POST /pg/keys)", "mock": True,
                      "simulated": True, "note": "demo: no call made"})
    from core import providers
    return _json(providers.test(provider, cfg, model=model, base_url=body.get("base_url")))


# ---------------------------------------------------------------- parse, run, state, events

@app.post("/pg/parse")
def parse(body: dict = Body(...)):
    url, html, page_type = body.get("url"), body.get("html"), body.get("page_type") or "auto"
    if not url or not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise HTTPException(400, "url (http or https) is required")
    if html is not None and not isinstance(html, str):
        raise HTTPException(400, "html must be a string")
    if page_type != "auto" and page_type not in state.MODEL_IDS[:-1]:
        raise HTTPException(400, f"page_type must be auto or one of {state.MODEL_IDS[:-1]}")
    cfg = state.get_config()
    if MOCK:
        return _json(mock.parse(url, page_type, cfg["router"]["enabled"], cfg["models"]))
    try:
        return _json(_live().parse(url, html=html, page_type=page_type, cfg=cfg))
    except _live().Refused as e:
        raise HTTPException(e.status, str(e))
    except Exception as e:  # a model or engine failure: say what failed, never a key
        raise HTTPException(500, state.scrub(f"parse failed: {type(e).__name__}: {e}")[:400])


@app.post("/pg/run")
def run(body: dict = Body(default={})):
    urls = body.get("urls") or []
    if not isinstance(urls, list) or any(not isinstance(u, str) for u in urls):
        raise HTTPException(400, "urls must be a list of URLs")
    repeat = body.get("repeat") or 1
    if not isinstance(repeat, int) or not 1 <= repeat <= 1000:
        raise HTTPException(400, "repeat must be 1 to 1000")
    page_type = body.get("page_type") or "auto"
    if page_type != "auto" and page_type not in state.MODEL_IDS[:-1]:
        raise HTTPException(400, f"page_type must be auto or one of {state.MODEL_IDS[:-1]}")
    cfg = state.get_config()
    run_id = f"run-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    if MOCK or cfg["fetch"]["mode"] == "replay" and body.get("replay", MOCK):
        state.TALLY.reset()
        state.BUS.emit("run.reset", {"why": "new replay"}, run_id=run_id)
        n = mock.PLAYER.start(run_id, speed=float(body.get("speed") or cfg["replay"]["speed"]),
                              loop=bool(body.get("loop", cfg["replay"]["loop"])))
        return _json({"run_id": run_id, "mock": True, "requests": n,
                      "note": "mock mode: the recorded run plays (the URLs sent are not fetched)"})
    if not urls:
        raise HTTPException(400, "urls is empty")
    try:
        n = _live().start_run(run_id, urls, page_type, repeat, cfg)
    except _live().Refused as e:
        raise HTTPException(e.status, str(e))
    return _json({"run_id": run_id, "mock": False, "requests": n})


@app.post("/pg/run/stop")
def run_stop():
    stopped = False
    if mock.PLAYER.running:
        stopped = mock.PLAYER.stop()
    if not MOCK and LIVE is not None:
        stopped = LIVE.stop_run() or stopped
    return _json({"stopped": stopped})


@app.get("/pg/state")
def get_state():
    v = state.TALLY.view()
    v["running"] = mock.PLAYER.running or (not MOCK and LIVE is not None and LIVE.running())
    v["run_id"] = mock.PLAYER.run_id if MOCK else (LIVE.current_run() if LIVE else None)
    v["mock"] = MOCK
    if not MOCK and LIVE is not None:
        v.update(LIVE.state_extra())
    return _json(v)


@app.post("/pg/reset")
def reset():
    if mock.PLAYER.running:
        mock.PLAYER.stop()
    if not MOCK and LIVE is not None:
        LIVE.reset()
    state.TALLY.reset()
    state.BUS.clear()
    state.BUS.emit("run.reset", {"why": "reset"})
    return _json({"ok": True})


@app.get("/pg/events")
async def events(request: Request, since: int | None = None):
    loop = asyncio.get_running_loop()
    qu, back = state.BUS.subscribe(loop, since)

    async def gen():
        try:
            yield "retry: 2000\n\n"
            for ev in back:
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(qu.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            state.BUS.unsubscribe(qu)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/pg/events/recent")
def events_recent(n: int = 200):
    return _json(state.BUS.recent(max(1, min(n, 1000))))


# ---------------------------------------------------------------- pages

# Every folder playground/ui/<name>/ with an index.html is a UI, served at /<name>/ (core/uis.py). The default UI
# (env PLAYGROUND_UI or PG_UI, the file ui/DEFAULT, a ui.json that says "default": true, else the repo's own page,
# core/uis.REPO_DEFAULT) opens at /: the repo's page is served at / itself, another UI is a redirect to /<name>/ that
# keeps the query. ui/shared/ (the page's common assets) is served at /shared/. The designs before 18 Dec redirect:
# /v1/ -> /?view=2d, /v3/ -> /?view=3d, /v2/ -> / (their query kept).

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".ico": "image/x-icon",
         ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf", ".txt": "text/plain",
         ".md": "text/markdown; charset=utf-8", ".map": "application/json", ".webm": "video/webm", ".mp4": "video/mp4"}
NO_CACHE = {"Cache-Control": "no-cache"}  # a refresh always gets the newest file of a UI


LEGACY = {"v1": {"view": "2d"}, "v3": {"view": "3d"}, "v2": {}}  # the designs before 18 Dec: /v1/ -> /?view=2d ...


def _with_query(path, request, extra=None):
    """path plus the request's query string, with extra parameters set: an address keeps what the caller sent."""
    from urllib.parse import parse_qsl, urlencode
    q = [(k, v) for k, v in parse_qsl(request.url.query, keep_blank_values=True) if not (extra and k in extra)]
    q += list((extra or {}).items())
    return path + ("?" + urlencode(q) if q else "")


def _page_at_root(name):
    """The repo's own page, served at / itself (its files are linked as /<name>/...)."""
    from core import uis
    f = uis.resolve(name, "index.html")
    if not f:
        raise HTTPException(404, f"playground/ui/{name}/ has no index.html")
    return FileResponse(f, media_type=TYPES[".html"], headers=NO_CACHE)


@app.get("/pg/uis")
def get_uis():
    from core import uis
    dflt, why = uis.default_ui()
    return _json({"default": dflt, "why": why, "uis": [{k: u[k] for k in ("name", "title", "description", "url",
                                                                         "default")} for u in uis.list_uis()]})


@app.get("/pg/skill")
def get_skill():
    p = os.path.join(HERE, "skills", "parser-writer", "SKILL.md")
    try:
        with open(p, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        raise HTTPException(404, "the parser writer's SKILL.md is missing")
    return _json({"name": "parser-writer", "path": "playground/skills/parser-writer/SKILL.md", "text": text})


@app.get("/", response_class=HTMLResponse)
def root(request: Request):
    from core import uis
    dflt, _ = uis.default_ui()
    name = dflt or uis.REPO_DEFAULT
    if name and name == uis.REPO_DEFAULT:
        return _page_at_root(name)
    if name:
        return RedirectResponse(_with_query(f"/{name}/", request), status_code=307)
    raise HTTPException(404, "no page: playground/ui/ has no UI folder")


@app.get("/ui", include_in_schema=False)
@app.get("/ui/", include_in_schema=False)
def ui_list(request: Request):
    return RedirectResponse(_with_query("/", request), status_code=307)  # one page now; /pg/uis lists the UI folders


SHOT_DIRS = {"demo": os.path.join(HERE, "fixtures", "shots"), "live": os.path.join(state.DATA, "shots")}


@app.get("/pg/shots/{group}/{name}")
def shot(group: str, name: str):
    base = SHOT_DIRS.get(group)
    if not base or "/" in name or "\\" in name or ".." in name or \
            not name.lower().endswith((".png", ".jpg", ".webp", ".svg")):
        raise HTTPException(404, "no such screenshot")
    p = os.path.join(base, name)
    if not os.path.isfile(p):
        raise HTTPException(404, "no such screenshot")
    return FileResponse(p, media_type=TYPES.get(os.path.splitext(name)[1].lower()))


# ---- lane I: the site inspector (core/site_inspector.py): /pg/sites..., /pg/requests/{id}, /pg/inspect/shots/... ----
from core import site_inspector  # noqa: E402  (never core/inspect.py: core/switches.py runs with core/ on sys.path)
app.include_router(site_inspector.router)
# ---- end lane I ----


# ---------------------------------------------------------------- UI folders: catch-all, keep these two routes LAST
# They match every path not matched above (FastAPI tries routes in the order they are registered): put every other
# route, /pg/... included, ABOVE this line. /shared/ and /_shared/ (asset folders) are served by ui_file below.

@app.api_route("/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def ui_slash(name: str, request: Request):
    from core import uis
    if uis.resolve(name, "") or name in uis.ASSET_DIRS:
        return RedirectResponse(_with_query(f"/{name}/", request), status_code=307)
    if name in LEGACY:
        return RedirectResponse(_with_query("/", request, LEGACY[name]), status_code=307)
    raise HTTPException(404, "not found")


@app.api_route("/{name}/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def ui_file(name: str, path: str, request: Request):
    from core import uis
    if name == "ui":  # /ui/<name>/... is the same UI as /<name>/...
        name, _, path = path.partition("/")
        if not _ and uis.resolve(name, ""):
            return RedirectResponse(_with_query(f"/ui/{name}/", request), status_code=307)
    f = uis.resolve(name, path)
    if not f and name in LEGACY and path in ("", "index.html"):  # an old design's address: the one page, same query
        return RedirectResponse(_with_query("/", request, LEGACY[name]), status_code=307)
    if not f:
        raise HTTPException(404, "not found")
    ext = os.path.splitext(f)[1].lower()
    return FileResponse(f, media_type=TYPES.get(ext, "application/octet-stream"), headers=NO_CACHE)


def main():
    global MOCK, PUBLIC
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PG_PORT", "8765")))
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--ui", help="the UI that opens at / (a folder name under playground/ui/)")
    ap.add_argument("--public", action="store_true", help="the public demo (core/public.py): password, one visitor's "
                                                          "view, Scrape.do fetches, locked settings")
    a = ap.parse_args()
    MOCK = a.mock or MOCK
    PUBLIC = a.public or os.environ.get("PG_PUBLIC", "0") == "1"
    if a.ui:
        os.environ["PLAYGROUND_UI"] = a.ui
    os.environ["PG_MOCK"] = "1" if MOCK else "0"
    os.makedirs(state.DATA, exist_ok=True)
    with open(os.path.join(state.DATA, f"server-{a.port}.pid"), "w") as f:
        f.write(str(os.getpid()))
    if PUBLIC:
        from core import public
        public.configure()
        public.protect_output()
        os.environ.pop("PLAYGROUND_UI", None)
        os.environ.pop("PG_UI", None)  # public mode serves the repo's page only
        names = public.enable(mock=MOCK)
        print(f"{public.product_name()} public demo on http://{a.host}:{a.port}/  ({'mock' if MOCK else 'remote' if public.REMOTE else 'live'} "
              f"mode, pid {os.getpid()}; secrets: {', '.join(names)})", flush=True)
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=3, server_header=False,
                    proxy_headers=False, date_header=False)
        return
    from core import uis
    dflt, why = uis.default_ui()
    names = ", ".join(u["name"] for u in uis.list_uis()) or "none"
    print(f"Laya playground on http://{a.host}:{a.port}/  ({'mock' if MOCK else 'live'} mode, pid {os.getpid()})\n"
          f"  UIs: {names}; opens at /: {dflt or uis.REPO_DEFAULT} ({why}); the UI list: http://{a.host}:{a.port}/pg/uis",
          flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=3, server_header=False)


if __name__ == "__main__":
    main()
