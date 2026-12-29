"""The HTTP layer without models: which routes need which token, the body-size limit, metrics. No lifespan runs, so no
model loads and no database is opened."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from core import config  # noqa: E402

INTERNAL_GET = ["/v1/models", "/v1/metrics", "/v1/state", "/v1/requests?key=x", "/v1/requests/1", "/v1/settings",
                "/v1/keys/x.com%7Cecommerce_product%7C%2F%2A"]
INTERNAL_POST = ["/v1/admin/reload", "/v1/settings", "/v1/keys/x.com%7Cecommerce_product%7C%2F%2A/retry"]


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(server.app)

    def test_internal_routes_refused_without_a_token(self):
        with mock.patch.object(config, "ADMIN_TOKEN", ""), mock.patch.object(config, "ADMIN_LOCAL", False):
            for path in INTERNAL_GET:
                self.assertEqual(self.c.get(path).status_code, 403, path)
            for path in INTERNAL_POST:
                self.assertEqual(self.c.post(path, json={}).status_code, 403, path)

    def test_local_opt_in_answers_loopback_only(self):
        with mock.patch.object(config, "ADMIN_TOKEN", ""), mock.patch.object(config, "ADMIN_LOCAL", True):
            self.assertEqual(self.c.get("/v1/models").status_code, 403)  # the test client is not on loopback
            with mock.patch.object(server, "LOOPBACK", {"testclient"}):
                self.assertEqual(self.c.get("/v1/models").status_code, 200)

    def test_local_opt_in_never_applies_to_forwarded_requests(self):
        # a reverse proxy on the same host makes every client look like loopback
        with mock.patch.object(config, "ADMIN_TOKEN", ""), mock.patch.object(config, "ADMIN_LOCAL", True),                 mock.patch.object(server, "LOOPBACK", {"testclient"}):
            self.assertEqual(self.c.get("/v1/models").status_code, 200)
            for h in ({"X-Forwarded-For": "203.0.113.7"}, {"Forwarded": "for=203.0.113.7"}, {"X-Real-IP": "203.0.113.7"}):
                self.assertEqual(self.c.get("/v1/models", headers=h).status_code, 403, h)

    def test_admin_token(self):
        with mock.patch.object(config, "ADMIN_TOKEN", "s3cret-admin"):
            self.assertEqual(self.c.get("/v1/models").status_code, 401)
            self.assertEqual(self.c.get("/v1/models", headers={"Authorization": "Bearer wrong"}).status_code, 401)
            ok = self.c.get("/v1/models", headers={"Authorization": "Bearer s3cret-admin"})
            self.assertEqual(ok.status_code, 200)
            m = self.c.get("/v1/metrics?format=prometheus", headers={"Authorization": "Bearer s3cret-admin"})
            self.assertEqual(m.status_code, 200)
            self.assertIn("sdoai_uptime_seconds", m.text)

    def test_public_routes_and_api_token(self):
        self.assertIn(self.c.get("/healthz").status_code, (200, 503))  # no auth, ever
        with mock.patch.object(config, "API_TOKEN", "s3cret-api"):
            self.assertEqual(self.c.post("/v1/parse", json={"page_type": "x", "url": "u"}).status_code, 401)
            self.assertEqual(self.c.post("/v1/scrape", json={"page_type": "x", "url": "u"}).status_code, 401)
            r = self.c.post("/v1/parse", json={"url": "u"}, headers={"Authorization": "Bearer s3cret-api"})
            self.assertEqual(r.status_code, 400)  # past the token check: the body is incomplete

    def test_docs_are_off(self):
        self.assertEqual(self.c.get("/docs").status_code, 404)
        self.assertEqual(self.c.get("/openapi.json").status_code, 404)


class BodyLimitTest(unittest.TestCase):
    def test_over_the_limit_is_413(self):
        c = TestClient(server.app)
        big = b'{"page_type": "ecommerce_product", "url": "u", "html": "' + b"x" * (config.MAX_BODY + 10) + b'"}'
        r = c.post("/v1/parse", content=big, headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 413)


if __name__ == "__main__":
    unittest.main()
