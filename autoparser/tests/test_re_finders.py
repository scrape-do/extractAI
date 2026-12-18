"""ai/re_finders.py: bedrooms, bathrooms and area in the forms listing portals print (RE_FINDERS=1, off by default).
The forms are the ones the 8 portals of the competitor run print (28 Oct 2026, part B). No network, no GPU."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "ai"))
import re_finders as R  # noqa: E402


class Baths(unittest.TestCase):
    def test_forms(self):
        for text, want in [
            ("2 baths", 2), ("2.5 Baths", 2.5), ("3 ba", 3), ("2 Full Baths", 2), ("2 FULL BATHS", 2), ("1 Partial Bath", 1),
            ("8 Total Baths", 8), ("Total Bathrooms: 3", 3), ("Full Bathrooms: 2", 2), ("Full Bathrooms 2", 2),
            ("Bathrooms (1 Full 1 Partial)", 2), ("Bathrooms 2 Full", 2), ("Bathrooms 1 Full1 Partial", 2),
            ("3 Beds 2 Full Baths 1 Partial Bath 3,000 Sq. Ft.", 3), ("Bedrooms 4 Bathrooms 3", 3), ("4 Bedrooms 3 Bathrooms", 3),
            ("Baths: 2", 2), ("2-bath", 2),
        ]:
            self.assertEqual(R.parse_baths(text), want, text)

    def test_not_a_count(self):
        for text in ["Bathrooms Any 1+ 1.5+ 2+ 3+", "Bathroom", "Bed/Bath", "1st Floor Bath", "Bathrooms", "$2 bath mat",
                     "Half Bathrooms"]:
            self.assertIsNone(R.parse_baths(text), text)


class Beds(unittest.TestCase):
    def test_forms(self):
        for text, want in [
            ("3 beds", 3), ("4 BEDS", 4), ("3 Bedrooms", 3), ("2 bd", 2), ("3 BR", 3), ("Bedrooms: 4", 4), ("Total Bedrooms 4", 4),
            ("Total Bedrooms: 2", 2), ("Bedrooms 4 Bathrooms 3", 4), ("4 Bedrooms 3 Bathrooms", 4), ("Beds 3 Baths 2", 3),
            ("3-bedroom", 3),
        ]:
            self.assertEqual(R.parse_beds(text), want, text)

    def test_not_a_count(self):
        for text in ["Bedrooms Any 1+ 2+ 3+ 4+", "1st Floor Bedroom", "Bedrooms", "Bathrooms 3", "Master Bedroom Level: 2nd"]:
            self.assertIsNone(R.parse_beds(text), text)


class Area(unittest.TestCase):
    def test_forms(self):
        for text, want, unit in [
            ("1,500 sq ft", 1500, "sq ft"), ("2,298 Sq. Ft.", 2298, "sq. ft."), ("1,021 square ft", 1021, "square ft"),
            ("1.676 sq ft", 1676, "sq ft"), ("3.240 sq ft", 3240, "sq ft"), ("Square Feet: 1,021", 1021, "sq ft"),
            ("Interior: 2,640 Sq Ft.", 2640, "sq ft."), ("Interior 2,640 Sq Ft.", 2640, "sq ft."), ("85 m²", 85, "m²"),
            ("85,5 m²", 85.5, "m²"), ("Living Area: 1,850", 1850, "sq ft"), ("1,200 SF", 1200, "sf"), ("2157 Sq.Ft.", 2157, "sq.ft."),
            ("0.41 Acres", 0.41, "acres"), ("10.48 Acre(s)", 10.48, "acres"), ("Lot size5 Acres", 5, "acres"),
            ("Lot Size Acres: 0.41", 0.41, "acres"), ("Vacant Land · 0.41 Acres", 0.41, "acres"),
        ]:
            got = R.parse_area(text)
            self.assertIsNotNone(got, text)
            self.assertAlmostEqual(got["value"], want, places=3, msg=text)
            self.assertEqual(got["unit"], unit, text)

    def test_floor_area_before_the_lot(self):
        self.assertEqual(R.parse_area("3 Beds 2 Baths 1,500 Sq. Ft. 0.25 Acres")["value"], 1500)

    def test_not_an_area(self):
        for text in ["Price per sqft$0.32", "$167 / Sq Ft", "Sq Ft", "Square Feet", "Interior Features: 1 Fireplace", "acre lot"]:
            self.assertIsNone(R.parse_area(text), text)


class SwitchOff(unittest.TestCase):
    def test_default_parsers_unchanged(self):
        """Without RE_FINDERS=1 the page reader keeps its own three patterns."""
        if os.environ.get("RE_FINDERS") == "1":
            self.skipTest("the switch is on in this process")
        import candidates as C
        self.assertIsNone(C.PARSERS["baths"]("2 Full Baths"))
        self.assertIsNone(C.PARSERS["baths"]("Total Bathrooms: 3"))
        self.assertEqual(C.PARSERS["baths"]("2 baths"), 2)
        self.assertEqual(C.PARSERS["area"]("1,500 sq ft")["value"], 1500)
        self.assertIsNot(C.PARSERS["baths"], R.parse_baths)


class Rent(unittest.TestCase):
    """RE_RENT=1 (16 Dec 2026, off by default): the rent printed near the listing's heading goes first among the price
    options of a real-estate page; product pages and the switch off keep their options."""
    HTML = ("<html><body><h1>76 North 4th St Unit 411</h1><p class='address'>Brooklyn, NY 11249</p>"
            "<h4 class='lp-h4'>$4,800/mo</h4><div class='similar'><div class='property__price'>$5,495,000</div>"
            "<div class='property__price'>$3,195,000</div></div></body></html>")

    def _page(self, html):
        import cand_modes as CM
        from candidates import Page
        page = Page(html, "https://example.com/properties/1")
        units = CM._page_units(page)
        return page, units, CM._h1_index(page, units)

    def test_rent_near_the_heading(self):
        _, units, h = self._page(self.HTML)
        v, _, _ = R.rent_option(units, h)
        self.assertEqual(v["value"], 4800)
        for frag, want in [("<div>£1,500 pcm</div>", 1500), ("<div>€ 950 per month</div>", 950), ("<div>$3,500 / month</div>", 3500)]:
            _, units, h = self._page(f"<html><body><h1>Flat 2, High St</h1>{frag}</body></html>")
            self.assertEqual(R.rent_option(units, h)[0]["value"], want, frag)

    def test_not_a_rent(self):
        for frag in ["<div>Est. payment $2,345/mo</div>", "<div>HOA fee $450/mo</div>", "<div>$12/sq ft</div>",
                     "<div>$950,000</div>", "<div><span>Estimated payment</span> <span>$2,345/mo</span></div>"]:
            _, units, h = self._page(f"<html><body><h1>12 Main St</h1>{frag}</body></html>")
            self.assertIsNone(R.rent_option(units, h), frag)
        _, units, h = self._page("<html><body><div>$4,800/mo</div></body></html>")   # no heading: nothing
        self.assertIsNone(R.rent_option(units, h))

    def test_switch(self):
        import cand_modes as CM
        import candidates
        f = {"name": "price", "kind": "price"}
        old = os.environ.pop("RE_RENT", None)
        try:
            candidates.set_page_type(None)   # another test file may leave a page type set
            page, _, _ = self._page(self.HTML)
            off = [c["value"] for c in CM.element_candidates(page, f, [])]
            os.environ["RE_RENT"] = "1"
            page, _, _ = self._page(self.HTML)
            on = [c["value"] for c in CM.element_candidates(page, f, [])]
            candidates.set_page_type("ecommerce_product")
            page, _, _ = self._page(self.HTML)
            product = [c["value"] for c in CM.element_candidates(page, f, [])]
            candidates.set_page_type("real_estate_listing")
            page, _, _ = self._page(self.HTML)
            listing = [c["value"] for c in CM.element_candidates(page, f, [])]
        finally:
            candidates.set_page_type(None)
            os.environ.pop("RE_RENT", None)
            if old is not None:
                os.environ["RE_RENT"] = old
        self.assertFalse(any(isinstance(v, dict) and v.get("value") == 4800 for v in off))
        self.assertEqual(on[0]["value"], 4800)
        self.assertEqual(listing, on)
        self.assertEqual(product, off)
        self.assertEqual(sorted(json.dumps(v, sort_keys=True) for v in on[1:]),
                         sorted(json.dumps(v, sort_keys=True) for v in off))


class Lang(unittest.TestCase):
    """RE_LANG=1 (16 Dec 2026, off by default): bedrooms, bathrooms and area in other languages; rooms are never bedrooms."""

    def test_beds(self):
        for text, want in [("3 Schlafzimmer", 3), ("Schlafzimmer: 2", 2), ("4 chambres", 4), ("Dormitorios 3", 3),
                           ("2 slaapkamers", 2), ("3 quartos", 3), ("Sypialnie: 2", 2), ("3 soveværelser", 3), ("2 sovrum", 2),
                           ("3 dormitoare", 3), ("2 camere da letto", 2), ("3 Bedrooms", 3)]:
            self.assertEqual(R.parse_beds_any(text), want, text)
        for text in ["4 Zimmer", "3 pièces", "5 kamers", "4 værelser", "3 rum", "2 camere", "3 pokoje", "4 rooms", "chambre d'hôte 3"]:
            self.assertIsNone(R.parse_beds_any(text), text)

    def test_baths(self):
        for text, want in [("2 Badezimmer", 2), ("Bäder: 2", 2), ("1 salle de bains", 1), ("2 baños", 2), ("2 badkamers", 2),
                           ("Badeværelser: 2", 2), ("1 badrum", 1), ("2 bagni", 2), ("2 băi", 2), ("1 łazienka", 1),
                           ("2 casas de banho", 2), ("2 Baths", 2)]:
            self.assertEqual(R.parse_baths_any(text), want, text)
        for text in ["bad condition", "Badezimmer", "2 Zimmer"]:
            self.assertIsNone(R.parse_baths_any(text), text)

    def test_area(self):
        for text, want in [("Wohnfläche: 120 m²", 120), ("Wohnfläche 85", 85), ("120 qm", 120), ("98 kvm", 98),
                           ("Superficie: 75 mq", 75), ("Woonoppervlakte 110", 110), ("Boligareal 134", 134), ("1,021 sq ft", 1021)]:
            self.assertEqual((R.parse_area_any(text) or {}).get("value"), want, text)

    def test_switch_off(self):
        import candidates as C
        if os.environ.get("RE_LANG") != "1":
            self.assertFalse(C.RE_LANG)
            self.assertIs(R.PARSERS["beds"], R.parse_beds)


class PriceStrict(unittest.TestCase):
    """RE_PRICE_STRICT=1 (16 Dec 2026, off by default): no currency-less price option that names no price."""

    def test_filter(self):
        opts = [{"value": {"value": 10, "currency": None}, "context": "10 photos", "locator": "css:span.count"},
                {"value": {"value": 450000, "currency": None}, "context": "Vraagprijs 450.000 k.k.", "locator": "css:div.x"},
                {"value": {"value": 395000, "currency": "EUR"}, "context": "€ 395.000", "locator": "css:div.y"},
                {"value": {"value": 2, "currency": None}, "context": "2 værelser", "locator": "css:li"},
                {"value": {"value": 1200, "currency": None}, "context": "1200", "locator": "css:span.price"}]
        kept = [c["value"]["value"] for c in R.price_strict(opts)]
        self.assertEqual(kept, [450000, 395000, 1200])

    def test_no_price_wording(self):
        for text in ["Price on request", "SOLD STC", "Prijs op aanvraag", "Verkocht onder voorbehoud", "Preis auf Anfrage",
                     "Prix sur demande", "Precio a consultar", "Solgt", "Preț la cerere", "Not for sale"]:
            self.assertTrue(R.NO_PRICE.search(text), text)
        for text in ["Price £450,000", "Soldier Road 4", "Vraagprijs € 450.000 k.k."]:
            self.assertFalse(R.NO_PRICE.search(text), text)


class Forms(unittest.TestCase):
    """RE_FORMS=1 (16 Dec 2026, round 3, off by default): the form classes the two gates still missed."""

    def _page(self, html):
        import cand_modes as CM
        from candidates import Page
        page = Page(html, "https://example.com/listing/1")
        return page, CM._page_units(page)

    def test_number_words(self):
        self.assertEqual(R.parse_baths_forms("Met drie ruime slaapkamers en twee badkamers"), 2)
        self.assertEqual(R.parse_beds_forms("drie ruime slaapkamers"), 3)
        self.assertEqual(R.parse_baths_forms("two bathrooms"), 2)
        self.assertIsNone(R.parse_beds_forms("2 Habitacion/es"))

    def test_options(self):
        from candidates import context_of, locator_for
        html = ("<html><body><h1>Flat</h1><ul><li>Salón Cocina Dormitorio Baño</li><li>2 Habitacion/es</li>"
                "<li>Værelser 5 Heraf stuer 1</li><li>Size 10 Marla</li></ul><p>" + "Lovely home. " * 30 +
                "It offers over 2,000 sq ft of space and two bathrooms.</p></body></html>")
        page, units = self._page(html)
        beds = [(c["value"], c["context"][:24]) for c in R.forms_options(page, units, "beds", [], context_of, locator_for)]
        self.assertIn(4, [v for v, _ in beds])                      # rooms minus living rooms
        self.assertTrue(any(v == 2 and c.startswith("[counts: habitacion") for v, c in beds))
        self.assertTrue(any(v == 1 and c.startswith("[room list]") for v, c in beds))
        baths = [c["value"] for c in R.forms_options(page, units, "baths", [], context_of, locator_for)]
        self.assertIn(1, baths)                                    # the room list's one bathroom
        self.assertIn(2, baths)                                    # "two bathrooms" in the description
        area = [c["value"] for c in R.forms_options(page, units, "area", [], context_of, locator_for)]
        self.assertIn({"value": 10, "unit": "marla"}, area)
        self.assertTrue(any(isinstance(a, dict) and a.get("value") == 2000 for a in area))

    def test_card_flag(self):
        page, units = self._page("<html><body><div class='grid'>" + "".join(
            f"<div class='card'><span class='p'>$ {i}00,000</span></div>" for i in range(1, 5)) +
            "</div><div class='main'><span class='p'>$ 950,000</span></div></body></html>")
        flags = {txt: R.card_flag(el) for el, txt, _ in units if txt.startswith("$")}
        self.assertEqual(flags["$ 950,000"], "")
        self.assertEqual(flags["$ 100,000"], "[one of many cards] ")


class Kind(unittest.TestCase):
    """RE_KIND=1 (16 Dec 2026, round 4, off by default): the page's kind in the question state; area options name their label."""

    def test_page_kind(self):
        from candidates import Page
        grid = "".join(f"<div class='card'><h3>Flat {i}</h3><span>$ {i}50,000</span></div>" for i in range(1, 9))
        lst = Page(f"<html><body><h1>Homes for sale</h1><p>124 results</p><div class='grid'>{grid}</div></body></html>", "https://x.com/s")
        one = Page("<html><body><h1>12 High St</h1><span>$ 450,000</span><p>3 beds</p></body></html>", "https://x.com/l/1")
        self.assertTrue(R.page_kind(lst).startswith("cards with a price: 8"))
        self.assertIn("results count: yes", R.page_kind(lst))
        self.assertTrue(R.page_kind(one).startswith("cards with a price: 0"))
        self.assertIn("results count: no", R.page_kind(one))

    def test_area_flag(self):
        import cand_modes as CM
        from candidates import Page
        page = Page("<html><body><ul><li><b>Plot</b> <span>4,500 m²</span></li><li><b>Living area</b> <span>120 m²</span></li>"
                    "<li><span>95 m²</span></li></ul></body></html>", "https://x.com/l/2")
        flags = {txt: R.area_flag(el, txt) for el, txt, _ in CM._page_units(page) if "m²" in txt and len(txt) < 12}
        self.assertEqual(flags["4,500 m²"], "[plot area] ")
        self.assertEqual(flags["120 m²"], "[floor area] ")
        self.assertEqual(flags["95 m²"], "")

    def test_state_off_by_default(self):
        import engine
        from candidates import Page
        if os.environ.get("RE_KIND") != "1":
            st = engine.summary_state(Page("<html><body><h1>x</h1></body></html>", "https://x.com/"), "https://x.com/")
            self.assertNotIn("page", st)


class Forms2(unittest.TestCase):
    """RE_FORMS2=1 (16 Dec 2026, phase 6, off by default): "Bed(s) 3", "Bath(s) 2.5", Portuguese dormitórios / dorm."""

    def test_parsers(self):
        self.assertEqual(R.parse_beds_forms2("Features Bed(s) 7 Bath(s) 7 Total SQ Feet 5,807"), 7)
        self.assertEqual(R.parse_baths_forms2("Features Bed(s) 4 Bath(s) 5 Total SQ Feet 4,296"), 5)
        self.assertEqual(R.parse_baths_forms2("Bath(s): 2.5"), 2.5)
        self.assertEqual(R.parse_beds_forms2("Apartamento à venda, 2 dormitórios, 1 suíte, área 87"), 2)
        self.assertEqual(R.parse_beds_forms2("Porto Alegre/RS 3 dorm. 1 suíte 3 banheiros"), 3)
        self.assertEqual(R.parse_beds_forms2("Dormitórios: 4"), 4)
        self.assertEqual(R.parse_beds_forms2("3 beds, 2 baths"), 3)            # the earlier readers still come first
        self.assertIsNone(R.parse_beds_forms2("4 Zimmer"))                     # a room count is never a bedroom count
        self.assertIsNone(R.parse_beds_forms2("Dormitory furniture sale"))

    def test_off_by_default(self):
        if os.environ.get("RE_FORMS2") != "1":
            self.assertIsNot(R.PARSERS.get("beds"), R.parse_beds_forms2)
            self.assertNotIn("dorm.", R.ML_KEYWORDS["beds"])


if __name__ == "__main__":
    unittest.main()
