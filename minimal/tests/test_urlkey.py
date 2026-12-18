"""URL-pattern key (core/urlkey.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core.urlkey import host_of, key_of, pattern_of  # noqa: E402


class TestPattern(unittest.TestCase):
    def check(self, url, want):
        self.assertEqual(pattern_of(url), want, url)

    def test_shopify(self):
        self.check("https://www.allbirds.com/products/mens-wool-runners", "/products/{slug}")
        self.check("https://www.allbirds.com/products/hat", "/products/{slug}")  # last segment is the identity
        self.check("https://www.brooklinen.com/products/classic-duvet-cover?variant=123#x", "/products/{slug}")

    def test_ikea_locale_kept(self):
        self.check("https://www.ikea.com/us/en/p/zebrasaev-pendant-lamp-white-plastic-10580070/", "/us/en/p/{slug}")
        self.check("https://www.ikea.com/en-us/p/poang-chair-1/", "/en-us/p/{slug}")

    def test_ids(self):
        self.check("https://www.zillow.com/homedetails/1404-Verdana-Dr-Austin-TX-78753/124843289_zpid/", "/homedetails/{slug}/{id}")
        self.check("https://www.rightmove.co.uk/properties/163482923", "/properties/{id}")
        self.check("https://www.walmart.com/ip/MS-5C-COFFEEMKR-BLK/16511261839", "/ip/{slug}/{id}")
        self.check("https://shop.example/item/9f8b7c6d-1234-4abc-9def-001122334455", "/item/{id}")

    def test_amazon_ref_dropped(self):
        a = pattern_of("https://www.amazon.com/JBL-Vibe-Beam/dp/B0DN45YMP6/ref=sr_1_2")
        b = pattern_of("https://www.amazon.com/Other-Thing/dp/B0FQFB8F12")
        self.assertEqual(a, "/{slug}/dp/{id}")
        self.assertEqual(a, b)

    def test_extension_kept(self):
        self.check("https://shop.example/catalogue/red-shoe_123.html", "/catalogue/{slug}.html")

    def test_root_and_static(self):
        self.check("https://shop.example/", "/")
        self.check("https://shop.example/about/team", "/about/{slug}")

    def test_same_template_same_key(self):
        urls = ["https://www.allbirds.com/products/mens-tree-runners-jet-black",
                "https://www.allbirds.com/products/womens-wool-runner-up-mizzles-hazy-indigo",
                "https://allbirds.com/products/socks"]
        self.assertEqual(len({key_of(u, "ecommerce_product") for u in urls}), 1)

    def test_host_and_type_in_key(self):
        self.assertEqual(host_of("https://WWW.Zillow.com/x"), "zillow.com")
        self.assertNotEqual(key_of("https://a.com/p/x-1", "ecommerce_product"), key_of("https://a.com/p/x-1", "real_estate_listing"))


if __name__ == "__main__":
    unittest.main()
