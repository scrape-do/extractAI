"""Backend endpoint recipes (core/backend.py, fetcher stubbed) and the visual helpers (core/visual.py, no browser)."""
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import backend, settings, visual  # noqa: E402

SHOPIFY_HTML = ('<html><head><link href="//cdn.shopify.com/s/files/theme.css"></head><body><script>Shopify.country = "IT";'
                'Shopify.currency = {"active":"EUR","rate":"1.0"};</script></body></html>')
SHOPIFY_JS = {"title": "Austin Boot", "vendor": "Belle & Bloom", "description": "<p>Leather boot</p>",
              "featured_image": "//cdn.shopify.com/s/files/boot.jpg",
              "variants": [{"id": 1, "price": 18495, "compare_at_price": 24995, "available": False, "sku": "AUS-6"},
                           {"id": 2, "price": 18495, "compare_at_price": None, "available": True, "sku": "AUS-7"}]}
WOO = [{"name": "Coin &amp; Co", "sku": "C-1", "is_in_stock": True, "images": [{"src": "https://w.nl/c.jpg"}],
        "prices": {"price": "1250", "regular_price": "1500", "currency_code": "EUR", "currency_minor_unit": 2}}]
USM = {"listings": [{"listPrice": "985000", "bedroomsTotal": 3, "bathroomsFull": 2, "bathroomsHalf": 1,
                     "buildingAreaTotal": 2080, "address": {"display": "62 Duck Marsh", "city": "Chatham", "stateOrProvince": "MA"}}]}
S = {**settings.DEFAULTS}


class TestRecipes(unittest.TestCase):
    def test_platform_fingerprints(self):
        self.assertEqual(backend.platform_of(SHOPIFY_HTML), "shopify")
        self.assertEqual(backend.platform_of('<link href="/wp-content/plugins/woocommerce/x.css">'), "woocommerce")
        self.assertEqual(backend.platform_of("<script src='https://usmre.com/x.js'></script>"), "union_street_media")
        self.assertEqual(backend.platform_of("<html></html>"), "custom")

    def test_shopify_url_pins_the_pages_market(self):
        url, ctx = backend._shopify_url("https://shop.com/en/products/austin-boot?variant=1", SHOPIFY_HTML)
        self.assertEqual(url, "https://shop.com/en/products/austin-boot.js?country=IT")
        self.assertEqual((ctx["currency"], ctx["vid"]), ("EUR", "1"))
        url, _ = backend._shopify_url("https://shop.com/products/x", "", {"country": "US", "currency": "USD"})
        self.assertEqual(url, "https://shop.com/products/x.js?country=US")
        self.assertIsNone(backend._shopify_url("https://shop.com/collections/x", SHOPIFY_HTML)[0])

    def test_other_recipes(self):
        self.assertEqual(backend._woo_url("https://w.nl/product/coin-a/", "")[0],
                         "https://w.nl/wp-json/wc/store/v1/products?slug=coin-a")
        u = backend._usm_url("https://re.com/listing/MA12345/62-duck-marsh/", "")[0]
        self.assertTrue(u.startswith("https://re.com/api/listings/?listingId=MA12345&standardStatus="))

    def test_mappers(self):
        v = backend.map_shopify_js(SHOPIFY_JS, None, "EUR")  # first available variant
        self.assertEqual((v["price"], v["original_price"], v["sku"], v["in_stock"], v["currency"]), (184.95, None, "AUS-7", True, "EUR"))
        v = backend.map_shopify_js(SHOPIFY_JS, "1", "EUR")   # the variant in the URL
        self.assertEqual((v["original_price"], v["sku"], v["in_stock"]), (249.95, "AUS-6", False))
        self.assertTrue(v["image"].startswith("https://"))
        w = backend.map_woo_store(WOO)
        self.assertEqual((w["price"], w["original_price"], w["currency"], w["title"]), (12.5, 15.0, "EUR", "Coin & Co"))
        u = backend.map_usm(USM)
        self.assertEqual((u["price"], u["bathrooms"], u["area"]), (985000.0, 2.5, {"value": 2080.0, "unit": "sqft"}))

    def test_check_through_the_fetcher(self):
        samples = [{"url": f"https://shop.com/products/p{i}", "html": SHOPIFY_HTML} for i in range(5)]
        calls = []

        def fake(url, live=True):
            calls.append((url, live))
            return {"status": 200, "json": SHOPIFY_JS, "source": "live", "cost": 1}
        with mock.patch.object(backend.fetcher, "fetch_endpoint", fake):
            out = backend.check(samples, "ecommerce_product", {**S, "MODE": "live"}, urls=[samples[3]["url"]])
        self.assertEqual(out["platform"], "shopify")
        self.assertEqual(len(out["values"]), 3)                       # at most 3 pages
        self.assertEqual(calls[0][0], "https://shop.com/products/p3.js?country=IT")  # asked-for pages first
        self.assertTrue(all(live for _, live in calls))
        self.assertEqual(out["credits"], 3)
        self.assertEqual(backend.market_of(out["checked"]), {"country": "IT", "currency": "EUR"})

    def test_replay_mode_reads_the_cache_only_and_off_does_nothing(self):
        samples = [{"url": "https://shop.com/products/p1", "html": SHOPIFY_HTML}]
        with mock.patch.object(backend.fetcher, "fetch_endpoint", lambda url, live=True: {"source": "miss", "json": None, "cost": 0}) as m:
            out = backend.check(samples, "ecommerce_product", {**S, "MODE": "replay"})
        self.assertEqual(out["values"], {})
        self.assertEqual(out["credits"], 0)
        with mock.patch.object(backend.fetcher, "fetch_endpoint") as m:
            out = backend.check(samples, "ecommerce_product", {**S, "BACKEND_CHECK": "off"})
            m.assert_not_called()
        self.assertIsNone(out["recipe"])
        out = backend.check(samples, "real_estate_listing", S)  # a Shopify recipe does not apply to listings
        self.assertIsNone(out["recipe"])

    def test_fetch_values_for_endpoint_first(self):
        ep = {"platform": "shopify", "market": {"country": "IT", "currency": "EUR"}, "validated": True}
        with mock.patch.object(backend.fetcher, "fetch_endpoint", lambda url, live=True: {"json": SHOPIFY_JS, "source": "cache"}):
            v = backend.fetch_values(ep, "https://shop.com/products/austin-boot")
        self.assertEqual((v["price"], v["currency"], v["sku"]), (184.95, "EUR", "AUS-7"))
        with mock.patch.object(backend.fetcher, "fetch_endpoint", lambda url, live=True: {"json": None, "source": "error"}):
            self.assertIsNone(backend.fetch_values(ep, "https://shop.com/products/austin-boot"))


class TestVisual(unittest.TestCase):
    def test_pick_pages_prefers_diverse_templates(self):
        a = {"url": "u1", "html": "<body class='template-product tpl-a'>" + "x" * 10, "laya": {"title": "t", "price": 1, "original_price": 2}}
        b = {"url": "u2", "html": "<body class='template-product tpl-a'>", "laya": {"title": "t", "price": 1, "original_price": 3}}
        c = {"url": "u3", "html": "<body class='template-gift-card'>", "laya": {"title": "t", "price": 1}}
        picked = visual.pick_pages([a, b, c], 2)
        self.assertEqual(picked, ["u1", "u3"])  # the richest page, then the most different one
        self.assertEqual(visual.pick_pages([a, b, c], 2, exclude=("u1",)), ["u2", "u3"])

    def test_outlines_merge_shared_elements_and_find_the_photo(self):
        out = {"used": {"price": "css:.now", "currency": "css:.now", "title": "xpath://h1", "sku": "jsonld:sku",
                        "image": "meta:og:image", "brand": None},
               "data": {"image": "https://cdn.x.com/files/austin-boot_640x.jpg?v=3"}}
        ol = visual.outlines_for(out)
        self.assertIn(("price+currency", "css", ".now"), ol)
        self.assertIn(("title", "xpath", "//h1"), ol)
        img = [x for x in ol if x[0] == "image"][0]
        self.assertIn("contains(@src,'austin-boot')", img[2])
        self.assertEqual(len(ol), 3)  # JSON-LD sku has no element to outline

    def test_blank_and_tiles(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("pillow not installed (requirements-builder.txt)")
        buf = io.BytesIO()
        Image.new("RGB", (300, 300), "white").save(buf, "PNG")
        white = buf.getvalue()
        im = Image.new("RGB", (300, 300), "white")
        d = ImageDraw.Draw(im)
        for y in range(0, 300, 20):
            d.rectangle([10, y, 290, y + 8], fill="black")
        buf = io.BytesIO()
        im.save(buf, "PNG")
        self.assertTrue(visual.blank(white))
        self.assertFalse(visual.blank(buf.getvalue()))
        shot = {"tiles": [b"1", b"2", b"3"], "boxes": {"price": {"found": True, "visible": True, "y": 3000}}}
        self.assertEqual(visual.keep_tiles(shot), [b"1", b"3"])  # the first tile + the one with a box


class SaveAcrossDrivesTest(unittest.TestCase):
    def test_tiles_saved_outside_the_shots_drive_get_an_absolute_path(self):
        # regression (review, 11 Nov): os.path.relpath raised ValueError when <data>/shots and the job folder were on
        # different Windows drives (data on D:, temp on C:)
        import tempfile
        folder = tempfile.mkdtemp(prefix="shots-")
        drive = os.path.splitdrive(folder)[0]
        other = ("Y:" if drive.upper() != "Y:" else "Z:") if drive else ""
        with mock.patch.object(visual, "SHOTS", os.path.join(other or os.sep, "elsewhere", "shots")):
            out = visual.save([b"png1", b"png2"], folder, "A-a1")
        self.assertEqual(len(out), 2)
        for p in out:
            self.assertTrue(os.path.exists(p if os.path.isabs(p) else os.path.join(visual.SHOTS, p)), p)


if __name__ == "__main__":
    unittest.main()
