"""Tests of the listing chapter (training/listing/): the hand-over copy, the gates, and the CPU smoke test.

  python -m unittest discover -s training/tests        (from the repo root)

The smoke test (copy alone: imports -> records -> one training step -> inference -> decode -> gate -> score on 2-3
eval1 TRAIN pages, CPU, several minutes) runs only when its data variables are set: LL_SMOKE_RUN, LL_SMOKE_MODELS,
LL_SMOKE_FROZEN, LL_SMOKE_CKPT (see training/listing/smoke.py). Otherwise it is skipped.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LISTING = os.path.join(os.path.dirname(HERE), "listing")
sys.path.insert(0, LISTING)
import listing_gate  # noqa: E402


class Copy(unittest.TestCase):
    def test_copy_has_code_only(self):
        src = os.path.join(LISTING, "src")
        bad = []
        for root, _, files in os.walk(src):
            for f in files:
                if f == "__pycache__" or root.endswith("__pycache__"):
                    continue
                if not f.endswith((".py", ".md")) or f == ".env":
                    bad.append(os.path.join(root, f))
        self.assertEqual(bad, [], "data or secrets in the copy")
        self.assertTrue(os.path.exists(os.path.join(src, "listing", "ll_run.py")))
        self.assertTrue(os.path.exists(os.path.join(src, "ai", "candidates.py")))

    def test_every_copied_file_is_listed_in_sources(self):
        src = os.path.join(LISTING, "src")
        listed = open(os.path.join(LISTING, "SOURCES.md"), encoding="utf-8").read()
        for root, _, files in os.walk(src):
            if "__pycache__" in root:
                continue
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), src).replace(os.sep, "/")
                self.assertIn(f"`{rel}`", listed)


class Gate(unittest.TestCase):
    def row(self, pid, ok, bound=True, tp=10, n=10, spt=1, spp=1, spg=1):
        return {"pid": pid, "exact_typed": ok, "boundary": bound, "tp": tp, "n_pred": n, "n_gold": n,
                "sp_tp": spt, "sp_pred": spp, "sp_gold": spg}

    def test_gates_json_loads(self):
        g = json.load(open(os.path.join(LISTING, "gates.json"), encoding="utf-8"))
        self.assertEqual(g["page_type"], "listing_page")
        for k in ("pages_fully_right", "first_last_right", "ad_precision", "sure_or_likely_fully_right"):
            self.assertIn(k, g["rules"])

    def test_noise_level_gain_does_not_promote(self):
        g = json.load(open(os.path.join(LISTING, "gates.json"), encoding="utf-8"))
        live = {f"p{i}": self.row(f"p{i}", i < 72) for i in range(120)}
        cand = {f"p{i}": self.row(f"p{i}", i < 73) for i in range(120)}     # r1's sealed result: +1 page
        lv = {f"p{i}": "sure" for i in range(120)}
        dec, fails, sets, _, _ = listing_gate.decide(live, cand, lv, g)
        self.assertEqual(dec, "DO NOT PROMOTE")
        self.assertTrue(any("pages fully right" in f for f in fails))

    def test_clear_win_promotes_and_report_fits_package_model(self):
        g = json.load(open(os.path.join(LISTING, "gates.json"), encoding="utf-8"))
        live = {f"p{i}": self.row(f"p{i}", i < 60) for i in range(120)}
        cand = {f"p{i}": self.row(f"p{i}", i < 80) for i in range(120)}
        lv = {f"p{i}": ("sure" if i < 70 else "flagged") for i in range(120)}
        dec, fails, sets, ml, mc = listing_gate.decide(live, cand, lv, g)
        self.assertEqual(dec, "PROMOTE", fails)
        for s in sets:                                      # the keys package_model.entry_for reads
            self.assertTrue({"set", "cand_pct", "live_pct", "delta_pts", "values", "key"} <= set(s))

    def test_cli_writes_report(self):
        d = tempfile.mkdtemp()
        rows = lambda k: {"rows": [self.row(f"p{i}", i < k) for i in range(120)]}  # noqa: E731
        json.dump(rows(60), open(os.path.join(d, "live.json"), "w"))
        json.dump(rows(85), open(os.path.join(d, "cand.json"), "w"))
        os.makedirs(os.path.join(d, "gated"))
        for i in range(120):
            json.dump({"gate_level": "likely" if i < 80 else "flagged"}, open(os.path.join(d, "gated", f"p{i}.json"), "w"))
        p = subprocess.run([sys.executable, os.path.join(LISTING, "listing_gate.py"), "--live-scores", os.path.join(d, "live.json"),
                            "--cand-scores", os.path.join(d, "cand.json"), "--gated", os.path.join(d, "gated"),
                            "--live-id", "r1", "--cand-id", "r2", "--out", os.path.join(d, "gate_r2.json")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        rep = json.load(open(os.path.join(d, "gate_r2.json"), encoding="utf-8"))
        self.assertEqual((rep["decision"], rep["candidate"], rep["live"]), ("PROMOTE", "r2", "r1"))


SMOKE_VARS = ("LL_SMOKE_RUN", "LL_SMOKE_MODELS", "LL_SMOKE_FROZEN", "LL_SMOKE_CKPT")


@unittest.skipUnless(all(os.environ.get(v) for v in SMOKE_VARS), "listing smoke test: set " + ", ".join(SMOKE_VARS))
class Smoke(unittest.TestCase):
    def test_copy_alone_retrains_on_cpu(self):
        cwd = tempfile.mkdtemp()             # not the repo: nothing can be imported from the repo's listing/
        p = subprocess.run([sys.executable, "-I", os.path.join(LISTING, "smoke.py")], cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=3600)
        if p.returncode == 3:
            self.skipTest(p.stdout.strip()[-200:])
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-3000:])
        line = [l for l in p.stdout.splitlines() if l.startswith("SMOKE-OK ")]
        self.assertTrue(line)
        s = json.loads(line[-1][len("SMOKE-OK "):])
        self.assertGreater(s["train"]["head_change"], 0)
        self.assertTrue(all(pg["level"] in ("sure", "likely", "flagged") for pg in s["pages_out"]))


if __name__ == "__main__":
    unittest.main()
