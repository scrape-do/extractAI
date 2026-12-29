import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from extractai import mcp, runtime

from .support import PRODUCT, HomeCase

META = {"_meta": {mcp.VERSION_KEY: mcp.MODERN}}


def ask(method, number=1, **params):
    return {"jsonrpc": "2.0", "id": number, "method": method, "params": params}


class Answers(HomeCase):
    def setUp(self):
        super().setUp()
        self.reader = mcp.Reader()
        self.addCleanup(self.reader.close)

    def answer(self, message):
        return mcp.answer(self.reader, message)

    def test_older_clients_shake_hands(self):
        got = self.answer(ask("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "x", "version": "1"}))["result"]
        self.assertEqual((got["protocolVersion"], got["serverInfo"]["name"]), ("2025-06-18", "extractai"))
        self.assertNotIn("resultType", got)
        self.assertEqual(self.answer(ask("initialize", protocolVersion="1999-01-01"))["result"]["protocolVersion"], mcp.LEGACY[0])
        self.assertIsNone(self.answer({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_current_clients_do_not(self):
        got = self.answer(ask("server/discover", **META))["result"]
        self.assertEqual((got["supportedVersions"], got["resultType"]), ([mcp.MODERN], "complete"))
        tools = self.answer(ask("tools/list", **META))["result"]
        self.assertEqual([t["name"] for t in tools["tools"]], ["read_page", "page_types"])
        self.assertIn("ttlMs", tools)
        wrong = self.answer(ask("tools/list", _meta={mcp.VERSION_KEY: "2031-01-01"}))
        self.assertEqual((wrong["error"]["code"], wrong["error"]["data"]["supported"]), (-32022, [mcp.MODERN]))

    def test_reading_a_page(self):
        self.pretend("product")
        with mock.patch.object(runtime, "engine_missing", lambda: []), mock.patch("extractai.cli._service", lambda cfg: None):
            got = self.answer(ask("tools/call", name="read_page", arguments={"url": "https://shop.example.com/", "html": PRODUCT}))["result"]
        self.assertFalse(got["isError"])
        self.assertEqual(json.loads(got["content"][0]["text"])["data"]["price"], 89.95)

    def test_a_page_that_fails_is_an_answer_for_the_agent(self):
        with mock.patch("extractai.cli._service", lambda cfg: None):
            for arguments, words in (({"url": "https://example.com/"}, "extractai setup"), ({}, "url is missing")):
                got = self.answer(ask("tools/call", name="read_page", arguments=arguments))["result"]
                self.assertTrue(got["isError"])
                self.assertIn(words, got["content"][0]["text"])

    def test_unknown_things(self):
        self.assertEqual(self.answer(ask("tools/call", name="rm"))["error"]["code"], -32602)
        self.assertEqual(self.answer(ask("resources/list"))["error"]["code"], -32601)

    def test_only_messages_on_standard_output(self):
        lines = [ask("initialize", 1, protocolVersion="2025-11-25"), {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 ask("tools/list", 2), ask("tools/call", 3, name="page_types")]
        text = "".join(json.dumps(x) + "\n" for x in lines) + "this is not json\n"
        root = str(Path(__file__).resolve().parent.parent)
        done = subprocess.run([sys.executable, "-m", "extractai", "mcp"], input=text.encode(), capture_output=True, timeout=30, cwd=root,
                              env={**os.environ, "PYTHONPATH": root})
        got = [json.loads(ln) for ln in done.stdout.decode("utf-8").splitlines()]
        self.assertEqual(sorted((m.get("id") or 0) for m in got), [0, 1, 2, 3])
        self.assertEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
