"""factory_api with a scripted fake client: no network, no API call, no factory pages needed.

  .venv\\Scripts\\python.exe -I -m unittest discover -s listing\\tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import types
import unittest

TMP = tempfile.mkdtemp(prefix="factory_api_test_")
os.environ["LISTING_OUT"] = os.path.join(TMP, "out")        # the ledger of these tests never touches the real one
os.environ["LISTING_RUN"] = os.path.join(TMP, "run")
os.environ["FACTORY_ROOT"] = os.path.join(TMP, "factory")
os.environ.pop("FACTORY_API_APPROVED", None)
os.makedirs(os.environ["LISTING_OUT"], exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import common as C  # noqa: E402
import factory_api as A  # noqa: E402

assert C.LEDGER.startswith(TMP), "the tests must write a temporary ledger"
PRICE = (4.00, 20.00, 0.20)  # $ per 1M tokens (input, output, cached input): a priced writer for the cap tests


# ---------------------------------------------------------------- fakes

def usage(i=1000, o=500, cr=0, cw=0):
    return types.SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=cr, cache_creation_input_tokens=cw)


def msg(content, stop="tool_use", u=None, model="qwen3.5-27b"):
    return types.SimpleNamespace(content=content, stop_reason=stop, usage=u or usage(), model=model)


def tool_use(name, inp, i):
    return {"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": inp}


def text(t):
    return {"type": "text", "text": t}


class FakeStream:
    def __init__(self, m):
        self.m = m

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.m


class FakeMessages:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def stream(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        if not self.script:
            raise AssertionError("fake client: no scripted reply left")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return FakeStream(item)


class FakeClient:
    def __init__(self, script):
        self.beta = types.SimpleNamespace(messages=FakeMessages(script))

    @property
    def calls(self):
        return self.beta.messages.calls


class FakeTools:
    """Records tool calls; `submit` / `giveup` end the writer's site like the factory does."""
    registry = {}

    def __init__(self, brand, role="writer", worker="w", queue=None):
        self.brand, self.role, self.worker = brand, role, worker
        self.queue = queue if queue is not None else []
        self.calls = []
        self.state = {"writer": "writing", "judge": "judging"}[role]
        if brand:
            FakeTools.registry[brand] = self

    def run(self, name, inp):
        self.calls.append((name, inp))
        if name == "submit":
            self.state = "done"
            return "DONE: written out", False
        if name == "giveup":
            self.state = "failed"
            return "site closed as failed", False
        if name == "apply":
            return [text("list main: 20 items; code checks: pass"),
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAAA"}}], False
        return f"{name} ok", False

    def site_state(self):
        return self.state

    def claim(self, role):
        if role != "writer" or not self.queue:
            return None
        b = self.queue.pop(0)
        return b, f"SITE {b}  domain {b}.com  vertical shop  entity product  lang en", []


def args(**kw):
    d = dict(model="qwen3.5-27b", max_rounds=40, price=PRICE, usd_cap=100.0,
             sites=1, max_sites=0, run="t", approved=False)
    d.update(kw)
    return types.SimpleNamespace(**d)


def ledger_rows(run_id):
    if not os.path.exists(C.LEDGER):
        return []
    return [r for r in (json.loads(l) for l in open(C.LEDGER, encoding="utf-8")) if r.get("run") == run_id]


def new_conv(name, brand="shop1", role="writer"):
    p = os.path.join(TMP, "convos", name + ".json")
    if os.path.exists(p):
        os.remove(p)
    return A.Conversation(p, role, brand, "qwen3.5-27b", [text(f"SITE {brand}")])


# ---------------------------------------------------------------- tests

class TestLoop(unittest.TestCase):
    def test_tool_rounds_and_parallel_results(self):
        cl = FakeClient([
            msg([text("look"), tool_use("propose", {"pid": "p1"}, 1)]),
            msg([tool_use("write_spec", {"spec": {"entity": "product", "lists": []}}, 2),
                 tool_use("apply", {"pids": ["p1", "p2"]}, 3)]),
            msg([tool_use("submit", {"tiles": ["p1", "p2"]}, 4)]),
            msg([text("worker api: done shop1")], stop="end_turn"),
        ])
        conv, tools = new_conv("rounds"), FakeTools("shop1")
        st = A.converse(cl, conv, tools, A.Budget("t-rounds", 100, PRICE), args(), "t-rounds", log=lambda *a: None)
        self.assertEqual([c[0] for c in tools.calls], ["propose", "write_spec", "apply", "submit"])
        self.assertEqual(st, "site done")            # the loop ends when the factory says the site is written out
        self.assertEqual(len(cl.calls), 3)
        # the two parallel results of round 2 travel in ONE user message, images included
        res2 = conv.messages[4]["content"]
        self.assertEqual([r["tool_use_id"] for r in res2], ["toolu_2", "toolu_3"])
        self.assertTrue(any(b.get("type") == "image" for b in res2[1]["content"]))
        # request shape: the model, max_tokens, one system block, the tools with their JSON schemas, the messages
        kw = cl.calls[0]
        self.assertEqual(sorted(kw), ["max_tokens", "messages", "model", "system", "tools"])
        self.assertEqual([b["type"] for b in kw["system"]], ["text"])
        self.assertTrue(all(t["input_schema"]["type"] == "object" for t in kw["tools"]))

    def test_bad_tool_input_is_not_run(self):
        cl = FakeClient([
            msg([tool_use("apply", {"pid": "p1"}, 1)]),                       # wrong field, missing pids
            msg([tool_use("apply", {"pids": ["a", "b", "c", "d"]}, 2)]),        # too many pages
            msg([tool_use("outline", {"pid": "p1", "lid": "12"}, 3)]),          # lid must be an integer
            msg([text("gave up")], stop="end_turn"),
        ])
        conv, tools = new_conv("bad"), FakeTools("shop2")
        A.converse(cl, conv, tools, A.Budget("t-bad", 100, PRICE), args(), "t-bad", log=lambda *a: None)
        self.assertEqual(tools.calls, [])
        for i in (2, 4, 6):
            r = conv.messages[i]["content"][0]
            self.assertTrue(r["is_error"])
            self.assertIn("INVALID_INPUT", r["content"])

    def test_cap_stops_before_a_call_that_could_pass_it(self):
        # worst case of one call: max_tokens 32000 x $20/M = $0.64 + input; actual cost of the first call $0.60
        cl = FakeClient([msg([tool_use("propose", {"pid": "p1"}, 1)], u=usage(i=1000, o=30000)),
                         msg([text("never sent")], stop="end_turn")])
        conv, tools = new_conv("cap"), FakeTools("shop3")
        b = A.Budget("t-cap", 1.00, PRICE)
        with self.assertRaises(A.BudgetExceeded):
            A.converse(cl, conv, tools, b, args(), "t-cap", log=lambda *a: None)
        self.assertEqual(len(cl.calls), 1)
        self.assertEqual(len(ledger_rows("t-cap")), 1)
        self.assertLessEqual(b.spent, 1.00)
        saved = C.jload(conv.path)
        self.assertEqual((saved["rounds"], saved["status"]), (1, "open"))     # resumable
        # a resumed run with the same id counts what the ledger already holds
        self.assertAlmostEqual(A.Budget("t-cap", 1.00, PRICE).spent, b.spent, places=4)
        # a cap below one call's worst case: no call at all
        cl2 = FakeClient([msg([text("x")], stop="end_turn")])
        with self.assertRaises(A.BudgetExceeded):
            A.converse(cl2, new_conv("cap2"), FakeTools("shop3b"), A.Budget("t-cap2", 0.10, PRICE),
                       args(), "t-cap2", log=lambda *a: None)
        self.assertEqual(cl2.calls, [])

    def test_ledger_line_per_call(self):
        cl = FakeClient([msg([tool_use("propose", {"pid": "p1"}, 1)], u=usage(i=1000, o=500, cr=2000, cw=100)),
                         msg([text("done")], stop="end_turn", u=usage(i=10, o=10))])
        A.converse(cl, new_conv("ledger", "shop4"), FakeTools("shop4"), A.Budget("t-led", 100, PRICE), args(),
                   "t-led", log=lambda *a: None)
        rows = ledger_rows("t-led")
        self.assertEqual(len(rows), 2)
        r = rows[0]
        self.assertEqual((r["kind"], r["model"], r["site"], r["role"], r["input_tokens"], r["output_tokens"],
                          r["cache_read_input_tokens"], r["cache_creation_input_tokens"]),
                         ("writer", "qwen3.5-27b", "shop4", "writer", 1000, 500, 2000, 100))
        self.assertAlmostEqual(r["cost"], (1000 * 4 + 100 * 4 + 2000 * 0.2 + 500 * 20) / 1e6, places=6)
        self.assertNotIn("key", json.dumps(r).lower().replace("cache_", ""))

    def test_resume_after_crash(self):
        cl = FakeClient([msg([tool_use("propose", {"pid": "p1"}, 1)]), RuntimeError("process killed")])
        conv, tools = new_conv("crash"), FakeTools("shop5")
        with self.assertRaises(RuntimeError):
            A.converse(cl, conv, tools, A.Budget("t-crash", 100, PRICE), args(), "t-crash",
                       log=lambda *a: None)
        # a new process: the conversation comes back from disk with the complete round
        conv2 = A.Conversation(conv.path, "writer", "shop5", "qwen3.5-27b")
        self.assertEqual(conv2.rounds, 1)
        self.assertEqual([m["role"] for m in conv2.messages], ["user", "assistant", "user"])
        cl2 = FakeClient([msg([tool_use("submit", {"tiles": ["p1", "p2"]}, 2)]), msg([text("done")], stop="end_turn")])
        st = A.converse(cl2, conv2, tools, A.Budget("t-crash", 100, PRICE), args(), "t-crash",
                        log=lambda *a: None)
        self.assertEqual(cl2.calls[0]["messages"], conv2.messages[:3])        # the resumed request carries the history
        self.assertEqual([c[0] for c in tools.calls], ["propose", "submit"])  # propose ran once only
        self.assertEqual(st, "site done")

    def test_max_tokens_and_refusal_never_run_tools(self):
        cl = FakeClient([msg([tool_use("submit", {"tiles": ["p1"]}, 1)], stop="max_tokens"),
                         msg([tool_use("giveup", {"why": "x"}, 2)], stop="refusal")])
        conv, tools = new_conv("trunc"), FakeTools("shop6")
        st = A.converse(cl, conv, tools, A.Budget("t-tr", 100, PRICE), args(), "t-tr", log=lambda *a: None)
        self.assertEqual(tools.calls, [])
        self.assertEqual(cl.calls[1]["max_tokens"], 64000)                  # re-issued with room
        self.assertEqual(st, "stopped: refusal")

    def test_round_cap_gives_up_the_site(self):
        cl = FakeClient([msg([tool_use("propose", {"pid": "p1"}, i)]) for i in range(3)])
        conv, tools = new_conv("rcap"), FakeTools("shop7")
        st = A.converse(cl, conv, tools, A.Budget("t-rc", 100, PRICE), args(max_rounds=3), "t-rc",
                        log=lambda *a: None)
        self.assertEqual(st, "stopped: 3 tool rounds")
        self.assertEqual(tools.calls[-1][0], "giveup")
        self.assertEqual(len(cl.calls), 3)


class TestRun(unittest.TestCase):
    def test_run_takes_sites_stops_at_cap_and_resumes(self):
        root = os.path.join(TMP, "factory_run")
        os.environ["FACTORY_ROOT"] = root
        queue = ["s1", "s2", "s3"]
        made = {}

        def tf(brand, role, worker):
            if brand and brand in made:
                return made[brand]
            t = FakeTools(brand, role, worker, queue)
            if brand:
                made[brand] = t
            return t
        # s1: 2 cheap calls; s2: one call of $0.30, then its next call could pass the $0.90 cap (worst case $0.65)
        # -> the run stops cleanly with s2 open; s3 is never taken
        script = [msg([tool_use("propose", {"pid": "p"}, 1)], u=usage(o=100)),
                  msg([tool_use("submit", {"tiles": ["a", "b"]}, 2)], u=usage(o=100)),
                  msg([tool_use("propose", {"pid": "p"}, 3)], u=usage(o=15000))]
        cl = FakeClient(script)
        done, sp = A.run(args(run="t-run", usd_cap=0.9), client=cl, log=lambda *a: None, tools_factory=tf)
        self.assertEqual([d[0] for d in done], ["s1"])
        self.assertEqual(len(cl.calls), 3)
        self.assertLessEqual(sp["usd"], 0.9)
        self.assertEqual(queue, ["s3"])
        cdir = A.convo_dir(root, "t-run")
        s2 = C.jload(os.path.join(cdir, "s2.writer.json"))
        self.assertEqual((s2["status"], s2["rounds"]), ("open", 1))
        self.assertNotIn("_taken", s2)
        # resume with a higher cap: s2 first (from its saved round), then s3 from the queue
        cl2 = FakeClient([msg([tool_use("submit", {"tiles": ["a", "b"]}, 4)], u=usage(o=100)),
                          msg([tool_use("submit", {"tiles": ["a", "b"]}, 5)], u=usage(o=100))])
        done2, sp2 = A.run(args(run="t-run", usd_cap=5.0), client=cl2, log=lambda *a: None, tools_factory=tf)
        self.assertEqual([d[0] for d in done2], ["s2", "s3"])
        self.assertEqual(len(cl2.calls[0]["messages"]), 3)                  # s2 resumed with its history
        self.assertEqual(len(ledger_rows("t-run")), 5)
        self.assertEqual(made["s2"].calls[0][0], "propose")
        self.assertEqual([c[0] for c in made["s2"].calls], ["propose", "submit"])


class TestPieces(unittest.TestCase):
    def test_no_client_without_approval(self):
        with self.assertRaises(SystemExit):
            A.make_client(args(approved=False))

    def test_validate(self):
        self.assertIsNone(A.validate("xpath", {"pid": "p", "xpath": "//li"}))
        self.assertIn("missing", A.validate("xpath", {"pid": "p"}))
        self.assertIn("unknown field", A.validate("find", {"pid": "p", "text": "x", "brand": "other"}))
        self.assertIn("needs", A.validate("submit", {"tiles": ["p1"]}))
        self.assertIsNone(A.validate("write_verdict", {"pages": {"p1": {"right": "A", "problems": ""}}}))
        self.assertIn("right", A.validate("write_verdict", {"pages": {"p1": {"right": "C", "problems": ""}}}))
        self.assertIn("unknown tool", A.validate("bash", {}))

    def test_system_prompt_is_stable_and_complete(self):
        a, b = A.system_prompt("writer"), A.system_prompt("writer")
        self.assertEqual(a, b)                                              # same bytes every site: the cache hits
        t = a[0]["text"]
        for need in ("Label factory: writer brief", "Eval gold: how it is written", "8. **Check.**", "write_spec"):
            self.assertIn(need, t)
        j = A.system_prompt("judge")[0]["text"]
        self.assertIn("judge brief", j)
        self.assertIn("writer brief", j)
        names = [x["name"] for x in A.tool_schemas("judge")]
        self.assertIn("write_verdict", names)
        self.assertNotIn("write_verdict", [x["name"] for x in A.tool_schemas("writer")])

    def test_chat_client_maps_requests_and_answers(self):
        self.assertNotIn("Authorization", A.ChatClient().headers())          # no key: no Authorization header
        self.assertEqual(A.ChatClient(key="k").headers()["Authorization"], "Bearer k")
        sent = []

        def post(body):
            sent.append(body)
            return {"model": "qwen3.5-27b", "choices": [{"finish_reason": "tool_calls", "message": {
                "content": "next", "tool_calls": [{"id": "c9", "type": "function", "function": {
                    "name": "submit", "arguments": json.dumps({"tiles": ["p1", "p2"]})}}]}}],
                "usage": {"prompt_tokens": 1200, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 200}}}
        cl = A.ChatClient("http://127.0.0.1:9/v1")
        cl.post = post                                                          # no network
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAAA"}}
        messages = [{"role": "user", "content": [text("SITE shop1")]},
                    {"role": "assistant", "content": [text("look"), tool_use("apply", {"pids": ["p1"]}, 1)]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": [
                        text("list main: 20 items"), text("image: t.jpg [tile 1]"), img]}]}]
        with cl.beta.messages.stream(model="qwen3.5-27b", max_tokens=32000, system=A.system_prompt("writer"),
                                     tools=A.tool_schemas("writer"), messages=messages) as s:
            m = s.get_final_message()
        body = sent[0]
        self.assertEqual(sorted(body), ["max_tokens", "messages", "model", "tools"])   # nothing server-specific
        self.assertEqual([x["role"] for x in body["messages"]], ["system", "user", "assistant", "tool", "user"])
        self.assertIn("writer brief", body["messages"][0]["content"])
        call = body["messages"][2]["tool_calls"][0]
        self.assertEqual((call["id"], call["function"]["name"], json.loads(call["function"]["arguments"])),
                         ("toolu_1", "apply", {"pids": ["p1"]}))
        self.assertEqual(body["messages"][3]["tool_call_id"], "toolu_1")
        self.assertTrue(body["messages"][3]["content"].startswith("list main: 20 items"))
        follow = body["messages"][4]["content"]                                 # the image, after its caption
        self.assertEqual([p["type"] for p in follow], ["text", "image_url"])
        self.assertEqual(follow[1]["image_url"]["url"], "data:image/jpeg;base64,AAAA")
        self.assertEqual([t["function"]["name"] for t in body["tools"]], A.ROLE_TOOLS["writer"])
        self.assertEqual(body["tools"][0]["function"]["parameters"]["type"], "object")
        # the answer: tool_calls -> tool_use blocks, finish_reason -> stop_reason, usage -> the loop's token fields
        self.assertEqual(m.stop_reason, "tool_use")
        self.assertEqual(m.content, [text("next"), {"type": "tool_use", "id": "c9", "name": "submit",
                                                    "input": {"tiles": ["p1", "p2"]}}])
        self.assertEqual((m.usage.input_tokens, m.usage.cache_read_input_tokens, m.usage.output_tokens), (1000, 200, 30))
        for finish, stop in (("length", "max_tokens"), ("stop", "end_turn"), ("content_filter", "refusal")):
            self.assertEqual(A.chat_message({"choices": [{"finish_reason": finish, "message": {"content": "x"}}]},
                                            "m").stop_reason, stop)
        with self.assertRaises(ValueError):                                     # the loop re-issues such a call
            A.chat_message({"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
                {"id": "c1", "function": {"name": "apply", "arguments": '{"pids": ['}}]}}]}, "m")

    def test_tile_lines_become_images(self):
        from PIL import Image
        paths = []
        for n in ("zeit.de_x_spec_sheet.jpg", "zeit.de_x_spec_1.jpg", "zeit.de_x_ab_2.jpg"):
            p = os.path.join(TMP, n)
            Image.new("RGB", (1280, 1600), "white").save(p)
            paths.append(p)
        out = (f"--- tiles of zeit.de_x\n  {paths[0]}  [overview: the first 3 of 3 tiles]\n  {paths[1]}  [tile 1/3: M1..M9 (9 outlined)]\n"
               f"  tile {paths[2]}  [tile 2/3: =1..=9]\n  {os.path.join(TMP, 'missing.jpg')}  [tile 3/3]\n")
        blocks = A.FactoryTools("zeit", "writer", "m", "w", root=TMP)._images(out)
        imgs = [b for b in blocks if b["type"] == "image"]
        self.assertEqual(len(imgs), 3)                                      # the missing file is skipped
        self.assertIn("overview", blocks[0]["text"])

    def test_images_are_downscaled(self):
        from PIL import Image
        p = os.path.join(TMP, "tile_1.jpg")
        Image.new("RGB", (1280, 1600), "white").save(p)
        data = A.shrink_image(p, 640)
        import base64
        import io
        im = Image.open(io.BytesIO(base64.standard_b64decode(data)))
        self.assertEqual(im.size, (640, 800))


CALIB = os.environ.get("FACTORY_CALIB_DIR", "")   # a calibration copy (<LISTING_OUT>/factory_calib/calib_a); unset: skipped


@unittest.skipUnless(CALIB and os.path.exists(os.path.join(CALIB, "sites", "zeit.json")), "needs the calibration copy of zeit")
class TestRealTools(unittest.TestCase):
    """The real tool wrappers on a COPY of one calibration site (no API): subprocess commands, tiles as images."""
    def test_commands_and_tiles(self):
        root = os.path.join(TMP, "factory_real")
        s = json.load(open(os.path.join(CALIB, "sites", "zeit.json"), encoding="utf-8"))
        pids = [p["pid"] for p in s["pages"] if p.get("ok")][:2]
        os.makedirs(os.path.join(root, "sites"))
        os.makedirs(os.path.join(root, "pages"))
        os.makedirs(os.path.join(root, "wip", "zeit"))
        s["state"] = "writing"
        json.dump(s, open(os.path.join(root, "sites", "zeit.json"), "w", encoding="utf-8"))
        for pid in pids:
            for ext in (".html.gz", ".json"):
                shutil.copy(os.path.join(CALIB, "pages", pid + ext), os.path.join(root, "pages", pid + ext))
        spec = json.load(open(os.path.join(CALIB, "specs", "zeit.json"), encoding="utf-8"))
        t = A.FactoryTools("zeit", "writer", "qwen3.5-27b", "test", root=root)
        out, err = t.run("xpath", {"pid": pids[0], "xpath": "//article"})
        self.assertFalse(err)
        self.assertIn("matches", out)
        out, err = t.run("write_spec", {"spec": {k: v for k, v in spec.items() if k != "factory"}})
        self.assertIn("format ok", out)
        import factory as F
        if os.environ.get("LISTING_FLOOR_SYSTEM") and shutil.disk_usage(os.environ["LISTING_FLOOR_SYSTEM"]).free < F.MIN_C + 0.1e9:
            self.skipTest(f"apply part: factory.shoot waits while C: has under {F.MIN_C / 1e9:.1f} GB free")
        blocks, err = t.run("apply", {"pids": [pids[0]]})
        self.assertFalse(err, blocks[0]["text"][-500:])
        self.assertIn("list main", blocks[0]["text"])
        imgs = [b for b in blocks if b["type"] == "image"]
        self.assertGreaterEqual(len(imgs), 1)
        self.assertLessEqual(len(imgs), 6)
        self.assertEqual(t.site_state(), "writing")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
