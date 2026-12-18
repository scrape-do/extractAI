"""The page-type router in ai/engine.py (ROUTER_MODEL, 16 Dec 2026, off by default): the router's input exactly as its
rows were built (the page with its markup hidden, summary_state at 900 characters, the 12-class question), its class
mapped to the engine's page types, and parse() taking the page type from it only when the switch is set.
No network, no GPU: the model is a stand-in here (the real checkpoint was checked against the router lane's own answers
on 100 held-out pages: <scratch>/night/integration/out/router)."""
import ast
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO, "ai"))
os.environ.setdefault("SPANS", "0")   # parse() below must not load the span model (core/laya.py sets the same in the suite)
import engine  # noqa: E402
from candidates import Page  # noqa: E402

CKPT_QUESTIONS = os.environ.get("ROUTER_QUESTIONS", "")   # <final weights>/models/router/ckpt/questions.json; unset: skipped
B_ROUTER = os.environ.get("ROUTER_TOOL", "")   # <run folder>/training/2026-12-types-b/_tools/b_router.py; unset: skipped

PAGE = ('<html><head><title>Senior Nurse - Example Health</title><meta name="description" content="Apply now">'
        '<meta property="og:type" content="website"><meta charset="utf-8">'
        '<script type="application/ld+json">{"@type": "JobPosting", "title": "Senior Nurse"}</script></head>'
        '<body><h1 itemprop="title">Senior Nurse</h1><div itemscope itemtype="https://schema.org/Place">'
        '<span itemprop="address">Leeds</span></div><p>Full time, day shifts. Apply by Friday.</p></body></html>')


class StubRouter:
    def __init__(self, choice, confidence=0.93):
        self.choice, self.confidence, self.calls = choice, confidence, []

    def predict(self, state, questions, max_len=None):
        self.calls.append((state, questions, max_len))
        return {"answers": {"page_type": {"choice": self.choice, "confidence": self.confidence}}}


def stub_ask(state, questions, model=None, max_len=None):
    return {n: ({"choice": "none", "confidence": 0.9} if q.get("type") == "choice" else {"noul": 0.2}) for n, q in questions.items()}


class Patched:
    """Set engine attributes for a block and put them back."""
    def __init__(self, **kw):
        self.kw, self.old = kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(engine, k)
            setattr(engine, k, v)
        return self

    def __exit__(self, *exc):
        for k, v in self.old.items():
            setattr(engine, k, v)


class Switch(unittest.TestCase):
    def test_off_by_default(self):
        if os.environ.get("ROUTER_MODEL", "").strip():
            self.skipTest("ROUTER_MODEL is set in this environment")
        self.assertEqual(engine.ROUTER_MODEL, "")
        self.assertIsNone(engine._page_router)

    def test_load_needs_the_switch(self):
        with Patched(ROUTER_MODEL="", _page_router=None):
            with self.assertRaises(RuntimeError):
                engine.load_page_router()


class TheQuestionAsTrained(unittest.TestCase):
    def test_twelve_classes(self):
        self.assertEqual(len(engine.ROUTER_CLASSES), 12)
        q = engine.router_question()
        self.assertEqual(list(q), ["page_type"])
        self.assertEqual(q["page_type"]["type"], "choice")
        self.assertEqual(q["page_type"]["instructions"], "What kind of web page is this? Think about what a visitor came here to see.")
        self.assertEqual(list(q["page_type"]["criteria"]), list(engine.ROUTER_CLASSES))

    @unittest.skipUnless(os.path.exists(CKPT_QUESTIONS), "the router's checkpoint is not on this machine")
    def test_same_as_the_checkpoint(self):
        with open(CKPT_QUESTIONS, encoding="utf-8") as f:
            self.assertEqual(json.load(f), engine.router_question())

    @unittest.skipUnless(os.path.exists(B_ROUTER), "the types-b tools are not on this machine")
    def test_same_as_the_row_builder(self):
        with open(B_ROUTER, encoding="utf-8") as f:
            text = f.read()
        found = {}
        for node in ast.parse(text).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("CLASSES", "QUESTION"):
                found[node.targets[0].id] = ast.literal_eval(node.value)
        self.assertEqual(found["CLASSES"], engine.ROUTER_CLASSES)
        self.assertEqual(list(found["CLASSES"]), list(engine.ROUTER_CLASSES))
        self.assertEqual(found["QUESTION"], engine.ROUTER_QUESTION)


class TheState(unittest.TestCase):
    def test_hide_is_bench_common_hide(self):
        sys.path.insert(0, os.path.join(REPO, "bench"))
        try:
            import common
        finally:
            sys.path.remove(os.path.join(REPO, "bench"))
        self.assertEqual([(rx.pattern, rx.flags, rep) for rx, rep in engine.ROUTER_HIDE],
                         [(rx.pattern, rx.flags, rep) for rx, rep in common.HIDE])
        st = engine.router_state(PAGE, "https://jobs.example/nurse-1")
        self.assertEqual(st, engine.summary_state(Page(common.hide(PAGE), "https://jobs.example/nurse-1"),
                                                  "https://jobs.example/nurse-1", chars=900))

    def test_markup_hidden(self):
        st = engine.router_state(PAGE, "https://jobs.example/nurse-1")
        self.assertEqual(list(st), ["url", "title", "h1", "description", "text"])
        self.assertEqual(st["description"], "")            # meta tags are hidden
        self.assertNotIn("JobPosting", json.dumps(st))      # so is the JSON-LD
        self.assertEqual(st["title"], "Senior Nurse - Example Health")
        self.assertEqual(st["h1"], "Senior Nurse")
        self.assertIn("Apply by Friday", st["text"])

    def test_no_re_kind_line(self):
        old = os.environ.get("RE_KIND")
        os.environ["RE_KIND"] = "1"
        try:
            st = engine.router_state(PAGE, "https://jobs.example/nurse-1")
        finally:
            if old is None:
                os.environ.pop("RE_KIND")
            else:
                os.environ["RE_KIND"] = old
        self.assertNotIn("page", st)
        self.assertEqual(list(st), ["url", "title", "h1", "description", "text"])

    def test_the_model_gets_the_state_and_question(self):
        stub = StubRouter("job_posting", 0.81)
        with Patched(ROUTER_MODEL="stub", _page_router=stub):
            self.assertEqual(engine.router_page_type(PAGE, "https://jobs.example/nurse-1"), ("job_posting", 0.81))
        state, q, max_len = stub.calls[0]
        self.assertEqual(state, engine.router_state(PAGE, "https://jobs.example/nurse-1"))
        self.assertEqual(q, engine.router_question())
        self.assertEqual(max_len, 1024)


class TheEnginesPageType(unittest.TestCase):
    def test_classes(self):
        page = Page("<html><body><h1>x</h1></body></html>", "https://example.com/a")
        for c in ("ecommerce_product", "real_estate_listing", "news_article", "job_posting", "vehicle_listing", "hotel_or_travel",
                  "local_business", "event", "discussion", "reviews"):
            self.assertEqual(engine.router_site_type(c, page, "https://example.com/a"), c)
        for c in ("none", None, ""):
            self.assertEqual(engine.router_site_type(c, page, "https://example.com/a"), "other")

    def test_list_pages(self):
        cards = "".join(f'<div class="card"><a href="/p/{i}">Item {i}</a><span class="price">{i}9,99 €</span></div>' for i in range(1, 13))
        url = "https://shop.example/c/shoes"
        shop = '<html><body><script type="application/ld+json">{"@type": "ItemList"}</script>' + cards + '</body></html>'
        self.assertEqual(engine.structured_type(Page(shop, url), url)[0], "ecommerce_listing")
        self.assertEqual(engine.router_site_type("list_page", Page(shop, url), url), "ecommerce_listing")
        priced = "<html><body>" + cards + "</body></html>"   # no markup: the engine's 'listing?priced'
        self.assertEqual(engine.structured_type(Page(priced, url), url)[0], "listing?priced")
        self.assertEqual(engine.router_site_type("list_page", Page(priced, url), url), "ecommerce_listing")
        bare = Page("<html><body><h1>Results</h1><p>no markup</p></body></html>", "https://example.com/search?q=x")
        self.assertEqual(engine.router_site_type("list_page", bare, "https://example.com/search?q=x"), "other")
        jobs = ('<html><body>' + "".join('<script type="application/ld+json">{"@type": "JobPosting", "title": "Job %d"}</script>' % i
                                          for i in range(4)) + '</body></html>')
        self.assertEqual(engine.router_site_type("list_page", Page(jobs, "https://example.com/jobs/"), "https://example.com/jobs/"),
                         "job_search")
        for c in engine.ROUTER_LISTS:   # every listing type has the same fields as "other"
            self.assertEqual([f["name"] for f in engine.FIELDS[c]], [f["name"] for f in engine.FIELDS["other"]])


class Parse(unittest.TestCase):
    URL = "https://jobs.example/nurse-1"

    def test_switch_on_the_router_names_the_page_type(self):
        def no_classify(page, url):
            raise AssertionError("classify() was asked although the router is on")
        stub = StubRouter("job_posting", 0.93)
        with Patched(ROUTER_MODEL="stub", _page_router=stub, ask=stub_ask, classify=no_classify):
            out = engine.parse(PAGE, self.URL)
        self.assertEqual(out["site_type"], "job_posting")
        self.assertEqual(out["site_confidence"], 0.93)
        self.assertEqual(out["trace"]["router"], "job_posting")
        self.assertEqual(len(stub.calls), 1)
        self.assertEqual(stub.calls[0][0], engine.router_state(PAGE, self.URL))

    def test_none_is_other(self):
        with Patched(ROUTER_MODEL="stub", _page_router=StubRouter("none", 0.7), ask=stub_ask):
            out = engine.parse(PAGE, self.URL)
        self.assertEqual((out["site_type"], out["trace"]["router"]), ("other", "none"))

    def test_memory_and_force_type_come_first(self):
        stub = StubRouter("event")
        with Patched(ROUTER_MODEL="stub", _page_router=stub, ask=stub_ask):
            out = engine.parse(PAGE, self.URL, memory={"site_type": "job_posting"})
        self.assertEqual(out["site_type"], "job_posting")
        self.assertNotIn("router", out["trace"])
        self.assertEqual(stub.calls, [])

    def test_switch_off_parse_as_before(self):
        def boom(*a, **k):
            raise AssertionError("the router was used with the switch off")
        with Patched(ROUTER_MODEL="", _page_router=None, load_page_router=boom, router_page_type=boom, ask=stub_ask,
                     classify=lambda page, url: ("news_article", 0.55)):
            out = engine.parse(PAGE, self.URL)
        self.assertEqual((out["site_type"], out["site_confidence"]), ("news_article", 0.55))
        self.assertNotIn("router", out["trace"])


if __name__ == "__main__":
    unittest.main()
