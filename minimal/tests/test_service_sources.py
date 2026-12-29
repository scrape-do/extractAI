"""The request path with format-2 parsers: sources in metadata, Laya filling empty fields on checks, fields Laya is not
trusted on left out of checks, the rollback to the previous version, endpoint-first. Laya, fetches and storage are
stubbed / redirected to a temp dir (nothing touches the data folder). Copied from autoparser/tests; the demo's Break
test is left out (no Break control here) and a test for requests that bring their own HTML is added."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import backend, events, fetcher, laya, writer, routing, service, settings, store  # noqa: E402

HTML = """<html><head><meta property="og:image" content="https://cdn.x.com/boot-camel.jpg"></head><body>
<h1>Austin Boot</h1><span class="now">€184.95</span><div class="desc">A leather boot with a block heel.</div>
<button name="add">Add to cart</button></body></html>"""
URL = "https://shop.example.com/products/austin-boot"
KEY = "shop.example.com|ecommerce_product|/*"


def dom(*css):
    return {"type": "dom", "xpath": [], "css": list(css), "attr": None, "regex": None, "bool_mode": None}


def spec(version, title_css="h1", extra=None):
    f = {"title": {"kind": "title", "sources": [dom(title_css)], "fallback": "laya"},
         "price": {"kind": "price", "sources": [dom(".now")], "fallback": "laya"},
         "sku": {"kind": "code", "sources": [dom(".sku"), {"type": "meta", "name": "sku", "regex": None}], "fallback": "laya"},
         "image": {"kind": "image", "sources": [{"type": "meta", "name": "og:image", "regex": None}], "fallback": "laya"}}
    f.update(extra or {})
    return {"key": KEY, "version": version, "page_type": "ecommerce_product", "format": 2, "fields": f}


LAYA = {"data": {"title": "Austin Boot", "price": 184.95, "currency": "EUR", "sku": "AUS-7", "image": None,
                 "brand": "Belle & Bloom"},
        "confidence": {"title": 0.97, "price": 0.95, "currency": 0.95, "sku": 0.9, "brand": 0.9}, "ms": 300}


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ap-test-")
        self.patches = [mock.patch.object(store, "DB_PATH", os.path.join(self.tmp, "t.db")),
                        mock.patch.object(store, "_conn", None),
                        mock.patch.object(events, "LOG", os.path.join(self.tmp, "events.jsonl")),
                        mock.patch.object(settings, "SETTINGS_FILE", os.path.join(self.tmp, "settings.json")),
                        mock.patch.object(service, "HTML_DIR", os.path.join(self.tmp, "html")),
                        mock.patch.object(writer, "LEDGER", os.path.join(self.tmp, "ledger.jsonl")),
                        mock.patch.object(fetcher, "CREDITS_FILE", os.path.join(self.tmp, "credits.json")),
                        mock.patch.object(fetcher, "fetch", lambda url, mode=None: {"html": HTML, "source": "cache", "status": 200,
                                                                                    "cost": 0, "level": "cache", "ms": 1}),
                        mock.patch.object(laya, "parse", lambda html, url, pt: dict(LAYA)),
                        mock.patch.object(laya, "page_types", lambda: ["ecommerce_product", "real_estate_listing"])]
        for p in self.patches:
            p.start()
        settings._values = None
        service.KEYS.clear()

    def tearDown(self):
        service.KEYS.clear()
        if store._conn is not None:
            store._conn.close()
        for p in reversed(self.patches):
            p.stop()
        settings._values = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def active_key(self, sp, rollback=None, check_next=False):
        k = service.get_key(KEY)
        k.ks.state, k.ks.parser_version, k.ks.k = routing.ACTIVE, sp["version"], 25
        k.ks.n_since_check = 24 if check_next else 0
        k.spec, k.rollback = sp, rollback
        for v in ([rollback["spec"]] if rollback else []) + [sp]:
            store.add_parser(KEY, v["version"], v, "create", 1.0, 0, 0, 0)
        return k

    def test_parser_request_reports_sources_and_missing(self):
        self.active_key(spec(1))
        code, body = service.scrape(URL, "ecommerce_product")
        self.assertEqual(code, 200)
        m = body["metadata"]
        self.assertEqual(m["route"], "parser")
        self.assertEqual(m["sources"]["title"], "css:h1")
        self.assertEqual(m["sources"]["image"], "meta:og:image")
        self.assertIsNone(m["sources"]["sku"])
        self.assertIn("sku", m["missing"])           # every source empty, Laya did not run
        self.assertIn("brand", m["missing"])         # a required field the parser does not cover
        self.assertIsNone(body["data"]["sku"])
        out = service.request_detail(m["request_id"])["outputs"]["parser"]
        self.assertEqual(out["meta"]["used"]["price"], "css:.now")

    def test_check_request_fills_empty_fields_from_laya_and_skips_untrusted_fields(self):
        sp = spec(1)
        sp["monitor"] = {"skip_laya": ["image"]}
        self.active_key(sp, check_next=True)
        code, body = service.scrape(URL, "ecommerce_product")
        m = body["metadata"]
        self.assertEqual(m["route"], "both")
        self.assertEqual(body["data"]["sku"], "AUS-7")   # Laya's value where every source was empty
        self.assertEqual(m["sources"]["sku"], "laya")
        self.assertEqual(m["filledFromLaya"], ["sku"])
        self.assertNotIn("sku", m["missing"])
        # the overlap is the parser's own output (sku empty = a disagreement), image is not compared
        cmp_ = store.q("SELECT per_field FROM comparisons")[0]["per_field"]
        self.assertIn('"sku"', cmp_)
        self.assertNotIn('"image"', cmp_)
        self.assertLess(m["overlap"], 1.0)

    def test_fields_laya_cannot_check_are_checked_by_their_own_sources(self):
        sp = spec(1, extra={"brand": {"kind": "org", "fallback": "laya",
                                      "sources": [dom("h1"), {"type": "meta", "name": "og:image", "regex": None}]}})
        sp["monitor"] = {"skip_laya": ["brand"]}  # two sources, different values on this page: a defect
        self.active_key(sp, check_next=True)
        code, body = service.scrape(URL, "ecommerce_product")
        per = __import__("json").loads(store.q("SELECT per_field FROM comparisons")[0]["per_field"])
        self.assertEqual(per["brand"]["check"], "sources disagree")
        self.assertIs(per["brand"]["ok"], False)
        self.assertLess(body["metadata"]["overlap"], 1.0)

    def test_new_version_rolls_back_when_it_fails_a_check_the_previous_one_passes(self):
        v1, v2 = spec(1), spec(2, title_css="h2.nothing", extra={"price": {"kind": "price", "sources": [dom(".gone")]}})
        del v1["fields"]["sku"]  # v1 answers for fewer fields, all of them right
        k = self.active_key(v2, rollback={"version": 1, "spec": v1}, check_next=True)
        settings.update({"OVERLAP_LAYA_EMPTY": "skip"}, persist=False)
        code, body = service.scrape(URL, "ecommerce_product")
        self.assertEqual(k.ks.parser_version, 1)
        self.assertIsNone(k.rollback)
        self.assertEqual(k.ks.state, routing.ACTIVE)
        self.assertEqual(store.active_parser(KEY)["version"], 1)
        self.assertIn("rolled back to v1", k.note)

    def test_request_with_html_is_not_fetched(self):
        self.active_key(spec(1))
        page = HTML.replace("Austin Boot", "Boston Boot")
        with mock.patch.object(fetcher, "fetch", side_effect=AssertionError("the page must not be fetched")):
            code, body = service.scrape(URL, "ecommerce_product", html=page)
        self.assertEqual(code, 200)
        self.assertEqual(body["metadata"]["fetch"]["source"], "request")
        self.assertEqual(body["data"]["title"], "Boston Boot")

    def test_unknown_page_type_is_refused(self):
        code, body = service.scrape(URL, "listing_page_unknown", html=HTML)
        self.assertEqual(code, 400)

    def test_endpoint_first_when_on_and_validated(self):
        sp = spec(1)
        for f in sp["fields"].values():
            f["sources"] = f["sources"] + [{"type": "endpoint"}]
        sp["endpoint"] = {"platform": "shopify", "validated": True, "market": {"country": "IT", "currency": "EUR"}}
        self.active_key(sp)
        settings.update({"ENDPOINT_FIRST": True}, persist=False)
        vals = {"title": "Austin Boot", "price": 184.95, "sku": "AUS-7", "image": "https://cdn.x.com/boot-camel.jpg",
                "brand": "Belle & Bloom", "currency": "EUR", "in_stock": True, "description": "Leather"}
        with mock.patch.object(backend, "fetch_values", lambda ep, url, live=True: vals), \
                mock.patch.object(fetcher, "fetch", side_effect=AssertionError("the page must not be fetched")):
            code, body = service.scrape(URL, "ecommerce_product")
        self.assertEqual(code, 200)
        self.assertEqual(body["metadata"]["fetch"]["source"], "endpoint")
        self.assertEqual(body["data"]["sku"], "AUS-7")
        self.assertEqual(body["metadata"]["sources"]["price"], "endpoint")


if __name__ == "__main__":
    unittest.main()
