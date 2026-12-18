"""What the model is shown, round product-v10 step 6 / 7 (27 Nov 2026): brand options without a name list, stock
evidence, the page's own value among the options, the compact option format. No network, no GPU, no model.
Every switch is off by default; the tests turn the module flags on and put them back."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engine"))
sys.path.insert(0, HERE)

import brand_read  # noqa: E402
import engine  # noqa: E402
from candidates import Page  # noqa: E402


def page(body, title="Product | My Shop", head="", url="https://www.myshop.example/p/1"):
    return Page(f"<html><head><title>{title}</title>{head}</head><body>{body}</body></html>", url)


class BrandOptionsWithoutAList(unittest.TestCase):
    def test_label_title_word_and_shop_name_are_offered(self):
        p = page("<nav><a href='/'>Home</a> &gt; <a href='/b/acme'>Acme</a></nav><h1>Acme Drill 18V</h1>"
                 "<table><tr><th>Brand</th><td>Acme Tools</td></tr></table><footer>My Shop</footer>",
                 title="Acme Drill 18V | My Shop", head='<meta property="og:site_name" content="My Shop">')
        opts = brand_read.options_live(p)
        vals = [v for v, _ in opts]
        self.assertIn("Acme Tools", vals)                     # the brand row
        self.assertIn("Acme", vals)                           # a title word the page also prints as a link
        self.assertTrue(any("shop" in c for _, c in opts))    # the shop's name as printed

    def test_no_list_is_read(self):
        # 18 Dec 2026: the brand name list and its two word lists are gone from the engine. brand_read has no reader of a
        # data file left, and no such file sits beside it (scripts/sync_minimal.py copies none)
        for name in ("names", "known", "title_names", "common", "compat", "NAMES_PATH", "COMMON_PATH", "COMPAT_PATH"):
            self.assertFalse(hasattr(brand_read, name), name)
        here = os.path.dirname(os.path.abspath(brand_read.__file__))
        self.assertEqual(sorted(f for f in os.listdir(here) if f.startswith("brand_") and not f.endswith(".py")), [])
        self.assertTrue(brand_read.options_live(page("<h1>Montre Connectée Maxwell GTX12</h1>"), wide=True))

    def test_title_words(self):
        w = dict(brand_read.title_words("Газовая колонка Ariston FAST R Display"))
        self.assertIn("Ariston", " ".join(w))
        w = [t for t, _ in brand_read.title_words("Montre Connectée Maxwell GTX12")]
        self.assertIn("Maxwell", w)
        self.assertEqual(brand_read.title_words("blue cotton shirt for men"), [])   # plain words are not offered
        self.assertEqual(brand_read.title_words("Drill"), [])

    def test_more_places_a_page_names_its_shop_or_maker(self):
        # BRAND_OPTS=4: the web address, the parts of the browser title, the start of the product's name there
        p = page("<h1>Bahama Breeze Bikini</h1><p>Lovely bikini.</p>", title="Ujena Bahama Breeze Bikini - Swimwear Ireland",
                 url="https://www.dom-stroi.example/p/1")
        opts = dict(brand_read.options_live(p, wide=True, more=True))
        self.assertEqual(opts.get("Dom Stroi"), "the shop's web address")
        self.assertEqual(opts.get("Swimwear Ireland"), "a part of the browser title")
        self.assertEqual(opts.get("Ujena"), "start of the browser title")
        plain = dict(brand_read.options_live(p, wide=True))           # none of them without the switch
        self.assertFalse({"Dom Stroi", "Swimwear Ireland", "Ujena"} & set(plain))

    def test_a_one_word_address_is_cut_only_by_the_pages_own_words(self):
        p = page("<h1>Kočárek Sport</h1><p>Jsem ráda, že jste tu. Každá maminkou.</p>", title="Kočárek Sport",
                 url="https://www.jsemmaminkou.example/p/1")
        self.assertIn("Jsem Maminkou", dict(brand_read.options_live(p, wide=True, more=True)))
        q = page("<h1>Kočárek Sport</h1><p>Nothing that spells it.</p>", title="Kočárek Sport",
                 url="https://www.jsemmaminkou.example/p/1")
        self.assertNotIn("the shop's web address", dict(brand_read.options_live(q, wide=True, more=True)).values())


class StockEvidence(unittest.TestCase):
    def test_signals_come_first_and_in_the_pages_words(self):
        p = page("<h1>Honig 250 g</h1><p class='stock'>Ausverkauft</p><form action='/cart/add'><button disabled>In den Warenkorb</button></form>")
        old = engine.STOCK_EVIDENCE
        engine.STOCK_EVIDENCE = True
        try:
            ev = engine.bool_evidence(p, ["in_stock"])
        finally:
            engine.STOCK_EVIDENCE = old
        self.assertTrue(ev.startswith("stock signals:"))
        self.assertIn("Ausverkauft", ev)
        self.assertNotIn("stock signals", engine.bool_evidence(p, ["in_stock"]))   # off: the evidence as before

    def test_the_pages_own_data_is_named(self):
        p = page("<h1>Honig</h1>")
        self.assertTrue(engine.bool_evidence(p, ["in_stock"], {"in_stock": False}).startswith("the page's own data says: not in stock"))


class PagesOwnValueAmongTheOptions(unittest.TestCase):
    def test_an_option_that_holds_it_is_marked(self):
        cands = [{"value": {"value": 20.0, "currency": "EUR"}, "context": "x"}, {"value": {"value": 34.0, "currency": "EUR"}, "context": "y"}]
        out = engine.with_markup_option(cands, 34.0)
        self.assertEqual(len(out), 2)
        self.assertNotIn("flags", out[0])
        self.assertIn("page's own data", out[1]["flags"])

    def test_a_value_no_option_holds_goes_first(self):
        out = engine.with_markup_option([{"value": "Acme", "context": "brand label"}], "Other Brand", "ld:Product:brand")
        self.assertEqual(out[0]["value"], "Other Brand")
        self.assertTrue(out[0]["_markup"])
        self.assertEqual(out[0]["locator"], "ld:Product:brand")
        self.assertEqual(out[1]["value"], "Acme")


class OptionFinders(unittest.TestCase):
    REVIEW = {"name": "review_count", "kind": "count"}
    CODE = {"name": "sku", "kind": "code"}

    def setUp(self):
        self.old = set(engine.LIVE_OPTS)

    def tearDown(self):
        engine.LIVE_OPTS.clear()
        engine.LIVE_OPTS.update(self.old)

    def test_off_by_default(self):
        p = page("<h1>Honey</h1><p>No reviews yet</p><p>Art. nr: 7702</p>")
        engine.LIVE_OPTS.clear()
        self.assertEqual(engine.live_options(p, self.REVIEW, []), [])
        self.assertEqual(engine.live_options(p, self.CODE, []), [])

    def test_zero_reviews_is_offered(self):
        engine.LIVE_OPTS.update({"review0"})
        out = engine.live_options(page("<h1>Honey</h1><div>Reviews (0)</div>"), self.REVIEW, [])
        self.assertEqual([c["value"] for c in out], [0])
        self.assertEqual(engine.live_options(page("<h1>Honey</h1><div>Reviews (12)</div>"), self.REVIEW, []), [])
        have = [{"value": 0, "context": "x"}]
        self.assertEqual(engine.live_options(page("<h1>Honey</h1><div>Reviews (0)</div>"), self.REVIEW, have), have)

    def test_a_labelled_code_is_offered_once(self):
        engine.LIVE_OPTS.update({"codes"})
        p = page("<h1>Drill</h1><p>Art. nr: 7702</p>")
        out = engine.live_options(p, self.CODE, [{"value": "X", "context": ""}])
        self.assertEqual(out[0]["value"], "7702")
        self.assertEqual(len(engine.live_options(p, self.CODE, [{"value": "7702", "context": ""}])), 1)


class CompactOptionFormat(unittest.TestCase):
    def setUp(self):
        self.old = engine.OPT_FMT

    def tearDown(self):
        engine.OPT_FMT = self.old

    def test_default_format_is_unchanged(self):
        c = {"value": {"value": 433, "currency": "EUR"}, "context": "433,00€ [class: price amount]"}
        self.assertEqual(engine.label(c), '{"value": 433, "currency": "EUR"} | 433,00€ [class: price amount]')

    def test_price_marks_and_class_names_come_first(self):
        engine.OPT_FMT = "2"
        c = {"value": {"value": 255.0, "currency": "EUR"}, "context": "Regular price €255,00 [class: price__sale] [struck/old price]",
             "flags": "[struck-through] [also the page's own data]"}
        s = engine.label(c)
        self.assertTrue(s.startswith("255 EUR [struck] [page data too] | [struck/old price] price__sale · Regular price"))
        self.assertEqual(engine.label({"value": "Acme", "context": "start of the product title"}), "Acme | title start")
        self.assertEqual(engine.label({"value": {"value": 5.9, "currency": None}, "context": ""}), "5.9 | ")


if __name__ == "__main__":
    unittest.main()
