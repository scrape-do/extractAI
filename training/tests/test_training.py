"""Offline tests for training/ (no network, no GPU, no live store):
  python -m unittest discover -s training/tests        (from the repo root)
"""
import collections
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TRAINING = os.path.dirname(HERE)
sys.path.insert(0, TRAINING)
import lib  # noqa: E402
import build_dataset  # noqa: E402
import eval_gate  # noqa: E402


class Domains(unittest.TestCase):
    def test_registrable_domain(self):
        self.assertEqual(lib.domain("https://www.shop.co.uk/p/1"), "shop.co.uk")
        self.assertEqual(lib.domain("a.b.example.com.ar"), "example.com.ar")
        self.assertEqual(lib.domain("foo.myshopify.com"), "foo.myshopify.com")  # private suffix: each shop its own

    def test_norm_url(self):
        self.assertEqual(lib.norm_url("https://WWW.Shop.com/p/1/?utm_source=x&variant=7&a=1#top"),
                         "https://shop.com/p/1?a=1&variant=7")

    def test_export_strips_query(self):
        self.assertEqual(lib.strip_query_for_export("https://s.com/p?variant=3&email=a@b.c&session=9"), "https://s.com/p?variant=3")


class Templates(unittest.TestCase):
    def test_ids(self):
        self.assertEqual(lib.template_id('<script>Shopify.theme = {"name":"Dawn - copy","id":1,"schema_name":"Dawn"}</script>'), "shopify:dawn")
        self.assertEqual(lib.template_id('<link href="/wp-content/themes/astra/style.css">'), "wordpress:astra")
        self.assertEqual(lib.template_id('<script src="https://x.kvcore.com/a.js">'), "re:kvcore")
        self.assertIsNone(lib.template_id("<html><body>plain</body></html>"))


class Split(unittest.TestCase):
    def pages(self):
        rnd = random.Random(1)
        out = []
        for i in range(120):
            d = f"shop{i}.com"
            t = f"shopify:theme{i % 7}" if i % 3 == 0 else None  # every third shop shares one of 7 themes
            for j in range(rnd.randint(1, 6)):
                out.append({"url": f"https://{d}/{['p', 'c', 'x'][j % 3]}/{j}", "domain": d, "template": t, "task": {}})
        return out

    def test_no_domain_or_template_in_two_splits(self):
        st = collections.Counter()
        out, big = build_dataset.assign_splits(self.pages(), 20, 10, 0.5, 200, 2000, random.Random(0), st)
        seen_d, seen_t = {}, {}
        for s, v in out.items():
            for p in v:
                self.assertIn(seen_d.setdefault(p["domain"], s), (s,))
                if p["template"]:
                    self.assertIn(seen_t.setdefault(p["template"], s), (s,))
        self.assertTrue(out["train"] and out["test"])
        self.assertEqual(big, [])

    def test_per_domain_cap_spreads_sections(self):
        pages = [{"url": f"https://a.com/{sec}/{i}", "domain": "a.com", "template": None} for sec in ("x", "y") for i in range(10)]
        got = build_dataset.pick_spread(pages, 4, random.Random(0))
        self.assertEqual(collections.Counter(p["url"].split("/")[3] for p in got), {"x": 2, "y": 2})

    def test_template_too_common_is_split_by_domain_and_reported(self):
        pages = [{"url": f"https://s{i}.com/p", "domain": f"s{i}.com", "template": "shopify:dawn"} for i in range(50)]
        pages += [{"url": f"https://o{i}.com/p", "domain": f"o{i}.com", "template": None} for i in range(10)]
        out, big = build_dataset.assign_splits(pages, 20, 10, 0.2, 200, 2000, random.Random(0), collections.Counter())
        self.assertEqual(big, ["shopify:dawn"])


class Pii(unittest.TestCase):
    def test_masks_contacts_keeps_prices(self):
        html = ('<p>Listed by: <b>Jane Q Doe</b>, call (555) 010-1234 or 555-010-9876, mail jane@realty.example</p>'
                '<a href="tel:+15550101234">Call</a><p>Price $1,250,000</p><p>COP 12.500.000</p><p>3 beds 2.5 baths 1,820 sq ft</p>'
                '<div class="agent-card"><span>John Smith</span></div><p>Phone: +44 20 7946 0958</p>')
        out, c = lib.mask_text(html)
        for s in ("Jane Q Doe", "John Smith", "010-1234", "010-9876", "jane@realty", "+15550101234", "7946"):
            self.assertNotIn(s, out)
        for s in ("$1,250,000", "12.500.000", "2.5 baths", "1,820 sq ft"):
            self.assertIn(s, out)
        self.assertGreaterEqual(c["phone"], 4)
        self.assertGreaterEqual(c["name"], 2)

    def test_names_from_markup(self):
        raw = '<script type="application/ld+json">{"@type":"RealEstateListing","agent":{"@type":"Person","name":"Ann Lee"}}</script><p>Ann Lee</p>'
        out, c = lib.mask_pii(raw)
        self.assertNotIn("Ann Lee", out.split("</script>")[1])


class Gate(unittest.TestCase):
    def test_identical_predictions_are_no_change(self):
        preds = {"u1": {"fields": {"price": 1}}, "u2": {"fields": {"price": 2}}}
        self.assertTrue(eval_gate.same_preds(["price"], ["u1", "u2"], preds, json.loads(json.dumps(preds))))
        d, lo, hi = eval_gate.paired_delta({"u1": (1, 1), "u2": (0, 1)}, {"u1": (1, 1), "u2": (0, 1)}, 200)
        self.assertEqual((d, lo, hi), (0.0, 0.0, 0.0))

    def test_better_candidate_has_positive_interval(self):
        cand = {f"u{i}": (1, 1) for i in range(100)}
        live = {f"u{i}": (1 if i % 2 else 0, 1) for i in range(100)}
        d, lo, hi = eval_gate.paired_delta(cand, live, 300)
        self.assertAlmostEqual(d, 50.0)
        self.assertGreater(lo, 0)


class Switch(unittest.TestCase):
    """package -> promote (refused without a PROMOTE gate) -> promote -> rollback, on a fake model in a temp folder."""

    def run_pkg(self, *args):
        return subprocess.run([sys.executable, os.path.join(TRAINING, "package_model.py"), *args], capture_output=True, text=True)

    def fake_model(self, root, name, payload):
        d = os.path.join(root, "src", name)
        os.makedirs(os.path.join(d, "tokenizer"))
        open(os.path.join(d, "model.safetensors"), "wb").write(payload)
        json.dump({"encoder": "jhu-clsp/mmBERT-base"}, open(os.path.join(d, "rl_agent_config.json"), "w"))
        open(os.path.join(d, "tokenizer", "tokenizer.json"), "w").write("{}")
        os.makedirs(os.path.join(d, "checkpoint_latest"))
        open(os.path.join(d, "checkpoint_latest", "model.safetensors"), "wb").write(payload)
        return d

    def test_switch_cycle(self):
        with tempfile.TemporaryDirectory() as root:
            models = os.path.join(root, "models")
            a, b = self.fake_model(root, "m-a", b"A" * 100), self.fake_model(root, "m-b", b"B" * 100)
            gate = os.path.join(root, "gate.json")
            json.dump({"decision": "PROMOTE", "candidate": "m-b", "live": "m-a", "sets": []}, open(gate, "w"))
            for mid, d in (("m-a", a), ("m-b", b)):
                r = self.run_pkg("package", "--models-root", models, "--page-type", "ecommerce_product", "--model-id", mid, "--model-dir", d)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(models, "ecommerce_product", "m-a", "checkpoint_latest")))
            r = self.run_pkg("promote", "--models-root", models, "--page-type", "ecommerce_product", "--model-id", "m-a", "--force-no-gate", "initial")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = self.run_pkg("promote", "--models-root", models, "--page-type", "ecommerce_product", "--model-id", "m-b")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("REFUSED", r.stdout + r.stderr)
            r = self.run_pkg("promote", "--models-root", models, "--page-type", "ecommerce_product", "--model-id", "m-b", "--gate-report", gate)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            man = json.loads(open(os.path.join(models, "manifest.json"), encoding="utf-8").read())
            e = man["page_types"]["ecommerce_product"]
            self.assertEqual((e["active"], e["previous"]), ("m-b", "m-a"))
            self.assertEqual(e["models"]["m-b"]["sha256"], lib.sha256_file(os.path.join(b, "model.safetensors")))
            r = self.run_pkg("rollback", "--models-root", models, "--page-type", "ecommerce_product")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            e = json.loads(open(os.path.join(models, "manifest.json"), encoding="utf-8").read())["page_types"]["ecommerce_product"]
            self.assertEqual((e["active"], e["previous"], e["rolled_back"]["from"]), ("m-a", None, "m-b"))
            r = self.run_pkg("rollback", "--models-root", models, "--page-type", "ecommerce_product")  # a second one
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("already rolled back from m-b to m-a", r.stdout + r.stderr)
            e = json.loads(open(os.path.join(models, "manifest.json"), encoding="utf-8").read())["page_types"]["ecommerce_product"]
            self.assertEqual(e["active"], "m-a")  # no flip back
            self.assertEqual(self.run_pkg("verify", "--models-root", models).returncode, 0)
            open(os.path.join(models, "ecommerce_product", "m-a", "tokenizer", "tokenizer.json"), "w").write("{changed}")
            self.assertNotEqual(self.run_pkg("verify", "--models-root", models).returncode, 0)  # tampering is caught


class Cli(unittest.TestCase):
    def test_launch_without_rows_says_what_to_do(self):
        with tempfile.TemporaryDirectory() as root:
            r = subprocess.run([sys.executable, os.path.join(TRAINING, "launch_runpod.py"), "--round", root, "--page-type",
                                "ecommerce_product", "--model-id", "x", "--base", "multilingual", "--dry-run"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("build_dataset.py", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_each_package_command_has_its_own_help(self):
        texts = {c: subprocess.run([sys.executable, os.path.join(TRAINING, "package_model.py"), c, "--help"],
                                   capture_output=True, text=True).stdout for c in ("package", "promote", "rollback")}
        self.assertEqual(len(set(texts.values())), 3)
        self.assertIn("--model-dir", texts["package"])
        self.assertIn("--force-no-gate", texts["promote"])


if __name__ == "__main__":
    unittest.main()
