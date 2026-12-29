import unittest

from types import SimpleNamespace

from extractai import page_types as pt
from extractai.client import Page
from extractai.reader import origin, read


class PageTypes(unittest.TestCase):
    def test_every_spelling_people_try(self):
        for text, want in {"product": "product", "Products": "product", "real estate": "real-estate", "real_estate": "real-estate",
                           "car": "vehicle", "listing": "list", "news": "article", "ecommerce_product": "product",
                           "real_estate_listing": "real-estate", "AUTO": "auto"}.items():
            with self.subTest(text):
                self.assertEqual(pt.resolve(text), want)

    def test_where_a_value_came_from(self):
        for engine, says in {"laya:0.97": "model", "structured": "page data", "structured:0.97": "page data", "agree:0.99": "both",
                             "structured-stands:0.60": "page data", "laya-fill:0.31": "guess", "price": "rule", "page": "rule", "model": "model"}.items():
            self.assertEqual(origin(engine), says, engine)

    def test_an_unsure_type_is_said(self):
        def answer(sure, page_type="article", url="https://news.example.com/1"):
            meta = {"type_confidence": sure} if sure else {}
            pool = SimpleNamespace(read=lambda html, url, kind: {"type": page_type, "data": {}, "confidence": {}, "source": {}, "meta": meta})
            return read(pool, url=url, html="<p>x</p>")["meta"].get("warning")
        self.assertIsNone(answer(0.9))
        self.assertIsNone(answer(None))                              # the caller named the type
        self.assertEqual(answer(0.5), "Not sure that this is an article page. Name the type if you know it.")
        self.assertIn("a list page", answer(0.5, "list"))
        self.assertIn("which address the page came from", answer(0.5, url=None))
        self.assertIsNone(answer(0.5, None))                         # none of the types: it has its own note

    def test_a_field_the_page_type_does_not_have(self):
        page = Page({"url": "https://shop.example.com/lamps", "type": "list", "data": {"items": []}})
        with self.assertRaises(KeyError) as e:
            page["price"]
        self.assertIn("type: list", str(e.exception))
        self.assertIn("items", str(e.exception))

    def test_unknown_names_say_what_is_possible(self):
        with self.assertRaises(ValueError) as e:
            pt.resolve("recipe")
        self.assertIn("product", str(e.exception))

    def test_lists(self):
        self.assertEqual(pt.resolve_many("article, product"), ["product", "article"])
        self.assertEqual(pt.resolve_many("all"), list(pt.NAMES))

    def test_detector_classes(self):
        for t in pt.TYPES:
            if t.name != "reviews":                 # reviews are part of other pages, the detector never answers it
                self.assertEqual(pt.from_router(t.router_class), t.name)
        self.assertIsNone(pt.from_router("none"))


if __name__ == "__main__":
    unittest.main()
