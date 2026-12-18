"""READ_FIXES, second set (26 Nov 2026): the brand reader and the late rule modules, on small pages. No network, no GPU,
no model. The engine folder is put first on the path so `import brand_read` finds the hand-over copy."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engine"))

sys.path.insert(0, HERE)
import brand_read  # noqa: E402
from candidates import Page  # noqa: E402


def page(body, title="Product | My Shop", head="", url="https://www.myshop.example/p/1"):
    return Page(f"<html><head><title>{title}</title>{head}</head><body>{body}</body></html>", url), url


class BrandRead(unittest.TestCase):
    def read(self, body, pick, markup=None, title=None, **kw):
        p, u = page(body, **kw)
        return brand_read.read(p, u, pick, markup, title)

    def test_label_cell_beats_a_shop_name_pick(self):
        r = self.read("<h1>Drill 18V</h1><table><tr><th>Brand</th><td>Acme Tools</td></tr></table>", "My Shop", title="Drill 18V")
        self.assertEqual(r[0], "Acme Tools")
        self.assertIn("label", r[1])

    def test_label_in_one_element_and_other_languages(self):
        for html in ("<p>Hersteller: Bosch</p>", "<div><strong>Výrobce:</strong> Bosch</div>", "<li>Бренд/Производитель: Bosch</li>",
                     "<div class='attr-item'><div class='attr-name'><span>●</span> Hãng sx:</div><div class='attr-value'>Bosch</div></div>"):
            r = self.read("<h1>GSR 18</h1>" + html, "myshop.example", title="GSR 18")
            self.assertEqual(r and r[0], "Bosch", html)

    def test_brand_logo_link_gives_its_target(self):
        r = self.read("<h1>Pump UPS 15</h1><div class='manufacturer'><strong>Výrobce: </strong>"
                      "<a href='/brands/manufacturers/thermona?tmpl=x'><img src='t.png'></a></div>", "My Shop s.r.o", title="Pump UPS 15")
        self.assertEqual(r[0], "Thermona")

    def test_a_country_is_not_a_brand(self):
        self.assertIsNone(self.read("<h1>Bag</h1><p>Manufacturer: China</p>", "My Shop", title="Bag"))

    def test_meta_brand_needs_the_title_to_agree(self):
        head = '<meta property="product:brand" content="Sahara">'
        r = self.read("<h1>Sahara Rapid BBQ</h1>", "Forget selection @ store", title="Sahara Rapid BBQ", head=head)
        self.assertEqual(r[0], "Sahara")
        self.assertIsNone(self.read("<h1>Rapid BBQ</h1>", "My Shop", title="Rapid BBQ", head=head))  # 2.0 alone is not enough

    def test_no_name_list(self):
        # 18 Dec 2026: the brand name list is gone (nothing built from data is read when serving), so a name inside the
        # title, with nothing on the page naming it a brand, never replaces the pick
        for name in ("names", "known", "title_names", "common", "compat"):
            self.assertFalse(hasattr(brand_read, name), name)
        for title in ("Монитор LG 27MR400", "Acebos ballerina taupe", "Top with lace", "Spotting scope Paragon 8-24"):
            self.assertIsNone(self.read(f"<h1>{title}</h1>", "My Shop", title=title), title)

    def test_supported_pick_is_kept(self):
        self.assertIsNone(self.read("<h1>Sony WH-1000</h1><p>Brand: Sony</p>", "Sony", title="Sony WH-1000"))

    def test_shop_name_as_printed(self):
        # a clean one-word shop name is left as the model gave it (re-spacing it lost as often as it gained on fresh6)
        self.assertIsNone(self.read("<h1>Trash can</h1><footer>© OCC Outdoors</footer>", "OCCOutdoors", title="Trash can",
                                    head='<meta property="og:site_name" content="OCC Outdoors">', url="https://www.occoutdoors.com/p/1"))
        # made-up contact line of the same shape (an order e-mail, a 9-digit phone, "Follow us:"): a junk pick
        r = self.read("<h1>Trash can</h1><footer>© OCC Outdoors</footer>", "pedidos@occoutdoors.example 955000000 Follow us:", title="Trash can",
                      head='<meta property="og:site_name" content="OCC Outdoors">', url="https://www.occoutdoors.com/p/1")
        self.assertEqual(r, ("OCC Outdoors", "brand-read:shop-name"))
        r = self.read("<h1>Trash can</h1>", "occoutdoors.com", title="Trash can",
                      head='<meta property="og:site_name" content="OCC Outdoors">', url="https://www.occoutdoors.com/p/1")
        self.assertEqual(r[0], "OCC Outdoors")

    def test_tidy(self):
        self.assertEqual(self.read("<h1>Pins</h1>", "Produttore: Prym", title="Pins")[0], "Prym")
        self.assertEqual(brand_read.tidy_pick("Zolemba B.V 2013-2026"), "Zolemba B.V")

    def test_options_for_the_model(self):
        p, u = page("<h1>Acebos ballerina taupe</h1><p>Marke: Acebos</p>")
        opts = brand_read.options(p, u)
        self.assertEqual(opts[0], ("Acebos", "brand label"))
        p, u = page("<h1>Barikit PWK carburettor 36mm</h1>")
        self.assertIn(("Barikit", "start of the product title"), brand_read.options(p, u))


class LateModules(unittest.TestCase):
    def test_each_module_leaves_a_plain_page_alone(self):
        import importlib
        p, u = page("<h1>Chair</h1><span class='price'>€ 49,00</span><button>Add to cart</button>")
        data = {"title": "Chair", "price": 49.0, "currency": "EUR", "in_stock": True, "brand": None, "sku": None,
                "original_price": None, "rating": None, "review_count": None}
        source = {"title": "laya:0.99", "price": "laya:0.98", "in_stock": "laya:0.97"}
        for mod in ("fix_price", "fix_codes", "fix_stock"):
            out = importlib.import_module(mod).apply(p, u, dict(data), dict(source), {**data, "_source": dict(source)})
            self.assertEqual(out, {}, mod)

    def test_a_failing_rule_set_never_costs_the_page_its_answers(self):
        import engine
        import fix_codes
        import fix_price
        p, u = page("<h1>Chair</h1><span class='price'>€ 49,00</span><button>Add to cart</button>")
        data = {"title": "Chair", "price": 49.0, "currency": "EUR", "in_stock": True, "brand": None, "sku": "AB 12",
                "original_price": None, "rating": None, "review_count": None}
        source = {"title": "laya:0.99", "price": "laya:0.98", "in_stock": "laya:0.97", "sku": "laya:0.90"}
        before, was = dict(data), (engine.READ_FIXES, fix_price.apply, fix_codes.apply, brand_read.read, dict(engine.LATE_ERRORS))

        def broken(*a, **k):
            raise ValueError("a page no rule expected")
        try:
            engine.READ_FIXES = {"price", "codes", "stock", "brand2"}
            fix_price.apply = broken
            fix_codes.apply = lambda *a, **k: {"sku": ("AB12", "rule:test")}   # the set after the broken one still runs
            brand_read.read = broken
            engine.late_fixes(p, u, data, source, {**data, "_source": dict(source)}, {})
            self.assertEqual({**before, "sku": "AB12"}, data)
            self.assertEqual(source["sku"], "rule:test")
            self.assertEqual(engine.LATE_ERRORS.get("price", 0), was[4].get("price", 0) + 1)
            self.assertEqual(engine.LATE_ERRORS.get("brand2", 0), was[4].get("brand2", 0) + 1)
        finally:
            engine.READ_FIXES, fix_price.apply, fix_codes.apply, brand_read.read = was[:4]


if __name__ == "__main__":
    unittest.main()
