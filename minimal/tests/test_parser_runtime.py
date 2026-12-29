"""Declarative parser runtime (core/parser_runtime.py) and the overlap metric (core/overlap.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import overlap, parser_runtime  # noqa: E402
from core.parser_runtime import SpecError  # noqa: E402

HTML = """<html><head><title>Wool Runner | Allbirds</title>
<meta property="og:title" content="Men's Wool Runner">
<meta property="product:price:currency" content="USD">
<script>var x = "<h1>not me</h1>";</script></head>
<body>
<nav><a href="/">Home</a></nav>
<ol class="breadcrumbs"><li><a href="/">Home</a></li><li><a href="/men">Men</a></li><li>Shoes</li></ol>
<h1 class="product-title">Men's Wool Runner</h1>
<div class="price-box"><span class="price price--sale">$98.00</span><s class="price--old">$120</s></div>
<div class="rating" aria-label="4.6 out of 5 stars">4.6</div><a class="reviews">1,234 reviews</a>
<p class="brand">Brand: Allbirds</p>
<p class="sku">SKU: WR-2041</p>
<button name="add" class="add-to-cart">Add to cart</button>
<img class="hero" src="/img/runner.jpg">
</body></html>"""
URL = "https://www.allbirds.com/products/mens-wool-runners"


def rule(**kw):
    base = {"xpath": [], "css": [], "attr": None, "regex": None, "kind": "text", "bool_mode": None}
    base.update(kw)
    return base


class TestRuntime(unittest.TestCase):
    def run_spec(self, fields, html=HTML):
        return parser_runtime.run({"fields": fields}, html, URL)

    def test_basic_fields_and_cleaners(self):
        out = self.run_spec({
            "title": rule(xpath=["//h1"], kind="title"),
            "price": rule(css=[".price--sale"], kind="price"),
            "original_price": rule(css=[".price--old"], kind="price"),
            "rating": rule(xpath=["//div[@class='rating']/@aria-label"], kind="rating"),
            "review_count": rule(css=["a.reviews"], kind="count"),
            "brand": rule(css=["p.brand"], kind="org"),
            "sku": rule(css=["p.sku"], kind="code"),
        })["data"]
        self.assertEqual(out["title"], "Men's Wool Runner")
        self.assertEqual(out["price"], 98)
        self.assertEqual(out["currency"], "USD")  # from the price text, like the engine
        self.assertEqual(out["original_price"], 120)
        self.assertEqual(out["rating"], 4.6)
        self.assertEqual(out["review_count"], 1234)
        self.assertEqual(out["brand"], "Allbirds")  # "Brand:" prefix removed by Laya's org cleaner
        self.assertEqual(out["sku"], "WR-2041")

    def test_first_selector_with_value_wins(self):
        out = self.run_spec({"title": rule(xpath=["//h2", "//h1[@class='nope']", "//h1"], css=["title"], kind="title")})
        self.assertEqual(out["data"]["title"], "Men's Wool Runner")
        self.assertEqual(out["used"]["title"], "xpath://h1")

    def test_css_after_xpath(self):
        out = self.run_spec({"title": rule(xpath=["//h3"], css=["h1.product-title"], kind="title")})
        self.assertEqual(out["used"]["title"], "css:h1.product-title")

    def test_attr_and_meta(self):
        out = self.run_spec({"title": rule(xpath=["//meta[@property='og:title']"], attr="content", kind="title"),
                             "image": rule(css=["img.hero"], attr="src", kind="image")})["data"]
        self.assertEqual(out["title"], "Men's Wool Runner")
        self.assertEqual(out["image"], "https://www.allbirds.com/img/runner.jpg")

    def test_regex_group(self):
        out = self.run_spec({"sku": rule(css=["p.sku"], regex=r"SKU:\s*([A-Z]+-\d+)", kind="code")})["data"]
        self.assertEqual(out["sku"], "WR-2041")

    def test_regex_then_number_fallback(self):
        html = HTML.replace("<p class=\"sku\">", "<p class=\"beds\">4 bd · 3 ba</p><p class=\"sku\">")
        out = parser_runtime.run({"fields": {"bedrooms": rule(css=["p.beds"], regex=r"(\d+)\s*bd", kind="beds")}}, html, URL)
        self.assertEqual(out["data"]["bedrooms"], 4)

    def test_scripts_are_not_in_the_dom(self):
        out = self.run_spec({"title": rule(xpath=["//script"], kind="title")})
        self.assertIsNone(out["data"]["title"])

    def test_bool_modes(self):
        out = self.run_spec({
            "in_stock": rule(css=["button.add-to-cart"], kind="bool", bool_mode="exists"),
        })["data"]
        self.assertIs(out["in_stock"], True)
        out = self.run_spec({"in_stock": rule(css=["button.sold-out"], kind="bool", bool_mode="exists")})["data"]
        self.assertIs(out["in_stock"], False)
        out = self.run_spec({"in_stock": rule(css=["button.add-to-cart"], kind="bool", bool_mode="match", regex="sold out")})["data"]
        self.assertIs(out["in_stock"], False)
        out = self.run_spec({"in_stock": rule(css=["button.add-to-cart"], kind="bool", bool_mode="match", regex="add to cart")})["data"]
        self.assertIs(out["in_stock"], True)

    def test_breadcrumbs_list(self):
        out = self.run_spec({"breadcrumbs": rule(css=["ol.breadcrumbs li"], kind="breadcrumbs")})["data"]
        self.assertEqual(out["breadcrumbs"], ["Home", "Men", "Shoes"])

    def test_old_price_not_above_price_dropped(self):
        html = HTML.replace("$120", "$90")
        out = parser_runtime.run({"fields": {"price": rule(css=[".price--sale"], kind="price"),
                                             "original_price": rule(css=[".price--old"], kind="price")}}, html, URL)
        self.assertIsNone(out["data"]["original_price"])

    def test_currency_kind(self):
        self.assertEqual(parser_runtime.currency_of("$4,936/mo"), "USD")
        self.assertEqual(parser_runtime.currency_of("usd"), "USD")
        self.assertEqual(parser_runtime.currency_of("1.299,00 €"), "EUR")
        self.assertIsNone(parser_runtime.currency_of("4936"))
        out = self.run_spec({"currency": rule(xpath=["//meta[@property='product:price:currency']"], attr="content", kind="currency")})
        self.assertEqual(out["data"]["currency"], "USD")

    def test_missing_selector_gives_none(self):
        out = self.run_spec({"rating": rule(css=[".does-not-exist"], kind="rating")})["data"]
        self.assertIsNone(out["rating"])

    def test_bad_selectors_do_not_crash(self):
        out = self.run_spec({"title": rule(xpath=["//h1[", "//h1"], css=["h1[[["], kind="title")})
        self.assertEqual(out["data"]["title"], "Men's Wool Runner")

    def test_shape_validation(self):
        names = ["title", "price"]
        parser_runtime.validate_spec_shape({"fields": {"title": rule(xpath=["//h1"])}}, names)
        with self.assertRaises(SpecError):
            parser_runtime.validate_spec_shape({"fields": {"nope": rule(xpath=["//h1"])}}, names)
        with self.assertRaises(SpecError):
            parser_runtime.validate_spec_shape({"fields": {"title": rule()}}, names)
        with self.assertRaises(SpecError):
            parser_runtime.validate_spec_shape({"fields": {"title": rule(xpath=["//h1["])}}, names)


class TestOverlap(unittest.TestCase):
    def test_union_of_filled_fields(self):
        ov, per = overlap.overlap({"title": "A shoe", "price": 98, "brand": None},
                                  {"title": "A shoe", "price": 98.0, "brand": "Allbirds", "sku": None})
        self.assertAlmostEqual(ov, 2 / 3)
        self.assertFalse(per["brand"]["ok"])
        self.assertNotIn("sku", per)

    def test_both_empty_is_full(self):
        self.assertEqual(overlap.overlap({}, {})[0], 1.0)

    def test_min_conf_skips_unsure_laya_fields(self):
        p, l = {"title": "x", "brand": "B"}, {"title": "x", "brand": "C"}
        self.assertEqual(overlap.overlap(p, l, {"title": 0.9, "brand": 0.2})[0], 0.5)
        self.assertEqual(overlap.overlap(p, l, {"title": 0.9, "brand": 0.2}, min_conf=0.3)[0], 1.0)

    def test_laya_empty_skip(self):
        p, l = {"title": "x", "brand": "B"}, {"title": "x", "brand": None}
        self.assertEqual(overlap.overlap(p, l)[0], 0.5)  # spec: union, Laya's empty brand is a disagreement
        self.assertEqual(overlap.overlap(p, l, laya_empty="skip")[0], 1.0)
        # a broken parser still shows: the parser is empty where Laya has a value
        self.assertEqual(overlap.overlap({"title": None}, {"title": "x"}, laya_empty="skip")[0], 0.0)

    def test_agreement_counts_confident_only(self):
        pairs = [({"title": "x", "price": 1}, {"title": "x", "price": 2, "sku": "s"}, {"title": 0.9, "price": 0.9, "sku": 0.1})]
        ag, n, fails, cov = overlap.agreement(pairs, confident=0.5)
        self.assertEqual((ag, n, cov), (0.5, 2, 1.0))
        self.assertEqual(fails[0]["field"], "price")
        # judged on the parser's fields only: price is left out, coverage drops to 1 of 2
        ag, n, fails, cov = overlap.agreement(pairs, confident=0.5, covered={"title"})
        self.assertEqual((ag, n, cov), (1.0, 1, 0.5))

    def test_covered_fields_include_currency_with_price(self):
        self.assertEqual(overlap.covered_fields({"fields": {"price": {}, "title": {}}}), {"price", "title", "currency"})

    def test_bool_and_list_compare(self):
        self.assertTrue(overlap.same(True, True))
        self.assertFalse(overlap.same(True, False))
        self.assertTrue(overlap.same(["Home", "Men"], ["home", "men"]))


if __name__ == "__main__":
    unittest.main()
