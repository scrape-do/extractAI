"""Labels read off the page (round product-v10, 27 Nov 2026): the rule-made labels, the merge with a screenshot reader's
answer, and the two ways a row teaches "leave it empty". No network, no GPU, no model.

  python -m unittest discover -s training/tests        (from the repo root)
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import lib  # noqa: E402

lib.add_paths()
sys.path.insert(0, os.path.join(lib.REPO, "bench"))
import teacher_rows  # noqa: E402


class MergeWithAScreenshotReader(unittest.TestCase):
    RULES = {"title": "Drill 18V", "price": 120.0, "brand": "My Shop", "sku": "AB-1", "review_count": 0, "in_stock": True,
             "original_price": 150.0, "description": "kept as it is"}

    def test_its_value_wins_where_it_gives_one(self):
        ans = {"page_ok": True, "title": "Acme Drill 18V", "price": 99.0, "brand": "Acme", "brand_where": "title", "sku": "AB-1",
               "in_stock": False, "original_price": None, "rating": 4.5, "review_count": 12}
        out, notes = teacher_rows.merge_vlm(ans, self.RULES)
        self.assertEqual((out["title"], out["price"], out["brand"], out["in_stock"]), ("Acme Drill 18V", 99.0, "Acme", False))
        self.assertEqual(out["rating"], 4.5)
        self.assertEqual(out["review_count"], 12)
        self.assertNotIn("original_price", out)          # it sees the page: no old price is shown
        self.assertEqual(out["description"], "kept as it is")
        self.assertEqual(notes["brand"], "screenshot reader")

    def test_where_it_gives_nothing(self):
        ans = {"page_ok": True, "title": None, "price": None, "brand": "X", "brand_where": "none", "sku": None,
               "in_stock": None, "original_price": None, "rating": None, "review_count": None}
        out, _ = teacher_rows.merge_vlm(ans, self.RULES)
        self.assertEqual((out["title"], out["price"], out["brand"], out["in_stock"]), ("Drill 18V", 120.0, "My Shop", True))
        self.assertNotIn("sku", out)                     # no code shown
        self.assertEqual(out["review_count"], 0)         # the rules read a printed zero: kept
        out, _ = teacher_rows.merge_vlm(ans, {**self.RULES, "review_count": 7})
        self.assertNotIn("review_count", out)            # a count only the markup knows is not shown


class TwoWaysToTeachEmpty(unittest.TestCase):
    def test_variants(self):
        row = {"state": {"url": "u"}, "questions": {"price": 1, "sku": 2, "brand": 3}, "expected": {"price": "c0", "sku": "none", "brand": "none"},
               "_absent": ["sku"], "_miss": ["brand"]}
        a, b = teacher_rows.variants(dict(row))
        self.assertEqual(sorted(a["questions"]), ["price", "sku"])      # A: the absent field is asked, the miss is not
        self.assertEqual(sorted(b["questions"]), ["brand", "price"])    # B: the other way round
        self.assertNotIn("_absent", a)
        only_miss = {"state": {}, "questions": {"brand": 3}, "expected": {"brand": "none"}, "_absent": [], "_miss": ["brand"]}
        self.assertIsNone(teacher_rows.variants(only_miss)[0])


if __name__ == "__main__":
    unittest.main()
