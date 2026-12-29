"""Sites added live (core/custom.py): input checks, sitemap shapes, the fast path, URL delivery, the demo's priority lane."""
import os
import queue
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import custom, settings  # noqa: E402
import demo_run  # noqa: E402

S = {**settings.DEFAULTS, "CUSTOM_URLS": 50, "CUSTOM_MIN_URLS": 15}


def site(products=60, pages=30):
    idx = ('<sitemapindex><sitemap><loc>https://shop.example/sitemap_pages_1.xml</loc></sitemap>'
           '<sitemap><loc>https://shop.example/sitemap_products_1.xml</loc></sitemap>'
           '<sitemap><loc>https://evil.example/sitemap.xml</loc></sitemap></sitemapindex>')
    prods = "<urlset>" + "".join(f"<url><loc>https://shop.example/products/item-{i}</loc></url>" for i in range(products)) + "</urlset>"
    pgs = "<urlset>" + "".join(f"<url><loc>https://shop.example/pages/page-{i}</loc></url>" for i in range(pages)) + "</urlset>"
    return {"https://shop.example/robots.txt": "Sitemap: https://shop.example/sitemap.xml\nSitemap: http://10.0.0.1/sitemap.xml",
            "https://shop.example/sitemap.xml": idx, "https://shop.example/sitemap_products_1.xml": prods,
            "https://shop.example/sitemap_pages_1.xml": pgs}


class Input(unittest.TestCase):
    def test_host_of(self):
        self.assertEqual(custom.host_of("https://www.Shop.example/products/x?y=1")[0], "shop.example")
        self.assertEqual(custom.host_of("shop.example")[0], "shop.example")
        for bad in ("localhost", "http://127.0.0.1/x", "10.0.0.1", "not a site", ""):
            with self.assertRaises(ValueError):
                custom.host_of(bad)


class Collect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (custom.DIR, custom.FILE, dict(custom.SITES))
        custom.DIR, custom.FILE = self.tmp.name, os.path.join(self.tmp.name, "sites.json")
        custom.SITES.clear()

    def tearDown(self):
        custom.DIR, custom.FILE = self.saved[0], self.saved[1]
        custom.SITES.clear()
        custom.SITES.update(self.saved[2])
        self.tmp.cleanup()

    def test_fast_path_picks_the_product_pattern_and_stays_on_the_site(self):
        web, fetched = site(), []

        def fetch(u):
            fetched.append(u)
            return web.get(u)
        r, new = custom.add("shop.example", "ecommerce_product")
        self.assertTrue(new and r["starred"])
        urls, note = custom.collect_fast(r, fetch, lambda u: "ecommerce_product" if "/products/" in u else None, S)
        self.assertEqual(len(urls), 50)
        self.assertTrue(all(u.startswith("https://shop.example/products/") for u in urls))
        self.assertIn("markup confirmed", note)
        self.assertFalse(any("10.0.0.1" in u or "evil.example" in u for u in fetched))

    def test_unconfirmed_pattern_hands_over_to_the_agent(self):
        web = site()
        r, _ = custom.add("shop.example", "real_estate_listing")
        urls, note = custom.collect_fast(r, web.get, lambda u: "ecommerce_product", S)
        self.assertEqual(urls, [])
        self.assertIn("no URL pattern confirmed", note)

    def test_no_sitemap(self):
        r, _ = custom.add("shop.example", "ecommerce_product")
        self.assertEqual(custom.collect_fast(r, lambda u: None, lambda u: None, S), ([], "no sitemap found"))

    def test_deliver_keeps_own_pages_and_needs_enough(self):
        r, _ = custom.add("shop.example", "ecommerce_product")
        mixed = [f"https://shop.example/p/{i}" for i in range(20)] + ["https://other.example/p/1", "javascript:alert(1)"]
        out = custom.deliver(r["id"], mixed + mixed[:3], by="agent")
        self.assertEqual(out["n_urls"], 20)
        self.assertTrue(all(u.startswith("https://shop.example/") for u in out["urls"]))
        with self.assertRaises(ValueError):
            custom.deliver(r["id"], mixed[:5])

    def test_adding_twice_while_collecting_is_one_site_and_survives_a_restart(self):
        a, new_a = custom.add("shop.example", "ecommerce_product")
        b, new_b = custom.add("https://www.shop.example/products/x", "ecommerce_product")
        self.assertTrue(new_a)
        self.assertFalse(new_b)
        self.assertIs(a, b)
        custom.SITES.clear()
        custom.load()
        self.assertEqual(custom.SITES[a["id"]]["status"], "needs_agent")  # collecting when the server stopped
        self.assertIn("shop.example", custom.starred_hosts())


class DemoLane(unittest.TestCase):
    def test_custom_jobs_carry_rounds_and_mode(self):
        jobs = demo_run.custom_jobs("ecommerce_product", ["a", "b", "c"], 3, mode="record", seed=1)
        self.assertEqual(len(jobs), 9)
        self.assertEqual({j[1] for j in jobs}, {"a", "b", "c"})
        self.assertTrue(all(j[0] == "ecommerce_product" and j[2] == "record" for j in jobs))

    def test_priority_lane_is_served_first(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                import json
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((body["url"], body.get("mode")))
                out = json.dumps({"data": {}, "metadata": {"route": "laya"}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            pri = queue.Queue()
            for j in demo_run.custom_jobs("ecommerce_product", ["https://new.example/1", "https://new.example/2"], 1, mode="record"):
                pri.put(j)
            st = demo_run.run(f"http://127.0.0.1:{srv.server_address[1]}", [("ecommerce_product", "https://old.example/1")],
                              concurrency=1, rounds=1, quiet=True, priority=pri)
        finally:
            srv.shutdown()
        self.assertEqual([u for u, _ in seen[:2]], ["https://new.example/1", "https://new.example/2"] if seen[0][0].endswith("1")
                         else ["https://new.example/2", "https://new.example/1"])
        self.assertEqual(seen[-1], ("https://old.example/1", None))
        self.assertTrue(all(m == "record" for u, m in seen[:2]))
        self.assertEqual(st["sent"], 3)


if __name__ == "__main__":
    unittest.main()
