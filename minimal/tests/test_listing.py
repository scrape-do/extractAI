"""Listing pages without a trained file, a GPU or the network.

The model folder is made of invented numbers (_listing_fixture.py) and the Laya forward is replaced by a stand-in that
answers the made-up smoke page correctly, so everything around the model runs: the rules engine, the path of one page
through the copied research code (record, blocks, pool, cards, decode, confidence, fields), the served contract, the
masking of phones and e-mails, the package tool, the models contract for a listing model (load, digests, fallback to the
rules, reload) and the two routes.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
import _listing_fixture as FX  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from core import config, laya, listing, models  # noqa: E402

L = listing.lserve()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEVELS = ("sure", "likely", "flagged")
STAND_IN = (object(), object(), "cpu", False)  # what ListingModel.laya holds: (model, tokenizer, device, fp16)


def contacts_page():
    """A made-up results page whose every card carries an agent's phone number and e-mail address."""
    cards = "".join(
        f'<li class="listing-card"><a href="/homes/{i}"><img src="https://homes.example.com/img/{i}.jpg" alt="Flat {i}">'
        f'<h3>Flat {i} with balcony</h3></a><p class="price">€{200 + i},000</p>'
        f'<p class="desc">Bright flat on floor {i} with two bedrooms, a fitted kitchen, a cellar and a parking space in the yard.</p>'
        f'<p class="agent">Agent Example {i}, call +90 532 111 22 {30 + i} or write agent{i}@example.com</p></li>'
        for i in range(1, 11))
    return ("<html><head><title>Flats for sale</title></head><body><h1>Flats for sale</h1>"
            f"<ul class='results'>{cards}</ul></body></html>")


def main_list(contract):
    return next((x for x in contract["lists"] if x["role"] == "main"), {"items": []})


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="listing-test-")
        cls.folder = FX.make_folder(os.path.join(cls.tmp, "listing-t1"))
        cls.html, cls.case = FX.smoke_page()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        FX.quiet()
        self.m = L.ListingModel(self.folder).load(want_laya=False)
        FX.SEEN.clear()
        FX.MAIN_MARK = "Trailrunner 2"

    def with_stand_in(self):
        self.m.laya = STAND_IN
        p = mock.patch.object(L.M, "predict", FX.fake_predict)
        p.start()
        self.addCleanup(p.stop)

    def test_rules_engine_reads_the_smoke_page(self):
        self.assertEqual(self.m.engines(), ["rules"])
        self.assertIn("rules", self.m.laya_error)
        r = self.m.parse(self.html, self.case["url"], "product")
        self.assertEqual((r["engine"], r["confidence"], r["gate"]), ("rules", "unrated", None))
        items = main_list(L.contract(r))["items"]
        self.assertEqual(len(items), 14)
        self.assertEqual([i["position"] for i in items], list(range(1, 15)))
        self.assertEqual([i["position"] for i in items if i["type"] == "sponsored"], [2, 9])
        self.assertEqual(items[0]["fields"]["title"], "Trailrunner 2 Running Shoe")
        self.assertEqual(items[-1]["fields"]["title"], "Alder Night Runner")
        self.assertFalse(any("Free shipping" in (i["fields"].get("title") or "") for i in items))  # the promo tile
        self.assertEqual(items[1]["evidence"]["text"], "Sponsored")  # why the rules call it an ad
        self.assertEqual(L.smoke_check(self.m)["ok"], True)

    def test_contract_shape(self):
        r = self.m.parse(self.html, self.case["url"], "product")
        c = L.contract(r)
        self.assertEqual(sorted(c), ["entity", "lists", "pagination"])
        self.assertEqual(c["entity"], "product")
        lst = main_list(c)
        self.assertEqual(sorted(lst), ["confidence", "container", "items", "role"])
        self.assertTrue(lst["container"]["xpath"].startswith("/html"))
        self.assertNotIn("lid", lst["container"])
        self.assertNotIn("lid", lst["items"][0])
        for k in ("position", "type", "confidence", "type_confidence", "fields"):
            self.assertIn(k, lst["items"][0])
        with_lids = main_list(L.contract(r, include_lids=True))
        self.assertIsInstance(with_lids["container"]["lid"], int)
        self.assertEqual(len({i["lid"] for i in with_lids["items"]}), 14)
        json.dumps(c)  # the contract is plain JSON

    def test_bad_requests_are_refused(self):
        for kw in ({"entity": "car"}, {"engine": "laya"}, {"engine": "rules+laya"}):
            with self.assertRaises(L.ListingError):
                self.m.parse(self.html, self.case["url"], **{"entity": "product", **kw})
        with self.assertRaises(L.ListingError):
            self.m.parse(self.html.encode(), self.case["url"], "product")

    def test_a_page_without_a_list(self):
        for engine in ("rules", "rules+laya"):
            if engine == "rules+laya":
                self.with_stand_in()
            r = self.m.parse("<html><body><h1>About us</h1><p>One paragraph.</p></body></html>", "https://example.com/about",
                             engine=engine)
            self.assertEqual(main_list(L.contract(r))["items"], [])
        self.assertEqual(r["confidence"], "flagged")  # nothing to read: never "sure"

    def test_line_ends_do_not_change_the_answer(self):
        a = L.contract(self.m.parse(self.html, self.case["url"], "product"), include_lids=True)
        b = L.contract(self.m.parse(self.html.replace("\n", "\r\n"), self.case["url"], "product"), include_lids=True)
        self.assertEqual(a, b)

    def test_rules_plus_laya_path_with_a_stand_in_model(self):
        self.with_stand_in()
        self.assertEqual(self.m.engines(), ["rules", "rules+laya"])
        r = self.m.parse(self.html, self.case["url"], "product")
        self.assertEqual(r["engine"], "rules+laya")
        self.assertIn(r["confidence"], LEVELS)
        self.assertEqual(r["gate"]["checks_total"], 7)
        self.assertEqual(r["gate"]["checks_passed"] + len(r["gate"]["failed"]), 7)
        self.assertEqual(r["gate"]["level"], r["confidence"])
        items = main_list(L.contract(r))["items"]
        self.assertEqual(len(items), 14)
        self.assertEqual([i["position"] for i in items if i["type"] == "sponsored"], [2, 9])  # the types are the model's
        self.assertFalse(any("Free shipping" in (i["fields"].get("title") or "") for i in items))
        self.assertTrue(all(0.9 < i["confidence"] <= 1 and 0.9 < i["type_confidence"] <= 1 for i in items))
        both = len(FX.SEEN)
        self.assertTrue({"g", "c"} <= {row["meta"]["kind"] for row in FX.SEEN})
        FX.SEEN.clear()
        r = self.m.parse(self.html, self.case["url"], "product", confidence=False)  # one reading, no confidence
        self.assertEqual((r["confidence"], r["gate"]), ("unrated", None))
        self.assertEqual(len(FX.SEEN) * 2, both)
        self.assertEqual(len(main_list(L.contract(r))["items"]), 14)
        self.assertEqual(L.smoke_check(self.m)["ok"], True)  # both engines against smoke.json
        self.assertEqual(L.C.MEM, {})  # the request's page is not kept

    def test_phones_and_emails_never_reach_the_model(self):
        self.with_stand_in()
        FX.MAIN_MARK = "Flat 1 with balcony"
        r = self.m.parse(contacts_page(), "https://homes.example.com/flats", "listing")
        self.assertEqual(len(main_list(L.contract(r))["items"]), 10)
        seen = " ".join(" ".join(row["opts"]) + " " + row["state"] for row in FX.SEEN)
        self.assertIn("Flat 1 with balcony", seen)  # the cards were read
        self.assertNotIn("@example.com", seen)
        self.assertNotIn("532 111", seen)
        mask = L.ll_feat.mask_pii
        self.assertEqual(mask("call +90 532 111 22 33 now"), "call [phone] now")
        self.assertEqual(mask("write to agent@example.com"), "write to [email]")
        for keep in ("1.250.000 TL", "2026-11-12", "ref 123456789012"):  # a price, a date, an id stay
            self.assertEqual(mask(keep), keep)

    def test_contact_blocks_do_not_take_other_text_out(self):
        # every card of this page has a contact block. The copied code names a card's contact elements by id(element);
        # ll_feat.build holds the page's elements while it runs (as the research path did), so those ids stay theirs
        # and the price and the title outside the block stay in the card's facts
        pid = "test-contacts"
        L.C.MEM[pid] = (contacts_page(), {"url": "https://homes.example.com/flats", "entity": "listing"})
        self.addCleanup(L.C.MEM.pop, pid, None)
        L.ll_feat._SC = self.m.scorecard
        for _ in range(3):  # repeated reads give the same facts
            rec = L.ll_feat.build(pid, "mem", gold=None, want_pools=("sc1",))
            cards = rec["pools"]["sc1"]["cards"]
            self.assertEqual(len(cards), 10)
            self.assertTrue(all(c["f"][5] == 1.0 for c in cards))        # every card reads as carrying a price
            self.assertTrue(all("with balcony" in c["line"] for c in cards))
            self.assertFalse(any("@example.com" in c["line"] or "532 111" in c["line"] for c in cards))  # the contact block is left out

    def test_smoke_check_says_what_differs(self):
        other = FX.make_folder(os.path.join(self.tmp, "listing-wrong"))
        with open(os.path.join(other, "smoke.json"), encoding="utf-8") as f:
            case = json.load(f)
        case["expect"]["main_entries"] = 99
        with open(os.path.join(other, "smoke.json"), "w", encoding="utf-8") as f:
            json.dump(case, f)
        r = L.smoke_check(L.ListingModel(other).load(want_laya=False))
        self.assertIs(r["ok"], False)
        self.assertIn("main_entries", r["why"])

    def test_missing_rules_file_is_an_error(self):
        broken = FX.make_folder(os.path.join(self.tmp, "listing-broken"))
        os.remove(os.path.join(broken, "gate.json"))
        with self.assertRaises(FileNotFoundError):
            L.ListingModel(broken).load(want_laya=False)


class PackageToolTest(unittest.TestCase):
    """tools/package_listing.py on a made-up checkpoint: the folder it builds loads and passes its smoke page."""

    def test_package_then_load(self):
        FX.quiet()
        import torch
        from safetensors.torch import save_file
        tmp = tempfile.mkdtemp(prefix="listing-pack-")
        self.addCleanup(shutil.rmtree, tmp, True)
        ck = os.path.join(tmp, "ckpt")
        os.makedirs(os.path.join(ck, "tokenizer"))
        os.makedirs(os.path.join(ck, "checkpoint_3"))
        save_file({"w": torch.zeros(2)}, os.path.join(ck, "model.safetensors"))
        save_file({"w": torch.zeros(2)}, os.path.join(ck, "checkpoint_3", "model.safetensors"))
        for rel, obj in (("rl_agent_config.json", {"encoder": "test-encoder", "max_len": 1536}),
                         ("tokenizer/tokenizer_config.json", {"tokenizer_class": "PreTrainedTokenizerFast"}),
                         ("r9.sel.json", {"name": "r9", "P": FX.P, "chosen": "edit", "dev": {"pages": 10, "exact_typed": 0.5}}),
                         ("r9.gate.json", {"name": "r9", "checks": FX.CHECKS, "cut": 6, "cut_sure": 7, "conf": {"7": 0.9},
                                           "points": {"sure": {"answered": 3, "wrong": ["shop.example.com"]}}}),
                         ("r9.json", {"args": {"adrule_front": 1}, "train_pages": 5}),
                         ("ranker2.json", FX.scorecard()), ("fam_scorecard.json", FX.scorecard()), ("sealed.json", {"pages": 3})):
            with open(os.path.join(ck if rel.startswith(("rl_", "tokenizer")) else tmp, rel), "w", encoding="utf-8") as f:
                json.dump(obj, f)
        net = torch.nn.Sequential(torch.nn.Linear(FX.FNET_IN, 96), torch.nn.GELU(), torch.nn.Dropout(0.1), torch.nn.Linear(96, 96),
                                  torch.nn.GELU(), torch.nn.Linear(96, 3))
        torch.save({"folds": [], "all": {"state": net.state_dict(), "mu": torch.zeros(FX.FNET_IN), "sd": torch.ones(FX.FNET_IN)}},
                   os.path.join(tmp, "r9.fnet.pt"))
        cmd = [sys.executable, os.path.join(ROOT, "tools", "package_listing.py"), "--ckpt", ck,
               "--fnet", os.path.join(tmp, "r9.fnet.pt"), "--sel", os.path.join(tmp, "r9.sel.json"),
               "--gate", os.path.join(tmp, "r9.gate.json"), "--ranker", os.path.join(tmp, "ranker2.json"),
               "--name", "listing-r9", "--out", os.path.join(tmp, "out"), "--sealed", os.path.join(tmp, "sealed.json")]
        env = {**os.environ, "CUDA_VISIBLE_DEVICES": "-1", "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        dst = os.path.join(tmp, "out", "listing-r9")
        self.assertEqual(r.stdout.strip().splitlines()[-1], dst)  # the last line is the model folder
        have = set()
        for root, _dirs, names in os.walk(dst):
            have |= {os.path.relpath(os.path.join(root, n), dst).replace(os.sep, "/") for n in names}
        self.assertEqual(have, {"model.safetensors", "rl_agent_config.json", "tokenizer/tokenizer_config.json", "fnet.safetensors",
                                "ranker.json", "scorecard.json", "decode.json", "gate.json", "smoke.html", "smoke.json",
                                "model_card.json"})  # no training checkpoint, no pickle
        with open(os.path.join(dst, "model_card.json"), encoding="utf-8") as f:
            card = json.load(f)
        self.assertEqual((card["kind"], card["model_id"], card["sealed_test"]), ("listing", "listing-r9", {"pages": 3}))
        self.assertEqual(card["dev"]["rules+laya"]["pages_fully_right"], 5)
        self.assertIn("caveat", card["dev"])
        self.assertEqual(card["files"], {rel: FX.sha256_file(os.path.join(dst, rel)) for rel in have - {"model_card.json"}})
        with open(os.path.join(dst, "decode.json"), encoding="utf-8") as f:
            dec = json.load(f)
        self.assertEqual((dec["P"], dec["adrule_front"]), (FX.P, True))
        with open(os.path.join(dst, "gate.json"), encoding="utf-8") as f:
            self.assertNotIn("wrong", json.load(f)["points"]["sure"])  # no site lists of the dev pages
        again = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertNotEqual(again.returncode, 0)  # a model id is not reused without --force
        self.assertIn("STOP", again.stderr)
        m = L.ListingModel(dst).load(want_laya=False)
        self.assertTrue(m.adrule_front)
        self.assertEqual(L.smoke_check(m)["ok"], True)


class ContractTest(unittest.TestCase):
    """A listing model in the models contract: load, digests, fallback to the rules, reload."""

    def setUp(self):
        FX.quiet()
        self.tmp = tempfile.mkdtemp(prefix="listing-models-")
        self.manifest = os.path.join(self.tmp, "manifest.json")
        self.patches = [mock.patch.object(config, "MANIFEST", self.manifest), mock.patch.object(config, "MODELS_DIR", self.tmp),
                        mock.patch.object(config, "PAGE_TYPES", []), mock.patch.object(config, "SMOKE", True),
                        mock.patch.object(config, "LISTING_ENGINE", "rules+laya")]
        for p in self.patches:
            p.start()
        laya.READY.clear()
        self.reg = models.Registry()
        self.entries = {}
        self.add("listing-t1")

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        laya.READY.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, mid, change=None):
        folder = FX.make_folder(os.path.join(self.tmp, "listing_page", mid))
        if change:
            change(folder)
        self.entries[mid] = FX.entry(folder)
        return folder

    def write(self, active, **extra):
        man = {"schema": 1, "page_types": {"listing_page": {"active": active, "shadow": None, "shadow_sample": 0.0,
                                                           "models": dict(self.entries), **extra}}}
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump(man, f)

    def test_setting_rules_never_loads_laya(self):
        self.write("listing-t1")
        with mock.patch.object(config, "LISTING_ENGINE", "rules"):
            self.reg.load_all()
            self.assertEqual(self.reg.state["listing_page"], {"state": "ready"})
            info = self.reg.view()["page_types"]["listing_page"]["active"]
        self.assertEqual((info["kind"], info["engines"], info["default_engine"]), ("listing", ["rules"], "rules"))
        self.assertFalse(info["laya_listing"]["loaded"])
        self.assertTrue(info["smoke"]["ok"])
        self.assertEqual(sorted(info["smoke"]["engines"]), ["rules"])

    def test_laya_cannot_load_so_the_rules_serve_and_say_so(self):
        self.write("listing-t1")  # the folder has no checkpoint
        self.reg.load_all()
        st = self.reg.state["listing_page"]
        self.assertEqual(st["state"], "ready")
        self.assertIn("model.safetensors is missing", st["degraded"])
        info = self.reg.view()["page_types"]["listing_page"]["active"]
        self.assertEqual(info["engines"], ["rules"])
        self.assertIn("model.safetensors is missing", info["laya_listing"]["why_not"])
        html, case = FX.smoke_page()
        with mock.patch.object(models, "REGISTRY", self.reg):
            res = listing.parse(html, case["url"], "listing_page", entity="product")
            self.assertEqual((res["engine"], res["confidence"]), ("rules", "unrated"))
            self.assertIn("Laya-listing is not loaded", res["note"])
            with self.assertRaises(listing.EngineUnavailable):
                listing.parse(html, case["url"], "listing_page", engine="rules+laya")
            with self.assertRaises(laya.NotInstalled):  # a listing model answers no field questions
                laya.parse(html, case["url"], "listing_page")

    def test_a_changed_rules_file_refuses_the_model(self):
        folder = os.path.join(self.tmp, "listing_page", "listing-t1")
        with open(os.path.join(folder, "ranker.json"), "a", encoding="utf-8") as f:
            f.write("\n")
        self.write("listing-t1")
        self.reg.load_all()
        st = self.reg.state["listing_page"]
        self.assertEqual(st["state"], "error")
        self.assertIn("ranker.json does not match its sha256", st["error"])
        self.assertNotIn("listing_page", self.reg.active)

    def test_a_changed_checkpoint_file_only_keeps_laya_out(self):
        folder = os.path.join(self.tmp, "listing_page", "listing-t1")
        with open(os.path.join(folder, "model.safetensors"), "wb") as f:
            f.write(b"not the weights the manifest names")
        self.write("listing-t1")  # the entry's sha256 is another one
        self.reg.load_all()
        self.assertEqual(self.reg.state["listing_page"]["state"], "ready")
        self.assertIn("model.safetensors does not match", self.reg.state["listing_page"]["degraded"])

    def test_reload_swaps_keeps_and_unloads(self):
        self.write("listing-t1")
        self.reg.load_all()
        first = self.reg.active["listing_page"]
        self.assertEqual(self.reg.reload()["page_types"]["listing_page"]["action"], "unchanged")

        def other_gate(folder):  # the same weights digest, another gate file: still another model
            with open(os.path.join(folder, "gate.json"), "a", encoding="utf-8") as f:
                f.write("\n")
        self.add("listing-t2")
        self.write("listing-t2")
        rep = self.reg.reload()
        self.assertEqual((rep["ok"], rep["page_types"]["listing_page"]["action"]), (True, "swapped"))
        self.assertEqual(self.reg.active["listing_page"].model_id, "listing-t2")
        self.assertIsNot(self.reg.active["listing_page"], first)

        other_gate(os.path.join(self.tmp, "listing_page", "listing-t2"))
        self.entries["listing-t2"] = FX.entry(os.path.join(self.tmp, "listing_page", "listing-t2"))
        self.write("listing-t2")
        self.assertEqual(self.reg.reload()["page_types"]["listing_page"]["action"], "swapped")  # same id, other files

        self.add("listing-t3")
        os.remove(os.path.join(self.tmp, "listing_page", "listing-t3", "decode.json"))
        self.write("listing-t3")
        rep = self.reg.reload()
        self.assertEqual((rep["ok"], rep["page_types"]["listing_page"]["action"]), (False, "kept"))
        self.assertEqual(self.reg.active["listing_page"].model_id, "listing-t2")  # the old one keeps serving
        self.assertIn("decode.json is missing", rep["page_types"]["listing_page"]["error"])

        self.write(None)
        self.assertEqual(self.reg.reload()["page_types"]["listing_page"]["action"], "unloaded")
        self.assertNotIn("listing_page", self.reg.active)

    def test_reload_never_takes_rules_plus_laya_away(self):
        self.write("listing-t1")
        self.reg.load_all()
        self.reg.active["listing_page"].obj.laya = STAND_IN  # the serving model has Laya-listing loaded
        self.add("listing-t2")
        self.write("listing-t2")  # the new one cannot load it (no checkpoint)
        rep = self.reg.reload()
        self.assertEqual((rep["ok"], rep["page_types"]["listing_page"]["action"]), (False, "kept"))
        self.assertIn("keeps rules+laya", rep["page_types"]["listing_page"]["error"])
        self.assertEqual(self.reg.active["listing_page"].model_id, "listing-t1")

    def test_a_failed_smoke_of_laya_alone_drops_laya_only(self):
        self.write("listing-t1")
        self.reg.load_all()
        m = self.reg.active["listing_page"]
        m.obj.laya = STAND_IN
        FX.MAIN_MARK = "Trailrunner 2"
        wrong = lambda *a, **k: [[[0.01, 0.01, 0.98] if len(s) == 3 else [1 / len(s)] * len(s) for s in row["sets"]]  # noqa: E731
                                 for row in a[2]]   # a "model" that calls every card "not an entry"
        with mock.patch.object(L.M, "predict", wrong):
            r = listing.smoke(m)
        self.assertTrue(r["ok"])
        self.assertIn("smoke parse failed", r["laya_dropped"])
        self.assertEqual(m.obj.engines(), ["rules"])

    def test_manifest_rules_for_listing_models(self):
        self.write("listing-t1", shadow="listing-t1", shadow_sample=0.5)
        with self.assertRaises(models.ManifestError) as cm:
            models.read_manifest(self.manifest)
        self.assertIn("cannot be a shadow", str(cm.exception))
        self.entries["listing-t1"]["kind"] = "tables"
        self.write("listing-t1")
        with self.assertRaises(models.ManifestError) as cm:
            models.read_manifest(self.manifest)
        self.assertIn("kind must be fields or listing", str(cm.exception))

    def test_manifest_paths_cannot_leave_the_model_folder(self):
        self.entries["listing-t1"]["files"]["../../outside.json"] = "d" * 64
        self.write("listing-t1")
        self.reg.load_all()
        self.assertIn("bad file path", self.reg.state["listing_page"]["error"])


class RouteTest(unittest.TestCase):
    """POST /v1/parse and /v1/scrape with page_type listing_page (no lifespan: the registry is put in place by hand)."""

    def setUp(self):
        FX.quiet()
        self.tmp = tempfile.mkdtemp(prefix="listing-route-")
        folder = FX.make_folder(os.path.join(self.tmp, "listing_page", "listing-t1"))
        manifest = os.path.join(self.tmp, "manifest.json")
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "page_types": {"listing_page": {"active": "listing-t1", "models": {"listing-t1": FX.entry(folder)}}}}, f)
        self.reg = models.Registry()
        self.patches = [mock.patch.object(config, "MANIFEST", manifest), mock.patch.object(config, "MODELS_DIR", self.tmp),
                        mock.patch.object(config, "PAGE_TYPES", []), mock.patch.object(config, "LISTING_ENGINE", "rules+laya"),
                        mock.patch.object(config, "API_TOKEN", ""), mock.patch.object(config, "ADMIN_TOKEN", "t0ken"),
                        mock.patch.object(models, "REGISTRY", self.reg)]
        for p in self.patches:
            p.start()
        laya.READY.clear()
        self.reg.load_all()
        self.c = TestClient(server.app)
        self.html, self.case = FX.smoke_page()
        self.body = {"page_type": "listing_page", "url": self.case["url"], "html": self.html, "entity": "product"}
        FX.MAIN_MARK = "Trailrunner 2"
        with listing._stats_lock:
            listing._stats.clear()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        laya.READY.clear()
        laya.STATUS.update(state="not loaded", error=None, load_s=None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stand_in(self):
        self.reg.active["listing_page"].obj.laya = STAND_IN
        self.reg.state["listing_page"] = self.reg._ready("listing_page")
        p = mock.patch.object(L.M, "predict", FX.fake_predict)
        p.start()
        self.addCleanup(p.stop)

    def test_parse_with_the_rules_when_laya_is_not_loaded(self):
        r = self.c.post("/v1/parse", json=self.body)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual(sorted(out), ["confidence", "data", "engine", "metadata", "page_type"])
        self.assertEqual((out["page_type"], out["engine"], out["confidence"]), ("listing_page", "rules", "unrated"))
        self.assertIn("Laya-listing is not loaded", out["metadata"]["engine_note"])  # said in the response
        self.assertEqual(out["metadata"]["model"], "listing-t1")
        lst = main_list(out["data"])
        self.assertEqual(len(lst["items"]), 14)
        self.assertEqual(sum(1 for i in lst["items"] if i["type"] == "sponsored"), 2)
        self.assertNotIn("lid", lst["items"][0])
        health = self.c.get("/healthz")
        self.assertEqual(health.status_code, 200)
        self.assertIn("rules only", health.json()["degraded"]["listing_page"])
        view = self.c.get("/v1/models", headers={"Authorization": "Bearer t0ken"}).json()["page_types"]["listing_page"]
        self.assertIn("rules only", view["degraded"])  # and in /v1/models
        self.assertEqual(view["active"]["engines"], ["rules"])
        self.assertEqual(view["requests"], 1)

    def test_parse_options(self):
        self.assertEqual(self.c.post("/v1/parse", json={**self.body, "engine": "rules+laya"}).status_code, 503)
        self.assertEqual(self.c.post("/v1/parse", json={**self.body, "engine": "fast"}).status_code, 400)
        self.assertEqual(self.c.post("/v1/parse", json={**self.body, "entity": "car"}).status_code, 400)
        self.assertEqual(self.c.post("/v1/parse", json={**self.body, "html": 5}).status_code, 400)
        r = self.c.post("/v1/parse", json={**self.body, "engine": "rules", "include_lids": True}).json()
        self.assertIsNone(r["metadata"]["engine_note"])  # the rules were asked for
        self.assertIsInstance(main_list(r["data"])["items"][0]["lid"], int)
        generic = self.c.post("/v1/parse", json={k: v for k, v in self.body.items() if k != "entity"}).json()
        self.assertEqual(generic["data"]["entity"], "generic")

    def test_parse_with_rules_plus_laya(self):
        self.stand_in()
        out = self.c.post("/v1/parse", json=self.body).json()
        self.assertEqual(out["engine"], "rules+laya")
        self.assertIn(out["confidence"], LEVELS)
        self.assertIsNone(out["metadata"]["engine_note"])
        self.assertEqual(out["metadata"]["confidence"]["checks_total"], 7)
        self.assertEqual(out["metadata"]["confidence"]["level"], out["confidence"])
        self.assertEqual(len(main_list(out["data"])["items"]), 14)
        rules = self.c.post("/v1/parse", json={**self.body, "engine": "rules"}).json()  # a request may still ask for the rules
        self.assertEqual((rules["engine"], rules["confidence"]), ("rules", "unrated"))
        fast = self.c.post("/v1/parse", json={**self.body, "confidence": False}).json()
        self.assertEqual((fast["engine"], fast["confidence"]), ("rules+laya", "unrated"))
        self.assertNotIn("degraded", self.c.get("/healthz").json())
        m = self.c.get("/v1/metrics", headers={"Authorization": "Bearer t0ken"}).json()
        self.assertEqual(sum(m["listing"]["pages_by_confidence"].values()), 3)
        if out["confidence"] == "flagged":
            self.assertEqual(m["listing"]["flagged_hosts"][0]["host"], "shop.example.com")
        routes = {(x["endpoint"], x["page_type"], x["route"]) for x in m["requests"]}
        self.assertTrue({("parse", "listing_page", "rules"), ("parse", "listing_page", "rules+laya")} <= routes)

    def test_scrape_answers_with_the_listing_engine(self):
        r = self.c.post("/v1/scrape", json=self.body)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["engine"], out["metadata"]["route"]), ("rules", "listing"))
        self.assertEqual(len(main_list(out["data"])["items"]), 14)
        self.assertEqual(self.c.post("/v1/scrape", json={**self.body, "engine": "rules+laya"}).status_code, 503)


@unittest.skipUnless(os.path.isdir(os.path.join(config.MODELS_DIR, "listing_page")), "no models/listing_page folder next to the code")
class ShippedModelTest(unittest.TestCase):
    """With the hand-over bundle: the shipped listing model's rules engine on its own smoke page (CPU, no Laya load)."""

    def test_rules_engine_of_the_shipped_model(self):
        man = models.read_manifest()
        e = man["page_types"]["listing_page"]
        if not e.get("active"):
            self.skipTest("the manifest has no active listing model")
        folder = os.path.join(config.MODELS_DIR, "listing_page", e["active"])
        self.assertIsNone(listing.verify(folder, e["models"][e["active"]], want_laya=False))  # the rules files match the manifest
        r = L.smoke_check(L.ListingModel(folder).load(want_laya=False))
        self.assertEqual(r["ok"], True, r)


if __name__ == "__main__":
    unittest.main()
