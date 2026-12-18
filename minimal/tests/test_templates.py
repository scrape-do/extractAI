"""Sites with several structures (18 Dec 2026): template signatures, URL words, key resolution (auto and given page
types, the router asked only when needed), the guard, the split, the store migration, and a mixed-site replay.

Laya, the router and the parser writer are stubbed (the writer is the suites' fake: a one-field spec); the pages are
synthetic copies of the sahibinden shape (cars and flats on one detail template under one URL pattern, list pages
under another) plus, when they are on this PC, the real kleinanzeigen.de and eBay pages of the replay
(<release folder>/mixed-sites/pages, skipped elsewhere)."""
import collections
import glob
import gzip
import json
import os
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import events, fetcher, laya, writer, pagetype, routing, service, settings, signature, store, templates  # noqa: E402
from core.urlkey import base_of, key_of, split_key, template_of  # noqa: E402

TYPES = ["ecommerce_product", "real_estate_listing", "vehicle_listing", "listing_page"]
SKELETON = ("site-header nav-bar search-box user-menu breadcrumb classified-detail classified-title price-box "
            "gallery gallery-thumb info-list info-row info-label info-value seller-card contact-button share-bar "
            "description-box footer footer-links cookie-banner").split()
CAR_ONLY = "damage-diagram part-paint part-changed engine-specs expertise-report fuel-icon gear-icon".split()
FLAT_ONLY = "map-box map-pin room-plan facade-info heating-type building-age neighbourhood-score".split()
CAR_B = ("vdp-hero vdp-price vdp-specs vdp-dealer vdp-financing vdp-history vdp-carousel vdp-cta "
         "vdp-badge vdp-tabs vdp-tab vdp-footer vdp-header vdp-crumbs").split()
LIST = ("site-header nav-bar search-box user-menu breadcrumb result-grid result-card result-title result-price "
        "pager filter-panel filter-row sort-select footer footer-links cookie-banner").split()


def html_of(classes, i=0, extra=()):
    rnd = random.Random(i)
    opt = [c for c in ("promo-strip", "video-box", "badge-new") if rnd.random() < 0.3]
    body = "".join(f'<div class="{c} css-{rnd.randrange(10**6)}">text {rnd.random()}</div>'
                   for c in list(classes) + opt + list(extra))
    return f'<html><head><title>Item {i}</title></head><body><h1>Item {i}</h1>{body}<span id="x{i}">{i}</span></body></html>'


def car(i):
    return f"https://www.sahibinden.com/ilan/vasita-otomobil-volkswagen-passat-{i}-{1000000 + i}/detay", \
        html_of(SKELETON + CAR_ONLY, i), "vehicle_listing"


def flat(i):
    return f"https://www.sahibinden.com/ilan/emlak-konut-satilik-3-1-daire-{i}-{2000000 + i}/detay", \
        html_of(SKELETON + FLAT_ONLY, i), "real_estate_listing"


def car_b(i):
    return f"https://www.sahibinden.com/ilan/vasita-otomobil-bmw-{i}-{3000000 + i}/detay", \
        html_of(CAR_B + ["footer"], i), "vehicle_listing"


def listing(i):
    return f"https://www.sahibinden.com/otomobil?page={i}", html_of(LIST, i), "listing_page"


LABEL = {}  # url -> the page's true type (the router stub answers with it)


class Router:
    def __init__(self, score=0.97):
        self.calls = 0
        self.score = score

    def __call__(self, html, url):
        self.calls += 1
        t = LABEL[url]
        return {"class": "list_page" if t == "listing_page" else t, "score": self.score, "ms": 900}


def fake_laya(html, url, pt):
    """Laya stub: the title from the h1 (or the h2, where a variant template has no h1)."""
    tag = "h1" if "<h1>" in html else "h2"
    t = html.split(f"<{tag}>")[1].split(f"</{tag}>")[0] if f"<{tag}>" in html else None
    return {"data": {"title": t}, "confidence": {"title": 0.97}, "source": {"title": "laya:0.97"}, "locators": {}, "ms": 900}


WRITER_LOG = []


def fake_run_job(key, page_type, samples, s, old_spec=None, failing=None, on_event=None, samples_fn=None, tag=None):
    """The suites' fake writer: a one-field parser (title from the h1), accepted on every sample."""
    WRITER_LOG.append({"key": key, "urls": [x["url"] for x in samples]})
    spec = {"fields": {"title": {"kind": "title", "fallback": "laya",
                                 "sources": [{"type": "dom", "xpath": [], "css": ["h1"], "attr": None, "regex": None,
                                              "bool_mode": None}]}}}
    return {"ok": True, "spec": spec, "model": "fake-writer", "agreement": 1.0, "coverage": 1.0,
            "report": {"n": len(samples), "why": [], "accepted": True}, "field_rates": {"title": [len(samples), len(samples)]},
            "visual": {}, "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0, "cost_usd": 0.0,
            "attempts": 1, "attempt_log": []}


class Base(unittest.TestCase):
    SETTINGS = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ap-tpl-")
        self.router = Router()
        self.patches = [mock.patch.object(store, "DB_PATH", os.path.join(self.tmp, "t.db")),
                        mock.patch.object(store, "_conn", None),
                        mock.patch.object(events, "LOG", os.path.join(self.tmp, "events.jsonl")),
                        mock.patch.object(settings, "SETTINGS_FILE", os.path.join(self.tmp, "settings.json")),
                        mock.patch.object(service, "HTML_DIR", os.path.join(self.tmp, "html")),
                        mock.patch.object(writer, "LEDGER", os.path.join(self.tmp, "ledger.jsonl")),
                        mock.patch.object(fetcher, "CREDITS_FILE", os.path.join(self.tmp, "credits.json")),
                        mock.patch.object(fetcher, "fetch", mock.Mock(side_effect=AssertionError("no fetch"))),
                        mock.patch.object(laya, "parse", fake_laya),
                        mock.patch.object(laya, "page_types", lambda: list(TYPES)),
                        mock.patch.object(writer, "run_job", fake_run_job)]
        for p in self.patches:
            p.start()
        settings._values = None
        settings.update({"KEY_MODE": "pattern", "N_LEARN": 4, "VISUAL_CHECK": False, **self.SETTINGS}, persist=False)
        service.KEYS.clear()
        service.HOSTS.clear()
        pagetype.install(self.router)
        WRITER_LOG.clear()
        LABEL.clear()

    def tearDown(self):
        pagetype.install(None)
        self.wait_jobs()
        service.KEYS.clear()
        service.HOSTS.clear()
        if store._conn is not None:
            store._conn.close()
        for p in reversed(self.patches):
            p.stop()
        settings._values = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_jobs(self):
        for f in list(service.RUNNING_JOBS.values()):
            f.result(timeout=30)

    def send(self, page, page_type="auto"):
        url, html, label = page
        LABEL[url] = label
        code, body = service.scrape(url, page_type, html=html)
        self.wait_jobs()
        return code, body


class SignatureTest(unittest.TestCase):
    def test_text_ids_and_hashed_classes_do_not_change_the_signature(self):
        a = html_of(SKELETON + CAR_ONLY, 1)
        b = a.replace("text", "other words").replace('id="x1"', 'id="y99"')
        b = b.replace("css-", "css-9")  # hashed CSS-in-JS names change with every deploy
        self.assertEqual(signature.features(a), signature.features(b))
        self.assertIn("c:damage-diagram", signature.features(a))
        self.assertFalse(any(f.startswith("c:css-") for f in signature.features(a)))

    def test_same_template_scores_high_other_template_low(self):
        sig = signature.TemplateSig()
        for i in range(5):
            sig.add(signature.features(car(i)[1]))
        same = signature.similarity(signature.features(car(9)[1]), sig)
        other = signature.similarity(signature.features(car_b(9)[1]), sig)
        lst = signature.similarity(signature.features(listing(9)[1]), sig)
        self.assertGreater(same, 0.95)
        self.assertLess(other, 0.5)
        self.assertLess(lst, 0.8)

    def test_shared_skeleton_weighs_little_between_two_templates(self):
        cs, fs = signature.TemplateSig(), signature.TemplateSig()
        for i in range(5):
            cs.add(signature.features(car(i)[1]))
            fs.add(signature.features(flat(i)[1]))
        shared = signature.shared_core([cs, fs])
        page = signature.features(flat(20)[1])
        plain_gap = signature.similarity(page, fs) - signature.similarity(page, cs)
        weighted_gap = signature.similarity(page, fs, shared) - signature.similarity(page, cs, shared)
        self.assertGreater(weighted_gap, plain_gap)
        self.assertGreater(weighted_gap, 0.3)

    def test_round_trip_and_remove(self):
        sig = signature.TemplateSig()
        f1, f2 = signature.features(car(1)[1]), signature.features(flat(1)[1])
        sig.add(f1)
        sig.add(f2)
        back = signature.TemplateSig.from_json(json.loads(json.dumps(sig.to_json())))
        self.assertEqual(back.counts, sig.counts)
        back.remove(f2)
        self.assertEqual(back.n, 1)
        self.assertEqual(back.core(), frozenset(f1))

    def test_speed_on_stored_pages(self):
        """Up to 200 stored pages (the replay's real pages, then the autoparser's page cache): median per page."""
        mixed = os.environ.get("MIXED_SITES_DIR", "")   # the replay's pages (<release folder>/mixed-sites/pages); unset: skipped
        files = sorted(glob.glob(os.path.join(mixed, "*", "*.html"))) if mixed else []
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        files += sorted(glob.glob(os.path.join(here, "autoparser", "data", "cache", "*.html.gz")))[:200 - len(files)]
        files = files[:200]
        if len(files) < 50:
            self.skipTest("fewer than 50 stored pages on this machine")
        pages = []
        for f in files:
            if f.endswith(".gz"):
                with gzip.open(f, "rt", encoding="utf-8", errors="replace") as fh:
                    pages.append(fh.read())
            else:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    pages.append(fh.read())
        ms = [signature.of(p)[1] for p in pages]
        med = statistics.median(ms)
        print(f"\nsignature on {len(pages)} stored pages: median {med:.2f} ms, p90 "
              f"{sorted(ms)[int(0.9 * len(ms))]:.2f} ms, max {max(ms):.2f} ms, median size "
              f"{statistics.median(len(p) for p in pages) // 1024} KB")
        self.assertLess(med, 10.0)  # target 5 ms; a loose bound here because other jobs share this machine

    def test_stable_across_runs(self):
        p = car(3)[1]
        self.assertEqual(signature.of(p)[0], signature.of(p)[0])


class UrlWordsTest(unittest.TestCase):
    def test_category_words_and_ids(self):
        w = templates.url_words("https://www.sahibinden.com/ilan/vasita-otomobil-volkswagen-passat-1-5-tsi-1234567/detay")
        self.assertIn("1:vasita", w)
        self.assertIn("1:otomobil", w)
        self.assertIn("2:detay", w)
        self.assertFalse(any("1234567" in x for x in w))
        k = templates.url_words("https://www.kleinanzeigen.de/s-anzeige/golf-7-gti/3514756053-216-9008")
        self.assertIn("2:216", k)
        self.assertFalse(any("3514756053" in x for x in k))
        self.assertEqual(templates.url_words("https://www.ebay.com/itm/266123456789"), frozenset({"0:itm"}))

    def test_profile_core_and_fit(self):
        p = templates.UrlProfile()
        for i in range(3):
            p.add(templates.url_words(car(i)[0]))
        self.assertIsNone(templates.UrlProfile().fits(frozenset(), 3))
        self.assertTrue(p.fits(templates.url_words(car(7)[0]), 3))
        self.assertFalse(p.fits(templates.url_words(flat(7)[0]), 3))
        self.assertIn("1:vasita", p.missing(templates.url_words(flat(7)[0]), 3))


class KeysTest(unittest.TestCase):
    def test_template_suffix(self):
        self.assertEqual(template_of("a.com|vehicle_listing|/ilan/{slug}/detay"), 1)
        self.assertEqual(template_of("a.com|vehicle_listing|/ilan/{slug}/detay|t3"), 3)
        self.assertEqual(base_of("a.com|vehicle_listing|/x|t2"), "a.com|vehicle_listing|/x")
        self.assertEqual(split_key("a.com|vehicle_listing|/x|t2"), ("a.com", "vehicle_listing", "/x"))


class AutoTest(Base):
    def test_router_only_for_new_structures_then_signature_and_url_words(self):
        for i in range(6):
            self.send(car(i))
        after_cars = self.router.calls
        self.assertLessEqual(after_cars, 1 + 3)  # the new key, then its first pages are confirmed
        code, body = self.send(flat(0))
        m = body["metadata"]
        self.assertEqual(m["page_type"], "real_estate_listing")  # the URL lacks the car key's words: the router decides
        self.assertEqual(m["resolution"]["chosen_by"], "router")
        self.assertIsNotNone(m["resolution"]["router"])
        for i in range(1, 8):
            self.send(flat(i))
        calls = self.router.calls
        for i in range(10, 20):
            _, b = self.send(car(i))
            self.assertEqual(b["metadata"]["page_type"], "vehicle_listing")
            _, b = self.send(flat(i))
            self.assertEqual(b["metadata"]["page_type"], "real_estate_listing")
            self.assertIn(b["metadata"]["resolution"]["chosen_by"], ("signature", "url_hint", "pattern"))
            self.assertIsNone(b["metadata"]["resolution"]["router"])
        self.assertEqual(self.router.calls, calls)  # 20 known pages: no router
        keys = sorted(service.KEYS)
        self.assertEqual(len([k for k in keys if "|vehicle_listing|" in k]), 1)
        self.assertEqual(len([k for k in keys if "|real_estate_listing|" in k]), 1)

    def test_list_pages_and_a_second_car_template(self):
        for i in range(4):
            self.send(car(i))
        _, b = self.send(listing(1))
        self.assertEqual(b["metadata"]["page_type"], "listing_page")
        _, b = self.send(car_b(1))
        m = b["metadata"]
        self.assertEqual(m["page_type"], "vehicle_listing")
        self.assertEqual(m["key_parts"]["template"], "t2")
        self.assertTrue(m["key"].endswith("|t2"))
        _, b = self.send(car_b(2))
        self.assertEqual(b["metadata"]["key_parts"]["template"], "t2")

    def test_no_router_and_no_key_asks_for_a_type(self):
        pagetype.install(None)
        with mock.patch.object(pagetype, "available", lambda: False):
            code, body = self.send(car(1))
        self.assertEqual(code, 400)
        self.assertIn("page_type is needed", body["error"])

    def test_router_says_none(self):
        pagetype.install(lambda html, url: {"class": "none", "score": 0.99})
        code, body = self.send(car(1))
        self.assertEqual(code, 422)


class GivenTest(Base):
    def test_one_type_for_a_whole_site_flags_the_other_type(self):
        for i in range(5):
            self.send(car(i), "vehicle_listing")
        code, body = self.send(flat(1), "vehicle_listing")
        m = body["metadata"]
        self.assertEqual(code, 200)
        self.assertEqual(m["route"], "laya")
        self.assertEqual(m["page_type"], "vehicle_listing")      # Laya answers with the caller's type
        self.assertEqual(m["page_type_mismatch"]["looks_like"], "real_estate_listing")
        self.assertEqual(m["page_type_mismatch"]["by"], "router")
        car_key = next(k for k in service.KEYS.values() if k.page_type == "vehicle_listing")
        self.assertFalse(any("emlak" in x["url"] for x in car_key.samples))  # never on the car stack
        # the next flats are recognised without the router (signature / URL words of the key they look like)
        calls = self.router.calls
        for i in range(2, 12):
            _, b = self.send(flat(i), "vehicle_listing")
            self.assertEqual(b["metadata"]["page_type_mismatch"]["looks_like"], "real_estate_listing")
            self.assertEqual(b["metadata"]["route"], "laya")
        self.assertLessEqual(self.router.calls - calls, 3)

    def test_router_agrees_with_the_caller(self):
        _, b = self.send(car(1), "vehicle_listing")
        self.assertIsNone(b["metadata"]["page_type_mismatch"])
        self.assertEqual(b["metadata"]["resolution"]["type_from"], "given")

    def test_a_car_parser_never_serves_a_flat(self):
        for i in range(8):
            self.send(car(i), "vehicle_listing")
        car_key = next(k for k in service.KEYS.values() if k.page_type == "vehicle_listing")
        self.assertEqual(car_key.ks.state, routing.ACTIVE)
        for i in range(8):
            _, b = self.send(flat(i), "vehicle_listing")
            self.assertEqual(b["metadata"]["route"], "laya")
        _, b = self.send(car(30), "vehicle_listing")
        self.assertEqual(b["metadata"]["route"], "parser")


class GuardTest(Base):
    SETTINGS = {"ROUTER": "off"}

    def test_a_page_outside_the_template_goes_to_laya(self):
        pagetype.install(None)
        for i in range(8):
            self.send(car(i), "vehicle_listing")
        k = next(iter(service.KEYS.values()))
        self.assertEqual(k.ks.state, routing.ACTIVE)
        _, b = self.send(car(40), "vehicle_listing")
        self.assertEqual(b["metadata"]["route"], "parser")
        self.assertTrue(b["metadata"]["resolution"]["guard"]["ok"])
        # same URL words, a page with a quarter of its components swapped: under the key's range, over TEMPLATE_MIN
        url, _, lab = car(41)
        odd = html_of(SKELETON + CAR_ONLY[:3], 41, extra=["new-module-a", "new-module-b", "new-module-c"])
        _, b = self.send((url, odd, lab), "vehicle_listing")
        m = b["metadata"]
        self.assertEqual(m["route"], "laya")
        self.assertFalse(m["resolution"]["guard"]["ok"])
        self.assertIn("threshold", m["resolution"]["guard"]["reason"])
        self.assertEqual(k.n_guarded, 1)
        self.assertEqual(m["key"], k.key)


class SplitTest(Base):
    SETTINGS = {"ROUTER": "off", "TEMPLATE_MIN": 0.5, "TEMPLATE_STRICT": 0.5, "SPLIT_MIN": 3, "K_START": 10,
                "K_LADDER": [1, 10], "K_AFTER_REPAIR": 1, "BAD_STREAK_REPAIR": 3, "OVERLAP_BREAK": 0.0}

    def test_pages_of_another_structure_that_fail_checks_become_a_new_template_key(self):
        pagetype.install(None)
        for i in range(8):
            self.send(car(i), "vehicle_listing")
        k = next(iter(service.KEYS.values()))
        self.assertEqual(k.ks.state, routing.ACTIVE)
        k.ks.k, k.ks.n_since_check = 1, 0  # check every request
        # a variant template inside the (loose) guard; the parser's h1 is gone there: every check fails
        variant = [(f"https://www.sahibinden.com/ilan/vasita-otomobil-volkswagen-passat-v2-{i}-{5000000 + i}/detay",
                    html_of(SKELETON + CAR_ONLY[:2] + ["v2-spec", "v2-gallery", "v2-seller", "v2-tabs"], i)
                    .replace("<h1>", "<h2>").replace("</h1>", "</h2>"), "vehicle_listing") for i in range(3)]
        for p in variant:
            self.send(p, "vehicle_listing")
        new = [x for x in service.KEYS.values() if x.split_from == k.key]
        self.assertEqual(len(new), 1, [x.key for x in service.KEYS.values()])
        nk = new[0]
        self.assertTrue(nk.key.endswith("|t2"))
        self.assertEqual(len(nk.samples), 3)
        self.assertIn(k.ks.state, (routing.ACTIVE, routing.DEGRADED))  # no repair of the car parser
        self.assertEqual(k.spec["version"], 1)
        self.assertTrue(any(e["type"] == "key.split" for e in events.recent(400)))
        # the next variant page resolves to the new template key
        _, b = self.send((variant[0][0].replace("v2-0", "v2-9"), variant[1][1], "vehicle_listing"), "vehicle_listing")
        self.assertEqual(b["metadata"]["key"], nk.key)


class MetadataTest(Base):
    def test_every_new_field_is_present(self):
        _, b = self.send(car(1))
        m = b["metadata"]
        for f in ("key_parts", "resolution", "page_type_mismatch"):
            self.assertIn(f, m)
        for f in ("chosen_by", "type_from", "page_type_given", "similarity", "threshold", "runner_up", "candidates",
                  "url_hint", "router", "guard", "ms"):
            self.assertIn(f, m["resolution"])
        self.assertEqual(set(m["key_parts"]), {"host", "page_type", "pattern", "template"})
        self.assertIn("signature", m["ms"])
        d = service.key_detail(m["key"])
        for f in ("base_key", "template", "type_source", "split_from", "signature", "siblings", "resolution_counts",
                  "n_guarded", "n_mismatch"):
            self.assertIn(f, d)
        rq = service.requests_for(m["key"])["requests"][0]
        for f in ("given_type", "page_type", "template", "chosen_by", "type_from", "similarity", "router_type",
                  "router_score", "router_ms", "mismatch", "guard_ok", "sig_ms"):
            self.assertIn(f, rq)
        rd = service.request_detail(m["request_id"])
        self.assertEqual(rd["resolution"]["chosen_by"], m["resolution"]["chosen_by"])
        self.assertIn("page_type_mismatch", rd)

    def test_templates_off_keeps_the_old_keys(self):
        settings.update({"TEMPLATES": False}, persist=False)
        _, b = self.send(car(1), "vehicle_listing")
        self.assertEqual(b["metadata"]["key"], key_of(car(1)[0], "vehicle_listing", "pattern"))
        self.assertEqual(b["metadata"]["resolution"]["chosen_by"], "pattern")
        code, _ = self.send(car(2), "auto")
        self.assertEqual(code, 400)


OLD_SCHEMA = """
CREATE TABLE keys (key TEXT PRIMARY KEY, host TEXT, page_type TEXT, pattern TEXT, state TEXT, k INTEGER,
  n_requests INTEGER DEFAULT 0, n_since_check INTEGER DEFAULT 0, parser_version INTEGER DEFAULT 0,
  good_streak INTEGER DEFAULT 0, bad_streak INTEGER DEFAULT 0, n_laya INTEGER DEFAULT 0, n_parser INTEGER DEFAULT 0,
  n_checks INTEGER DEFAULT 0, jobs INTEGER DEFAULT 0, samples_seen INTEGER DEFAULT 0, retry_at INTEGER DEFAULT 0,
  last_overlap REAL, note TEXT, created_ts REAL, updated_ts REAL);
CREATE TABLE requests (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, key TEXT, url TEXT, route TEXT,
  fetch_ms INTEGER, laya_ms INTEGER, parser_ms INTEGER, total_ms INTEGER, status TEXT,
  fetch_source TEXT, credits INTEGER, parser_version INTEGER, k INTEGER, error TEXT);
CREATE TABLE outputs (request_id INTEGER, source TEXT, data TEXT, confidence TEXT, meta TEXT);
CREATE TABLE parsers (key TEXT, version INTEGER, spec TEXT, reason TEXT, agreement REAL, created_ts REAL,
  writer_tokens_in INTEGER, writer_tokens_out INTEGER, cost_usd REAL, active INTEGER DEFAULT 0, PRIMARY KEY (key, version));
CREATE TABLE comparisons (request_id INTEGER, key TEXT, overlap REAL, per_field TEXT, parser_version INTEGER, ts REAL);
CREATE TABLE samples (key TEXT, request_id INTEGER, url TEXT, html_path TEXT, ts REAL);
CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, reason TEXT, status TEXT, started_ts REAL,
  ended_ts REAL, n_samples INTEGER, attempts INTEGER, agreement REAL, version INTEGER, model TEXT, tokens_in INTEGER,
  tokens_out INTEGER, cache_read INTEGER, cache_write INTEGER, cost_usd REAL, error TEXT, coverage REAL,
  attempt_log TEXT, checks TEXT, visual TEXT, backend TEXT, validated_on INTEGER);
"""


class MigrationTest(Base):
    SETTINGS = {"ROUTER": "off"}

    def test_an_old_database_keeps_its_rows_and_gains_the_columns(self):
        if store._conn is not None:
            store._conn.close()
        store._conn = None
        db = store.DB_PATH
        c = sqlite3.connect(db)
        c.executescript(OLD_SCHEMA)
        key = key_of(car(0)[0], "vehicle_listing", "pattern")
        c.execute("INSERT INTO keys (key, host, page_type, pattern, state, k, n_requests, parser_version, note, created_ts)"
                  " VALUES (?,?,?,?,?,?,?,?,?,?)", (key, "sahibinden.com", "vehicle_listing", split_key(key)[2],
                                                    "ACTIVE", 25, 40, 1, "old", time.time()))
        spec = {"key": key, "version": 1, "page_type": "vehicle_listing", "format": 2,
                "fields": fake_run_job(key, "vehicle_listing", [], {})["spec"]["fields"]}
        c.execute("INSERT INTO parsers VALUES (?,?,?,?,?,?,?,?,?,1)", (key, 1, json.dumps(spec), "create", 1.0, time.time(), 0, 0, 0))
        for i in range(40):
            c.execute("INSERT INTO requests (ts, key, url, route, status) VALUES (?,?,?,?,?)",
                      (time.time(), key, car(i)[0], "parser", "ok"))
        c.commit()
        c.close()
        store.conn()  # opens and migrates
        cols = {r["name"] for r in store.q("PRAGMA table_info(requests)")}
        self.assertTrue({"chosen_by", "similarity", "router_type", "mismatch", "resolution"} <= cols)
        kcols = {r["name"] for r in store.q("PRAGMA table_info(keys)")}
        self.assertTrue({"template", "sig", "url_profile", "type_source", "split_from"} <= kcols)
        self.assertEqual(store.q("SELECT COUNT(*) AS n FROM requests")[0]["n"], 40)
        service.load_from_db()
        k = service.KEYS[key]
        self.assertEqual(k.template, 1)
        self.assertEqual(k.ks.state, routing.ACTIVE)
        self.assertEqual(k.sig.n, 0)
        # the old key (no signature yet) keeps serving its parser, then learns its template from check pages
        _, b = self.send(car(50), "vehicle_listing")
        self.assertEqual(b["metadata"]["key"], key)
        self.assertEqual(b["metadata"]["route"], "parser")
        self.assertEqual(service.requests_for(key)["total"], 41)


class MixedSiteReplayTest(Base):
    """A mixed site (cars, flats, list pages, shuffled) in every mode: no parser ever answers a page of another
    structure, and the router runs on a small share of the requests."""

    def replay(self, mode):
        rnd = random.Random(7)
        pages = [car(i) for i in range(30)] + [flat(i) for i in range(30)] + [listing(i) for i in range(10)]
        rnd.shuffle(pages)
        wrong = parser = 0
        for p in pages:
            url, html, label = p
            pt = "auto" if mode == "auto" else ("vehicle_listing" if mode == "one-type" else label)
            code, b = self.send(p, pt)
            if code != 200:
                continue
            m = b["metadata"]
            if m["route"] in ("parser", "both"):
                parser += 1
                built = [LABEL[u] for w in WRITER_LOG if w["key"] == m["key"] for u in w["urls"]]
                major = collections.Counter(built).most_common(1)[0][0]
                wrong += int(major != label)
        return wrong, parser, self.router.calls, len(pages)

    def test_auto(self):
        wrong, parser, calls, n = self.replay("auto")
        self.assertEqual(wrong, 0)
        self.assertGreater(parser, 20)
        self.assertLess(calls, n / 3)

    def test_one_type_for_the_whole_site(self):
        wrong, parser, calls, n = self.replay("one-type")
        self.assertEqual(wrong, 0)
        self.assertGreater(parser, 5)


if __name__ == "__main__":
    unittest.main()


class ServerAutoTest(Base):
    """POST /v1/scrape with page_type "auto": field types go through the service, a page the router calls a list
    goes to the listing engine (stubbed here), with the resolution in its metadata."""

    def test_auto_over_http(self):
        from fastapi.testclient import TestClient
        import server
        c = TestClient(server.app)
        url, html, label = car(1)
        LABEL[url] = label
        with mock.patch.dict(server.models.REGISTRY.active, {"vehicle_listing": mock.Mock(model_id="veh", kind="fields")}):
            r = c.post("/v1/scrape", json={"url": url, "page_type": "auto", "html": html})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["metadata"]["page_type"], "vehicle_listing")
        url, html, label = flat(1)
        LABEL[url] = label
        r = c.post("/v1/scrape", json={"url": url, "page_type": "auto", "html": html})
        self.assertEqual(r.status_code, 503, r.text)  # no real-estate model here
        url, html, label = listing(1)
        LABEL[url] = label
        stub = {"engine": "rules", "lists": [], "metadata": {"model": None, "page_type": "listing_page"}}
        with mock.patch.object(server, "_is_listing", lambda pt: pt == "listing_page"), \
                mock.patch.object(server, "_parse", lambda body, t0: {**stub, "metadata": dict(stub["metadata"])}):
            r = c.post("/v1/scrape", json={"url": url, "page_type": "auto", "html": html})
        self.assertEqual(r.status_code, 200, r.text)
        m = r.json()["metadata"]
        self.assertEqual(m["route"], "listing")
        self.assertEqual(m["resolution"]["type_from"], "router")


class ReviewFixesTest(Base):
    """Cases from the blind review (18 Dec): twins under concurrency, junk pages, the router's "none", the split's
    stored rows, a type no model serves."""

    def test_a_key_made_meanwhile_is_taken_not_twinned(self):
        url, html, lab = car(1)
        LABEL[url] = lab
        res, feats, words = service._resolve(url, "vehicle_listing", html, settings.get())
        self.assertIsNotNone(res.new_key)
        url2, html2, _ = car(2)
        LABEL[url2] = lab
        res2, feats2, _ = service._resolve(url2, "vehicle_listing", html2, settings.get())
        with service.LOCK:
            k1 = service._key_for(res, url, feats, settings.get())
            k2 = service._key_for(res2, url2, feats2, settings.get())
        self.assertIs(k1, k2)
        self.assertEqual(len(service.KEYS), 1)

    def test_error_pages_never_make_templates_or_samples(self):
        for i in range(3):
            self.send(car(i), "vehicle_listing")
        n_keys = len(service.KEYS)
        for i in range(4):
            url = f"https://www.sahibinden.com/ilan/vasita-otomobil-x-{i}-{9000000 + i}/detay"
            LABEL[url] = "vehicle_listing"
            code, b = service.scrape(url, "vehicle_listing", html=f"<html><body>Access denied {i}</body></html>")
            self.assertEqual(code, 200)
            self.assertEqual(b["metadata"]["route"], "laya")
        self.assertEqual(len(service.KEYS), n_keys)
        k = next(iter(service.KEYS.values()))
        self.assertFalse(any("x-" in x["url"] for x in k.samples))

    def test_router_none_flags_and_learns_nothing(self):
        for i in range(3):
            self.send(car(i), "vehicle_listing")
        pagetype.install(lambda html, url: {"class": "none", "score": 0.95})
        _, b = self.send(listing(3), "vehicle_listing")
        m = b["metadata"]
        self.assertIsNone(m["page_type_mismatch"]["looks_like"])
        self.assertEqual(m["page_type_mismatch"]["by"], "router")
        self.assertEqual(m["route"], "laya")
        self.assertFalse(any("page=3" in x["url"] for k in service.KEYS.values() for x in k.samples))

    def test_auto_type_without_a_model_is_503(self):
        url, html, lab = flat(1)
        LABEL[url] = lab
        code, b = service.scrape(url, "auto", html=html, served=lambda pt: pt == "vehicle_listing")
        self.assertEqual(code, 503)
        self.assertIn("no model serves real_estate_listing", b["error"])

    def test_split_moves_the_stored_sample_rows(self):
        settings.update({"ROUTER": "off", "TEMPLATE_MIN": 0.5, "TEMPLATE_STRICT": 0.5, "K_START": 10, "K_LADDER": [1, 10],
                         "K_AFTER_REPAIR": 1}, persist=False)
        pagetype.install(None)
        for i in range(8):
            self.send(car(i), "vehicle_listing")
        k = next(iter(service.KEYS.values()))
        k.ks.k, k.ks.n_since_check = 1, 0
        url = "https://www.sahibinden.com/ilan/vasita-otomobil-volkswagen-passat-v2-1-5000001/detay"
        page = html_of(SKELETON + CAR_ONLY[:2] + ["v2-spec", "v2-gallery", "v2-seller", "v2-tabs"], 1)
        page = page.replace("<h1>", "<h2>").replace("</h1>", "</h2>")
        self.send((url, page, "vehicle_listing"), "vehicle_listing")
        nk = next(x for x in service.KEYS.values() if x.split_from == k.key)  # the first far failing check splits
        rows = store.q("SELECT key FROM samples WHERE url=?", (url,))
        self.assertEqual([r["key"] for r in rows], [nk.key])
        self.assertEqual(k.ks.state, routing.ACTIVE)
