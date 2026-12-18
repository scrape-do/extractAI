"""ai/re_bath2.py (RE_BATH2, RE_BATH3) and ai/re_price2.py (RE_CUR2, RE_CTX2): the forms of the real-estate reader path
(17 Dec 2026, off by default). Built pages only: no network, no GPU, no model."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "ai"))
import candidates  # noqa: E402
import re_bath2 as B  # noqa: E402
import re_finders as R  # noqa: E402
import re_price2 as P  # noqa: E402


def _opts(html, out=None, parse=None):
    page = candidates.Page(html, "https://example.org/listing/1")
    units = [(el, txt, "") for el, txt in page.small(160)]
    return B.bath2_options(page, units, "baths", list(out or []), candidates.context_of, candidates.locator_for,
                           parse or R.parse_baths, R.card_flag)


class IconCounts(unittest.TestCase):
    def test_class_on_the_number(self):
        o = _opts('<body><div><span class="hero__beds">3</span><span class="hero__baths">2</span></div></body>')
        self.assertEqual([c["value"] for c in o], [2])
        self.assertIn("[labelled by its icon: bathrooms]", o[0]["context"])

    def test_icon_before_the_number(self):
        o = _opts('<body><div class="feature-item"><img src="/i/bath.svg" alt="bathrooms"><span>2</span></div>'
                  '<div class="feature-item"><img src="/i/bed.svg" alt="bedrooms"><span>4</span></div></body>')
        self.assertEqual([c["value"] for c in o], [2])

    def test_count_in_a_title(self):
        o = _opts('<body><p>Sleeps 4</p><span class="icon bathrooms" title="1 bathroom"><svg></svg></span></body>')
        self.assertEqual([c["value"] for c in o], [1])

    def test_bed_icon_is_not_a_bathroom(self):
        self.assertEqual(_opts('<body><div><i class="icon-bed"></i><span>3</span></div><p>Lovely home</p></body>'), [])

    def test_existing_options_first(self):
        o = _opts('<body><span class="baths">2</span></body>', out=[{"value": 3, "context": "3 baths"}])
        self.assertEqual([c["value"] for c in o], [3, 2])


class TextForms(unittest.TestCase):
    def test_slash_and_plus(self):
        o = _opts("<body><p>This 2 bedroom/1 bathroom home</p></body>")
        self.assertEqual([c["value"] for c in o], [1])
        o = _opts("<body><p>2 Bedrooms, 1 Bathroom + Bonus Room</p></body>")
        self.assertEqual([c["value"] for c in o], [1])

    def test_mid_length_block(self):
        s = ("Ontdek jouw droomhuis aan de laan, een prachtige tussenwoning die sfeer en comfort moeiteloos combineert. "
             "Met drie ruime slaapkamers en twee badkamers biedt deze woning voldoende ruimte voor het hele gezin.")
        self.assertTrue(160 < len(s) <= 300)
        parse = R.parse_baths_forms if os.environ.get("RE_FORMS") == "1" and os.environ.get("RE_LANG") == "1" else None
        if parse is None:   # the number words need RE_FORMS and RE_LANG: test the block scan with a digit instead
            s = s.replace("twee badkamers", "2 bathrooms")
        o = _opts(f"<body><div><p>{s}</p></div></body>", parse=parse)
        self.assertEqual([c["value"] for c in o], [2])
        self.assertIn("[description]", o[0]["context"])

    def test_named_without_count_needs_its_switch(self):
        html = "<body><p>Es besteht aus Eingangshalle, Küche und ein Badezimmer im Erdgeschoss.</p></body>"
        old = B.RE_BATH3
        try:
            B.RE_BATH3 = False
            self.assertEqual(_opts(html), [])
            B.RE_BATH3 = True
            o = _opts(html)
            self.assertEqual([c["value"] for c in o], [1])
            self.assertIn("[a bathroom is named, no count]", o[0]["context"])
            self.assertEqual(_opts(html, out=[{"value": 2, "context": "2 baths"}])[1:], [])   # only when nothing is offered
        finally:
            B.RE_BATH3 = old


class Currency(unittest.TestCase):
    def test_prefixed_dollars(self):
        self.assertEqual(P.prefixed_currency("CA$292,500 [class: px-4]", 292500), "CAD")
        self.assertEqual(P.prefixed_currency("Price CI $1,500,000", 1500000), "KYD")
        self.assertEqual(P.prefixed_currency("AU$ 850,000", 850000), "AUD")
        self.assertIsNone(P.prefixed_currency("$292,500", 292500))
        self.assertIsNone(P.prefixed_currency("CA$292,500", 100))   # another amount
        o = P.fix_prefixed([{"value": {"value": 292500, "currency": "USD"}, "context": "CA$292,500"},
                            {"value": {"value": 5, "currency": "EUR"}, "context": "CA$5"}])
        self.assertEqual([c["value"]["currency"] for c in o], ["CAD", "EUR"])

    def test_country_of_the_page(self):
        au = candidates.Page('<html><body><p>$583,500</p><a href="tel:+61398765432">Call</a></body></html>', "https://x.com/")
        self.assertEqual(P.local_currency(au, "https://x.com/", "USD"), "AUD")
        us = candidates.Page('<html><body><p>US$583,500</p><a href="tel:+61398765432">Call</a></body></html>', "https://x.com/")
        self.assertIsNone(P.local_currency(us, "https://x.com/", "USD"))
        pk = candidates.Page('<html><head><script type="application/ld+json">{"@type":"Residence","address":'
                             '{"addressCountry":"PK"}}</script></head><body><p>Rs 5,700,000</p></body></html>', "https://x.com/")
        self.assertEqual(P.local_currency(pk, "https://x.com/", "INR"), "PKR")
        plain = candidates.Page("<html><body><p>$400,000</p></body></html>", "https://x.com/")
        self.assertIsNone(P.local_currency(plain, "https://x.com/", "USD"))
        self.assertIsNone(P.local_currency(au, "https://x.com/", "EUR"))

    def test_own_text_first(self):
        ctx = "Detaje të pronës Lokalizimi: Apartament ne qender Tipi: Apartament 2+1 [class: list]"
        self.assertTrue(P.own_first(None, "700 Euro në muaj", ctx).startswith("700 Euro në muaj / Detaje"))
        self.assertEqual(P.own_first(None, "Price 450 €", "Price 450 € [class: price]"), "Price 450 € [class: price]")


class PriceFilter(unittest.TestCase):
    def test_filter_lists(self):
        page = candidates.Page('<body><form class="search-form"><div class="advanced-search-filters"><ul>'
                               '<li>50,000€</li><li>80,000€</li></ul></div></form>'
                               '<div class="title"><ul class="price"><li>450€/lună</li></ul></div></body>', "https://x.ro/")
        els = {txt: el for el, txt in page.small(160)}
        self.assertTrue(P.is_price_filter(els["50,000€"], "50,000€"))
        self.assertFalse(P.is_price_filter(els["450€/lună"], "450€/lună"))
        self.assertTrue(P.is_price_filter(els["450€/lună"], "Preț min. Oricare 50,000€ 80,000€ 100,000€ 125,000€"))

    def test_drop_by_context(self):
        out = [{"value": {"value": 50000, "currency": "EUR"}, "context": "Preț min. Oricare 50,000€ 80,000€ 100,000€ 125,000€"},
               {"value": {"value": 450, "currency": "EUR"}, "context": "Preț: 450€/lună [class: price]"}]
        self.assertEqual([c["value"]["value"] for c in P.drop_filters(out)], [450])
        self.assertEqual(len(P.drop_filters(out[:1])), 1)   # never leaves the question without options


class OffByDefault(unittest.TestCase):
    def test_switches(self):
        for name, mod in (("RE_BATH2", B), ("RE_BATH3", B), ("RE_CUR2", P), ("RE_CTX2", P), ("RE_PRICE2", P)):
            if os.environ.get(name) != "1":
                self.assertFalse(getattr(mod, name), name)


if __name__ == "__main__":
    unittest.main()
