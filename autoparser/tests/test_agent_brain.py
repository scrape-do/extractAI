"""Parser builds answered by a coding agent (core/agent_brain.py): the unchanged builder loop writes each turn to
disk, a fake agent answers from disk, and the job is accepted. Also: a malformed answer is set aside and waited on."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import agent_brain, writer, settings  # noqa: E402
import test_checks as T  # noqa: E402
from test_writer_loop import all_ok, as_list, fake_render  # noqa: E402

S = {**settings.DEFAULTS, "WRITER_MAX_ATTEMPTS": 3, "PARSER_BRAIN": "agent", "AGENT_TURN_TIMEOUT_S": 60}


class AgentBrain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ap-agent-")
        self.root, agent_brain.ROOT = agent_brain.ROOT, os.path.join(self.tmp, "turns")
        self.pages = [T.page(i) for i in range(6)]
        self.p = [mock.patch.object(writer.visual, "render", fake_render),
                  mock.patch.object(writer.backend, "check", lambda *a, **k: {"platform": "custom", "recipe": None, "values": {},
                                                                            "checked": [], "credits": 0, "requests": 0, "note": ""})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        agent_brain.ROOT = self.root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_agent(self, answers, stop):
        """Answers each pending turn in order; the first answer of the list may be a malformed one."""
        answers = list(answers)
        while answers and not stop.is_set():
            for r in agent_brain.pending():
                ans = answers.pop(0)
                with open(os.path.join(r["dir"], "response.json"), "w", encoding="utf-8") as f:
                    json.dump(ans, f)
                break
            time.sleep(0.2)

    def answer(self, fields=None, verdicts=None):
        return {"fields": fields or [], "verdicts": verdicts or [], "not_product_pages": [], "screenshot_requests": [], "notes": "agent"}

    def test_job_is_built_by_the_agent(self):
        stop = threading.Event()
        bad = {"fields": [{"name": "nope", "kind": "text", "sources": []}]}  # malformed: set aside, the turn waits on
        ag = threading.Thread(target=self.fake_agent, args=([bad, self.answer(as_list(T.FULL)), self.answer(verdicts=all_ok())], stop), daemon=True)
        ag.start()
        try:
            res = writer.run_job("x.com|ecommerce_product|/*", "ecommerce_product", self.pages[:4], S,
                               samples_fn=lambda: self.pages, shots_dir=self.tmp, tag="t1")
        finally:
            stop.set()
        self.assertTrue(res["ok"], res["report"]["why"])
        self.assertEqual(res["model"], "coding-agent")
        self.assertEqual(res["cost_usd"], 0.0)
        job = agent_brain.job_dir("x.com|ecommerce_product|/*", "t1")
        self.assertTrue(os.path.exists(os.path.join(job, "samples", "index.json")))
        w = os.path.join(job, "write1")
        for n in ("system.txt", "schema.json", "conversation.md", "request.json", "response.json", "problems.txt"):
            self.assertTrue(os.path.exists(os.path.join(w, n)), n)
        self.assertTrue(any(n.startswith("response.rejected-") for n in os.listdir(w)))
        review = [n for n in os.listdir(job) if n.startswith("review")]
        self.assertTrue(review)
        self.assertTrue(any(n.startswith("img-") for n in os.listdir(os.path.join(job, review[0]))))  # screenshots as files
        self.assertEqual(agent_brain.pending(), [])


if __name__ == "__main__":
    unittest.main()
