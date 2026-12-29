import contextlib
import io
import os
import sys
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from extractai import show, tui

SOME = [tui.Option("a", "Apple"), tui.Option("b", "Pear", "green"), tui.Option("c", "Plum")]


class Numbered(unittest.TestCase):
    """Without arrow keys the menus are numbered questions."""

    def ask(self, function, *typed, **options):
        with mock.patch("builtins.input", side_effect=typed), contextlib.redirect_stdout(io.StringIO()):
            return function("Which?", SOME, **options)

    def test_one(self):
        self.assertEqual(self.ask(tui.choose, "2"), "b")
        self.assertEqual(self.ask(tui.choose, "", default="c"), "c")
        self.assertEqual(self.ask(tui.choose, "9", "x", "1"), "a")

    def test_many(self):
        self.assertEqual(self.ask(tui.choose_many, "1, 3"), ["a", "c"])
        self.assertEqual(self.ask(tui.choose_many, "all"), ["a", "b", "c"])
        self.assertEqual(self.ask(tui.choose_many, "", defaults=["b"]), ["b"])


@unittest.skipIf(os.name == "nt", "needs a pseudo-terminal")
class Arrows(unittest.TestCase):
    def press(self, call, *keys):
        import pty
        import select
        script = textwrap.dedent("""
            import sys; sys.path.insert(0, %r)
            from extractai import tui
            from tests.test_tui import SOME
            try: print("RESULT", %s)
            except KeyboardInterrupt: print("RESULT stopped")
        """ % (str(Path(__file__).resolve().parent.parent), call))
        pid, fd = pty.fork()
        if pid == 0:
            os.environ.update(TERM="xterm", LINES="40", COLUMNS="100")
            os.execv(sys.executable, [sys.executable, "-c", script])
        text, end, keys = b"", time.time() + 20, list(keys)
        while time.time() < end and b"RESULT" not in text.split(b"continues")[-1]:
            if select.select([fd], [], [], 0.15)[0]:
                try:
                    text += os.read(fd, 65536)
                except OSError:
                    break
            elif keys and (b"continues" in text or b"chooses" in text):
                os.write(fd, keys.pop(0))
        os.waitpid(pid, 0)
        return text.decode("utf-8", "replace").split("RESULT ")[-1].strip()

    def test_moving_and_choosing(self):
        self.assertEqual(self.press("tui.choose('?', SOME)", b"\x1b[B", b"\x1b[B", b"\r"), "c")
        self.assertEqual(self.press("tui.choose('?', SOME)", b"\x1b[A", b"\r"), "c")
        self.assertEqual(self.press("tui.choose_many('?', SOME, ['a'])", b"\x1b[B", b" ", b"\r"), "['a', 'b']")
        self.assertEqual(self.press("tui.choose_many('?', SOME)", b"\r", b"a", b"\r"), "['a', 'b', 'c']")

    def test_stopping(self):
        self.assertEqual(self.press("tui.choose('?', SOME)", b"\x03"), "stopped")


class Screen(unittest.TestCase):
    def test_a_page(self):
        text = show.screen({"url": "https://example.com/", "type": "product", "data": {"title": "Lamp", "in_stock": True, "image": None},
                            "confidence": {"title": 0.99}, "meta": {"read_ms": 1200, "fetched_with": "scrape.do", "credits": 1}})
        for part in ("Product", "Lamp", "99%", "yes", "not on the page: image", "1.2 seconds, opened with Scrape.do (1 credit)"):
            self.assertIn(part, text)

    def test_where_a_value_came_from_when_asked(self):
        page = {"type": "product", "data": {"title": "Lamp", "price": 5, "url": "/a"}, "confidence": {"title": 0.99, "price": 0.3}, "meta": {}}
        self.assertNotIn("page data", show.screen(page))
        text = show.screen({**page, "source": {"title": "page data", "price": "guess"}})
        self.assertRegex(text, r"Lamp +99%  page data\n")
        self.assertRegex(text, r"5 +30%  guess\n")
        self.assertLess(max(map(len, text.splitlines())), 100)

    def test_the_time_for_loading_is_named(self):
        page = {"type": "product", "data": {"title": "Lamp"}, "meta": {"detect_ms": 600, "read_ms": 2000, "fetched_with": "direct"}}
        self.assertIn("2.6 seconds, plus 6 to load the models, opened from this computer", show.screen(page, waited=8.5))
        self.assertIn("2.6 seconds, opened from this computer", show.screen(page, waited=2.9))

    def test_a_long_list_is_cut_with_a_way_to_all_of_it(self):
        text = show.screen({"type": "list", "data": {"items": [{"title": "Item %d" % i, "price": i} for i in range(1, 31)]}, "meta": {}})
        self.assertIn("... and 10 more. Add --out items.csv", text)

    def test_a_table_uses_the_width_and_never_leaves_it(self):
        long = "A headline that goes on and on, much longer than anybody would want it to be, and then a little longer still"
        items = [{"title": long, "date": "November 10, 2026", "rating": "4.7"}, {"title": "Short", "date": "May 1", "rating": ""}]
        reviews = [{"author": "Nordby", "rating": "5", "date": "2026-11-10", "text": long}, {"title": long, "text": long}]
        for columns in (50, 92, 100):
            with mock.patch.dict(os.environ, {"COLUMNS": str(columns)}):
                table = show.screen({"type": "list", "data": {"items": items}, "meta": {}})
                self.assertIn("November 10, 2026", table)                    # a date is never cut to make room for a headline
                product = show.screen({"type": "product", "data": {"title": long}, "confidence": {"title": 1.0}, "meta": {}}, indent=2)
                self.assertLess(max(map(len, product.splitlines())), columns - 2)
                for text in (table, show.screen({"type": "reviews", "data": {"reviews": reviews}, "meta": {}})):
                    self.assertLess(max(map(len, text.splitlines())), columns)

    def test_a_review_shows_its_text(self):
        reviews = [{"title": "Good", "author": "Nordby", "rating": 5, "date": "2026-11-10", "text": "Bright enough for a desk."}]
        self.assertIn("Bright enough for a desk.", show.screen({"type": "reviews", "data": {"reviews": reviews}, "meta": {}}))
        self.assertIn("2 items", show.screen({"type": "list", "data": {"items": [{"url": "/a"}, {"url": "/b"}]}, "meta": {}}))

    def test_an_amount_with_its_unit(self):
        self.assertIn("44591 mi", show.screen({"type": "vehicle", "data": {"mileage": {"value": 44591, "unit": "mi"}}, "meta": {}}))


if __name__ == "__main__":
    unittest.main()
