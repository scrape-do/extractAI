"""Public mode's gate (server.py calls handle() for every request when PUBLIC is on; private mode never imports this).

Order: the security headers go on every answer; the open routes (the login page and its assets, robots.txt,
/healthz) need no session; every other route needs the signed session cookie and is on the allowlist below, else 404.
The visitor's own view (/pg/state, /pg/events, /pg/run, the site inspector) is answered here from core/public.py;
the page's static files, /pg/models and the in-page demo's /pg/sites/fold go on to server.py's own routes.
"""
import asyncio
import json
import os
import re
import secrets
import time
import traceback
import urllib.parse

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import public, state

PLAY_INDEX = os.path.join(state.HERE, "ui", "play", "index.html")

CSP = ("default-src 'self'; script-src 'self'{nonce}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")
HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}
ROBOTS = "User-agent: *\nDisallow: /\n"

# open without a session (GET/HEAD): the login page's assets
OPEN_ASSETS = re.compile(r"^/shared/(sdo\.css|fonts/[A-Za-z0-9._-]+\.(ttf|woff2?)|brand/(extractai/)?[A-Za-z0-9._-]+\.(svg|png))$")
# the page's static files (GET/HEAD, with a session): served by server.py's UI routes from playground/ui/
STATIC = re.compile(r"^/(play|shared|_shared)/[A-Za-z0-9._/-]+$")
SITES = re.compile(r"^/pg/sites/[^/]+(/(requests|build|shots))?$")
REQUEST = re.compile(r"^/pg/requests/[^/]+$")
SHOT = re.compile(r"^/pg/inspect/shots/(live|recorded)/[A-Za-z0-9._/-]+$")
MAX_BODY = 4 << 20  # the in-page demo's /pg/sites/fold sends its played events


def _sec(resp, nonce=None):
    for k, v in HEADERS.items():
        resp.headers[k] = v
    resp.headers["Content-Security-Policy"] = CSP.format(nonce=f" 'nonce-{nonce}'" if nonce else "")
    if "cache-control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _j(obj, status=200):
    return JSONResponse(json.loads(state.scrub(json.dumps(obj, ensure_ascii=False, default=str))), status_code=status)


def _err(status, msg):
    return _j({"detail": msg, "error": msg}, status)


def _cookie(resp, value, max_age):
    secure = public.CFG.get("PG_COOKIE_SECURE", True)
    resp.set_cookie(public.cookie_name(), value, max_age=max_age, path="/", httponly=True, secure=secure,
                    samesite="lax")  # no Domain: the cookie stays on this host (the __Host- prefix enforces it)


def _same_origin(request):
    """A POST must come from this page. A browser says where a request comes from: Sec-Fetch-Site (set by the browser,
    no page script can change it) must be same-origin; with Referrer-Policy no-referrer a form's Origin is "null", so
    the Origin header, when it names a host, must name this one (the Host header, the proxy's X-Forwarded-Host when
    the connection comes from the proxy, or one of PG_PUBLIC_HOSTS). A client that sends neither is not a browser."""
    sfs = (request.headers.get("sec-fetch-site") or "").lower()
    origin = request.headers.get("origin")
    if sfs and sfs not in ("same-origin", "none"):
        return False
    if not origin or origin == "null":
        return origin is None or sfs == "same-origin"
    o = (urllib.parse.urlsplit(origin).netloc or "").lower()
    ok = {(request.headers.get("host") or "").lower()}
    ok |= {h.strip().lower() for h in public.CFG.get("PG_PUBLIC_HOSTS", "").split(",") if h.strip()}
    if request.client and public.trusted_proxy(request.client.host) and request.headers.get("x-forwarded-host"):
        ok.add(request.headers["x-forwarded-host"].split(",")[0].strip().lower())
    return o in ok


_THREADS = {"set": False}


async def handle(request, call_next):
    if not _THREADS["set"]:  # dozens of visitors at once: more threads for the sync routes (anyio's default is 40)
        import anyio
        anyio.to_thread.current_default_thread_limiter().total_tokens = 128
        _THREADS["set"] = True
    try:
        resp = await _handle(request, call_next)
    except Exception as e:  # never a stack trace in an answer; the log gets the type only (scrubbed)
        public.log_line("error", path=request.url.path[:80], error=type(e).__name__)
        try:
            traceback.print_exc()
        except Exception:
            pass
        resp = _err(500, "internal error")
    nonce = getattr(request.state, "nonce", None)
    return _sec(resp, nonce)


BODY_CAP = {"/login": 4096, "/logout": 4096, "/pg/run": 512 * 1024, "/pg/run/stop": 4096, "/pg/sites/fold": MAX_BODY}


async def _handle(request, call_next):
    path, method = request.url.path, request.method.upper()
    if method not in ("GET", "HEAD", "POST"):
        return _err(405, "method not allowed")
    if method == "POST":
        if not _same_origin(request):
            return _err(403, "cross-site request refused")
        # the body's size is known before it is read: a POST without Content-Length, or over its route's cap, is refused
        cl = request.headers.get("content-length")
        if cl is None and request.headers.get("transfer-encoding"):
            return _err(411, "send a Content-Length")
        try:
            n = int(cl or 0)
        except ValueError:
            return _err(400, "bad Content-Length")
        if n > BODY_CAP.get(path, 4096):
            return _err(413, "the request is too large")
    # ---- open routes
    if path == "/robots.txt" and method in ("GET", "HEAD"):
        return PlainTextResponse(ROBOTS)
    if path == "/healthz" and method in ("GET", "HEAD"):
        return _j({"ok": True})
    if path == "/login":
        if method == "POST":
            return await _login(request)
        if _session(request):
            return RedirectResponse("/", status_code=303)
        return HTMLResponse(public.login_html())
    if OPEN_ASSETS.match(path) and method in ("GET", "HEAD"):
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp
    # ---- everything else needs the session
    sess = _session(request)
    if not sess:
        if path.startswith("/pg/"):
            return _err(401, "sign in first")
        if method in ("GET", "HEAD") and (path == "/" or STATIC.match(path)):
            return RedirectResponse("/login", status_code=303)
        return _err(404, "not found")
    vid = sess["vid"]
    public.visitor(vid)
    if path == "/logout" and method == "POST":
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(public.cookie_name(), path="/", secure=public.CFG.get("PG_COOKIE_SECURE", True),
                           httponly=True, samesite="lax")
        return resp
    if path == "/" and method in ("GET", "HEAD"):
        return await _page(request)
    if path in ("/play", "/play/", "/play/index.html"):  # the page itself only at / (its public form)
        return RedirectResponse("/", status_code=303)
    if path == "/play/tooltips.json" and method in ("GET", "HEAD"):  # the map's tooltips, with public mode's words
        with open(os.path.join(state.HERE, "ui", "play", "tooltips.json"), encoding="utf-8") as f:
            return _j(public.tooltips_json(f.read()))
    if STATIC.match(path) and method in ("GET", "HEAD") and ".." not in path:
        return await call_next(request)
    if not path.startswith("/pg/"):
        return _err(404, "not found")
    return await _api(request, call_next, path, method, vid)


def _session(request):
    return public.read_session(request.cookies.get(public.cookie_name()))


async def _login(request):
    ip = public.client_ip(request.client.host if request.client else "", request.headers)
    wait = public.LOGIN.locked_for(ip)
    if wait:
        public.log_line("login", outcome="locked")
        return HTMLResponse(public.login_html(f"Too many wrong passwords from your network. Try again in "
                                              f"{max(1, round(wait / 60))} minutes."), status_code=429)
    if not public.LOGIN.begin(ip):  # one sign-in at a time per address: no parallel guessing before the lockout
        return HTMLResponse(public.login_html("One sign-in at a time, please. Try again in a moment."), status_code=429)
    try:
        body = await request.body()
        if len(body) > 4096:
            return HTMLResponse(public.login_html("That password is not right."), status_code=400)
        form = urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
        pw = (form.get("password") or [""])[0]
        ok = await run_in_threadpool(public.check_password, pw, public.secret("DEMO_PASSWORD_HASH"))
        if not ok:
            public.LOGIN.failed(ip)
    finally:
        public.LOGIN.end(ip)
    if not ok:
        public.log_line("login", outcome="wrong")
        return HTMLResponse(public.login_html("That password is not right."), status_code=401)
    value, payload = public.make_session()
    public.log_line("login", outcome="ok")
    resp = RedirectResponse("/", status_code=303)
    _cookie(resp, value, payload["exp"] - payload["iat"])
    return resp


async def _page(request):
    nonce = secrets.token_urlsafe(18)
    request.state.nonce = nonce
    with open(PLAY_INDEX, encoding="utf-8") as f:
        raw = f.read()
    return HTMLResponse(public.page_html(raw, nonce), headers={"Cache-Control": "no-store"})


def _qs(request, name, default=None):
    v = request.query_params.get(name)
    return default if v is None else v


async def _api(request, call_next, path, method, vid):
    if path == "/pg/state" and method == "GET":
        return _j(public.state_view(vid))
    if path == "/pg/events/recent" and method == "GET":
        try:
            n = max(1, min(int(_qs(request, "n", 200)), 1000))
        except ValueError:
            n = 200
        return _j(public.recent(vid, n))
    if path == "/pg/events" and method == "GET":
        return _events(request, vid)
    if path == "/pg/run" and method == "POST":
        return await _run(request, vid)
    if path == "/pg/run/stop" and method == "POST":
        return _j({"stopped": public.stop_visitor(vid)})
    if path == "/pg/config" and method == "GET":
        return _j(public.public_config_view())
    if path == "/pg/health" and method == "GET":
        return await run_in_threadpool(_health)
    if path == "/pg/models" and method == "GET":
        return await call_next(request)
    if path == "/pg/sites/fold" and method == "POST":
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _err(413, "too many events")
        return await call_next(request)
    if method == "GET" and (path == "/pg/sites" or SITES.match(path) or REQUEST.match(path)):
        return await run_in_threadpool(_inspector, request, path, vid)
    if method == "GET" and SHOT.match(path):
        rel = path[len("/pg/inspect/shots/"):]
        if ".." in rel.split("/") or not public.shot_allowed(vid, path):
            return _err(404, "no such screenshot")
        src, _, p = rel.partition("/")
        from . import site_inspector
        return await run_in_threadpool(site_inspector.inspect_shot, src, p)
    return _err(404, "not found")


def _health():
    out = {"ready": True, "mock": public.MOCK, "public": True, "name": public.product_name(), "note": None,
           "mode": "mock" if public.MOCK else "remote" if public.REMOTE else "in-process"}
    if not public.MOCK:
        from . import live
        h = live.health()
        out.update({k: h.get(k) for k in ("models_loaded", "loading", "device", "max_loaded")})
    out["queue"] = {"waiting": len(public.QUEUE), "running": len(public.RUNNING)}
    return _j(out)


def _inspector(request, path, vid):
    from fastapi import HTTPException
    from . import site_inspector as si
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
    q = request.query_params
    try:
        if path == "/pg/sites":
            resp = si.sites()
        elif parts[1] == "requests":
            resp = si.request_detail(parts[2], q.get("source"))
        elif len(parts) == 3:
            resp = si.site(parts[2], q.get("source"))
        elif parts[3] == "requests":
            def num(n, d):
                try:
                    return int(q.get(n, d))
                except ValueError:
                    return d
            resp = si.site_requests(parts[2], q.get("key"), q.get("route"), num("limit", 500), num("offset", 0),
                                    q.get("source"), q.get("recent") in ("1", "true"))
        elif parts[3] == "build":
            resp = si.site_build(parts[2], q.get("key"), q.get("source"))
        else:
            resp = si.site_shots(parts[2], q.get("source"))
    except HTTPException as e:
        return _err(e.status_code if e.status_code in (400, 404) else 404, "not found" if e.status_code != 400 else e.detail)
    data = json.loads(resp.body)
    out = public.inspector_filter(path, data, vid)
    if out is None:
        return _err(404, "not found")
    return _j(out)


def _events(request, vid):
    try:
        since = int(request.query_params["since"]) if "since" in request.query_params else None
    except ValueError:
        since = None
    loop = asyncio.get_running_loop()
    qu, back = public.subscribe(vid, loop, since)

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
            public.unsubscribe(vid, qu)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _run(request, vid):
    body = await request.body()
    if len(body) > BODY_CAP["/pg/run"]:
        return _err(413, "the list is too long")
    try:
        b = json.loads(body or b"{}")
    except ValueError:
        return _err(400, "the body must be JSON")
    if not isinstance(b, dict):
        return _err(400, "the body must be a JSON object")
    urls = b.get("urls") or []
    cap = public.CFG.get("PG_PUBLIC_MAX_URLS", 100)
    if not isinstance(urls, list) or not urls or any(not isinstance(u, str) for u in urls):
        return _err(400, "add at least one URL")
    if len(urls) > cap:
        return _err(400, f"one run takes up to {cap} URLs: split the list")
    repeat = b.get("repeat") or 1
    rmax = public.CFG.get("PG_PUBLIC_MAX_REPEAT", 10)
    if not isinstance(repeat, int) or isinstance(repeat, bool) or not 1 <= repeat <= rmax:
        return _err(400, f"repeat must be 1 to {rmax}")
    pt = b.get("page_type") or "auto"
    ids = [m["id"] for m in state.MODELS if m["kind"] != "router"]
    if pt != "auto" and pt not in ids:
        return _err(400, f"page_type must be auto or one of {ids}")
    if pt == "reviews":
        return _err(400, "reviews are not in this demo yet")
    if pt != "auto" and not public.MOCK and not await run_in_threadpool(public.type_live, pt):
        return _err(400, f"{public.type_name(pt)}: not in this demo yet")
    clean = []
    for u in urls:
        try:
            clean.append(await run_in_threadpool(public.check_url, u))
        except public.Refused as e:
            shown = u if len(u) <= 80 else u[:77] + "..."
            return _err(e.status, f"{shown}: {e}")
    seen, uniq = set(), []
    for u in clean:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    job = public.Job(vid, uniq, pt, repeat)
    q = public.submit(job)
    public.log_line("run", pages=len(uniq) * repeat, sites=len({urllib.parse.urlsplit(u).hostname for u in uniq}),
                    type=pt, position=q["position"])
    return _j({"run_id": job.id, "mock": public.MOCK, "requests": len(uniq) * repeat, "queued": q["ahead"] > 0,
               "position": q["position"], "ahead": q["ahead"],
               "note": "mock mode: the recorded run plays (the URLs sent are not fetched)" if public.MOCK else None})
