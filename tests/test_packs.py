import hashlib
import io
import json
import os
import unittest
import zipfile
from unittest import mock

from extractai import packs
from extractai.config import SetupError

from .support import HomeCase, website


def make_zip(prefix, files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, body in files.items():
            z.writestr(prefix + name, body)
    return out.getvalue()


class Packs(HomeCase):
    def setUp(self):
        super().setUp()
        self.zip = make_zip("models/ecommerce_product/pr/", {"model.bin": os.urandom(300000), "SHA256SUMS": "0  model.bin\n"})
        self.serving = {"product": {"pack": "p", "folder": "ecommerce_product/pr"}, "router": {"pack": "r", "folder": "router/x"}}

    def install(self, base, sha=None, **more):
        manifest = {"p": {"url": base + "/p.zip", "file": "p.zip", "zip_mb": 0.3, "unpacked_mb": 0.3,
                          "sha256": sha or hashlib.sha256(self.zip).hexdigest()}}
        with mock.patch.object(packs, "_manifest", lambda: manifest), mock.patch.object(packs, "_serving", lambda: self.serving), \
                mock.patch("extractai.packs.time.sleep"):
            packs.install("product", **more)
            return packs.is_installed("product")

    def files(self):
        root = self.home / "models"
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    def test_download_check_unpack(self):
        shown = []
        with website(lambda *_: (200, {}, self.zip)) as (base, _):
            self.assertTrue(self.install(base, progress=lambda *a: shown.append(a)))
        self.assertEqual(self.files(), ["ecommerce_product/pr/SHA256SUMS", "ecommerce_product/pr/model.bin"])
        self.assertEqual(shown[-2][1], len(self.zip))

    def test_a_cut_connection_continues_where_it_stopped(self):
        def answer(_, headers):
            start = int((headers.get("Range") or "bytes=0-")[6:].rstrip("-"))
            if start == 0:                          # promises all of it, sends a part
                return 200, {"Content-Length": str(len(self.zip))}, self.zip[:100000]
            return 206, {}, self.zip[start:]
        with website(answer) as (base, seen):
            self.assertTrue(self.install(base))
        self.assertEqual([h.get("Range") for _, h in seen], [None, "bytes=100000-"])

    def test_a_line_that_keeps_breaking_still_gets_there(self):
        def answer(_, headers):                     # 20,000 bytes per connection: 16 connections for this file
            start = int((headers.get("Range") or "bytes=0-")[6:].rstrip("-"))
            return 206 if start else 200, {"Content-Length": str(len(self.zip) - start)}, self.zip[start:start + 20000]
        shown = []
        with website(answer) as (base, seen), mock.patch.object(packs, "MOVED", 20000):
            self.assertTrue(self.install(base, progress=lambda *a: shown.append(a[0])))
        self.assertGreater(len(seen), 10)
        self.assertIn("product (connection lost, trying again)", shown)

    def test_a_dead_line_gives_up(self):
        with website(lambda *_: (503, {}, b"")) as (base, seen), self.assertRaises(SetupError) as e:
            self.install(base)
        self.assertEqual(len(seen), 5)
        self.assertIn("continues where it stopped", e.exception.hint)

    def test_a_finished_part_is_not_downloaded_again(self):
        part = self.home / "models" / ".downloads" / "p.zip.part"
        part.parent.mkdir(parents=True)
        part.write_bytes(self.zip)
        with website(lambda *_: (416, {}, b"")) as (base, _):
            self.assertTrue(self.install(base))

    def test_a_damaged_file_is_thrown_away(self):
        with website(lambda *_: (200, {}, self.zip)) as (base, _), self.assertRaises(SetupError) as e:
            self.install(base, sha="0" * 64)
        self.assertIn("checksum", e.exception.message)
        self.assertEqual(self.files(), [])

    def test_a_missing_file_says_so_at_once(self):
        with website(lambda *_: (404, {}, b"")) as (base, seen), self.assertRaises(SetupError):
            self.install(base)
        self.assertEqual(len(seen), 1)

    def test_a_zip_cannot_write_elsewhere(self):
        self.zip = make_zip("models/ecommerce_product/pr/", {"../../../evil.py": "x"})
        with website(lambda *_: (200, {}, self.zip)) as (base, _), self.assertRaises(SetupError):
            self.install(base)
        self.assertFalse(list(self.home.rglob("evil.py")))

    def test_a_folder_of_zips_replaces_the_internet(self):
        (self.home / "usb").mkdir()
        (self.home / "usb" / "p.zip").write_bytes(self.zip)
        os.environ["EXTRACTAI_PACKS"] = str(self.home / "usb")
        self.assertTrue(self.install("http://127.0.0.1:9"))
        self.assertTrue((self.home / "usb" / "p.zip").is_file())

    def test_a_full_disk_is_noticed_before_the_download(self):
        with mock.patch("extractai.packs.shutil.disk_usage", return_value=mock.Mock(free=1000)), \
                website(lambda *_: (200, {}, self.zip)) as (base, seen), self.assertRaises(SetupError) as e:
            self.install(base)
        self.assertIn("disk space", e.exception.message)
        self.assertEqual(seen, [])

    def test_half_a_model_is_not_installed(self):
        self.pretend("product")
        self.assertTrue(packs.is_installed("product"))
        (packs.folder("product") / "model.bin").unlink()
        self.assertFalse(packs.is_installed("product"))

    def test_more_than_one_type_brings_the_detector(self):
        self.assertEqual(packs.with_router(["product"]), ["product"])
        self.assertEqual(packs.with_router(["product", "job"]), ["product", "job", "router"])


class Catalog(HomeCase):
    def test_every_page_type_has_a_pack(self):
        for name in [*packs.NAMES, "router"]:
            with self.subTest(name):
                pack = packs._pack(name)
                self.assertRegex(pack["sha256"], r"^[0-9a-f]{64}$")
                self.assertTrue(pack["url"].startswith("https://github.com/scrape-do/extractAI/releases/download/"))
                self.assertEqual(pack["url"].rsplit("/", 1)[1], pack["file"])
        json.dumps(packs._manifest())


if __name__ == "__main__":
    unittest.main()
