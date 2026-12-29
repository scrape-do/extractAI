"""Laya failure sites (core/failures.py): grading Laya against the verified parser, keeping pages, harvest, export."""
import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import failures, settings  # noqa: E402

S = {**settings.DEFAULTS, "FAILURE_MAX_PAGES": 5, "FAILURE_HARVEST_PAGES": 3}
KEY = "shop.example|ecommerce_product|/*"
SPEC = {"version": 2, "fields": {"title": {}, "price": {}, "sku": {}, "brand": {}, "description": {}}}


def report(outs, unreliable=()):
    return {"n": len(outs), "outputs": [{"url": u, "data": d} for u, d in outs.items()], "laya_unreliable": list(unreliable),
            "visual": {"ok": 6, "judged": 6}, "endpoint": {"agree": 2, "judged": 2}}


def html(i):
    return f"<html><head><title>Item {i}</title></head><body><h1>Item {i}</h1><span>€{10 + i}.00</span></body></html>"


class Grade(unittest.TestCase):
    def test_right_wrong_and_missed(self):
        outs = {"https://shop.example/p/1": {"title": "Item 1", "price": 11.0, "sku": "A1", "description": "long text"},
                "https://shop.example/p/2": {"title": "Item 2", "price": 12.0, "sku": "A2"}}
        samples = [{"url": "https://shop.example/p/1", "laya": {"title": "Item 1", "price": 99.0, "sku": "A1"}},
                   {"url": "https://shop.example/p/2", "laya": {"title": "Item 2", "price": 12.0}},  # sku missed
                   {"url": "https://shop.example/p/3", "laya": {"title": "x"}}]  # set aside by the writer: not graded
        g = failures.grade(SPEC, report(outs), samples, "ecommerce_product")
        self.assertEqual(g["judged"], 6)  # description is not graded
        self.assertEqual(g["fields"]["price"], [1, 2])
        self.assertEqual(g["fields"]["sku"], [1, 2])
        self.assertAlmostEqual(g["acc"], 4 / 6, places=3)
        self.assertTrue(failures.is_failure(g, S))

    def test_good_site_is_not_a_failure_unless_proven_wrong(self):
        outs = {"https://shop.example/p/1": {"title": "Item 1", "price": 11.0}}
        samples = [{"url": "https://shop.example/p/1", "laya": {"title": "Item 1", "price": 11.0}}]
        self.assertFalse(failures.is_failure(failures.grade(SPEC, report(outs), samples, "ecommerce_product"), S))
        self.assertTrue(failures.is_failure(failures.grade(SPEC, report(outs, ["price"]), samples, "ecommerce_product"), S))
        self.assertFalse(failures.is_failure({"acc": None, "judged": 0}, S))


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, failures.ROOT = failures.ROOT, self.tmp.name

    def tearDown(self):
        failures.ROOT = self.root
        self.tmp.cleanup()

    def test_mark_save_dedupe_and_cap(self):
        g = {"acc": 0.5, "judged": 4, "fields": {}, "proven_wrong": ["price"]}
        failures.mark(KEY, "ecommerce_product", 2, g, report({}))
        self.assertTrue(failures.save_page(KEY, "https://shop.example/p/1", html(1), {"price": 11.0}, 2, "build", s=S))
        self.assertFalse(failures.save_page(KEY, "https://shop.example/p/1", html(1), {"price": 11.0}, 2, "traffic", s=S))
        self.assertFalse(failures.save_page(KEY, "https://shop.example/p/9", html(9), {}, 2, "traffic", s=S))  # no label
        for i in range(2, 10):
            failures.save_page(KEY, f"https://shop.example/p/{i}", html(i), {"price": 10.0 + i}, 2, "traffic", s=S)
        meta = failures.load(KEY)
        self.assertEqual(meta["pages"], 5)  # FAILURE_MAX_PAGES
        self.assertEqual(meta["by_source"], {"build": 1, "traffic": 4})
        rows = [json.loads(x) for x in open(os.path.join(failures.site_dir(KEY), "pages.jsonl"), encoding="utf-8")]
        self.assertEqual(rows[0]["provenance"], {"label": "parser-verified", "parser_version": 2, "source": "build", "tenant": "demo"})
        with gzip.open(os.path.join(failures.site_dir(KEY), "html", rows[0]["html"]), "rt", encoding="utf-8") as f:
            self.assertIn("Item 1", f.read())

    def test_unmarked_site_keeps_nothing(self):
        self.assertFalse(failures.save_page(KEY, "https://shop.example/p/1", html(1), {"price": 11.0}, 2, "traffic", s=S))

    def test_harvest_takes_own_domain_sitemaps_and_product_pages_only(self):
        failures.mark(KEY, "ecommerce_product", 2, {"acc": 0.5, "judged": 4}, report({}))
        site = {
            "https://shop.example/robots.txt": "Sitemap: https://shop.example/sitemap.xml\nSitemap: http://169.254.169.254/latest/meta-data/",
            "https://shop.example/sitemap.xml": "<sitemapindex><sitemap><loc>https://shop.example/sitemap-products.xml</loc></sitemap>"
                                                "<sitemap><loc>https://evil.example/sitemap.xml</loc></sitemap></sitemapindex>",
            "https://shop.example/sitemap-products.xml": "<urlset>" + "".join(
                f"<url><loc>https://shop.example/p/{i}</loc></url>" for i in range(10, 20))
                + "<url><loc>https://shop.example/about</loc></url><url><loc>https://other.example/p/1</loc></url></urlset>",
        }
        fetched = []

        def fetch(u):
            fetched.append(u)
            if u in site:
                return site[u]
            if u.startswith("https://shop.example/p/"):
                return html(int(u.rsplit("/", 1)[1]))
            return None

        def run(spec, h, u):
            n = int(u.rsplit("/", 1)[1])
            return {"title": f"Item {n}", "price": 10.0 + n if n != 11 else None}  # p/11 reads as no product
        kept = failures.harvest(KEY, SPEC, ["https://shop.example/p/1", "https://shop.example/p/2"], fetch, run, s=S)
        self.assertFalse(any("169.254" in u or "evil.example" in u or "other.example" in u for u in fetched))
        self.assertEqual(kept, sum(1 for u in fetched if u.startswith("https://shop.example/p/") and not u.endswith("/11")))
        self.assertLessEqual(kept, S["FAILURE_HARVEST_PAGES"])
        self.assertEqual(failures.load(KEY)["harvest"]["kept"], kept)

    def test_export_excludes_test_sites_and_caps(self):
        failures.mark(KEY, "ecommerce_product", 2, {"acc": 0.5, "judged": 4}, report({}))
        page = ('<html><head><script type="application/ld+json">{"@type":"Product","name":"Item 3"}</script></head>'
                '<body><h1>Item 3</h1><span class="price">€13.00</span></body></html>')
        failures.save_page(KEY, "https://shop.example/p/3", page, {"title": "Item 3", "price": 13.0, "sku": None}, 2, "build", s=S)
        other = "other.example|ecommerce_product|/*"
        failures.mark(other, "ecommerce_product", 1, {"acc": 0.4, "judged": 4}, report({}))
        failures.save_page(other, "https://other.example/p/1", page, {"title": "Item 3", "price": 13.0}, 1, "build", s=S)
        excl = os.path.join(self.tmp.name, "test_set.jsonl")
        with open(excl, "w", encoding="utf-8") as f:
            f.write(json.dumps({"url": "https://www.other.example/x"}) + "\n")
        out = os.path.join(self.tmp.name, "tasks.jsonl")
        r = subprocess.run([sys.executable, os.path.join(HERE, "tools", "export_failures.py"), "--out", out, "--root", self.tmp.name,
                            "--exclude-tasks", excl], capture_output=True, text=True, env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        tasks = [json.loads(x) for x in open(out, encoding="utf-8")]
        self.assertEqual([t["url"] for t in tasks], ["https://shop.example/p/3"])  # other.example is a test site
        t = tasks[0]
        self.assertEqual(t["truth"], {"title": "Item 3", "price": 13.0})
        self.assertNotIn("ld+json", t["hidden"])  # markup removed like every training page
        self.assertTrue(t["label_sources"]["price"][0].startswith("parser-verified:v2:build"))


if __name__ == "__main__":
    unittest.main()
