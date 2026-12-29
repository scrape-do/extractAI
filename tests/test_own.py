"""Fields and models of your own: ~/.extractai/own/<page type>/ (docs/make-it-yours.md)."""
import importlib.util
import json
import os
import subprocess
import sys
import unittest

from extractai import config

from .support import HomeCase

BARCODE = {"name": "barcode", "question": "Which is the product's barcode number (EAN, UPC, GTIN or ISBN)?",
           "pattern": r"\d{8}|\d{12,14}", "words": ["ean", "gtin", "upc"], "markup": ["gtin13", "gtin"]}
PAGE = """<html><head><script type="application/ld+json">{"@type": "Product", "name": "Halden Desk Lamp", "gtin13": "9520123456788"}</script></head>
<body><h1>Halden Desk Lamp</h1><p>$89.95</p><table><tr><td>EAN</td><td>9520123456788</td></tr><tr><td>Order</td><td>12-95201234567881</td></tr></table></body></html>"""


class Own(HomeCase):
    def put(self, text, page_type="product"):
        folder = self.home / "own" / page_type
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "own_fields.json").write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
        return folder

    def test_nothing_there(self):
        self.assertEqual(config.own("product"), (None, None))
        self.assertEqual(config.own_fields("product"), [])

    def test_fields_with_the_installed_model(self):
        self.put({"fields": [BARCODE]})
        spec, model = config.own("product")
        self.assertEqual((spec["fields"][0]["name"], model), ("barcode", None))
        self.assertEqual(config.own_fields("product"), ["barcode"])
        self.assertEqual(config.own_fields("article"), [])

    def test_a_trained_model_takes_over(self):
        folder = self.put({"page_type": "ecommerce_product", "fields": [BARCODE]})
        (folder / "model.safetensors").write_bytes(b"x")
        self.assertEqual(config.own("product")[1], folder)

    def test_what_is_wrong_is_said(self):
        for text, word in (("{", "not usable"), ({"fields": []}, "no fields"), ({"fields": [{**BARCODE, "pattern": "("}]}, "not usable"),
                           ({"fields": [{"name": "barcode", "pattern": "x"}]}, "question")):
            self.put(text)
            with self.assertRaises(config.SetupError) as e:
                config.own("product")
            self.assertIn(word, str(e.exception))
            self.assertIn("own_fields.json", str(e.exception))
            self.assertEqual(config.own_fields("product"), [])


@unittest.skipUnless(importlib.util.find_spec("lxml"), "the engine's packages are not installed")
class Engine(unittest.TestCase):
    """The engine without a model: which pieces of the page would it offer for the new field?"""

    def options(self, spec):
        code = ("import json, sys; sys.path.insert(0, 'ai'); import engine, fields; from candidates import Page, structured\n"
                "page = Page(sys.stdin.read(), 'https://shop.example/p/1'); f = fields.FIELDS['ecommerce_product'][-1]\n"
                "print(json.dumps([[str(c['value']) for c in engine.field_candidates(page, f, [f], {})], structured(page, f)[0]]))")
        env = {**os.environ, "OWN_FIELDS": json.dumps({"page_type": "ecommerce_product", "fields": [spec]}), "PYTHONUTF8": "1"}
        run = subprocess.run([sys.executable, "-c", code], input=PAGE, env=env, cwd=config.app_root(), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        return json.loads(run.stdout.splitlines()[-1])

    def test_whole_values_only(self):
        seen, from_data = self.options(BARCODE)
        self.assertEqual((set(seen), from_data), ({"9520123456788"}, "9520123456788"))

    def test_a_group_is_taken_as_it_is(self):
        self.assertIn("95201234567881", self.options({**BARCODE, "markup": [], "pattern": r"12-(\d{14})"})[0])


class OddPages(unittest.TestCase):
    def test_characters_the_reader_refuses(self):
        from extractai.worker import clean
        self.assertEqual(clean("a\x0bb\x00c&#1;d&#x1F;e\ud800f\n\t&#10;&#x20;&#128;"), "abcdef\n\t&#10;&#x20;&#128;")


if __name__ == "__main__":
    unittest.main()
