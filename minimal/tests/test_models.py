"""The models contract without real weights: manifest checks, start-up load, reload (swap, keep on failure, unload) and
NotInstalled. Model.load and the smoke parse are stubbed; nothing here loads torch."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import config, laya, models  # noqa: E402

SHA_A, SHA_B = "a" * 64, "b" * 64


def manifest(active="m1", models_=None, shadow=None, rate=0.0, extra=None):
    m = {"schema": 1, "page_types": {
        "ecommerce_product": {"active": active, "shadow": shadow, "shadow_sample": rate,
                              "models": models_ if models_ is not None else {"m1": {"sha256": SHA_A}, "m2": {"sha256": SHA_B}}},
        "listing_page": {"active": None, "shadow": None, "shadow_sample": 0.0, "models": {}, "note": "not trained yet"}}}
    m["page_types"].update(extra or {})
    return m


NEW_FIELDS = [{"name": "title", "kind": "title", "question": "Which is the title?"},
              {"name": "colour", "kind": "text", "question": None}]


class FakeModel(models.Model):
    fail = set()
    with_fields = set()  # model ids that ship a fields.json

    def load(self):
        if self.model_id in self.fail:
            raise RuntimeError("weights do not match their sha256")
        self.obj, self.device, self.load_s = object(), "cpu", 0.0
        self.fields = NEW_FIELDS if self.model_id in self.with_fields else None
        return self


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="models-test-")
        self.path = os.path.join(self.tmp, "manifest.json")
        FakeModel.fail = set()
        FakeModel.with_fields = set()
        self.p = [mock.patch.object(config, "MANIFEST", self.path), mock.patch.object(config, "MODELS_DIR", self.tmp),
                  mock.patch.object(config, "PAGE_TYPES", []), mock.patch.object(models, "Model", FakeModel),
                  mock.patch.object(models, "smoke", lambda m: {"ok": True, "ms": 1})]
        for x in self.p:
            x.start()
        laya.READY.clear()
        self.reg = models.Registry()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        laya.install_fields("ecommerce_product", laya.BASE_FIELDS["ecommerce_product"])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, man):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(man, f)

    def test_manifest_problems_are_all_reported(self):
        self.write({"schema": 2, "page_types": {"ecommerce_product": {"active": "nope", "models": {"m1": {"sha256": "x"}}}}})
        with self.assertRaises(models.ManifestError) as cm:
            models.read_manifest(self.path)
        msg = str(cm.exception)
        self.assertIn("schema must be 1", msg)
        self.assertIn("sha256", msg)
        self.assertIn("'nope' is not in", msg)

    def test_start_loads_active_models_and_keeps_the_empty_slot(self):
        self.write(manifest())
        self.reg.load_all()
        self.assertTrue(laya.READY.is_set())
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m1")
        self.assertEqual(self.reg.state["listing_page"]["state"], "no model")
        with self.assertRaises(laya.NotInstalled):
            self.reg.get("listing_page")
        with self.assertRaises(laya.NotInstalled):
            self.reg.get("unknown_type")

    def test_reload_swaps_and_failed_reload_keeps_the_old_model(self):
        self.write(manifest())
        self.reg.load_all()
        old = self.reg.active["ecommerce_product"]
        self.write(manifest(active="m2"))
        rep = self.reg.reload()
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["page_types"]["ecommerce_product"]["action"], "swapped")
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m2")
        self.assertIsNot(self.reg.active["ecommerce_product"], old)
        FakeModel.fail = {"m1"}
        self.write(manifest(active="m1"))
        rep = self.reg.reload()
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["page_types"]["ecommerce_product"]["action"], "kept")
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m2")  # still serving

    def test_reload_with_a_bad_manifest_changes_nothing(self):
        self.write(manifest())
        self.reg.load_all()
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{ not json")
        rep = self.reg.reload()
        self.assertFalse(rep["ok"])
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m1")

    def test_unchanged_model_is_not_reloaded_and_null_active_unloads(self):
        self.write(manifest())
        self.reg.load_all()
        self.assertEqual(self.reg.reload()["page_types"]["ecommerce_product"]["action"], "unchanged")
        self.write(manifest(active=None))
        self.assertEqual(self.reg.reload()["page_types"]["ecommerce_product"]["action"], "unloaded")
        self.assertNotIn("ecommerce_product", self.reg.active)

    def test_shadow_loads_next_to_the_active_model(self):
        self.write(manifest(shadow="m2", rate=0.25))
        self.reg.load_all()
        sh, rate = self.reg.shadow["ecommerce_product"]
        self.assertEqual((sh.model_id, rate), ("m2", 0.25))

    def test_bad_checksum_keeps_the_old_model_serving(self):
        # the real loader: laya checks the digests before it reads any weight
        folder = os.path.join(self.tmp, "ecommerce_product", "m2")
        os.makedirs(folder)
        with open(os.path.join(folder, "model.safetensors"), "wb") as f:
            f.write(b"not the weights the manifest names")
        self.write(manifest())
        self.reg.load_all()
        real = models.Model.__mro__[1]  # FakeModel's base: the real Model

        class Mixed(FakeModel):
            def load(self_):
                return real.load(self_) if self_.model_id == "m2" else FakeModel.load(self_)
        with mock.patch.object(models, "Model", Mixed):
            self.write(manifest(active="m2"))
            rep = self.reg.reload()
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["page_types"]["ecommerce_product"]["action"], "kept")
        self.assertIn("ValueError", rep["page_types"]["ecommerce_product"]["error"])
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m1")

    def test_failing_smoke_parse_keeps_the_old_model_serving(self):
        self.write(manifest())
        self.reg.load_all()
        self.write(manifest(active="m2"))
        with mock.patch.object(models, "smoke", lambda m: {"ok": m.model_id != "m2", "why": "title wrong"}):
            rep = self.reg.reload()
        self.assertEqual(rep["page_types"]["ecommerce_product"]["action"], "kept")
        self.assertIn("smoke parse failed", rep["page_types"]["ecommerce_product"]["error"])
        self.assertEqual(self.reg.active["ecommerce_product"].model_id, "m1")

    def test_a_request_queued_across_a_swap_parses_with_the_new_model(self):
        import threading
        self.write(manifest())
        self.reg.load_all()
        used = []

        def fake_run(m, html, url, pt, hide):
            used.append(m.model_id)
            return {"data": {}, "source": {}, "locators": {}}
        with mock.patch.object(models, "REGISTRY", self.reg), mock.patch.object(laya, "run_model", fake_run):
            laya.LOCK.acquire()  # a parse in hand
            t = threading.Thread(target=laya.parse, args=("<p>", "https://x.example/p/1", "ecommerce_product"))
            t.start()
            self.write(manifest(active="m2"))
            self.reg.active["ecommerce_product"] = FakeModel("ecommerce_product", "m2", {"sha256": SHA_B}).load()
            laya.LOCK.release()
            t.join(5)
        self.assertEqual(used, ["m2"])

    def test_priority_acquirer_goes_ahead_of_queued_requests(self):
        import threading
        import time as _t
        lock, order = laya.PriorityLock(), []
        lock.acquire()

        def normal():
            with lock:
                order.append("request")

        def prio():
            with lock.priority():
                order.append("smoke")
        a = threading.Thread(target=normal)
        a.start()
        _t.sleep(0.05)
        b = threading.Thread(target=prio)
        b.start()
        _t.sleep(0.05)
        lock.release()
        a.join(2)
        b.join(2)
        self.assertEqual(order, ["smoke", "request"])

    def test_a_failed_reload_keeps_the_old_field_list(self):
        base = laya.BASE_FIELDS["ecommerce_product"]
        self.write(manifest())
        self.reg.load_all()
        FakeModel.with_fields = {"m2"}
        self.write(manifest(active="m2"))
        with mock.patch.object(models, "smoke", lambda m: {"ok": m.model_id != "m2", "why": "title wrong"}):
            rep = self.reg.reload()
        self.assertEqual(rep["page_types"]["ecommerce_product"]["action"], "kept")
        self.assertEqual(laya.FIELDS["ecommerce_product"], base)  # m1 keeps the engine's list

    def test_a_swap_installs_the_new_field_list_and_a_swap_back_restores_it(self):
        base = laya.BASE_FIELDS["ecommerce_product"]
        self.write(manifest())
        self.reg.load_all()
        FakeModel.with_fields = {"m2"}
        self.write(manifest(active="m2"))
        self.assertEqual(self.reg.reload()["page_types"]["ecommerce_product"]["action"], "swapped")
        self.assertEqual(laya.FIELDS["ecommerce_product"], NEW_FIELDS)
        self.write(manifest(active="m1"))
        self.reg.reload()
        self.assertEqual(laya.FIELDS["ecommerce_product"], base)

    def test_page_types_filter(self):
        self.write(manifest(extra={"real_estate_listing": {"active": "r1", "models": {"r1": {"sha256": SHA_A}}}}))
        with mock.patch.object(config, "PAGE_TYPES", ["real_estate_listing"]):
            self.reg.load_all()
        self.assertEqual(sorted(self.reg.active), ["real_estate_listing"])


if __name__ == "__main__":
    unittest.main()
