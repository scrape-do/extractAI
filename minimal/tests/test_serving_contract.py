"""What the setup guides (docs/stacks) rely on, from lane T's checks of 18 Dec 2026: serve.py's manifest holds list
pages and keeps them, an "auto" page of a type with no model here says which type it is, /healthz waits for the
page-type router, and every error body carries "error" and "detail". No model loads: Laya, the router and the writer
are the suites' stubs; model folders are stand-ins with a SHA256SUMS."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
MINIMAL = os.path.dirname(HERE)
REPO = os.path.dirname(MINIMAL)
sys.path.insert(0, MINIMAL)
sys.path.insert(0, HERE)
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
import test_templates as T  # noqa: E402  (the synthetic pages, the stub router, Laya and writer)
from core import config, laya, models, pagetype, service, settings  # noqa: E402
import engine  # noqa: E402  (minimal/engine, on sys.path through core.laya)

HELPER = os.path.join(REPO, "docs", "stacks", "examples", "add_listing_to_manifest.py")


def load_serve():
    """scripts/serve.py, loaded from its file (scripts/ stays off sys.path)."""
    spec = importlib.util.spec_from_file_location("serve_under_test", os.path.join(REPO, "scripts", "serve.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 1. list pages in serve.py's manifest

class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.serve = load_serve()
        self.cfg = self.serve.config()
        self.root = tempfile.mkdtemp(prefix="sdoai-man-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.install("news_article")
        self.install("list-pages")

    def install(self, mid):
        """A stand-in for an installed pack: its folder with a SHA256SUMS (weights, two model files, the card)."""
        d = os.path.join(self.root, *self.cfg["models"][mid]["folder"].split("/"))
        os.makedirs(d)
        sums = {"CARD.md": "a" * 64, "model.safetensors": "b" * 64, "tokenizer/tokenizer.json": "c" * 64,
                "ranker.json": "d" * 64}
        with open(os.path.join(d, "SHA256SUMS"), "w", encoding="utf-8") as f:
            f.writelines(f"{h}  ./{n}\n" for n, h in sums.items())

    def run_serve(self, *argv):
        err = io.StringIO()
        with mock.patch.object(self.serve.subprocess, "call", return_value=0) as call, contextlib.redirect_stderr(err):
            code = self.serve.main(list(argv))
        return code, call, err.getvalue()

    def test_list_pages_are_in_the_manifest(self):
        path, pts = self.serve.write_manifest(self.cfg, self.root)
        self.assertEqual(sorted(pts), ["listing_page", "news_article"])
        man = models.read_manifest(path)  # minimal's own reader takes it
        e = man["page_types"]["listing_page"]
        self.assertEqual(e["active"], "listing-r1")
        m = e["models"]["listing-r1"]
        self.assertEqual((m["kind"], m["sha256"]), ("listing", "b" * 64))
        self.assertEqual(sorted(m["files"]), ["ranker.json", "tokenizer/tokenizer.json"])  # no weights, no card
        f = man["page_types"]["news_article"]
        self.assertNotIn("kind", f["models"][f["active"]])  # the field models as before

    @unittest.skipUnless(os.path.exists(HELPER), "docs/stacks/examples/add_listing_to_manifest.py is not in this copy")
    def test_a_rewrite_keeps_them_and_the_old_helper_changes_nothing(self):
        self.serve.write_manifest(self.cfg, self.root)
        path, pts = self.serve.write_manifest(self.cfg, self.root)
        self.assertIn("listing_page", pts)
        with open(path, "rb") as f:
            before = f.read()
        out = subprocess.run([sys.executable, HELPER, "--models", self.root], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("nothing to do", out.stdout)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    @unittest.skipUnless(os.path.exists(HELPER), "docs/stacks/examples/add_listing_to_manifest.py is not in this copy")
    def test_the_helper_still_fills_an_old_manifest_with_the_same_entry(self):
        path, _ = self.serve.write_manifest(self.cfg, self.root)
        with open(path, encoding="utf-8") as f:
            new = json.load(f)
        old = {**new, "page_types": {k: v for k, v in new["page_types"].items() if k != "listing_page"}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f)  # as the serve.py of before wrote it
        out = subprocess.run([sys.executable, HELPER, "--models", self.root], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["page_types"]["listing_page"], new["page_types"]["listing_page"])

    def test_no_entry_without_the_pack(self):
        shutil.rmtree(os.path.join(self.root, "listing_page"))
        _, pts = self.serve.write_manifest(self.cfg, self.root)
        self.assertEqual(pts, ["news_article"])

    def test_minimal_keeps_list_pages_and_serves_them(self):
        code, call, _ = self.run_serve("minimal", "news_article", "--models", self.root, "--port", "8799")
        self.assertEqual(code, 0)
        self.assertEqual(call.call_args.kwargs["env"]["SDOAI_PAGE_TYPES"], "news_article")
        with open(os.path.join(self.root, "manifest.json"), encoding="utf-8") as f:
            self.assertIn("listing_page", json.load(f)["page_types"])  # its rewrite keeps them
        code, call, _ = self.run_serve("minimal", "list-pages", "--models", self.root, "--port", "8799",
                                       "--device", "cpu")
        self.assertEqual(code, 0)
        env = call.call_args.kwargs["env"]
        self.assertEqual((env["SDOAI_PAGE_TYPES"], env["SDOAI_MODELS_DIR"], env["SDOAI_DEVICE"]),
                         ("listing_page", os.path.abspath(self.root), "cpu"))
        self.assertEqual(env["LISTING_READER_V5"], "1")  # the model's serving line from models/serving.json

    def test_minimal_refuses_list_pages_without_the_pack(self):
        shutil.rmtree(os.path.join(self.root, "listing_page"))
        code, call, err = self.run_serve("minimal", "list-pages", "--models", self.root)
        self.assertEqual(code, 2)
        call.assert_not_called()
        self.assertIn("install the pack extractai-model-list-pages", err)
        code, _, err = self.run_serve("minimal", "router", "--models", self.root)  # still not served this way
        self.assertEqual(code, 2)
        self.assertIn("not served by minimal/", err)


# ---------------------------------------------------------------- 2. "auto": a type with no model here

class NoModelHereTest(T.Base):
    """TYPES (the stub manifest) has no news_article: a page the router calls one is answered by name."""

    def test_auto_names_the_type_and_says_its_model_is_not_installed(self):
        url, html, _ = T.flat(1)
        T.LABEL[url] = "news_article"
        code, b = service.scrape(url, "auto", html=html)
        self.assertEqual(code, 503)
        self.assertEqual(b["error"], "the page looks like news_article, and no model for news_article is installed here")
        m = b["metadata"]
        self.assertEqual((m["looks_like"], m["page_type"]), ("news_article", "news_article"))
        self.assertEqual((m["resolution"]["router"]["class"], m["resolution"]["router"]["type"]), ("news_article", None))
        self.assertEqual(len(service.KEYS), 0)  # no key of a type this service cannot read

    def test_a_list_page_without_a_listing_model(self):
        url, html, _ = T.listing(1)
        T.LABEL[url] = "listing_page"  # the stub router answers its class, list_page
        with mock.patch.object(laya, "page_types", lambda: ["vehicle_listing"]):
            code, b = service.scrape(url, "auto", html=html)
        self.assertEqual(code, 503)
        self.assertEqual(b["metadata"]["looks_like"], "listing_page")

    def test_none_of_the_types_is_still_422(self):
        pagetype.install(lambda html, url: {"class": "none", "score": 0.99})
        url, html, _ = T.flat(1)
        code, b = service.scrape(url, "auto", html=html)
        self.assertEqual(code, 422)
        self.assertIn("none of the page types", b["error"])
        self.assertNotIn("looks_like", b["metadata"])

    def test_a_type_this_process_does_not_load_is_named_too(self):
        url, html, lab = T.flat(1)
        T.LABEL[url] = lab
        code, b = service.scrape(url, "auto", html=html, served=lambda pt: pt == "vehicle_listing")
        self.assertEqual(code, 503)
        self.assertIn("no model serves real_estate_listing here", b["error"])
        self.assertEqual(b["metadata"]["looks_like"], "real_estate_listing")

    def test_a_typed_page_gets_looks_like_without_a_model_and_learns_nothing(self):
        for i in range(3):
            self.send(T.car(i), "vehicle_listing")
        url, html, _ = T.listing(3)
        T.LABEL[url] = "news_article"
        code, b = service.scrape(url, "vehicle_listing", html=html)
        m = b["metadata"]
        self.assertEqual(code, 200)
        self.assertEqual((m["page_type_mismatch"]["looks_like"], m["page_type_mismatch"]["by"]), ("news_article", "router"))
        self.assertEqual((m["route"], m["page_type"]), ("laya", "vehicle_listing"))  # Laya answers with the caller's type
        self.assertIn("looks like news_article, and no model for it is installed here", m["resolution"]["guard"]["reason"])
        self.assertFalse(any(k.page_type == "news_article" for k in service.KEYS.values()))  # kept on a key it can read
        self.assertFalse(any("page=3" in x["url"] for k in service.KEYS.values() for x in k.samples))

    def test_over_http_with_both_error_keys(self):
        url, html, _ = T.flat(2)
        T.LABEL[url] = "news_article"
        r = TestClient(server.app).post("/v1/scrape", json={"url": url, "page_type": "auto", "html": html})
        self.assertEqual(r.status_code, 503, r.text)
        b = r.json()
        self.assertEqual(b["error"], b["detail"])
        self.assertNotIn("loading", b["error"])  # the shipped clients retry a 503 only while models load
        self.assertEqual(b["metadata"]["looks_like"], "news_article")


# ---------------------------------------------------------------- 3. the router and /healthz

class RouterReadinessTest(unittest.TestCase):
    def setUp(self):
        saved = dict(pagetype.ROUTER)
        self.addCleanup(lambda: (pagetype.ROUTER.clear(), pagetype.ROUTER.update(saved)))
        pagetype.ROUTER.update(wanted=False, state="off", error=None, load_s=None)
        pagetype.install(None)
        reg = models.Registry()
        reg.state = {"news_article": {"state": "ready"}}
        self.loaded = []
        self.patches = [mock.patch.object(models, "REGISTRY", reg),
                        mock.patch.object(engine, "ROUTER_MODEL", os.path.join(tempfile.gettempdir(), "router-stand-in")),
                        mock.patch.object(engine, "load_page_router", self.fake_load),
                        mock.patch.object(settings, "_values", dict(settings.DEFAULTS)),
                        mock.patch.object(config, "ADMIN_TOKEN", "t0ken")]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        laya.READY.set()
        laya.STATUS.update(state="ready", error=None)
        self.addCleanup(laya.STATUS.update, state="not loaded", error=None, load_s=None)
        self.addCleanup(laya.READY.clear)
        self.c = TestClient(server.app)

    def fake_load(self):
        self.loaded.append(laya.LOCK._held)  # was the model lock held during the load?
        return object()

    def health(self):
        r = self.c.get("/healthz")
        return r.status_code, r.json()

    def test_healthz_waits_for_the_router_then_says_ready(self):
        self.assertTrue(pagetype.plan(True))
        code, body = self.health()
        self.assertEqual((code, body["ok"], body["router"]), (503, False, "not loaded"))
        self.assertEqual(body["page_types"], {"news_article": "ready"})  # the keys of before are all there
        self.assertTrue(pagetype.load())
        code, body = self.health()
        self.assertEqual((code, body["ok"], body["router"]), (200, True, "ready"))

    def test_the_start_loads_the_models_then_the_router(self):
        order = []
        with mock.patch.object(laya, "load", lambda: order.append("models")), \
                mock.patch.object(pagetype, "load", lambda: order.append("router")):
            pagetype.plan(True)
            server._load_models()
        self.assertEqual(order, ["models", "router"])
        order.clear()
        with mock.patch.object(laya, "load", lambda: order.append("models")), \
                mock.patch.object(pagetype, "load", lambda: order.append("router")):
            pagetype.plan(False)  # tier 1 only: no router
            server._load_models()
        self.assertEqual(order, ["models"])

    def test_no_router_never_holds_readiness(self):
        with mock.patch.object(engine, "ROUTER_MODEL", ""):
            self.assertFalse(pagetype.plan(True))
        code, body = self.health()
        self.assertEqual((code, body["router"]), (200, "off"))
        with mock.patch.object(settings, "_values", {**settings.DEFAULTS, "ROUTER": "off"}):
            self.assertFalse(pagetype.plan(True))
        pagetype.install(lambda html, url: {"class": "none", "score": 1.0})  # an installed router (the playground)
        self.addCleanup(pagetype.install, None)
        self.assertFalse(pagetype.plan(True))
        self.assertEqual(self.loaded, [])

    def test_a_failed_load_serves_on_without_the_router_and_says_why(self):
        pagetype.plan(True)
        broken = mock.Mock(side_effect=FileNotFoundError("no router folder"))
        with mock.patch.object(engine, "load_page_router", broken), \
                mock.patch.object(engine, "router_page_type") as rpt:
            self.assertFalse(pagetype.load())
            code, body = self.health()
            self.assertEqual((code, body["ok"], body["router"]), (200, True, "error"))  # as without Laya-listing
            view = self.c.get("/v1/models", headers={"Authorization": "Bearer t0ken"}).json()["router"]
            self.assertIn("no router folder", view["error"])
            with self.assertRaises(RuntimeError):  # the service's caller logs router.error and decides without it
                pagetype.classify("<html></html>", "https://x.example/")
            rpt.assert_not_called()
        self.assertEqual(broken.call_count, 1)  # no request retries the load (it would stall that request)

    def test_a_request_before_the_start_load_loads_it_outside_the_model_lock(self):
        pagetype.plan(True)
        with mock.patch.object(engine, "router_page_type", return_value=("news_article", 0.97)):
            r = pagetype.classify("<html></html>", "https://x.example/")
            pagetype.load()  # the start thread, after it: nothing left to load
        self.assertEqual((r["class"], self.loaded), ("news_article", [False]))  # loaded once, the lock not held
        self.assertEqual(self.health()[0], 200)


# ---------------------------------------------------------------- 4. one error shape

class ErrorShapeTest(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(server.app)

    def check(self, r, status, words):
        self.assertEqual(r.status_code, status, r.text)
        b = r.json()
        self.assertEqual(b["error"], b["detail"])
        self.assertIn(words, b["error"])
        return b

    def test_parse_and_scrape_errors(self):
        self.check(self.c.post("/v1/parse", json={"url": "u"}), 400, "page_type and url are required")
        self.check(self.c.post("/v1/scrape", json={"url": "u"}), 400, "url and page_type are required")
        answer = (422, {"error": "the page-type router says this page is none of the page types",
                        "metadata": {"page_type": None}})
        with mock.patch.object(service, "scrape", return_value=answer):
            b = self.check(self.c.post("/v1/scrape", json={"url": "https://x.example/1", "page_type": "auto",
                                                           "html": "<html></html>"}), 422, "none of the page types")
        self.assertEqual(b["metadata"], {"page_type": None})  # the rest of the body as it was

    def test_token_size_route_and_method_errors(self):
        with mock.patch.object(config, "API_TOKEN", "s3cret-api"):
            self.check(self.c.post("/v1/parse", json={"page_type": "x", "url": "u"}), 401, "API token required")
        with mock.patch.object(config, "ADMIN_TOKEN", ""), mock.patch.object(config, "ADMIN_LOCAL", False):
            self.check(self.c.get("/v1/models"), 403, "internal route")
        big = b'{"page_type": "x", "url": "u", "html": "' + b"x" * (config.MAX_BODY + 10) + b'"}'
        self.check(self.c.post("/v1/parse", content=big, headers={"content-type": "application/json"}), 413,
                   "request body over")
        self.check(self.c.get("/no-such-route"), 404, "Not Found")
        r = self.c.get("/v1/parse")
        self.check(r, 405, "Method Not Allowed")
        self.assertIn("POST", r.headers["allow"])

    def test_a_body_that_is_not_an_object_keeps_fastapis_detail(self):
        r = self.c.post("/v1/parse", content=b"[1, 2]", headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 422)
        b = r.json()
        self.assertIsInstance(b["detail"], list)  # FastAPI's list of problems, as before
        self.assertTrue(b["error"].startswith("invalid request: body"))

    def test_a_reload_report_and_an_unexpected_error(self):
        report = {"ok": False, "page_types": {"event": {"action": "kept", "error": "smoke parse failed"}}}
        laya.READY.set()
        self.addCleanup(laya.READY.clear)
        with mock.patch.object(config, "ADMIN_TOKEN", "t0ken"), \
                mock.patch.object(models.REGISTRY, "reload", return_value=report):
            b = self.check(self.c.post("/v1/admin/reload", headers={"Authorization": "Bearer t0ken"}), 409,
                           "event: smoke parse failed")
        self.assertEqual(b["page_types"]["event"]["action"], "kept")
        c = TestClient(server.app, raise_server_exceptions=False)
        with mock.patch.object(server, "_parse", side_effect=ValueError("boom")):
            self.check(c.post("/v1/parse", json={"page_type": "x", "url": "u"}), 500, "internal error (ValueError)")


if __name__ == "__main__":
    unittest.main()
