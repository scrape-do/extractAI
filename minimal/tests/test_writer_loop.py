"""The writer job loop (core/writer.run_job) with the model call scripted: write -> checks -> screenshot review -> accept,
the stop when a review brings nothing new, a spec that cannot run, and the endpoint source added to confirmed fields.
No network, no browser (visual.render and backend.check are stubbed), files go to a temp dir."""
import concurrent.futures
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import writer, settings  # noqa: E402
import test_checks as T  # noqa: E402

S = {**settings.DEFAULTS, "WRITER_MAX_ATTEMPTS": 3}


def png():
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (200, 200), "white")
    d = ImageDraw.Draw(im)
    for y in range(0, 200, 12):
        d.rectangle([5, y, 195, y + 5], fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


try:
    import PIL  # noqa: F401  (pillow: requirements-builder.txt)
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
PNG = png() if HAVE_PIL else b""


def fake_render(html, url, outlines=None):
    f = concurrent.futures.Future()
    f.set_result({"tiles": [PNG], "boxes": {}, "height": 1000, "error": None})
    return f


def as_list(spec):
    out = []
    for n, r in spec["fields"].items():
        srcs = [{"type": x["type"], "path": x.get("path"), "ld_type": x.get("ld_type"), "name": x.get("name"),
                 "xpath": x.get("xpath") or [], "css": x.get("css") or [], "attr": x.get("attr"), "regex": x.get("regex"),
                 "bool_mode": x.get("bool_mode")} for x in r["sources"]]
        out.append({"name": n, "kind": r["kind"], "sources": srcs})
    return out


class Msg:
    model = "scripted-writer"
    content = [{"type": "text", "text": "{}"}]


def resp(fields=None, verdicts=None, requests=None, excluded=None):
    return ({"fields": fields or [], "verdicts": verdicts or [], "not_product_pages": excluded or [],
             "screenshot_requests": requests or [], "notes": "scripted"},
            {"tokens_in": 10, "tokens_out": 10, "cache_write": 0, "cache_read": 0, "cost_usd": 0.01, "secs": 0}, Msg())


def all_ok(letters="ABCDE"):
    names = ["title", "price", "original_price", "currency", "in_stock", "rating", "review_count", "brand", "sku",
             "description", "image", "breadcrumbs"]
    return [{"page": p, "field": f, "verdict": "ok", "shown_value": None, "note": None} for p in letters for f in names]


@unittest.skipUnless(HAVE_PIL, "pillow not installed (requirements-builder.txt)")
class LoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ap-loop-")
        self.pages = [T.page(i) for i in range(6)]
        self.p = [mock.patch.object(writer.visual, "render", fake_render),
                  mock.patch.object(writer.backend, "check", lambda *a, **k: {"platform": "custom", "recipe": None, "values": {},
                                                                            "checked": [], "credits": 0, "requests": 0, "note": ""})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_job(self, script, s=S):
        calls = iter(script)
        with mock.patch.object(writer, "call", lambda *a, **k: next(calls)):
            return writer.run_job("x.com|ecommerce_product|/*", "ecommerce_product", self.pages[:4], s,
                                samples_fn=lambda: self.pages, shots_dir=self.tmp, tag="t")

    def test_write_review_accept(self):
        res = self.run_job([resp(as_list(T.FULL)), resp(verdicts=all_ok())])
        self.assertTrue(res["ok"], res["report"]["why"])
        self.assertEqual(len(res["calls"]), 2)
        self.assertEqual(res["report"]["n"], 6)                 # validated on every page held, not only the 4 written from
        self.assertEqual(res["report"]["visual"]["wrong"], 0)
        self.assertGreaterEqual(len(res["visual"]["pages"]), 3)
        self.assertTrue(all(p.get("outlined") for p in res["visual"]["pages"]))
        rel = res["visual"]["pages"][0]["outlined"][0]  # relative to <data>/shots
        self.assertTrue(os.path.exists(os.path.normpath(os.path.join(writer.visual.SHOTS, rel))))
        self.assertEqual(res["spec"]["fields"]["price"]["fallback"], "laya")

    def test_accepted_job_returns_the_parser_outputs(self):
        # run_job's report is a summary without outputs; the per-page outputs come separately (failure capture, which
        # graded Laya with them, is not part of this copy)
        res = self.run_job([resp(as_list(T.FULL)), resp(verdicts=all_ok())])
        self.assertTrue(res["ok"], res["report"]["why"])
        self.assertNotIn("outputs", res["report"])
        self.assertEqual({o["url"] for o in res["outputs"]}, {p["url"] for p in self.pages})

    def test_wrong_verdict_then_fix(self):
        bad = as_list(T.FULL)
        for r in bad:
            if r["name"] == "title":
                r["sources"] = [{**r["sources"][0], "css": ["p.sku"]}]  # the SKU line as the title
        v1 = [v for v in all_ok() if v["field"] != "title"] + [
            {"page": p, "field": "title", "verdict": "wrong", "shown_value": "Item", "note": None} for p in "ABCDE"]
        res = self.run_job([resp(bad), resp(fields=as_list(T.FULL), verdicts=v1), resp(verdicts=all_ok())])
        self.assertTrue(res["ok"], res["report"]["why"])
        self.assertEqual(len(res["calls"]), 3)
        self.assertEqual(res["attempt_log"][0]["report"]["visual"]["wrong"] > 0, True)
        self.assertEqual(res["spec"]["fields"]["title"]["sources"][0]["css"], ["h1"])

    def test_stops_when_a_review_brings_nothing_new(self):
        v = [x for x in all_ok() if x["field"] != "price"] + [
            {"page": p, "field": "price", "verdict": "wrong", "shown_value": "1", "note": None} for p in "ABCDE"]
        res = self.run_job([resp(as_list(T.FULL)), resp(verdicts=v), resp(verdicts=v)])
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["calls"]), 2)  # no fix, no screenshot request: no third call

    def test_spec_that_cannot_run_gets_one_more_call(self):
        broken = as_list(T.FULL)
        broken[0]["sources"] = [{**broken[0]["sources"][0], "css": [], "xpath": []}]
        res = self.run_job([resp(broken), resp(fields=as_list(T.FULL)), resp(verdicts=all_ok())])
        self.assertTrue(res["ok"], res["report"]["why"])
        self.assertEqual(len(res["calls"]), 3)

    def test_endpoint_source_added_to_confirmed_fields(self):
        vals = {p["url"]: {"price": 49.0, "sku": "WRONG", "in_stock": True} for p in self.pages[:3]}
        with mock.patch.object(writer.backend, "check", lambda *a, **k: {"platform": "shopify", "recipe": {"name": "r", "template": "t"},
                                                                       "values": vals, "checked": [], "credits": 3, "requests": 3}):
            res = self.run_job([resp(as_list(T.FULL)), resp(verdicts=all_ok())])
        ep = res["spec"]["endpoint"]
        self.assertIn("price", ep["fields"])
        self.assertNotIn("sku", ep["fields"])
        self.assertEqual(res["spec"]["fields"]["price"]["sources"][-1], {"type": "endpoint"})
        self.assertFalse(any(x.get("type") == "endpoint" for x in res["spec"]["fields"]["sku"]["sources"]))


ANSWER = '{"fields": [], "verdicts": [], "not_product_pages": [], "screenshot_requests": [], "notes": "ok"}'


def chat_answer(content, finish="stop", **extra):
    """An OpenAI-compatible POST /chat/completions answer."""
    return {"model": "qwen3.5-27b", "choices": [{"index": 0, "finish_reason": finish,
                                                 "message": {"role": "assistant", "content": content, **extra}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}}


class TransportTest(unittest.TestCase):
    """The default transport with a fake HTTP call (no network): call()'s request -> the body of an OpenAI-compatible
    POST /chat/completions, and the server's answer -> (data, usage, message)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ap-transport-")
        self.env = {"WRITER_BASE_URL": "http://writer.test/v1/", "WRITER_API_KEY": "test-key-0123456789",
                    "WRITER_PRICE_IN": "1.5", "WRITER_PRICE_OUT": "6"}
        self.sent = []
        self.answer = chat_answer("```json\n" + ANSWER + "\n```")
        self.p = [mock.patch.object(writer, "LEDGER", os.path.join(self.tmp, "ledger.jsonl")),
                  mock.patch.object(writer, "secret", lambda name: self.env.get(name)),  # never a real .env
                  mock.patch.object(writer, "_post", self.fake_post)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_post(self, url, body, headers):
        self.sent.append((url, json.loads(json.dumps(body)), dict(headers)))
        return self.answer

    def messages(self):
        return [{"role": "user", "content": [{"type": "text", "text": "the samples"},
                                             {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                          "data": "iVBORw0KGgo="}}]},
                {"role": "assistant", "content": [SimpleNamespace(type="text", text='{"fields": []}')]},
                {"role": "user", "content": [{"type": "text", "text": "the review"}]}]

    def test_request_and_answer(self):
        data, usage, msg = writer.call("ecommerce_product", self.messages(), S, key="x.com|ecommerce_product|/*",
                                       phase="review")
        url, body, headers = self.sent[0]
        self.assertEqual(url, "http://writer.test/v1/chat/completions")
        self.assertEqual(headers, {"Authorization": "Bearer test-key-0123456789"})
        self.assertEqual((body["model"], body["max_tokens"]), (S["WRITER_MODEL"], S["WRITER_MAX_TOKENS"]))
        self.assertEqual(body["messages"][0], {"role": "system", "content": writer.system_prompt(S)})
        self.assertEqual(body["messages"][1]["content"], [
            {"type": "text", "text": "the samples"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}])
        self.assertEqual(body["messages"][2], {"role": "assistant", "content": '{"fields": []}'})
        self.assertEqual(body["messages"][3], {"role": "user", "content": [{"type": "text", "text": "the review"}]})
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertEqual(body["response_format"]["json_schema"]["schema"], writer.schema("ecommerce_product"))
        self.assertEqual(set(body), {"model", "messages", "max_tokens", "response_format"})  # nothing provider-specific
        self.assertNotIn("cache_control", json.dumps(body))
        self.assertEqual(data["notes"], "ok")  # the code fence around the JSON is dropped
        self.assertEqual((msg.model, msg.stop_reason), ("qwen3.5-27b", "end_turn"))
        self.assertEqual((usage["tokens_in"], usage["tokens_out"], usage["cache_read"]), (1000, 200, 0))
        self.assertAlmostEqual(usage["cost_usd"], (1000 * 1.5 + 200 * 6) / 1e6)
        with open(writer.LEDGER, encoding="utf-8") as f:
            rec = json.loads(f.readline())
        self.assertEqual((rec["phase"], rec["model"], rec["stop"], rec["tokens_in"]), ("review", "qwen3.5-27b", "end_turn", 1000))

    def test_no_key_no_header_default_server_no_cost(self):
        self.env = {}
        self.answer = chat_answer("<think>the {fields} first</think>\n" + ANSWER)  # a reasoning block is dropped
        data, usage, msg = writer.call("ecommerce_product", self.messages()[:1], S)
        url, body, headers = self.sent[0]
        self.assertEqual(url, writer.DEFAULT_BASE_URL + "/chat/completions")
        self.assertEqual(headers, {})
        self.assertEqual((usage["cost_usd"], data["notes"]), (0, "ok"))

    def test_truncated_and_refused_answers_raise(self):
        self.answer = chat_answer(ANSWER[:40], finish="length")
        with self.assertRaisesRegex(RuntimeError, "max_tokens"):
            writer.call("ecommerce_product", self.messages()[:1], S)
        self.answer = chat_answer(None, refusal="cannot help with that")
        with self.assertRaisesRegex(RuntimeError, "refusal"):
            writer.call("ecommerce_product", self.messages()[:1], S)

    def test_provider_hook_gets_the_request_without_the_http_call(self):
        seen = {}

        def provider(kw, page_type=None, phase=None):
            seen.update(kw=kw, page_type=page_type, phase=phase)
            return writer.chat_answer(chat_answer(ANSWER), kw["model"])
        with mock.patch.object(writer, "PROVIDER", provider):
            data, usage, msg = writer.call("ecommerce_product", self.messages(), S, phase="write")
        self.assertEqual(self.sent, [])  # the hook replaces the HTTP call
        self.assertEqual(set(seen["kw"]), {"model", "max_tokens", "system", "messages", "output_config"})
        self.assertEqual(seen["kw"]["system"], [{"type": "text", "text": writer.system_prompt(S)}])
        self.assertEqual(seen["kw"]["output_config"], {"effort": S["WRITER_EFFORT"], "format": {
            "type": "json_schema", "schema": writer.schema("ecommerce_product")}})
        self.assertEqual((seen["page_type"], seen["phase"], data["notes"]), ("ecommerce_product", "write", "ok"))


if __name__ == "__main__":
    unittest.main()
