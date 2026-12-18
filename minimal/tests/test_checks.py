"""Acceptance checks of a parser (core/checks.py): references, required fields, source conflicts, screenshot verdicts."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import checks, settings  # noqa: E402

S = {**settings.DEFAULTS}


def page(i, price="49.00", ld_price="49.00", sku="SK-%d", has_ld=True, sale=None):
    ld = (f'<script type="application/ld+json">{{"@type":"Product","name":"Item {i}","sku":"{sku % i}",'
          f'"brand":{{"@type":"Brand","name":"Acme"}},"offers":{{"@type":"Offer","price":"{ld_price}","priceCurrency":"EUR",'
          f'"availability":"https://schema.org/InStock"}}}}</script>') if has_ld else ""
    old = f'<s class="was">€{sale}</s>' if sale else ""
    html = (f"<html><head>{ld}<meta property='og:image' content='https://cdn.x.com/i{i}.jpg'></head><body>"
            f"<h1>Item {i}</h1><span class='now'>€{price}</span>{old}<p class='sku'>SKU: {sku % i}</p>"
            f"<div class='desc'>A long description of item number {i}, made of wool.</div></body></html>")
    return {"url": f"https://x.com/p/{i}", "html": html, "laya": {"title": f"Item {i}", "price": float(price)},
            "conf": {"title": 0.95, "price": 0.95}}


def dom(*css):
    return {"type": "dom", "xpath": [], "css": list(css), "attr": None, "regex": None, "bool_mode": None}


def ld(path):
    return {"type": "jsonld", "path": path, "ld_type": "Product", "regex": None}


FULL = {"fields": {
    "title": {"kind": "title", "sources": [dom("h1")]},
    "price": {"kind": "price", "sources": [dom(".now"), ld("offers.price")]},
    "currency": {"kind": "currency", "sources": [ld("offers.priceCurrency")]},
    "in_stock": {"kind": "bool", "sources": [ld("offers.availability")]},
    "brand": {"kind": "org", "sources": [ld("brand.name")]},
    "sku": {"kind": "code", "sources": [ld("sku"), dom(".sku")]},
    "description": {"kind": "text", "sources": [dom(".desc")]},
    "image": {"kind": "image", "sources": [{"type": "meta", "name": "og:image", "regex": None}]},
    "original_price": {"kind": "price", "sources": [dom("s.was")]},
}}
PT = "ecommerce_product"


class TestAgree(unittest.TestCase):
    def test_kinds(self):
        self.assertTrue(checks.agree("image", "https://cdn.shopify.com/s/files/a/b/hoodie_640x.jpg?v=1", "//cdn.shopify.com/s/files/a/b/hoodie.jpg"))
        self.assertFalse(checks.agree("image", "https://x.com/a.jpg", "https://x.com/b.jpg"))
        self.assertTrue(checks.agree("price", 98, "98.4"))
        self.assertFalse(checks.agree("price", 98, 120))
        self.assertTrue(checks.agree("code", "wr-2041", "WR2041"))
        self.assertTrue(checks.agree("org", "Belle & Bloom", "Belle &amp; Bloom"))
        self.assertTrue(checks.agree("breadcrumbs", ["Home", "Men", "Shoes"], ["Men", "Shoes"]))
        self.assertTrue(checks.agree("text", "Made from an ultra soft medium weight Viscose, the hoodie ...",
                                     "Made from an ultra soft medium weight viscose. The hoodie is"))
        self.assertTrue(checks.agree("area", {"value": 2080, "unit": "Square Feet"}, {"value": 2080, "unit": "sqft"}))
        self.assertFalse(checks.agree("bool", True, "true"))
        self.assertFalse(checks.agree("title", None, "x"))


class TestValidate(unittest.TestCase):
    def test_good_parser_is_accepted(self):
        pages = [page(i) for i in range(6)]
        rep = checks.validate(FULL, pages, PT, S)
        self.assertEqual(rep["why"], [])
        self.assertTrue(rep["accepted"])
        self.assertEqual(rep["n"], 6)
        self.assertEqual(rep["conflicts"], 0)
        self.assertEqual(rep["required"]["sku"], [6, 6])

    def test_required_field_missing_where_the_page_has_it(self):
        spec = {"fields": {k: v for k, v in FULL["fields"].items() if k != "sku"}}
        rep = checks.validate(spec, [page(i) for i in range(4)], PT, S)
        self.assertFalse(rep["accepted"])
        self.assertEqual(rep["required"]["sku"], [0, 4])  # the page's JSON-LD proves it has a SKU
        self.assertTrue(any("sku empty on 4 of 4" in w for w in rep["why"]))
        self.assertTrue(all(f["evidence"].startswith("page data ld:") for f in rep["failures"] if f["kind"] == "required_missing"))

    def test_no_evidence_no_requirement(self):
        pages = [page(i, has_ld=False) for i in range(3)]
        spec = {"fields": {k: FULL["fields"][k] for k in ("title", "price", "description", "image")}}
        rep = checks.validate(spec, pages, PT, S)
        self.assertNotIn("sku", rep["required"])  # no JSON-LD, no confident Laya value: nothing proves a SKU

    def test_two_sources_that_disagree_are_a_defect(self):
        pages = [page(0, ld_price="59.00"), page(1), page(2)]
        rep = checks.validate(FULL, pages, PT, S)
        self.assertEqual(rep["conflicts"], 1)
        self.assertFalse(rep["accepted"])
        c = [f for f in rep["failures"] if f["kind"] == "conflict"][0]
        self.assertEqual(c["field"], "price")

    def test_screenshot_verdict_beats_laya(self):
        pages = [page(i) for i in range(3)]
        for p in pages:
            p["laya"]["title"] = "Related item"  # Laya confidently wrong everywhere
        rep = checks.validate(FULL, pages, PT, S)
        self.assertLess(rep["agreement"], 1.0)
        verdicts = {(p["url"], "title"): {"verdict": "ok", "value": p["url"].replace("https://x.com/p/", "Item "), "shown_value": None}
                    for p in pages[:2]}
        rep = checks.validate(FULL, pages, PT, S, verdicts=verdicts)
        self.assertEqual(rep["by_ref"]["screenshot"], [2, 2])
        self.assertIn("title", rep["laya_unreliable"])  # proven wrong twice: Laya's title is not used for this site
        self.assertEqual([f for f in rep["failures"] if f["field"] == "title"], [])
        self.assertTrue(rep["accepted"], rep["why"])

    def test_page_data_referees_dom_values_before_laya(self):
        pages = [page(i) for i in range(3)]
        for p in pages:
            p["laya"]["price"] = 5.0
        rep = checks.validate(FULL, pages, PT, S)
        self.assertEqual(rep["by_ref"]["page data"][1] >= 3, True)  # the DOM price is judged by the page's JSON-LD
        self.assertNotIn("price", [f["field"] for f in rep["failures"]])

    def test_page_data_proven_wrong_is_dropped_as_a_referee(self):
        # JSON-LD carries the ex-VAT price (49 / 1.21 = 40.50); the page shows 49, screenshots confirm it twice
        pages = [page(i, ld_price="40.50") for i in range(4)]
        spec = {"fields": {k: v for k, v in FULL["fields"].items()}}
        spec["fields"]["price"] = {"kind": "price", "sources": [dom(".now")]}
        rep = checks.validate(spec, pages, PT, S)
        self.assertEqual(rep["by_ref"]["page data"][0] < rep["by_ref"]["page data"][1], True)  # 4 "disagreements"
        verdicts = {(p["url"], "price"): {"verdict": "ok", "value": 49, "shown_value": None} for p in pages[:2]}
        rep = checks.validate(spec, pages, PT, S, verdicts=verdicts)
        self.assertIn("price", rep["page_data_unreliable"])
        self.assertEqual([f for f in rep["failures"] if f["field"] == "price"], [])  # the other 2 pages fall to Laya (49)

    def test_shop_name_is_no_brand_evidence(self):
        html = ('<html><head><script type="application/ld+json">{"@type":"Product","name":"Coin","offers":{"@type":"Offer",'
                '"price":"9.95","seller":{"@type":"Organization","name":"101 munten"}}}</script></head><body><h1>Coin</h1></body></html>')
        from candidates import Page
        ev = checks.page_evidence(Page(html, "https://x.com/p"), PT)
        self.assertNotIn("brand", ev)
        self.assertEqual(ev["price"]["value"], 9.95)

    def test_monitor_skip(self):
        self.assertEqual(checks.monitor_skip({"laya_unreliable": ["price"], "laya_live": {"sku": [1, 10], "title": [9, 10], "brand": [0, 2]}}),
                         ["price", "sku"])

    def test_wrong_verdict_and_endpoint_are_failures(self):
        pages = [page(i) for i in range(3)]
        u = pages[0]["url"]
        rep = checks.validate(FULL, pages, PT, S, verdicts={(u, "title"): {"verdict": "wrong", "value": "Item 0", "shown_value": "Item Zero"}},
                              endpoint={pages[1]["url"]: {"price": 44.0, "sku": "SK-1"}})
        refs = {(f["url"], f["field"]): f.get("ref") for f in rep["failures"]}
        self.assertEqual(refs[(u, "title")], "screenshot")
        self.assertEqual(refs[(pages[1]["url"], "price")], "endpoint")
        self.assertEqual(rep["endpoint"], {"pages": 1, "judged": 2, "agree": 1})

    def test_visual_values_must_be_judged(self):
        pages = [page(i) for i in range(3)]
        rep = checks.validate(FULL, pages, PT, S, visual_pages=[pages[0]["url"]])
        self.assertFalse(rep["accepted"])
        self.assertGreater(rep["visual"]["stale"], 0)
        out = next(o for o in rep["outputs"] if o["url"] == pages[0]["url"])
        verdicts = {(pages[0]["url"], f): {"verdict": "ok", "value": v} for f, v in out["data"].items()}
        verdicts[(pages[0]["url"], "rating")] = {"verdict": "ok", "value": None}
        rep = checks.validate(FULL, pages, PT, S, verdicts=verdicts, visual_pages=[pages[0]["url"]])
        self.assertEqual(rep["visual"]["stale"], 0)
        self.assertTrue(rep["accepted"], rep["why"])
        verdicts[(pages[0]["url"], "price")] = {"verdict": "wrong", "value": 49, "shown_value": "39.00"}
        rep = checks.validate(FULL, pages, PT, S, verdicts=verdicts, visual_pages=[pages[0]["url"]])
        self.assertFalse(rep["accepted"])
        self.assertEqual(rep["visual"]["wrong"], 1)

    def test_set_aside_pages_and_their_limit(self):
        pages = [page(i) for i in range(10)]
        rep = checks.validate(FULL, pages, PT, S, excluded={pages[0]["url"]: "home page"})
        self.assertEqual((rep["n"], rep["n_excluded"]), (9, 1))
        self.assertTrue(rep["accepted"])
        rep = checks.validate(FULL, pages, PT, S, excluded={p["url"]: "x" for p in pages[:4]})
        self.assertFalse(rep["accepted"])  # 40% > EXCLUDE_MAX

    def test_laya_only_evidence_discounted_when_screenshots_show_no_value(self):
        pages = [page(i, has_ld=False) for i in range(3)]
        for p in pages:
            p["laya"]["sku"], p["conf"]["sku"] = "Size guide", 0.9
        spec = {"fields": {k: FULL["fields"][k] for k in ("title", "price", "description", "image")}}
        rep = checks.validate(spec, pages, PT, S)
        self.assertEqual(rep["required"]["sku"], [0, 3])
        v = {(pages[0]["url"], "sku"): {"verdict": "ok", "value": None}}
        rep = checks.validate(spec, pages, PT, S, verdicts=v)
        self.assertNotIn("sku", rep["required"])
        self.assertIn("sku", rep["laya_junk"])


if __name__ == "__main__":
    unittest.main()
