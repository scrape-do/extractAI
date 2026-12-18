"""LAYA_RULES (core/laya_rules.py): rules induced from Laya's own answers, no model and no API call in these tests."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import laya, laya_rules, parser_runtime, settings  # noqa: E402


def page(i, price, sku, brand_class="brand"):
    return (f'<html><head><meta property="og:title" content="Shoe {i}">'
            f'<script type="application/ld+json">{{"@type": "Product", "name": "Shoe {i}", "sku": "S-{sku}"}}</script></head>'
            f'<body><h1>Shoe {i}</h1><div id="buy"><span class="price-now">{price} EUR</span></div>'
            f'<div class="{brand_class}">Acme</div></body></html>')


def sample(i, price, sku, price_loc="//div[@id='buy']//span[contains(concat(' ',normalize-space(@class),' '),' price-now ')]",
           brand_class="brand"):
    return {"rid": i, "url": f"https://shop.example/p/{i}", "html": page(i, price, sku, brand_class),
            "laya": {"title": f"Shoe {i}", "price": price, "currency": "EUR", "sku": f"S-{sku}", "brand": "Acme"},
            "conf": {"title": 0.95, "price": 0.9, "currency": 0.9, "sku": 0.9, "brand": 0.7},
            "locators": {"title": "meta:og:title", "price": price_loc, "sku": "ld:Product:sku",
                         "brand": f"//div[contains(concat(' ',normalize-space(@class),' '),' {brand_class} ')]"}}


class TestInduce(unittest.TestCase):
    def test_off_by_default(self):
        self.assertIs(settings.DEFAULTS["LAYA_RULES"], False)
        self.assertEqual(settings.DEFAULTS["LAYA_RULES_N"], 5)

    def test_rules_from_markup_and_from_the_picked_element(self):
        smp = [sample(i, 10 + i, 100 + i) for i in range(5)]
        spec, report, laya_fields = laya_rules.induce(smp, "ecommerce_product", 5)
        f = spec["fields"]
        self.assertEqual(f["title"]["sources"], [{"type": "meta", "name": "og:title"}])
        self.assertEqual(f["sku"]["sources"], [{"type": "jsonld", "ld_type": "Product", "path": "sku"}])
        self.assertEqual(f["price"]["sources"][0]["type"], "dom")
        out = parser_runtime.run(spec, page(9, 77, 909), "https://shop.example/p/9")
        self.assertEqual(out["data"]["price"], 77)
        self.assertEqual(out["data"]["sku"], "S-909")
        self.assertEqual(out["data"]["title"], "Shoe 9")
        for name in ("title", "price", "sku", "brand"):
            self.assertEqual(f[name]["fallback"], "laya")

    def test_no_rule_unless_it_holds_on_n_minus_1(self):
        # the brand element changes class on 2 of 5 pages: no selector reproduces Laya on 4 of 5 -> Laya keeps it
        smp = [sample(i, 10 + i, 100 + i, brand_class=("brand" if i < 3 else f"x{i}y")) for i in range(5)]
        for i, x in enumerate(smp):
            if i >= 3:
                x["laya"]["brand"] = f"Other{i}"
                x["html"] = x["html"].replace(">Acme<", f">Other{i}<")
        spec, report, laya_fields = laya_rules.induce(smp, "ecommerce_product", 5)
        self.assertNotIn("brand", spec["fields"])
        self.assertIn("brand", laya_fields)

    def test_whole_numbers_are_exact(self):
        self.assertFalse(laya_rules.agrees("year", 2015, 2026))
        self.assertTrue(laya_rules.agrees("price", 19.99, 19.99))
        self.assertTrue(laya_rules.agrees("image", "https:////x.example/a.jpg", "https:////x.example/a.jpg"))

    def test_run_job_no_cost(self):
        smp = [sample(i, 10 + i, 100 + i) for i in range(5)]
        s = {**settings.get(), "LAYA_RULES": True, "LAYA_RULES_N": 5}
        res = laya_rules.run_job("shop.example|ecommerce_product|/*", "ecommerce_product", smp, s)
        self.assertEqual(res["model"], "laya-rules")
        self.assertEqual(res["cost_usd"], 0.0)
        self.assertIn("laya_fields", res["spec"])


class TestPartialRead(unittest.TestCase):
    def test_only_installs_the_open_fields(self):
        seen = {}

        def fake_parse(html, url, memory=None, hide_structured=False):
            seen["fields"] = [f["name"] for f in laya.FIELDS["ecommerce_product"]]
            return {"data": {}, "source": {}, "locators": {}}

        class M:
            path, obj, fields = "x", object(), None

        with mock.patch.object(laya.engine, "parse", fake_parse), \
                mock.patch.object(laya, "_registry", lambda: mock.Mock(active={})):
            laya.run_model(M(), "<html></html>", "u", "ecommerce_product", False, only=["brand", "price"])
            self.assertEqual(seen["fields"], ["price", "currency", "brand"])
            laya.run_model(M(), "<html></html>", "u", "ecommerce_product", False)
            self.assertIn("in_stock", seen["fields"])


if __name__ == "__main__":
    unittest.main()
