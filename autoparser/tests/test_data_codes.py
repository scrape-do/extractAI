"""LIVE_OPTS datacodes (15 Dec 2026): the product's code read from the data a shop embeds in its page, offered to the
model as an option. The finder (ai/fix_codes.py data_codes) on small pages, then the option branch of the engine
(ai/engine.py live_options). No network, no GPU, no model. The switch is off by default; the engine tests turn the
module flag on and put it back."""
import html as htmllib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "ai"))

import engine  # noqa: E402
import fix_codes  # noqa: E402
from candidates import Page  # noqa: E402

URL = "https://www.myshop.example/products/bottomless-box"
NAMES = ("Bottomless Box", "Bottomless Box | My Shop")
VARIANTS = [{"id": 41001, "title": "Small", "sku": "BOX-SBA", "price": 1200},
            {"id": 41002, "title": "Medium", "sku": "BOX-SBB", "price": 1500},
            {"id": 41003, "title": "Large", "sku": "BOX-SBC", "price": 1900}]
PRODUCT = {"id": 900, "title": "Bottomless Box", "handle": "bottomless-box", "description": "<p>A box {with} braces</p>",
           "variants": VARIANTS}
ONE = {**PRODUCT, "variants": VARIANTS[:1]}                                    # a product with a single variant
SAME = {**PRODUCT, "variants": [{**v, "sku": "BOX-1"} for v in VARIANTS]}      # every variant with the one code
SIGN_URL = "https://safety.example/product/area-clearance-sign/"


def shop(product=PRODUCT, extra="", body=""):
    """A product page the way a shop theme writes it: the product as JSON inside script code."""
    return (f"<html><head><title>{NAMES[1]}</title></head><body><h1>{NAMES[0]}</h1>{body}"
            f"<script>window.theme = window.theme || {{}};\nvar meta = {{\"product\": {json.dumps(product)}, \"page\": {{\"pageType\": \"product\"}}}};"
            f"\nfor (var i = 0; i < 2; i++) {{ track(i); }}</script>{extra}</body></html>")


def variations(selected=None):
    """A WooCommerce product form: the variations as HTML-escaped JSON in an attribute, the size in a <select>."""
    data = [{"attributes": {"attribute_size": "A4 (Metal)"}, "price_html": "<span class=\"price\">27.50</span>", "sku": "S-0116-A4", "variation_id": 20824},
            {"attributes": {"attribute_size": "A3 (Metal)"}, "price_html": "<span class=\"price\">38.50</span>", "sku": "S-0116-A3", "variation_id": 20825}]
    opts = "".join(f"<option value=\"{v}\"{' selected=' + chr(39) + 'selected' + chr(39) if v == selected else ''}>{v}</option>"
                   for v in ("A4 (Metal)", "A3 (Metal)"))
    return (f"<html><head><title>Area Clearance Sign - Safety Shop</title></head><body><h1>Area Clearance Sign</h1>"
            f"<form class=\"variations_form cart\" data-product_id=\"20823\" data-product_variations=\"{htmllib.escape(json.dumps(data))}\">"
            f"<select id=\"size\" name=\"attribute_size\"><option value=\"\">Choose an option</option>{opts}</select>"
            f"<input type=\"hidden\" name=\"variation_id\" class=\"variation_id\" value=\"0\" /></form></body></html>")


def found(html, url=URL, names=NAMES):
    return fix_codes.data_codes(html, url, names)


def values(html, url=URL, names=NAMES):
    return [d["value"] for d in found(html, url, names)]


class WhichVariant(unittest.TestCase):
    def test_the_variant_named_in_the_page_address(self):
        self.assertEqual(found(shop(), URL + "?variant=41002"),
                         [{"value": "BOX-SBB", "how": "selected", "at": 2, "of": 3, "by": "address", "tie": "name"}])

    def test_no_sign_of_a_chosen_variant_offers_nothing(self):
        # different codes and nothing says which variant is chosen: no guess at the first one
        self.assertEqual(found(shop()), [])
        self.assertEqual(found(shop(), URL + "?variant=99999"), [])     # an id that is none of the variants'
        mixed = {**PRODUCT, "variants": [{**VARIANTS[0], "sku": "BOX-1"}, {**VARIANTS[1], "sku": "BOX-1"}, {**VARIANTS[2], "sku": ""}]}
        self.assertEqual(found(shop(mixed)), [])                        # not every variant carries the code

    def test_all_variants_with_one_code(self):
        self.assertEqual(found(shop(SAME)), [{"value": "BOX-1", "how": "same", "at": None, "of": 3, "by": None, "tie": "name"}])
        self.assertEqual(found(shop(ONE)), [{"value": "BOX-SBA", "how": "only", "at": None, "of": 1, "by": None, "tie": "name"}])

    def test_the_cart_form_holds_the_chosen_variant(self):
        form = "<form action='/cart/add'><input type='hidden' name='id' value='41003'><button>Add</button></form>"
        self.assertEqual(found(shop(extra=form)), [{"value": "BOX-SBC", "how": "selected", "at": 3, "of": 3, "by": "form", "tie": "name"}])
        other = "<form action='/cart/add'><input type='hidden' name='id' value='77777'></form>"   # another product's form
        self.assertEqual(found(shop(extra=other)), [])

    def test_one_variant_embedded_on_its_own_is_the_one_shown(self):
        # a script string with escaped quotes: {\"productVariant\": {...}}
        event = json.dumps({"productVariant": {"id": "41002", "sku": "BOX-SBB", "title": "Medium", "product": {"title": "Bottomless Box"}}})
        script = "<script>pixels.publish(\"product_viewed\", " + json.dumps(event) + ");</script>"
        self.assertIn('\\"sku\\":', script)
        self.assertEqual(found(shop(extra=script)), [{"value": "BOX-SBB", "how": "selected", "at": 2, "of": 3, "by": "data", "tie": "name"}])
        alone = f"<html><head><title>{NAMES[1]}</title></head><body><h1>{NAMES[0]}</h1>{script}</body></html>"
        self.assertEqual(found(alone), [{"value": "BOX-SBB", "how": "only", "at": None, "of": 1, "by": None, "tie": "name"}])

    def test_the_products_own_code_above_its_variants_and_never_more_than_two(self):
        own = {**PRODUCT, "sku": "BOX"}
        self.assertEqual([(d["value"], d["how"]) for d in found(shop(own), URL + "?variant=41003")], [("BOX-SBC", "selected"), ("BOX", "product")])
        self.assertEqual([(d["value"], d["how"]) for d in found(shop({**SAME, "sku": "BOX"}))], [("BOX", "product"), ("BOX-1", "same")])
        self.assertEqual(found(shop(own)), [])     # different codes, none chosen: nothing of this product, its own code included


class EscapedJsonInAnAttribute(unittest.TestCase):
    def test_the_option_chosen_in_the_form_names_the_variant(self):
        # the variations name no product: the only such data on the page, and it says so (tie "")
        self.assertEqual(found(variations("A3 (Metal)"), SIGN_URL, ("Area Clearance Sign", "")),
                         [{"value": "S-0116-A3", "how": "selected", "at": 2, "of": 2, "by": "form", "tie": ""}])

    def test_variations_without_a_chosen_option_give_nothing(self):
        self.assertEqual(found(variations(), SIGN_URL, ("Area Clearance Sign", "")), [])

    def test_raw_json_in_a_single_quoted_attribute(self):
        html = ("<html><head><title>Mug</title></head><body><h1>Mug</h1><div data-product='"
                + json.dumps({"name": "Mug", "sku": "MUG-01"}) + "'></div></body></html>")
        self.assertEqual(values(html, "https://x.example/p/mug", ("Mug", "Mug")), ["MUG-01"])


class ValuesThatAreNoCode(unittest.TestCase):
    def test_empty_values_and_placeholders(self):
        for junk in ("N/A", "n/a", "null", "-", "--", "", " ", "0", "000", None, 0, False, "undefined", "none"):
            p = {**PRODUCT, "variants": [{**v, "sku": junk} for v in VARIANTS]}
            self.assertEqual(found(shop(p)), [], repr(junk))
            self.assertEqual(found(shop({**PRODUCT, "variants": [{**VARIANTS[0], "sku": junk}]})), [], repr(junk))
        some = {**PRODUCT, "variants": [{**VARIANTS[0], "sku": "N/A"}, {**VARIANTS[1], "sku": ""}, VARIANTS[2]]}
        self.assertEqual([(d["value"], d["how"], d["at"]) for d in found(shop(some), URL + "?variant=41003")], [("BOX-SBC", "selected", 3)])
        self.assertEqual(found(shop(some), URL + "?variant=41001"), [])     # the chosen variant has no code: no other one's stands in

    def test_a_code_that_is_only_the_products_title(self):
        p = {**PRODUCT, "variants": [{"id": 1, "title": "Default Title", "sku": "Bottomless Box"}]}
        self.assertEqual(found(shop(p)), [])
        p = {**PRODUCT, "variants": [{"id": 1, "title": "Default Title", "sku": "bottomless-box"}]}   # the same letters
        self.assertEqual(found(shop(p)), [])

    def test_labels_ids_and_long_text(self):
        for junk in ("Artikelnummer", "SKU:", "0a30d7da-c1dd-4175-bde4-9b0c1e2f3a4b", "a sentence that goes on for far too many words", "x" * 61):
            p = {**PRODUCT, "variants": [{"id": 1, "title": "Default Title", "sku": junk}]}
            self.assertEqual(found(shop(p)), [], junk)
        p = {**PRODUCT, "variants": [{"id": 41001, "title": "Default Title", "sku": "41001"}]}   # the record's own id repeated
        self.assertEqual(found(shop(p)), [])
        item = "<script>dataLayer.push(" + json.dumps({"ecommerce": {"items": [{"item_id": 497, "item_name": "Bottomless Box", "sku": 497}]}}) + ");</script>"
        self.assertEqual(found(f"<html><body><h1>Bottomless Box</h1>{item}</body></html>"), [])

    def test_a_number_is_a_code(self):
        p = {**PRODUCT, "variants": [{"id": 1, "title": "Default Title", "sku": 733237}]}
        self.assertEqual(values(shop(p)), ["733237"])


class WhatIsNotRead(unittest.TestCase):
    def test_json_ld_is_the_pages_markup_and_is_left_alone(self):
        ld = '<script type="application/ld+json">' + json.dumps({"@type": "Product", "name": "Bottomless Box", "sku": "LD-CODE-1"}) + "</script>"
        page = f"<html><head><title>{NAMES[1]}</title>{ld}</head><body><h1>{NAMES[0]}</h1></body></html>"
        self.assertEqual(found(page), [])
        self.assertEqual(values(shop(ONE, extra=ld.replace('type="application/ld+json"', "type='application/ld+json' id=\"x\""))), ["BOX-SBA"])

    def test_malformed_json_never_raises(self):
        for script in ('var meta = {"product": {"title": "Bottomless Box", "variants": [{"id": 1, "sku": "A1", ]}};',
                       'var meta = {"sku": "A1',                      # cut off
                       '"sku": "A1"',                                 # no object around it
                       'x = {sku: "A1", "sku": };',                   # script code, not JSON
                       '{"sku": {"sku": {"sku": [[[[[{"sku":',
                       '{"a": "' + "\\" * 7 + '"sku\\": \\"A1\\"}',   # odd escapes
                       "[" * 3000 + '{"sku": "A1"}'):
            html = f"<html><body><h1>Bottomless Box</h1><script>{script}</script><div data-x=\"&quot;sku&quot;:&quot;\"></div></body></html>"
            self.assertIsInstance(found(html), list, script[:40])
        self.assertEqual(found('<html><body><script>var meta = {"product": {"variants": [{"id": 1, "sku": "A1", ]}};</script></body></html>'), [])
        for odd in (None, b"<script>{\"sku\": \"A1\"}</script>", "", 12, "<p>sku</p>"):
            self.assertEqual(fix_codes.data_codes(odd, URL, NAMES), [])
        self.assertEqual(fix_codes.data_codes(shop(ONE), None, None), [{"value": "BOX-SBA", "how": "only", "at": None, "of": 1, "by": None, "tie": ""}])

    def test_other_products_are_left_out(self):
        related = ("<script>var related = " + json.dumps([{"name": "Other Thing", "sku": "OT-1", "url": "/products/other-thing"},
                                                         {"name": "Third Thing", "sku": "TT-9", "url": "/products/third-thing"}]) + ";</script>")
        self.assertEqual(values(shop(ONE, extra=related)), ["BOX-SBA"])
        only_related = f"<html><head><title>{NAMES[1]}</title></head><body><h1>{NAMES[0]}</h1>{related}</body></html>"
        self.assertEqual(found(only_related), [])
        nested = {**ONE, "related_products": [{"id": 7, "sku": "REL-7"}, {"id": 8, "sku": "REL-8"}]}   # inside the product, unnamed
        self.assertEqual(values(shop(nested)), ["BOX-SBA"])

    def test_unnamed_data_of_several_products_gives_nothing(self):
        cards = "".join(f"<div class='card' data-item=\"{htmllib.escape(json.dumps({'sku': s, 'price': 5}))}\"></div>" for s in ("AAA-1", "BBB-2", "CCC-3"))
        self.assertEqual(found(f"<html><body><h1>Bottomless Box</h1>{cards}</body></html>"), [])
        one = f"<div data-item=\"{htmllib.escape(json.dumps({'sku': 'AAA-1', 'price': 5}))}\"></div>"
        self.assertEqual(found(f"<html><body><h1>Bottomless Box</h1>{one}</body></html>"),
                         [{"value": "AAA-1", "how": "only", "at": None, "of": 1, "by": None, "tie": ""}])

    def test_the_address_ties_a_record_to_the_page_when_no_name_is_known(self):
        self.assertEqual(found(shop(ONE), URL, ())[0]["tie"], "name")                                   # "handle": "bottomless-box"
        self.assertEqual(found(shop(ONE), "https://www.myshop.example/products/another-box", ()), [])   # the data is another page's


class TheOption(unittest.TestCase):
    CODE = {"name": "sku", "kind": "code"}
    ELEMENT = {"value": "X-1", "context": "X-1 [class: sku]", "locator": "//p"}

    def setUp(self):
        self.old, self.fmt = set(engine.LIVE_OPTS), engine.OPT_FMT

    def tearDown(self):
        engine.LIVE_OPTS.clear()
        engine.LIVE_OPTS.update(self.old)
        engine.OPT_FMT = self.fmt

    def page(self, html, url=URL):
        p = Page(html, url)
        p.raw_html = html          # as engine.parse and make_train.rows_for do: Page() drops the scripts from its tree
        return p

    def test_off_by_default(self):
        engine.LIVE_OPTS.clear()
        p = Page(shop(ONE), URL)   # no raw_html: nothing asks for it
        self.assertEqual(engine.live_options(p, self.CODE, [self.ELEMENT]), [self.ELEMENT])
        engine.LIVE_OPTS.update({"review0", "codes", "oldprice"})
        self.assertEqual(engine.live_options(p, self.CODE, [self.ELEMENT]), [self.ELEMENT])

    def test_the_code_is_offered_with_its_place_in_the_data(self):
        engine.LIVE_OPTS.update({"datacodes"})
        out = engine.live_options(self.page(shop(), URL + "?variant=41002"), self.CODE, [self.ELEMENT])
        self.assertEqual(out, [{"value": "BOX-SBB", "context": 'selected variant, 2 of 3, "sku" in the shop\'s product data', "_data": True,
                                "flags": "[product data, printed nowhere]"}, self.ELEMENT])
        self.assertEqual(engine.live_options(self.page(shop()), self.CODE, [self.ELEMENT]), [self.ELEMENT])   # no sign of a choice: nothing
        out = engine.live_options(self.page(shop(SAME, body="<p>Code BOX-1</p>")), self.CODE, [])
        self.assertEqual((out[0]["flags"], out[0]["context"]), ("[product data]", 'all 3 variants, "sku" in the shop\'s product data'))
        out = engine.live_options(self.page(shop({**SAME, "sku": "BOX"})), self.CODE, [])
        self.assertEqual([c["context"] for c in out], ['the product, above 3 variants, "sku" in the shop\'s product data',
                                                      'all 3 variants, "sku" in the shop\'s product data'])
        out = engine.live_options(self.page(shop(ONE)), self.CODE, [])
        self.assertEqual((out[0]["flags"], out[0]["context"]), ("[product data, printed nowhere]", '"sku" in the shop\'s product data'))

    def test_data_that_names_no_product_says_so(self):
        engine.LIVE_OPTS.update({"datacodes"})
        out = engine.live_options(self.page(variations("A3 (Metal)"), SIGN_URL), self.CODE, [])
        self.assertEqual(out, [{"value": "S-0116-A3", "context": 'selected variant, 2 of 2, "sku" in the shop\'s product data', "_data": True,
                                "flags": "[unnamed product data, printed nowhere]"}])
        printed = variations("A3 (Metal)").replace("<h1>", "<p>Code: S-0116-A3</p><h1>")
        self.assertEqual(engine.live_options(self.page(printed, SIGN_URL), self.CODE, [])[0]["flags"], "[unnamed product data]")

    def test_never_a_value_the_options_already_hold(self):
        engine.LIVE_OPTS.update({"datacodes"})
        have = [{"value": "box sbb", "context": "SKU: box sbb", "locator": "//p"}]
        self.assertEqual(engine.live_options(self.page(shop(), URL + "?variant=41002"), self.CODE, have), have)

    def test_labelled_codes_stay_first(self):
        engine.LIVE_OPTS.update({"codes", "datacodes"})
        out = engine.live_options(self.page(shop(ONE, body="<p>Art. nr: 7702</p>")), self.CODE, [self.ELEMENT])
        self.assertEqual([c["value"] for c in out], ["7702", "BOX-SBA", "X-1"])
        self.assertEqual([c.get("flags") for c in out[:2]], ["[labelled code]", "[product data, printed nowhere]"])

    def test_a_page_without_its_html_is_refused_not_skipped(self):
        engine.LIVE_OPTS.update({"datacodes"})
        with self.assertRaises(RuntimeError):
            engine.live_options(Page(shop(ONE), URL), self.CODE, [self.ELEMENT])
        self.assertEqual(engine.live_options(Page(shop(ONE), URL), {"name": "review_count", "kind": "count"}, []), [])   # other fields: untouched

    def test_beside_the_pages_own_value(self):
        mine = {"value": "S-0116-A3", "context": 'selected variant, 2 of 6, "sku" in the shop\'s product data', "_data": True,
                "flags": "[unnamed product data, printed nowhere]"}
        out = engine.with_markup_option([mine, self.ELEMENT], "S-0116", "ld:Product:sku")       # a longer code never takes the mark
        self.assertEqual([c["value"] for c in out], ["S-0116", "S-0116-A3", "X-1"])
        self.assertEqual(out[1], mine)
        out = engine.with_markup_option([mine, self.ELEMENT], "s 0116 a3", "ld:Product:sku")    # the same code: the page's own option, once
        self.assertEqual([(c["value"], c["flags"]) for c in out[:1]], [("s 0116 a3", "[the page's own data]")])
        self.assertEqual([c["value"] for c in out], ["s 0116 a3", "X-1"])
        out = engine.with_markup_option([{"value": "S-0116-A3", "context": "x"}], "S-0116-A3")  # any other option: as it always was
        self.assertEqual(out, [{"value": "S-0116-A3", "context": "x", "flags": "[also the page's own data]"}])

    def test_compact_option_text(self):
        c = {"value": "BOX-SBB", "context": 'selected variant, 2 of 3, "sku" in the shop\'s product data', "flags": "[product data, printed nowhere]"}
        u = {"value": "S-0116-A3", "context": 'selected variant, 2 of 6, "sku" in the shop\'s product data', "flags": "[unnamed product data, printed nowhere]"}
        engine.OPT_FMT = "1"
        self.assertEqual(engine.label(c), 'BOX-SBB [product data, printed nowhere] | selected variant, 2 of 3, "sku" in the shop\'s product data')
        self.assertEqual(engine.label(u), 'S-0116-A3 [unnamed product data, printed nowhere] | selected variant, 2 of 6, "sku" in the shop\'s product data')
        engine.OPT_FMT = "2"
        self.assertEqual(engine.label(c), 'BOX-SBB [product data, NOT printed] | selected variant, 2 of 3, "sku" in the shop\'s product data')
        self.assertEqual(engine.label(u), 'S-0116-A3 [unnamed product data, NOT printed] | selected variant, 2 of 6, "sku" in the shop\'s product data')
        self.assertEqual(engine.label({**c, "flags": "[product data]", "context": '"sku" in the shop\'s product data'}),
                         'BOX-SBB [product data] | "sku" in the shop\'s product data')


if __name__ == "__main__":
    unittest.main()
