import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from extractai import runtime
from extractai.pool import Pool, ReadError

from .support import PRODUCT, HomeCase


class Pools(HomeCase):
    def pool(self, device="cpu", **options):
        pool = Pool(device=device, **options)
        self.addCleanup(pool.close)
        return pool

    def test_type_is_detected_then_the_page_read(self):
        self.pretend("product", "article", "router")
        answer = self.pool(max_loaded=3).read(PRODUCT, "https://shop.example.com/")
        self.assertEqual((answer["type"], answer["data"]["title"]), ("product", "Halden Desk Lamp"))
        self.assertEqual(answer["meta"]["type_confidence"], 0.98)

    def test_none_of_the_types(self):
        self.pretend("product", "article", "router")
        self.assertIsNone(self.pool().read("<html></html>", "https://example.com/")["type"])

    def test_one_model_needs_no_detector(self):
        self.pretend("product")
        self.assertEqual(self.pool().read("<h1>X</h1>", "https://example.com/")["type"], "product")

    def test_what_is_missing_is_named(self):
        with self.assertRaises(ReadError) as e:
            self.pool().read(PRODUCT, "https://example.com/")
        self.assertEqual(e.exception.code, "model_not_installed")
        self.pretend("product", "article")
        with self.assertRaises(ReadError) as e:
            self.pool().read(PRODUCT, "https://example.com/")
        self.assertIn("detector", e.exception.message)
        with self.assertRaises(ReadError) as e:
            self.pool().read(PRODUCT, "https://example.com/", "job")
        self.assertIn("extractai models add job", e.exception.hint)
        self.assertEqual(e.exception.message, "the job model is not installed")

    def test_a_detected_type_without_its_model(self):
        self.pretend("product", "router")
        for kind, says in (("list_page", "a list page (98% sure), and the list model"),
                           ("news_article", "an article page (98% sure), and the article model")):
            with self.assertRaises(ReadError) as e:
                self.pool().read('<html data-kind="%s">' % kind, "https://example.com/")
            self.assertEqual(e.exception.code, "model_not_installed")
            self.assertIn(says, e.exception.message)
            self.assertIn("name its type", e.exception.hint)

    def test_the_longest_idle_model_makes_room(self):
        self.pretend("product", "article", "job")
        pool = self.pool(max_loaded=2)
        for name in ("product", "article", "product", "job"):
            pool.read(PRODUCT, "https://example.com/", name)
        self.assertEqual(sorted(pool.loaded()), ["job", "product"])

    def test_a_bad_page_does_not_stop_the_model(self):
        self.pretend("product")
        pool = self.pool()
        with self.assertRaises(ReadError) as e:
            pool.read("FAIL", "https://example.com/", "product")
        self.assertEqual(e.exception.code, "read_failed")
        self.assertNotIn("second line", e.exception.message)
        self.assertEqual(pool.read(PRODUCT, "https://example.com/", "product")["type"], "product")

    def test_a_crashed_model_starts_again(self):
        self.pretend("product")
        pool = self.pool()
        with self.assertRaises(ReadError) as e:
            pool.read("CRASH", "https://example.com/", "product")
        self.assertEqual(e.exception.code, "model_stopped")
        self.assertEqual(pool.read(PRODUCT, "https://example.com/", "product")["type"], "product")

    def test_a_page_that_takes_too_long(self):
        self.pretend("product")
        pool = self.pool()
        pool.read(PRODUCT, "https://example.com/", "product")
        pool.timeout = 0.05
        with self.assertRaises(ReadError) as e:
            pool.read("SLOW", "https://example.com/", "product")
        self.assertEqual(e.exception.code, "timeout")

    def test_many_callers_one_model(self):
        self.pretend("product")
        pool, titles, started = self.pool(max_loaded=1), [], []
        pool.on_load = lambda name, seconds: started.append(name) if seconds is None else None

        def one(i):
            titles.append(pool.read("<h1>%d</h1>" % i, "https://example.com/", "product")["data"]["title"])
        threads = [threading.Thread(target=one, args=(i,)) for i in range(12)]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        self.assertEqual(sorted(titles, key=int), [str(i) for i in range(12)])
        self.assertEqual(started, ["product"])

    def test_more_models_wanted_than_fit(self):
        self.pretend("product", "article", "job")
        pool, done = self.pool(max_loaded=1), []
        threads = [threading.Thread(target=lambda n=n: done.append(pool.read("SLOW", "https://example.com/", n)["type"]))
                   for n in ("product", "article", "job")]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        self.assertEqual(sorted(done), ["article", "job", "product"])

    def read_three_at_once(self, device):
        self.pretend("product", "article", "job")
        pool = self.pool(device, max_loaded=3)
        names = ("product", "article", "job")
        for name in names:
            pool.read(PRODUCT, "https://example.com/", name)
        threads = [threading.Thread(target=pool.read, args=("SLOW", "https://example.com/", n)) for n in names]
        started = time.perf_counter()
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        return time.perf_counter() - started

    def test_a_processor_reads_one_page_at_a_time(self):
        self.assertGreater(self.read_three_at_once("cpu"), 1.15)       # each takes 0.4 seconds

    def test_a_gpu_reads_several_at_once(self):
        self.assertLess(self.read_three_at_once("cuda"), 1.0)

    def test_how_many_models_stay_loaded(self):
        card = SimpleNamespace(memory_mb=12288)
        for memory, gpu, device, fits in ((8000, None, "cpu", 2), (32000, None, "cpu", 10), (2000, None, "cpu", 1),
                                          (64000, card, "cuda", 5), (8000, card, "cuda", 2), (500000, None, "cpu", 12)):
            with patch.object(runtime, "memory_mb", lambda: memory), patch.object(runtime, "nvidia", lambda: gpu):
                self.assertEqual(runtime.models_that_fit(device), fits, (memory, device))

    def test_close_ends_the_processes(self):
        self.pretend("product")
        pool = self.pool()
        pool.read(PRODUCT, "https://example.com/", "product")
        process = pool._workers["product"].process
        pool.close()
        time.sleep(0.1)
        self.assertIsNotNone(process.poll())


if __name__ == "__main__":
    unittest.main()
