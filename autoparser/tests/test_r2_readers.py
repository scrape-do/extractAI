"""ai/r2_readers.py and the READER_PLUS switch of ai/engine.py (16 Dec 2026, off by default): the reader additions the
vehicle-ad (mileage), job-posting (location, salary, company) and hotel (street-line address) models were trained with.
No network, no GPU, no model (the span model is kept out: every call passes a filled span cache). With the types-a
round folder on this machine, the ported code is also compared with the adapters the models were trained with."""
import ast
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "ai"))
os.environ.setdefault("SPANS", "0")   # no span model in these tests (core/laya.py sets the same in the suite)
import engine  # noqa: E402
import r2_readers as RP  # noqa: E402
from candidates import Page, dedupe  # noqa: E402
from fields import FIELDS  # noqa: E402

R2 = os.environ.get("R2_ROUND_DIR", "")   # <run folder>/training/2026-12-types-r2; unset: skipped
ADAPTER = {"vehicle_listing": f"{R2}/plus/_tools/r2_reader_plus.py", "job_posting": f"{R2}/plus3/_tools/r2_reader_plus.py",
           "hotel_or_travel": f"{R2}/plus5/_tools/r2_reader_plus.py"}

VEHICLE = ('<html><head><title>VW Golf 1.5 TSI for sale</title></head><body><h1>VW Golf 1.5 TSI</h1><table>'
           '<tr><th>Laufleistung</th><td>45 000</td></tr><tr><th>Erstzulassung</th><td>03/2019</td></tr></table>'
           '<div class="odo">Kilometerstand: 120.500</div><p>Preis 15.990 EUR</p></body></html>')
JOB = ('<html><head><title>Data Engineer at Acme GmbH | Jobs</title></head><body><h1>Data Engineer</h1><dl>'
       '<dt>Arbeitsort</dt><dd>Berlin, Germany</dd><dt>Gehalt</dt><dd>55.000 - 65.000 EUR brutto</dd>'
       '<dt>Arbeitgeber</dt><dd>Acme GmbH</dd></dl><div class="job-location">Hamburg</div>'
       '<p>We pay €60k - €70k per year.</p><img alt="Acme logo" src="x.png"></body></html>')
HOTEL = ('<html><head><title>Hotel Sonne Berlin</title></head><body><h1>Hotel Sonne</h1>'
         '<div class="info">Hotel Sonne | Friedrichstraße 12 | 10117 Berlin | Tel 030 123</div>'
         '<p>Rooms from 89 EUR per night</p></body></html>')
PRODUCT = ('<html><head><title>Trail Shoe X | Shop</title></head><body><h1>Trail Shoe X</h1><div class="price">89,99 €</div>'
           '<s>119,99 €</s><div class="brand">Brand: Salomon</div><div>SKU: TS-4410</div><div>4.6 (231 reviews)</div>'
           '<div class="addr">Hauptstraße 5 | 10115 Berlin</div><p>Odometer 45 000 km. Location: Berlin. Salary 50k</p>'
           '</body></html>')
HOME = ('<html><head><title>3 bed house, Elm Road</title></head><body><h1>3 bedroom house for sale</h1><p>£450,000</p>'
        '<ul><li>3 bedrooms</li><li>2 bathrooms</li><li>1,200 sq ft</li></ul><div class="loc">12 Elm Road | SW1A 1AA London</div>'
        '<div>Location: London</div></body></html>')
PAGES = {"vehicle_listing": (VEHICLE, "https://cars.example.de/golf-123"),
         "job_posting": (JOB, "https://jobs.example.com/data-engineer-1"),
         "hotel_or_travel": (HOTEL, "https://hotel-sonne.example.de/")}


def options(html, url, page_type, name, plus, finder=False):
    """engine.field_candidates for one field with READER_PLUS set to `plus` for the call (no span model); finder=True:
    engine._finder_candidates, the reader's options before the option mode (CAND_MODE) shapes them, where the
    additions sit (the option mode differs between suites: autoparser's core/laya.py sets CAND_MODE=elements)."""
    old = engine.READER_PLUS
    engine.READER_PLUS = plus
    try:
        fields = FIELDS[page_type]
        f = next(x for x in fields if x["name"] == name)
        fn = engine._finder_candidates if finder else engine.field_candidates
        return fn(Page(html, url), f, fields, {"_all": {}})
    finally:
        engine.READER_PLUS = old


def values(cands):
    return [c["value"] for c in cands]


class Switch(unittest.TestCase):
    def test_off_by_default(self):
        if os.environ.get("READER_PLUS", "").strip() not in ("", "0"):
            self.skipTest("READER_PLUS is set in this environment")
        self.assertEqual(engine.READER_PLUS, frozenset())

    def test_values(self):
        three = frozenset({"vehicle_listing", "job_posting", "hotel_or_travel"})
        for v, want in (("", frozenset()), ("0", frozenset()), (" 0 ", frozenset()), ("1", three), ("all", three), ("ALL", three),
                        ("job_posting", {"job_posting"}), ("job_posting,hotel_or_travel", {"job_posting", "hotel_or_travel"}),
                        ("vehicle_listing + job_posting", {"vehicle_listing", "job_posting"})):
            self.assertEqual(RP.enabled(v), frozenset(want), v)
        for v in ("jobs", "ecommerce_product", "real_estate_listing", "job_posting,hotel"):
            with self.assertRaises(ValueError, msg=v):
                RP.enabled(v)

    def test_what_each_model_was_trained_with(self):
        self.assertEqual(RP.TRAINED, {"vehicle_listing": ("mileage",), "job_posting": ("location", "salary", "company"),
                                      "hotel_or_travel": ("address",)})
        for t, names in RP.TRAINED.items():
            for n in names:
                self.assertIn(n, [f["name"] for f in FIELDS[t]])
                self.assertIn((t, n), RP.EXTRAS)
        self.assertEqual(set(RP.EXTRAS), {(t, n) for t, names in RP.TRAINED.items() for n in names})

    def test_page_type_by_its_field_list(self):
        for t, fields in FIELDS.items():
            self.assertEqual(RP.type_of(fields), t if t in RP.TRAINED else None, t)


class Additions(unittest.TestCase):
    def test_off_never_reaches_the_additions(self):
        def boom(*a, **k):
            raise AssertionError("r2_readers.add_options was called with the switch off")
        old = RP.add_options
        RP.add_options = boom
        try:
            for t, (html, url) in PAGES.items():
                for f in FIELDS[t]:
                    if f["kind"] not in ("items", "breadcrumbs", "currency", "bool"):
                        options(html, url, t, f["name"], frozenset())
        finally:
            RP.add_options = old

    def test_extra_options_come_after_the_readers_own(self):
        all3 = RP.enabled("1")
        for t, (html, url) in PAGES.items():
            for name in RP.TRAINED[t]:
                off = options(html, url, t, name, frozenset(), finder=True)
                on = options(html, url, t, name, all3, finder=True)
                want = dedupe(list(off) + RP.extras(Page(html, url), t, name))[: len(off) + RP.LIMIT]
                self.assertEqual(values(on), values(want), f"{t}.{name}")
                self.assertEqual(values(on)[: len(off)], values(off), f"{t}.{name}: the reader's own options stay first")
                self.assertGreater(len(on), len(off), f"{t}.{name}: this page gets an addition")

    def test_before_the_option_mode(self):
        # as the adapter did (it wrapped engine._finder_candidates): the option mode shapes the options with the additions
        import cand_modes
        all3 = RP.enabled("1")
        for t, (html, url) in PAGES.items():
            fields = FIELDS[t]
            for name in RP.TRAINED[t]:
                f = next(x for x in fields if x["name"] == name)
                self.assertEqual(options(html, url, t, name, all3),
                                 cand_modes.apply(Page(html, url), f, options(html, url, t, name, all3, finder=True)), f"{t}.{name}")

    def test_the_additions_on_these_pages(self):
        all3 = RP.enabled("1")
        self.assertEqual(values(options(*PAGES["vehicle_listing"], "vehicle_listing", "mileage", all3, finder=True))[-2:],
                         [{"value": 45000, "unit": "km"}, {"value": 120500, "unit": "km"}])
        on = values(options(*PAGES["job_posting"], "job_posting", "location", all3, finder=True))
        self.assertIn("Berlin, Germany", on)
        self.assertIn("Hamburg", on)
        self.assertIn("55.000 - 65.000 EUR brutto", values(options(*PAGES["job_posting"], "job_posting", "salary", all3, finder=True)))
        self.assertIn("Acme GmbH", values(options(*PAGES["job_posting"], "job_posting", "company", all3, finder=True)))
        self.assertIn("Friedrichstraße 12, 10117 Berlin",
                      values(options(*PAGES["hotel_or_travel"], "hotel_or_travel", "address", all3, finder=True)))

    def test_only_the_listed_page_types(self):
        job_only = RP.enabled("job_posting")
        html, url = PAGES["vehicle_listing"]
        self.assertEqual(options(html, url, "vehicle_listing", "mileage", job_only),
                         options(html, url, "vehicle_listing", "mileage", frozenset()))
        html, url = PAGES["hotel_or_travel"]
        self.assertEqual(options(html, url, "hotel_or_travel", "address", job_only),
                         options(html, url, "hotel_or_travel", "address", frozenset()))
        html, url = PAGES["job_posting"]
        self.assertNotEqual(options(html, url, "job_posting", "location", job_only),
                            options(html, url, "job_posting", "location", frozenset()))

    def test_hotel_keeps_its_own_rating_and_review_count(self):
        # the hotel model was trained with the street-line additions only (plus5), not the earlier rating/count ones
        all3 = RP.enabled("1")
        page = ('<html><body><h1>Hotel Sonne</h1><div class="review-score">8.7</div><div class="review-count">(1.234)</div>'
                '<span>Scored 8.7</span><span>1.234 Bewertungen</span></body></html>')
        for name in ("rating", "review_count", "price", "title"):
            self.assertEqual(options(page, "https://h.example/", "hotel_or_travel", name, all3),
                             options(page, "https://h.example/", "hotel_or_travel", name, frozenset()), name)

    def test_job_date_posted_is_not_touched(self):
        all3 = RP.enabled("1")
        page = '<html><body><h1>Nurse</h1><span>Posted 3 days ago</span><time datetime="2026-12-01">1 Dec</time></body></html>'
        self.assertEqual(options(page, "https://j.example/1", "job_posting", "date_posted", all3),
                         options(page, "https://j.example/1", "job_posting", "date_posted", frozenset()))

    def test_product_and_real_estate_never_change(self):
        all3 = RP.enabled("1")
        for t, html, url in (("ecommerce_product", PRODUCT, "https://shop.example/p/trail-shoe-x"),
                             ("real_estate_listing", HOME, "https://homes.example.co.uk/property/123")):
            for f in FIELDS[t]:
                if f["kind"] in ("items", "breadcrumbs", "currency", "bool"):
                    continue
                self.assertEqual(options(html, url, t, f["name"], all3), options(html, url, t, f["name"], frozenset()),
                                 f"{t}.{f['name']}")

    def test_a_failing_finder_adds_nothing(self):
        def boom(page):
            raise ValueError("odd page")
        old = RP.EXTRAS[("vehicle_listing", "mileage")]
        RP.EXTRAS[("vehicle_listing", "mileage")] = boom
        try:
            html, url = PAGES["vehicle_listing"]
            self.assertEqual(options(html, url, "vehicle_listing", "mileage", RP.enabled("1")),
                             options(html, url, "vehicle_listing", "mileage", frozenset()))
        finally:
            RP.EXTRAS[("vehicle_listing", "mileage")] = old


def _defs(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    out = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef):
            out[node.name] = ast.get_source_segment(text, node)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = ast.get_source_segment(text, node)
    return out


@unittest.skipUnless(R2 and all(os.path.exists(p) for p in ADAPTER.values()), "the types-a round folder is not on this machine")
class SameAsTheAdapters(unittest.TestCase):
    """Each page type's finders are its own adapter's, byte for byte, and give its options."""
    OWN = {"vehicle_listing": ("_NUM", "_MI", "_MILAB", "_MILAB_RX", "_mile_val", "mileage_extras"),
           "job_posting": ("_LOC_LABELS", "_LOC_NAMES", "_loc_ok", "location_extras", "_SAL_LABELS", "_SAL_NAMES", "_CUR",
                           "_SAL_RX", "_sal_ok", "salary_extras", "_ORG_LABELS", "_ORG_NAMES", "_org_ok", "company_extras"),
           "hotel_or_travel": ("_STREET_WORDS", "_STREET_RX", "_HAS_NUM", "_POSTAL", "_SPLIT", "address_extras")}

    @staticmethod
    def _adapter(t):
        spec = importlib.util.spec_from_file_location(f"r2_reader_plus_{t}", ADAPTER[t])
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)   # no install(): the engine is not wrapped
        return mod

    def test_source(self):
        mine = _defs(RP.__file__)
        for t, names in self.OWN.items():
            theirs = _defs(ADAPTER[t])
            for n in names:
                self.assertEqual(mine.get(n), theirs.get(n), f"{n} ({ADAPTER[t]})")

    def test_trained_fields_are_each_adapters_own(self):
        for t in RP.TRAINED:
            self.assertEqual(set(RP.TRAINED[t]), set(self._adapter(t).PLUS[t]), t)
            self.assertEqual(RP.LIMIT, self._adapter(t).LIMIT)

    def test_options(self):
        for t, (html, url) in PAGES.items():
            mod = self._adapter(t)
            for name in RP.TRAINED[t]:
                self.assertEqual(RP.extras(Page(html, url), t, name), mod.extras(Page(html, url), t, name), f"{t}.{name}")
                self.assertEqual(mod._type_of(FIELDS[t]), RP.type_of(FIELDS[t]))


if __name__ == "__main__":
    unittest.main()
