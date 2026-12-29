"""Autoparser HTTP API + UI.

  cd scrape-ai/autoparser
  ../.venv/Scripts/python.exe server.py [--port 8077] [--host 127.0.0.1]

POST /v1/scrape {url, page_type, mode?}   GET /v1/state   GET /v1/keys/{key}   GET /v1/events (SSE)
POST /v1/reset   POST /v1/settings {name: value} | {"reset": true}   GET /v1/settings
Demo controls: POST /v1/demo/start {urls?, concurrency?, rounds?, delay_ms?, mode?}   POST /v1/demo/stop
               POST /v1/keys/{key}/break {check_next?: true}
UI at /. Laya loads in the background at startup (about 40 s); /v1/scrape waits for it.
"""
import argparse
import asyncio
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fastapi import Body, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from core import events, laya, service, settings, store  # noqa: E402

app = FastAPI(title="autoparser", version="1.0")
UI = os.path.join(HERE, "ui")
app.mount("/ui", StaticFiles(directory=UI), name="ui")
# screenshots of the writer's visual checks (data/shots/<key>/<job>/*.png), read-only
app.mount("/shots", StaticFiles(directory=os.path.join(settings.DATA, "shots"), check_dir=False), name="shots")
BASE = {"url": "http://127.0.0.1:8077"}


@app.on_event("startup")
async def _startup():
    # sync endpoints run in anyio's thread pool (40 by default); live fetches wait on the network, so allow more in flight
    import anyio.to_thread
    anyio.to_thread.current_default_thread_limiter().total_tokens = 128
    store.conn()
    service.load_from_db()
    service.custom.load()
    service._demo["base"] = BASE["url"]
    threading.Thread(target=laya.load, daemon=True, name="laya-load").start()
    events.emit("server.started", mode=settings.get("MODE"), keys=len(service.KEYS))


@app.on_event("shutdown")
def _shutdown():
    service.demo_stop()


@app.get("/")
def index():
    return FileResponse(os.path.join(UI, "index.html"), headers={"cache-control": "no-store"})


@app.get("/playground")
def playground():
    """Parse specific URLs now (ui/playground.html), each one a real POST /v1/scrape."""
    return FileResponse(os.path.join(UI, "playground.html"), headers={"cache-control": "no-store"})


@app.post("/v1/scrape")
def scrape(body: dict = Body(...)):
    url, page_type = body.get("url"), body.get("page_type")
    if not url or not page_type:
        raise HTTPException(400, "url and page_type are required")
    mode = body.get("mode")
    if mode not in (None, "live", "record", "replay"):
        raise HTTPException(400, "mode must be live, record or replay")
    status, out = service.scrape(url, page_type, mode=mode)
    return JSONResponse(out, status_code=status)


@app.get("/v1/state")
def state():
    return service.state()


@app.get("/v1/keys/{key:path}")
def key(key: str):
    d = service.key_detail(key)
    if d is None:
        raise HTTPException(404, "unknown key")
    return JSONResponse(json.loads(json.dumps(d, default=str)))


@app.post("/v1/keys/{key:path}/break")
def break_key(key: str, body: dict = Body(default={})):
    return service.break_parser(key, check_next=body.get("check_next", True))


@app.post("/v1/keys/{key:path}/retry")
def retry_key(key: str):
    return service.retry_key(key)


@app.get("/v1/agent/turns")
def agent_turns():
    from core import agent_brain
    return {"turns": agent_brain.pending()}


@app.post("/v1/reset")
def reset():
    return service.reset()


@app.get("/v1/settings")
def get_settings():
    return {"settings": settings.get(), "defaults": settings.DEFAULTS, "descriptions": settings.DESCRIPTIONS}


@app.post("/v1/settings")
def post_settings(body: dict = Body(...)):
    try:
        if body.get("reset"):
            new = settings.reset_to_defaults()
        else:
            new = settings.update(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    events.emit("settings.changed", changed=sorted(k for k in body if k != "reset"))
    return {"settings": new}


@app.post("/v1/demo/start")
def demo_start(body: dict = Body(default={})):
    return service.demo_start(BASE["url"], urls_file=body.get("urls"), concurrency=body.get("concurrency"),
                              rounds=body.get("rounds"), delay_ms=body.get("delay_ms"), mode=body.get("mode"))


@app.post("/v1/demo/stop")
def demo_stop():
    return service.demo_stop()


# sites added live (core/custom.py): the UI adds one; a coding agent claims pending ones and posts their URLs
@app.post("/v1/custom")
def custom_add(body: dict = Body(...)):
    try:
        return service.custom_add(body.get("input") or body.get("domain") or "", body.get("page_type") or "ecommerce_product")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/v1/custom")
def custom_list():
    return {"sites": [service.custom.public(r) for r in sorted(service.custom.SITES.values(), key=lambda r: -r.get("added_ts", 0))]}


@app.get("/v1/custom/pending")
def custom_pending():
    return {"sites": [service.custom.public(r) for r in service.custom.SITES.values() if r.get("status") == "needs_agent"]}


@app.post("/v1/custom/{rid}/claim")
def custom_claim(rid: str, body: dict = Body(default={})):
    try:
        return service.custom_claim(rid, body.get("who") or "agent")
    except KeyError:
        raise HTTPException(404, "unknown site")


@app.post("/v1/custom/{rid}/urls")
def custom_urls(rid: str, body: dict = Body(...)):
    try:
        return service.custom_urls(rid, body.get("urls") or [], by=body.get("by") or "agent", note=body.get("note") or "")
    except KeyError:
        raise HTTPException(404, "unknown site")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/v1/custom/{rid}/fail")
def custom_fail(rid: str, body: dict = Body(default={})):
    try:
        return service.custom_fail(rid, body.get("why") or "no product pages found")
    except KeyError:
        raise HTTPException(404, "unknown site")


@app.post("/v1/star")
def star(body: dict = Body(...)):
    host = (body.get("host") or "").lower().removeprefix("www.")
    if not host:
        raise HTTPException(400, "host is required")
    service.custom.star(host, bool(body.get("on", True)))
    return {"ok": True, "host": host, "on": bool(body.get("on", True))}


@app.post("/v1/demo/pause")
def demo_pause():
    return service.demo_pause(True)


@app.post("/v1/demo/resume")
def demo_resume():
    return service.demo_pause(False)


@app.get("/v1/requests")
def requests_list(key: str, limit: int = 300, offset: int = 0):
    return JSONResponse(json.loads(json.dumps(service.requests_for(key, min(limit, 1000), offset), default=str)))


@app.get("/v1/requests/{rid}")
def request_one(rid: int):
    d = service.request_detail(rid)
    if d is None:
        raise HTTPException(404, "unknown request")
    return JSONResponse(json.loads(json.dumps(d, default=str)))


@app.get("/v1/events")
async def sse(request: Request, history: int = 60):
    loop = asyncio.get_running_loop()
    qu = asyncio.Queue()
    past = events.subscribe(loop, qu)[-history:]

    async def gen():
        try:
            yield "retry: 2000\n\n"
            for ev in past:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(qu.get(), timeout=15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.unsubscribe(qu)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


def main():
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("AP_PORT", "8077")))
    a = ap.parse_args()
    BASE["url"] = f"http://127.0.0.1:{a.port}"
    os.makedirs(settings.DATA, exist_ok=True)
    with open(os.path.join(settings.DATA, "server.pid"), "w") as f:
        f.write(str(os.getpid()))  # stop with: Stop-Process -Id (Get-Content data/server.pid)
    print(f"autoparser on http://127.0.0.1:{a.port}  (pid {os.getpid()})", flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
