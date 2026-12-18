"""ai/re_area3.py (RE_AREA3, RE_BATH4) and listing/values_v5.py (LISTING_READER_V5): phase 8 lane M reader forms
(17 Dec 2026, off by default). Built pages only: no network, no GPU, no model."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "ai"))
import candidates  # noqa: E402
import re_area3 as A  # noqa: E402


class AreaForms(unittest.TestCase):
    def setUp(self):
        self._a, self._b = A.RE_AREA3, A.RE_BATH4
        A.RE_AREA3 = A.RE_BATH4 = True
        self.p = A.wrap({"area": lambda t: None, "baths": lambda t: 5.1 if "5.1" in (t or "") else None})

    def tearDown(self):
        A.RE_AREA3, A.RE_BATH4 = self._a, self._b

    def test_number_before_square_footage(self):
        self.assertEqual(self.p["area"]("$2,575,000 5 Bedrooms 5.1 Bathrooms 3,964 Square Footage"), {"value": 3964, "unit": "sq ft"})

    def test_living_before_total(self):
        self.assertEqual(self.p["area"]("4BR / 3.5BA 3,394 Living Square Footage 4,288 Total Square Footage")["value"], 3394)

    def test_small_number_is_not_an_area(self):
        self.assertIsNone(self.p["area"]("Beds 3 Square Feet"))

    def test_acres_four_decimals_and_hectares(self):
        self.assertEqual(self.p["area"]("Lot Size 0.1147 acres"), {"value": 0.1147, "unit": "acres"})
        self.assertEqual(self.p["area"]("Terrain 2,5 ha"), {"value": 2.5, "unit": "ha"})

    def test_older_unit_after_number_stays_first(self):
        p = A.wrap({"area": lambda t: {"value": 72, "unit": "sq. m."}, "baths": lambda t: None})
        self.assertEqual(p["area"]("72 SQ. M. 775 SQ. FT."), {"value": 72, "unit": "sq. m."})

    def test_us_bath_notation(self):
        self.assertEqual(self.p["baths"]("4 Bedrooms 5.1 Bathrooms"), 5)
        self.assertEqual(self.p["baths"]("Baths: 3.2"), 3)
        self.assertIsNone(A.bath_us("2.5 Baths"))

    def test_switches_off_change_nothing(self):
        A.RE_AREA3 = A.RE_BATH4 = False
        prev = {"area": lambda t: "old", "baths": lambda t: "old"}
        self.assertEqual(A.wrap(prev), prev)


class FloorTable(unittest.TestCase):
    HTML = ('<body><table><thead><tr><th>Floor</th><th>Sq Ft</th><th>Rent (psf)</th></tr></thead><tbody>'
            '<tr><td>1st</td><td>2,307</td><td>£136.00</td></tr><tr><td>2nd</td><td>1,950</td><td>£120.00</td></tr>'
            '<tr><td><strong>Total</strong></td><td><strong>4,257</strong></td><td></td></tr></tbody></table></body>')

    def test_total_first_rows_after(self):
        page = candidates.Page(self.HTML, "https://example.org/property/1")
        out = A.table_options(page, [{"value": {"value": 99, "unit": "sq ft"}, "context": "x"}], candidates.context_of, candidates.locator_for)
        self.assertEqual([c["value"]["value"] for c in out], [4257, 99, 2307, 1950])
        self.assertEqual(out[0]["value"]["unit"], "sq ft")
        self.assertIn("[floor table: Sq Ft]", out[0]["context"])

    def test_money_column_is_not_an_area(self):
        page = candidates.Page('<body><table><tr><th>Unit</th><th>Price per sq ft</th></tr><tr><td>A</td><td>1,200</td></tr></table></body>',
                               "https://example.org/property/2")
        self.assertEqual(A.table_options(page, [], candidates.context_of, candidates.locator_for), [])


_V5_CASES = {
    "magento_old_price_type": ('<div class="card"><div class="price-box price-final_price"><span class="old-price"><span class="price-container price-final_price">'
                               '<span data-price-type="oldPrice" class="price-wrapper">94,03 €</span></span></span><span class="normal-price">'
                               '<span class="price-container price-final_price"><span data-price-type="finalPrice" class="price-wrapper">70,50 €</span></span></span></div></div>',
                               "https://shop.example.com/"),
    "css_line_through_class": ('<style>.css-u6 span{text-decoration-line:line-through}</style><div class="card"><span class="css-u6"><span>₹899</span></span>'
                               '<span class="css-x1">₹809</span></div>', "https://www.shop.example.in/"),
    "currency_image": ('<div class="card"><h3>Laptop</h3><div><img src="/a/aed-icon.svg" alt="AED"><span><span>5299</span></span></div></div>',
                       "https://shop.example.com/"),
    "nordic": ('<div class="card"><p class="a">Ryggsäck</p><p class="b">399:-</p><p class="c">799:90</p></div>', "https://shop.example.com/"),
    "monthly_label": ('<div class="card"><div><span class="text">Měsíčně od</span> <span class="price">1 254 Kč</span></div>'
                      '<div><span class="text">Akční cena</span> <span class="price">390 000 Kč</span></div></div>', "https://www.cars.example.cz/"),
    "fee_line": ('<div class="card"><p>Expensas ARS 109.000</p><p>USD 89.900<span> · USD 2.139/m²</span></p></div>', "https://www.homes.example.ar/"),
    "ruble": ('<div class="card"><span class="price">Цена <strong>30 000 <span class="rur">Р.</span></strong></span>'
              '<span class="priceForeignCurrency"><span class="usd">394.74 $</span></span></div>', "https://msk.ads.example.ru/"),
    "cashback": ('<div class="card"><a>Tot €30 cashback Klopboormachine 900W</a><p>Bestel</p></div>', "https://shop.example.com/"),
}
_V5_RUN = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import common as C, values_v3 as V3, values_v5 as V5
V5.install({"read": lambda k, n, b: None})
out = {}
for k, (html, base) in json.loads(sys.stdin.read()).items():
    item = C.parse_doc("<html><body><div id='list'>" + html + "</div></body></html>").xpath("//div[@class='card']")[0]
    p = V3.pick_price(item, base)
    if "price" not in p:
        out[k] = None
        continue
    kind, n = p["price"]
    out[k] = n if kind == "v5" else V3.ws(V3.own_text(n) if kind == "own" else V3.text_of(n, 200))
print(json.dumps(out, ensure_ascii=False))
"""


class ListPriceV5(unittest.TestCase):
    """The list readers import listing/common.py by name, which other suites shadow with bench/common.py: the cases run
    in a child interpreter with listing/ first on its path (and v5's module patches stay out of this process)."""
    @classmethod
    def setUpClass(cls):
        import json
        import subprocess
        listing = os.path.normpath(os.path.join(HERE, "..", "..", "listing"))
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", _V5_RUN, listing], input=json.dumps(_V5_CASES),
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-1500:])
        cls.got = json.loads(r.stdout.strip().splitlines()[-1])

    def test_magento_old_price_type(self):
        self.assertEqual(self.got["magento_old_price_type"], "70,50 €")

    def test_css_line_through_class(self):
        self.assertEqual(self.got["css_line_through_class"], "₹809")

    def test_currency_image_before_number(self):
        self.assertEqual(self.got["currency_image"], "AED 5299")

    def test_nordic_shelf_price(self):
        self.assertEqual(self.got["nordic"], "399:-")

    def test_monthly_label_before_amount(self):
        self.assertEqual(self.got["monthly_label"], "390 000 Kč")

    def test_fee_line_is_not_the_price(self):
        self.assertEqual(self.got["fee_line"], "USD 89.900")

    def test_ruble_abbreviation_before_conversions(self):
        self.assertEqual(self.got["ruble"], "30 000 Р.")

    def test_cashback_is_not_an_embedded_price(self):
        self.assertIsNone(self.got["cashback"])


if __name__ == "__main__":
    unittest.main()
