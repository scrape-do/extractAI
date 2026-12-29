"""Public mode (core/public.py, core/public_routes.py): the password gate, the route allowlist, visitors kept apart,
URL checks, secrets scrubbed on every path, the locked config, noindex and the security headers. No network: DNS
answers are stubbed, the runs are mock-mode replays or a stub runner.

  .venv/Scripts/python.exe -m pytest playground/tests/test_public.py -q
"""
import json
import os
import re
import threading
import time

import pytest

from conftest import DATA

TOKEN = "sdo0123456789abcdef0123456789abcdTOKEN"   # fake: the shape of a Scrape.do token
LLMKEY = "rpa_FAKEKEY0123456789ABCDEFGHIJKLMNOP"
LAYAKEY = "rpa_FAKELAYA0123456789ABCDEFGHIJKLMN"
SESSION = "test-session-secret-0123456789abcdef0123456789"
PASSWORD = "maple-river-candle-47"
BASE = "https://testserver"


@pytest.fixture()
def pub(monkeypatch, tmp_path):
    """Public mode in mock mode on the app, with a secrets file; everything restored afterwards."""
    import server
    from core import public, state
    saved_update, saved_listeners = state.update_config, list(state.BUS.listeners)
    sec = tmp_path / "secrets.env"
    sec.write_text(f"SCRAPE_DO_TOKEN={TOKEN}\nDEMO_LLM_KEY={LLMKEY}\nDEMO_LAYA_KEY={LAYAKEY}\n"
                   f"DEMO_PASSWORD_HASH={public.hash_password(PASSWORD)}\nDEMO_SESSION_SECRET={SESSION}\n",
                   encoding="utf-8")
    os.chmod(sec, 0o600)
    env = {"PG_SECRETS_FILE": str(sec), "PG_PUBLIC_LOG": str(tmp_path / "requests.log"), "PG_LOGIN_FAILS": "3",
           "PG_PUBLIC_EXAMPLES": str(tmp_path / "examples.json"), "PG_PUBLIC_RUN_WORKERS": "2"}
    (tmp_path / "examples.json").write_text(json.dumps({"examples": [
        {"label": "Product", "type": "auto", "site": "shop.example.org",
         "urls": ["https://shop.example.org/p/1", "https://shop.example.org/p/2"]}]}), encoding="utf-8")
    public.configure(env)
    monkeypatch.setattr(public, "resolve_public", lambda host, timeout=4.0: not host.endswith("private-dns.org"))
    public.LOGIN.reset()
    public.enable(mock=True)
    server.PUBLIC, server.MOCK = True, True
    yield public
    from core import mock
    mock.PLAYER.stop()
    for j in list(public.QUEUE):
        public.QUEUE.remove(j)
    for j in list(public.RUNNING.values()):
        j.stop.set()
    t0 = time.time()
    while public.RUNNING and time.time() - t0 < 10:
        time.sleep(0.1)
    server.PUBLIC = False
    public.ENABLED = False
    public.VIS.clear()
    public.RUN_OWNER.clear()
    public.SECRETS.clear()
    state.update_config = saved_update
    state.BUS.listeners[:] = saved_listeners
    state._config = None
    state._EXTRA_SECRETS.clear()
    state._TOKEN_PARAM = None


def client():
    import server
    from fastapi.testclient import TestClient
    return TestClient(server.app, base_url=BASE, follow_redirects=False)


def signed_in(pub):
    c = client()
    r = c.post("/login", data={"password": PASSWORD}, headers={"Origin": BASE})
    assert r.status_code == 303 and r.headers["location"] == "/"
    return c


# ---------------------------------------------------------------- the password and the session

def test_password_hash_and_check():
    from core import public
    h = public.hash_password("abc-def-ghi-12")
    assert h.startswith("scrypt$") and "abc" not in h
    assert public.check_password("abc-def-ghi-12", h)
    assert not public.check_password("abc-def-ghi-13", h)
    assert not public.check_password("", h) and not public.check_password(None, h)
    for bad in ("", "plain", "scrypt$1$1$1$x$y", "md5$16384$8$1$AAAA$BBBB", h.replace("scrypt", "bcrypt"),
                "scrypt$999999999$8$1$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAA"):
        assert not public.check_password("abc-def-ghi-12", bad)


def test_make_password_is_typeable():
    from core import public
    for _ in range(50):
        pw = public.make_password()
        assert re.fullmatch(r"[a-z]+-[a-z]+-[a-z]+-\d\d", pw), pw
    assert len(set(public.WORDS)) >= 400


def test_session_sign_verify_tamper_expire(pub):
    v, p = pub.make_session(now=1000)
    assert pub.read_session(v, now=1001)["vid"] == p["vid"]
    assert re.fullmatch(r"[0-9a-f]{32}", p["vid"])
    assert pub.read_session(v, now=p["exp"] + 1) is None                 # expired
    body, sig = v.rsplit(".", 1)
    forged = json.loads(pub._unb64(body))
    forged["vid"] = "0" * 32
    assert pub.read_session(pub._b64(json.dumps(forged).encode()) + "." + sig, now=1001) is None
    assert pub.read_session(v[:-2] + ("AA" if v[-2:] != "AA" else "BB"), now=1001) is None
    assert pub.read_session("x" * 900) is None and pub.read_session("") is None and pub.read_session(None) is None
    pub.SECRETS["DEMO_SESSION_SECRET"] = "another-secret-entirely-0123456789"
    assert pub.read_session(v, now=1001) is None                         # rotated secret: every session ends


# ---------------------------------------------------------------- the gate

def test_gate_requires_session(pub):
    c = client()
    for path in ("/pg/state", "/pg/events/recent", "/pg/config", "/pg/health", "/pg/models", "/pg/sites"):
        r = c.get(path)
        assert r.status_code == 401, path
    assert c.post("/pg/run", json={"urls": ["https://shop.example.org/p"]}).status_code == 401
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert c.get("/play/view.css").status_code == 303
    assert c.get("/shared/core.js").status_code == 303
    assert c.get("/healthz").json() == {"ok": True}
    assert c.get("/robots.txt").text == "User-agent: *\nDisallow: /\n"
    assert c.get("/shared/sdo.css").status_code == 200                   # the login page's own assets
    assert c.get("/shared/brand/logo.svg").status_code == 200
    for f in ("lockup-light.svg", "lockup-dark.svg", "mark-light.svg", "mark-dark.svg", "mark-light-16.png", "mark-light-32.png"):
        assert c.get(f"/shared/brand/extractai/{f}").status_code == 200, f
    lg = c.get("/login")
    assert lg.status_code == 200 and "extractAI" in lg.text and 'name="robots" content="noindex' in lg.text
    assert "/shared/brand/extractai/lockup-light.svg" in lg.text and "/shared/brand/extractai/mark-light.svg" in lg.text
    assert "<script" not in lg.text


def test_login_cookie_attributes_and_page(pub):
    c = client()
    r = c.post("/login", data={"password": PASSWORD}, headers={"Origin": BASE})
    assert r.status_code == 303
    sc = r.headers["set-cookie"]
    assert sc.startswith("__Host-xai_session=") and "HttpOnly" in sc and "Secure" in sc
    assert "SameSite=lax" in sc or "SameSite=Lax" in sc
    assert "Path=/" in sc and "Domain" not in sc and "Max-Age=604800" in sc
    page = c.get("/")
    assert page.status_code == 200
    h = page.text
    assert "<title>extractAI · Scrape.do</title>" in h and 'class="top-name"' not in h
    assert 'src="/shared/brand/extractai/lockup-light.svg" alt="extractAI"' in h and "lockup-dark.svg" in h
    assert 'href="/shared/brand/extractai/mark-light.svg"' in h and "mark-light-16.png" in h and "mark-light-32.png" in h
    assert '<span class="xai-by">by</span>' in h and 'alt="Scrape.do"' in h
    assert 'name="robots" content="noindex, nofollow"' in h and 'class="pg-public"' in h
    assert re.search(r'id="btn-settings" type="button" hidden', h) and re.search(r'id="btn-reset" type="button" hidden', h)
    assert 'id="pub-examples"' in h and "shop.example.org" in h
    assert "Local playground" not in h and "Laya playground" not in h
    nonce = re.search(r"'nonce-([A-Za-z0-9_-]+)'", page.headers["content-security-policy"]).group(1)
    scripts = re.findall(r"<script([^>]*)>", h)
    assert scripts and all(("src=" in s) or (f'nonce="{nonce}"' in s) for s in scripts)
    assert 'target="_blank"' not in h and "window.open" not in h
    assert c.get("/login").status_code == 303                            # signed in: the login page sends you home


def test_wrong_passwords_lock_the_ip_out(pub):
    c = client()
    for i in range(3):
        r = c.post("/login", data={"password": f"wrong-{i}"}, headers={"Origin": BASE})
        assert r.status_code == 401 and "not right" in r.text and "set-cookie" not in r.headers
    r = c.post("/login", data={"password": PASSWORD}, headers={"Origin": BASE})
    assert r.status_code == 429 and "Too many wrong passwords" in r.text   # locked even for the right one
    pub.LOGIN.reset()
    assert c.post("/login", data={"password": PASSWORD}, headers={"Origin": BASE}).status_code == 303


def test_right_passwords_never_count_toward_a_lockout(pub):
    c = client()
    for _ in range(6):
        assert c.post("/login", data={"password": PASSWORD}, headers={"Origin": BASE}).status_code == 303


def test_lockout_uses_the_proxy_header_only_from_the_proxy(pub):
    pub.CFG["PG_TRUST_PROXY"] = "10.0.0.0/8"
    hdr = {"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": "198.51.100.1, 203.0.113.9"}
    assert pub.client_ip("10.1.2.3", hdr) == "203.0.113.9"
    assert pub.client_ip("192.0.2.50", hdr) == "192.0.2.50"               # not the proxy: headers ignored
    assert pub.client_ip("10.1.2.3", {"x-forwarded-for": "198.51.100.1, 203.0.113.9"}) == "203.0.113.9"
    assert pub.client_ip("10.1.2.3", {"x-forwarded-for": "not-an-ip"}) == "10.1.2.3"


def test_cross_site_posts_refused(pub):
    c = client()
    assert c.post("/login", data={"password": PASSWORD}, headers={"Origin": "https://evil.example.net"}).status_code == 403
    s = signed_in(pub)
    r = s.post("/pg/run", json={"urls": ["https://shop.example.org/p"]}, headers={"Origin": "https://evil.example.net"})
    assert r.status_code == 403


def test_browser_fetch_metadata_decides_same_origin(pub):
    """A form sent from this page with Referrer-Policy no-referrer carries Origin: null; Sec-Fetch-Site tells."""
    c = client()
    ok = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
    assert c.post("/login", data={"password": PASSWORD}, headers=ok).status_code == 303
    for bad in ({"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site", "Origin": "null"},
                {"Sec-Fetch-Site": "same-site", "Origin": "https://other-pod.proxy.example.net"}):
        assert c.post("/login", data={"password": PASSWORD}, headers=bad).status_code == 403, bad


def test_allowlist_everything_else_404(pub):
    c = signed_in(pub)
    for method, path in [("POST", "/pg/config"), ("POST", "/pg/keys"), ("POST", "/pg/llm/test"), ("POST", "/pg/reset"),
                         ("POST", "/pg/parse"), ("GET", "/pg/uis"), ("GET", "/pg/skill"), ("GET", "/pg/shots/demo/a.png"),
                         ("GET", "/v1/"), ("GET", "/v3/"), ("GET", "/ui/"), ("GET", "/ui/play/"), ("GET", "/docs"),
                         ("GET", "/openapi.json"), ("GET", "/pg/inspect/shots/live/x.png"), ("GET", "/pg/nothing"),
                         ("GET", "/pg/inspect/shots/live/../../server.py"), ("GET", "/etc/passwd")]:
        r = c.request(method, path, headers={"Origin": BASE} if method == "POST" else {})
        assert r.status_code == 404, (method, path, r.status_code)
    assert c.request("DELETE", "/pg/keys/openai").status_code == 405
    assert c.request("PUT", "/pg/config").status_code == 405
    assert c.get("/play/index.html").status_code == 303                   # the page is only served at / (public form)
    assert c.get("/play/view.css").status_code == 200 and c.get("/shared/core.js").status_code == 200


def test_security_headers_everywhere(pub):
    c = signed_in(pub)
    anon = client()
    for r in (c.get("/"), c.get("/pg/state"), c.get("/pg/nothing"), c.get("/play/view.css"), anon.get("/login"),
              anon.get("/robots.txt"), anon.get("/healthz"), anon.get("/pg/state"), anon.get("/")):
        h = r.headers
        assert h["strict-transport-security"].startswith("max-age=")
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "no-referrer" and h["x-robots-tag"] == "noindex, nofollow"
        csp = h["content-security-policy"]
        assert "frame-ancestors 'none'" in csp and "default-src 'self'" in csp and "script-src 'self'" in csp
        assert "unsafe-eval" not in csp and "*" not in csp
        assert "server" not in h or "uvicorn" not in h.get("server", "")


# ---------------------------------------------------------------- URLs

@pytest.mark.parametrize("url", [
    "https://shop.example.org/p/1", "http://news.example.com/a?b=c", "https://sub.domain.example.co.uk/x#frag",
    "https://8.8.8.8/x", "https://xn--bcher-kva.example.org/"])
def test_urls_accepted(pub, url):
    out = pub.check_url(url)
    assert out.startswith(("http://", "https://")) and "#" not in out


@pytest.mark.parametrize("url", [
    "ftp://shop.example.org/", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x", "http://127.0.0.1/",
    "http://10.0.0.5/", "http://172.16.3.4/", "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data/",
    "http://100.64.0.1/", "http://[::1]/", "http://[fe80::1]/", "http://0.0.0.0/", "http://localhost/",
    "http://LOCALHOST:80/", "http://app.localhost/", "http://2130706433/", "http://0x7f.1/", "http://127.1/",
    "http://user:pw@shop.example.org/", "http://shop.example.org@127.0.0.1/", "http://shop.example.org:8080/",
    "https://shop.example.org:80/", "http://printer.local/", "http://metadata.google.internal/", "http://intranet/",
    "https://evil.private-dns.org/", "https://shop.example.org/" + "a" * 2100, "https://shop.example.org/a b",
    "http://shop.example/", "https://-bad-.example.org/", ""])
def test_urls_refused(pub, url):
    with pytest.raises(pub.Refused) as e:
        pub.check_url(url)
    assert e.value.status == 400


def test_second_fetches_stay_public(pub):
    assert pub.public_fetch_ok("https://cdn.example.org/a.css") and pub.public_fetch_ok("data:image/png;base64,AA==")
    for u in ("http://127.0.0.1:8000/v1/models", "http://169.254.169.254/", "http://localhost:7681/", "http://10.0.0.1/",
              "http://[::1]/", "https://cdn.example.org:8443/x", "http://evil.private-dns.org/", "gopher://x.org/",
              "ws://127.0.0.1:8888/"):
        assert not pub.public_fetch_ok(u), u


def test_backend_endpoints_are_built_on_the_page_host():
    """The runtime keeps a parser spec's endpoint source (core/backend.py, a second fetch) on the page's own host."""
    from urllib.parse import urlsplit
    from core import live  # noqa: F401  (minimal's backend through the playground's own import)
    m = live.boot()
    from mcore import backend
    page = ('<script>Shopify.country = "US"; Shopify.currency = {"active":"USD"}</script>'
            '<a href="https://evil.example.net/products/x.js">x</a><base href="http://127.0.0.1:8000/">')
    n = 0
    for url in ("https://shop.example.org/products/blue-shoe", "https://shop.example.org/en/products/x?variant=3",
                "https://homes.example.org/listing/AB123/some-street/", "https://blog.example.org/a/b-c"):
        for rec in backend.RECIPES.values():
            ep, _ = rec["build"](url, page, None)
            n += bool(ep)
            if ep:
                assert urlsplit(ep).netloc == urlsplit(url).netloc and urlsplit(ep).scheme == urlsplit(url).scheme
    assert n >= 4 and m and set(backend.RECIPES) == {"shopify", "woocommerce", "union_street_media"}


def test_guarded_fetcher_refuses_private_and_uses_the_server_token(pub, monkeypatch):
    from types import SimpleNamespace
    calls = []

    class FetchError(Exception):
        pass
    fake = SimpleNamespace(FetchError=FetchError, _pg_scrapedo_get=lambda url, extra=None: calls.append(url) or (200, "x", 1),
                           scrapedo_get=None, secret=None)
    pub.guard_fetcher(SimpleNamespace(fetcher=fake))
    assert fake.secret("SCRAPE_DO_TOKEN") == TOKEN and fake.secret("WRITER_API_KEY") is None
    assert fake.scrapedo_get("https://shop.example.org/products/x.js")[0] == 200
    with pytest.raises(FetchError):
        fake.scrapedo_get("http://169.254.169.254/latest")
    assert calls == ["https://shop.example.org/products/x.js"]


def test_screenshot_browser_runs_no_script_and_loads_public_only(pub):
    seen = {}

    class Req:
        def __init__(self, url):
            self.request = type("R", (), {"url": url})()
            self.done = None

        def abort(self):
            self.done = "abort"

        def continue_(self):
            self.done = "continue"

    class Ctx:
        def route(self, pattern, handler):
            seen["handler"] = handler

    class Browser:
        def new_context(self, **k):
            seen["kw"] = k
            return Ctx()
    b = pub._GuardedBrowser(Browser())
    ctx = b.new_context(java_script_enabled=True, viewport={"width": 10, "height": 10})
    assert seen["kw"]["java_script_enabled"] is False
    ctx.route("**/*", lambda r: r.continue_())
    for url, want in (("https://cdn.example.org/a.css", "continue"), ("http://127.0.0.1:8000/v1/models", "abort"),
                      ("http://169.254.169.254/", "abort"), ("http://localhost:7681/ws", "abort")):
        r = Req(url)
        seen["handler"](r)
        assert r.done == want, url


# ---------------------------------------------------------------- visitors kept apart

def _wait(pred, secs=20):
    t0 = time.time()
    while time.time() - t0 < secs:
        if pred():
            return True
        time.sleep(0.2)
    return False


def test_two_visitors_never_see_each_other(pub):
    a, b = signed_in(pub), signed_in(pub)
    r = a.post("/pg/run", json={"urls": ["https://shop.example.org/p/1"]}, headers={"Origin": BASE})
    assert r.status_code == 200, r.text
    run_a = r.json()["run_id"]
    assert _wait(lambda: a.get("/pg/state").json()["sites"]), "A's replay showed no site"
    assert _wait(lambda: a.get("/pg/sites").json()["sites"]), "A's site inspector showed no site"
    sa, sb = a.get("/pg/state").json(), b.get("/pg/state").json()
    hosts_a = {s["host"] for s in sa["sites"]}
    assert hosts_a and sb["sites"] == [] and sb["counters"]["requests"] == 0 and sb["run_id"] is None
    ea, eb = a.get("/pg/events/recent?n=1000").json(), b.get("/pg/events/recent?n=1000").json()
    assert any(e["run_id"] == run_a for e in ea)
    blob = json.dumps(eb)
    assert run_a not in blob and not any(h in blob for h in hosts_a)
    assert {s["host"] for s in a.get("/pg/sites").json()["sites"]} & hosts_a
    sites_b = b.get("/pg/sites").json()
    assert sites_b["sites"] == [] and not any(h in json.dumps(sites_b) for h in hosts_a)
    h = sorted(hosts_a)[0]
    assert a.get(f"/pg/sites/{h}").status_code == 200
    for path in (f"/pg/sites/{h}", f"/pg/sites/{h}/requests", f"/pg/sites/{h}/build", f"/pg/sites/{h}/shots"):
        assert b.get(path).status_code == 404, path
    assert b.post("/pg/run/stop", headers={"Origin": BASE}).json()["stopped"] is False   # B cannot stop A's run
    assert a.post("/pg/run/stop", headers={"Origin": BASE}).json()["stopped"] is True


def test_site_level_events_drop_other_visitors_urls(pub):
    from core import state
    va, vb = pub.visitor("a" * 32), pub.visitor("b" * 32)
    for v, u in ((va, "https://shop.example.org/p/1"), (vb, "https://shop.example.org/p/2")):
        v.add_url(u)
        v.keys.add("shop.example.org|ecommerce_product|/*")
    state.BUS.emit("check.result", {"check": "screenshots", "pages": ["https://shop.example.org/p/1",
                                                                       "https://shop.example.org/p/2"],
                                    "note": "judged https://shop.example.org/p/1 and https://shop.example.org/p/2"},
                   key="shop.example.org|ecommerce_product|/*")
    ea, eb = pub.recent("a" * 32)[-1], pub.recent("b" * 32)[-1]
    assert ea["data"]["pages"] == ["https://shop.example.org/p/1", pub.OTHER]
    assert eb["data"]["pages"] == [pub.OTHER, "https://shop.example.org/p/2"]
    assert "p/2" not in json.dumps(ea) and "p/1" not in json.dumps(eb)
    vc = pub.visitor("c" * 32)
    state.BUS.emit("writer.start", {"reason": "create"}, key="shop.example.org|ecommerce_product|/*")
    assert not pub.recent("c" * 32)                                      # C never ran that site


def test_inspector_answers_hold_only_the_visitors_pages(pub):
    v = pub.visitor("d" * 32)
    v.add_url("https://shop.example.org/p/1")
    build = {"host": "shop.example.org", "keys": [{"samples": [{"url": "https://shop.example.org/p/1"},
                                                               {"url": "https://shop.example.org/p/9"}],
                                                   "jobs": [{"visual": {"pages": [
                                                       {"url": "https://shop.example.org/p/1", "plain": ["/pg/inspect/shots/live/k/j/a-t1.png"]},
                                                       {"url": "https://shop.example.org/p/9", "plain": ["/pg/inspect/shots/live/k/j/b-t1.png"]}]}}]}]}
    out = pub.inspector_filter("/pg/sites/shop.example.org/build", build, "d" * 32)
    blob = json.dumps(out)
    assert "p/9" not in blob and "b-t1.png" not in blob and "a-t1.png" in blob
    assert pub.shot_allowed("d" * 32, "/pg/inspect/shots/live/k/j/a-t1.png")
    assert not pub.shot_allowed("d" * 32, "/pg/inspect/shots/live/k/j/b-t1.png")
    req = {"url": "https://shop.example.org/p/9", "fields": []}
    assert pub.inspector_filter("/pg/requests/7", req, "d" * 32) is None
    assert pub.inspector_filter("/pg/sites/other.example.org", {"host": "other.example.org"}, "d" * 32) is None


# ---------------------------------------------------------------- the queue (no usage limits, one queue)

def test_queue_positions_and_stop(pub, monkeypatch):
    gate = threading.Event()
    started = []

    def runner(job):
        started.append(job.id)
        while not gate.is_set() and not job.stop.is_set():
            time.sleep(0.05)
    monkeypatch.setattr(pub, "RUNNER", runner)
    pub.CFG["PG_PUBLIC_RUN_WORKERS"] = 2
    c = signed_in(pub)
    ids = []
    for i in range(5):
        r = c.post("/pg/run", json={"urls": [f"https://shop.example.org/p/{i}"]}, headers={"Origin": BASE})
        assert r.status_code == 200
        ids.append(r.json())
    assert _wait(lambda: len(started) == 2, 5)
    st = c.get("/pg/state").json()
    assert st["running"] is True and st["queue"]["waiting"] == 3 and st["queue"]["position"] == 1
    assert ids[-1]["queued"] is True and ids[-1]["ahead"] >= 1
    assert c.post("/pg/run/stop", headers={"Origin": BASE}).json()["stopped"] is True
    assert not pub.QUEUE
    assert _wait(lambda: not pub.RUNNING, 5)
    gate.set()


def test_run_body_checks(pub):
    c = signed_in(pub)
    o = {"Origin": BASE}
    assert c.post("/pg/run", json={"urls": []}, headers=o).status_code == 400
    assert c.post("/pg/run", json={"urls": ["http://127.0.0.1/"]}, headers=o).status_code == 400
    r = c.post("/pg/run", json={"urls": ["https://shop.example.org/p", "http://10.0.0.1/admin"]}, headers=o)
    assert r.status_code == 400 and "10.0.0.1" in r.json()["detail"]
    assert c.post("/pg/run", json={"urls": ["https://shop.example.org/p"], "repeat": 11}, headers=o).status_code == 400
    assert c.post("/pg/run", json={"urls": ["https://shop.example.org/p"], "page_type": "reviews"}, headers=o).status_code == 400
    assert c.post("/pg/run", json={"urls": ["https://shop.example.org/p"], "page_type": "nope"}, headers=o).status_code == 400
    many = [f"https://shop.example.org/p/{i}" for i in range(101)]
    assert c.post("/pg/run", json={"urls": many}, headers=o).status_code == 400
    assert c.post("/pg/run", content=b"not json", headers={**o, "Content-Type": "application/json"}).status_code == 400


# ---------------------------------------------------------------- the locked config, secrets

def test_config_is_locked_and_never_shows_a_secret(pub):
    from core import state
    c = signed_in(pub)
    cfg = c.get("/pg/config").json()
    assert cfg["llm"]["provider"] == "local" and cfg["llm"]["models"]["local"] == "qwen3.5-27b"
    assert "base_url" not in cfg["llm"] and all(v is None for v in cfg["llm"]["keys"].values())
    assert cfg["autoparser"]["n_learn"] == 3
    with pytest.raises(state.ConfigError):
        state.update_config({"llm": {"provider": "openai"}})
    assert state.get_config()["llm"]["provider"] == "local"


def test_secrets_never_leave_the_server(pub, tmp_path):
    from core import state
    c = signed_in(pub)
    state.BUS.emit("error", {"message": f"boom with {TOKEN} and https://api.scrape.do/?token={TOKEN}&url=x and {LLMKEY}"})
    vid = pub.read_session(c.cookies.get("__Host-xai_session"))["vid"]
    pub.visitor(vid).keys.add("k|x|y")
    state.BUS.emit("error", {"message": f"site-level {TOKEN[:20]}"}, key="k|x|y")
    texts = [c.get(p).text for p in ("/", "/pg/config", "/pg/health", "/pg/state", "/pg/events/recent?n=1000",
                                     "/pg/models", "/pg/sites")]
    texts.append(json.dumps(state.BUS.recent(50)))
    texts.append(client().get("/login").text)
    pub.log_line("page", note=f"a fragment {TOKEN[:12]} and a key {LAYAKEY}")
    texts.append(open(pub.log_path(), encoding="utf-8").read())
    for t in texts:
        for s in (TOKEN, LLMKEY, LAYAKEY, SESSION, PASSWORD, TOKEN[:12]):
            assert s not in t, s[:6]
    assert "[secret]" in texts[-1]


def test_scrub_on_every_error_path(pub, monkeypatch, capsys):
    """A fake token pushed through every way an error can leave: an event, the request log, stdout and stderr (a
    traceback too), a 500 answer, a run's failed fetch."""
    import io
    import sys
    from core import public_routes, state
    buf = io.StringIO()
    s = pub.ScrubStream(buf)
    s.write(f"Traceback: httpx.ConnectError for https://api.scrape.do/?token={TOKEN}&url=https://x.org\n")
    s.write(f"key {LLMKEY} and part {TOKEN[:10]}\n")
    assert TOKEN not in buf.getvalue() and LLMKEY not in buf.getvalue() and TOKEN[:10] not in buf.getvalue()

    async def boom(request, call_next):
        raise RuntimeError(f"exploded with {TOKEN}")
    monkeypatch.setattr(public_routes, "_handle", boom)
    old = sys.stderr
    sys.stderr = pub.ScrubStream(io.StringIO())
    try:
        r = client().get("/pg/state")
        err = sys.stderr.inner.getvalue()
    finally:
        sys.stderr = old
    assert r.status_code == 500 and r.json() == {"detail": "internal error", "error": "internal error"}
    assert TOKEN not in r.text and TOKEN not in err and "Traceback" not in r.text
    assert TOKEN not in open(pub.log_path(), encoding="utf-8").read()


def test_a_failed_fetch_in_a_run_never_shows_the_token(pub, monkeypatch):
    """The live runner with a fetch that fails with the token in its message (as an httpx error would)."""
    from core import live, state
    pub.MOCK = False
    try:
        m = live.boot()

        def bad_fetch(url):
            raise pub.Refused(502, f"the page could not be fetched: GET https://api.scrape.do/?token={TOKEN}&url={url}")
        monkeypatch.setattr(pub, "fetch", bad_fetch)
        vid = "e" * 32
        job = pub.Job(vid, ["https://shop.example.org/p/1"])
        pub.RUN_OWNER[job.id] = vid
        pub.visitor(vid).runs.add(job.id)
        pub.run_job(job)
        evs = pub.recent(vid, 100)
        assert any(e["type"] == "error" for e in evs) and any(e["type"] == "run.done" for e in evs)
        blob = json.dumps(evs) + json.dumps(state.BUS.recent(200)) + open(pub.log_path(), encoding="utf-8").read()
        assert TOKEN not in blob and TOKEN[:8] not in blob
        assert m
    finally:
        pub.MOCK = True


def test_secrets_file_and_environment(pub, tmp_path, monkeypatch):
    f = tmp_path / "s.env"
    f.write_text("# comment\nSCRAPE_DO_TOKEN='abcd1234efgh5678'\nexport DEMO_LLM_KEY=xyz-0123456789\nOTHER=nope\n",
                 encoding="utf-8")
    os.chmod(f, 0o600)
    env = {"DEMO_LAYA_KEY": "env-laya-0123456789", "SCRAPE_DO_TOKEN": "from-env-ignored-0123"}
    names = pub.load_secrets(str(f), env)
    assert names == ["DEMO_LAYA_KEY", "DEMO_LLM_KEY", "SCRAPE_DO_TOKEN"]
    assert pub.secret("SCRAPE_DO_TOKEN") == "abcd1234efgh5678" and pub.secret("DEMO_LAYA_KEY") == "env-laya-0123456789"
    assert env == {}                                                       # the environment's copies are gone
    if os.name == "posix":
        os.chmod(f, 0o644)
        with pytest.raises(pub.SetupError):
            pub.read_secrets_file(str(f))


def test_public_mode_needs_its_secrets(tmp_path):
    from core import public
    f = tmp_path / "s.env"
    f.write_text("SCRAPE_DO_TOKEN=abcd1234efgh5678\n", encoding="utf-8")
    os.chmod(f, 0o600)
    public.configure({"PG_SECRETS_FILE": str(f)})
    with pytest.raises(public.SetupError) as e:
        public.enable(mock=True)
    assert "DEMO_PASSWORD_HASH" in str(e.value) and "abcd1234" not in str(e.value)
    public.SECRETS.clear()


def test_private_mode_untouched():
    """The gate is inert when PUBLIC is off: the private routes answer as before."""
    import server
    from fastapi.testclient import TestClient
    assert server.PUBLIC is False
    with TestClient(server.app) as c:
        r = c.get("/pg/config")
        assert r.status_code == 200 and "content-security-policy" not in r.headers
        assert c.get("/robots.txt").status_code == 404 and c.get("/login").status_code == 404


def test_remote_hook_reads_through_the_endpoint(monkeypatch):
    """Remote mode: the router and the Laya reads go to core/remote_laya.py (stubbed here); nothing loads locally."""
    from core import live

    class Remote:
        def router(self, html, url):
            return {"pick": "ecommerce_product", "confidence": 0.93, "scores": {"ecommerce_product": 0.93, "none": 0.07},
                    "ms": 12}

        def parse(self, html, url, page_type, use_markup=None):
            return {"data": {"title": "T"}, "confidence": {"title": 0.9}, "source": {"title": "laya:0.90"},
                    "locators": {}, "ms": 9, "model": "remote", "model_sha256": "0" * 64,
                    "options": {"title": [{"value": "T", "score": 0.9}, {"value": "U", "score": 0.08},
                                          {"value": None, "score": 0.02}]}}
    monkeypatch.setattr(live, "REMOTE", Remote())
    r = live.router_scores("<html></html>", "https://shop.example.org/p")
    assert r["pick"] == "ecommerce_product" and r["model"] == "ecommerce_product" and r["remote"] is True
    assert live.ensure("ecommerce_product")["remote"] is True and "ecommerce_product" not in live.LOADED
    assert live.why_not_live("ecommerce_product") is None and live.why_not_live("reviews")
    rec = live.remote_rec(Remote().parse("", "", ""))
    opts = live._options(rec, "title", "T", 0.9)
    assert opts[0] == {"value": "T", "score": 0.9} and {"value": None, "score": 0.02} in opts
    m = live.boot()
    res = m.laya.parse("<html></html>", "https://shop.example.org/p", "ecommerce_product")
    assert res["model"] == "remote" and res["data"]["title"] == "T"


def test_remote_writer_goes_through_the_endpoint_transport(pub, monkeypatch):
    """PG_WRITER_REMOTE: the writer's request body (as the local provider builds it) goes to remote_laya.writer_call
    (/run + /status), and its chat.completions answer comes back as the writer's message."""
    from core import live
    seen = {}

    class RL:
        def writer_call(self, body):
            seen["body"] = body
            return {"model": "qwen3.5-27b", "choices": [{"message": {"content": '{"fields": [], "notes": "remote"}'},
                                                         "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 7}}
    monkeypatch.setitem(pub.CFG, "PG_WRITER_REMOTE", "qwen-endpoint-id")
    monkeypatch.setitem(pub._REMOTE_MOD, "m", RL())
    monkeypatch.setattr(live, "_on_writer_call", lambda *a, **k: None)
    kw = {"system": [{"type": "text", "text": "S"}],
          "messages": [{"role": "user", "content": [{"type": "text", "text": "U"}]}],
          "output_config": {"format": {"type": "json_schema", "schema": {"type": "object"}}}}
    msg, usage = pub._writer_call(kw, page_type="ecommerce_product", phase="write")
    assert msg.content[0].text == '{"fields": [], "notes": "remote"}' and usage["tokens_in"] == 50
    assert seen["body"]["model"] == "qwen3.5-27b" and seen["body"]["response_format"]["type"] == "json_schema"
    assert LLMKEY not in json.dumps(seen["body"])                           # the key goes in a header, never the body


def test_public_tooltips_say_what_the_demo_does(pub):
    c = signed_in(pub)
    e = c.get("/play/tooltips.json").json()
    e = e.get("entries", e)
    assert "Scrape.do" in e["fetch"]["text"] and "this machine" not in e["fetch"]["text"]
    assert "Qwen" in e["writer"]["text"] and "settings" not in e["writer"]["text"].lower()
    assert "mock mode" not in e["model.listing_page"]["text"] and "not in this demo" in e["model.reviews"]["text"]
    assert e["router"] and len(e) >= 30                                   # every other entry kept
    assert client().get("/play/tooltips.json").status_code == 303           # signed out: the login page


def test_screenshot_guard_in_a_real_browser(pub):
    """The writer's screenshot browser (minimal/engine/page_shot.py) on a page that points CSS, an image, an iframe and
    an inline handler at a local server: unguarded it asks that server; guarded (public mode) it asks nothing local,
    runs no page script, and still draws the outlines."""
    import http.server
    import sys as _sys
    pytest.importorskip("playwright")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if os.path.join(root, "minimal", "engine") not in _sys.path:
        _sys.path.insert(0, os.path.join(root, "minimal", "engine"))
    import page_shot
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    loc = f"http://127.0.0.1:{port}"
    html = (f'<html><head><link rel="stylesheet" href="{loc}/a.css"></head><body><h1>Product</h1>'
            f'<img src="{loc}/b.png"><iframe src="{loc}/c"></iframe><img src="x.png" onerror="fetch(\'{loc}/d\')"></body></html>')
    try:
        try:
            sh = page_shot.Shooter().__enter__()
        except Exception as e:  # no Chromium on this machine
            pytest.skip(f"no browser: {type(e).__name__}")
        sh.__exit__(None, None, None)
        saved = page_shot.Shooter.__enter__
        try:
            pub.guard_screenshots()
            with page_shot.Shooter() as sh:
                r = sh.shoot(html, "https://shop.example.org/p", outlines=[("title", "css", "h1")])
        finally:
            page_shot.Shooter.__enter__ = saved
            page_shot.Shooter._pg_guarded = False
        assert r["tiles"] and r["boxes"]["title"]["found"]
        assert hits == [], hits
    finally:
        srv.shutdown()


def test_post_bodies_are_capped_before_they_are_read(pub):
    c = signed_in(pub)
    o = {"Origin": BASE}
    big = "password=" + "x" * 5000
    assert client().post("/login", content=big, headers={**o, "Content-Type": "application/x-www-form-urlencoded"}).status_code == 413
    r = c.post("/pg/run", content=b"{" + b" " * (600 * 1024) + b"}", headers={**o, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_one_sign_in_at_a_time_per_address(pub):
    assert pub.LOGIN.begin("203.0.113.7") and not pub.LOGIN.begin("203.0.113.7")
    assert pub.LOGIN.begin("203.0.113.8")
    pub.LOGIN.end("203.0.113.7")
    assert pub.LOGIN.begin("203.0.113.7")


def test_a_run_logs_each_page_without_content(pub, monkeypatch):
    """One page through the live runner with minimal's service stubbed: the result reaches its owner and the request
    log gets one line (host, type, route, timings, outcome; no URL path, no value), even with minimal's own "total"."""
    from core import live
    pub.MOCK = False
    try:
        m = live.boot()
        monkeypatch.setattr(pub, "fetch", lambda url: {"html": "<html><h1>x</h1></html>", "source": "scrape.do", "ms": 5,
                                                         "bytes": 20, "level": "plain", "status": 200})
        monkeypatch.setattr(m.service, "scrape", lambda url, pt, html=None, served=None, listing=None: (200, {
            "data": {"title": "Secret Title Value"}, "metadata": {"key": "shop.example.org|ecommerce_product|/*",
                                                                  "route": "laya", "page_type": "ecommerce_product",
                                                                  "ms": {"total": 12, "laya": 10, "signature": 1.5}}}))
        vid = "f" * 32
        job = pub.Job(vid, ["https://shop.example.org/p/secret-path-1"])
        pub.RUN_OWNER[job.id] = vid
        pub.visitor(vid).runs.add(job.id)
        pub.run_job(job)
        evs = pub.recent(vid, 50)
        assert [e["type"] for e in evs if e["type"] in ("result", "run.done")] == ["result", "run.done"]
        assert next(e for e in evs if e["type"] == "run.done")["data"]["ok"] == 1
        log = open(pub.log_path(), encoding="utf-8").read().splitlines()
        line = [x for x in log if " page " in x][-1]
        assert "host=shop.example.org" in line and "laya_ms=10" in line and "total_ms=" in line
        assert "secret-path" not in line and "Secret Title" not in line
    finally:
        pub.MOCK = True


def test_a_list_page_goes_to_the_listing_engine(pub, monkeypatch):
    """Auto mode: minimal resolves the page to listing_page and hands it back; the runner reads it with the listing
    engine (stubbed here) and the visitor who ran it gets one result with route listing and the first entries of each list."""
    from core import live
    pub.MOCK = False
    try:
        m = live.boot()
        monkeypatch.setattr(pub, "fetch", lambda url: {"html": "<html><ul><li>a</li></ul></html>", "source": "scrape.do",
                                                         "ms": 5, "bytes": 30, "level": "plain", "status": 200})
        seen = {}

        def scrape(url, pt, html=None, served=None, listing=None):
            seen["listing_pred"] = listing
            return 200, {"listing": "listing_page", "_html": html,
                         "metadata": {"page_type": "listing_page", "resolution": {"chosen_by": "router"}}}
        monkeypatch.setattr(m.service, "scrape", scrape)
        monkeypatch.setattr(pub, "_listing_live", lambda: True)
        monkeypatch.setattr(pub, "parse_listing", lambda html, url, pt="listing_page": {
            "engine": "rules+laya", "confidence": "sure", "ms": {"total": 40, "model": 30},
            "data": {"entity": "product", "pagination": {}, "lists": [
                {"role": "main", "confidence": 0.97, "items": [
                    {"position": i, "type": "entry", "fields": {"title": f"Bookcase {i}", "price": 49 + i, "currency": "USD"}}
                    for i in range(1, 25)]}]}})
        vid = "c" * 32
        job = pub.Job(vid, ["https://shop.example.org/cat/bookcases"])
        pub.RUN_OWNER[job.id] = vid
        pub.visitor(vid).runs.add(job.id)
        pub.run_job(job)
        assert seen["listing_pred"]("listing_page") is True and seen["listing_pred"]("ecommerce_product") is False
        res = [e for e in pub.recent(vid, 50) if e["type"] == "result"]
        assert len(res) == 1 and res[0]["data"]["route"] == "listing" and res[0]["key"] == "shop.example.org|listing_page|list"
        lv = res[0]["data"]["list_view"]
        assert lv["engine"] == "rules+laya" and lv["confidence"] == "sure" and lv["lists"][0]["n"] == 24
        assert len(lv["lists"][0]["items"]) == 15 and lv["lists"][0]["items"][0]["title"] == "Bookcase 1"
        assert res[0]["data"]["data"]["entries"] == 24
    finally:
        pub.MOCK = True


def test_a_type_without_its_model_here_is_refused_in_plain_words(pub, monkeypatch):
    """Live mode, a page type whose pack is not on this host yet (packs land one by one): the run is refused at once
    with the type's name, never the operator's install hint; a type whose pack is in goes through, and so does auto
    (the router decides); mock mode replays every type."""
    c = signed_in(pub)
    o = {"Origin": BASE}
    monkeypatch.setattr(pub, "type_live", lambda pt: pt == "ecommerce_product")
    took = []
    monkeypatch.setattr(pub, "submit", lambda job: took.append(job) or {"position": 1, "ahead": 0})
    pub.MOCK = False
    try:
        r = c.post("/pg/run", json={"urls": ["https://shop.example.org/v/1"], "page_type": "vehicle_listing"}, headers=o)
        assert r.status_code == 400 and r.json()["detail"] == "Vehicle ad: not in this demo yet"
        assert "addons" not in r.text and "install" not in r.text and not took
        r = c.post("/pg/run", json={"urls": ["https://shop.example.org/l"], "page_type": "listing_page"}, headers=o)
        assert r.status_code == 400 and r.json()["detail"] == "List pages: not in this demo yet"
        r = c.post("/pg/run", json={"urls": ["https://shop.example.org/p/1"], "page_type": "ecommerce_product"}, headers=o)
        assert r.status_code == 200 and len(took) == 1 and took[0].page_type == "ecommerce_product"
        assert c.post("/pg/run", json={"urls": ["https://shop.example.org/p/1"]}, headers=o).status_code == 200
    finally:
        pub.MOCK = True
    r = c.post("/pg/run", json={"urls": ["https://shop.example.org/v/1"], "page_type": "vehicle_listing"}, headers=o)
    assert r.status_code == 200


def test_an_auto_page_of_a_type_not_here_says_so_plainly(pub, monkeypatch):
    """Auto mode: the router reads the page as a type whose model is not on this host, so minimal answers 503 with
    looks_like; the visitor sees the type's name and "not in this demo yet", not minimal's wording."""
    from core import live
    pub.MOCK = False
    try:
        m = live.boot()
        monkeypatch.setattr(pub, "fetch", lambda url: {"html": "<html><h1>Car</h1></html>", "source": "scrape.do",
                                                         "ms": 5, "bytes": 30, "level": "plain", "status": 200})
        monkeypatch.setattr(m.service, "scrape", lambda url, pt, html=None, served=None, listing=None: (503, {
            "error": "the page looks like vehicle_listing, and no model serves vehicle_listing here",
            "metadata": {"page_type": "vehicle_listing", "looks_like": "vehicle_listing"}}))
        vid = "d" * 32
        job = pub.Job(vid, ["https://cars.example.org/v/1"])
        pub.RUN_OWNER[job.id] = vid
        pub.visitor(vid).runs.add(job.id)
        pub.run_job(job)
        errs = [e for e in pub.recent(vid, 50) if e["type"] == "error"]
        assert len(errs) == 1 and errs[0]["data"]["message"] == "the page looks like Vehicle ad: not in this demo yet"
    finally:
        pub.MOCK = True


def test_the_endpoints_install_hint_reaches_the_visitor_as_not_in_demo(pub, monkeypatch):
    """Remote mode: the Laya endpoint refuses a type whose pack has not landed there with the operator's install hint;
    public mode's wrapper turns it into "<type>: not in this demo yet" (same exception class), lets every other error
    through as it is, and hands everything else to core/remote_laya.py; the runner drops minimal's "Laya failed:" prefix."""
    from core import live

    class RemoteError(RuntimeError):
        pass

    class Mod:
        STATS = {"calls": 3}

        def parse(self, html, url, page_type, use_markup=None):
            if page_type == "vehicle_listing":
                raise RemoteError("vehicle_listing: not installed: python scripts/addons.py install, with the pack x")
            raise RemoteError("the Laya endpoint timed out")

        def router(self, html, url):
            return {"pick": "vehicle_listing"}

        def listing(self, html, url, page_type="listing_page"):
            raise RemoteError("listing_page: no pack yet: the model is still being improved")

        def health(self):
            return {"stats": self.STATS}

    w = pub._PublicRemote(Mod())
    with pytest.raises(RemoteError) as e:
        w.parse("<html></html>", "https://cars.example.org/v/1", "vehicle_listing")
    assert str(e.value) == "Vehicle ad: not in this demo yet" and "install" not in str(e.value)
    with pytest.raises(RemoteError) as e:
        w.parse("<html></html>", "https://shop.example.org/p/1", "ecommerce_product")
    assert str(e.value) == "the Laya endpoint timed out"
    with pytest.raises(RemoteError) as e:
        w.listing("<html></html>", "https://shop.example.org/l")
    assert str(e.value) == "List pages: not in this demo yet"
    assert w.router("<html></html>", "u") == {"pick": "vehicle_listing"} and w.health() == {"stats": {"calls": 3}}
    assert w.STATS == {"calls": 3}
    pub.MOCK = False
    try:
        m = live.boot()
        monkeypatch.setattr(pub, "fetch", lambda url: {"html": "<html><h1>Car</h1></html>", "source": "scrape.do",
                                                         "ms": 5, "bytes": 30, "level": "plain", "status": 200})
        monkeypatch.setattr(m.service, "scrape", lambda url, pt, html=None, served=None, listing=None: (500, {
            "error": "Laya failed: Vehicle ad: not in this demo yet", "metadata": {"page_type": "vehicle_listing"}}))
        vid = "e" * 32
        job = pub.Job(vid, ["https://cars.example.org/v/1"])
        pub.RUN_OWNER[job.id] = vid
        pub.visitor(vid).runs.add(job.id)
        pub.run_job(job)
        errs = [x for x in pub.recent(vid, 50) if x["type"] == "error"]
        assert len(errs) == 1 and errs[0]["data"]["message"] == "Vehicle ad: not in this demo yet"
    finally:
        pub.MOCK = True


def test_examples_show_only_the_types_this_host_reads(pub, monkeypatch, tmp_path):
    """An example names the model it needs; live mode shows it only when that model reads pages on this host (the
    in-process host has some packs, the remote front all of them); mock mode plays every example."""
    p = tmp_path / "examples-models.json"
    p.write_text(json.dumps({"examples": [
        {"label": "Product", "model": "ecommerce_product", "type": "auto", "urls": ["https://shop.example.org/p/1"]},
        {"label": "Vehicle", "model": "vehicle_listing", "type": "auto", "urls": ["https://cars.example.org/v/1"]},
        {"label": "Any", "type": "auto", "urls": ["https://shop.example.org/x"]}]}), encoding="utf-8")
    monkeypatch.setitem(pub.CFG, "PG_PUBLIC_EXAMPLES", str(p))
    monkeypatch.setattr(pub, "type_live", lambda pt: pt == "ecommerce_product")
    assert [e["label"] for e in pub.load_examples()] == ["Product", "Vehicle", "Any"]
    pub.MOCK = False
    try:
        assert [e["label"] for e in pub.load_examples()] == ["Product", "Any"]
    finally:
        pub.MOCK = True
