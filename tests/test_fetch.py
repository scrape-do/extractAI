import gzip
import json
import os
import time
import unittest
import zlib
from unittest import mock

from extractai import fetch

from .support import HomeCase, website

TEXT = "<html><head><title>Lamp</title></head><body><h1>Lamp</h1><p>" + "A brass lamp with a heavy base. " * 30 + "</p></body></html>"
HTML = {"Content-Type": "text/html; charset=utf-8"}


def page(body=TEXT.encode(), status=200, **headers):
    return lambda path, sent: (status, {**HTML, **{k.replace("_", "-"): v for k, v in headers.items()}}, body)


class Direct(HomeCase):
    def open(self, answer, path="/lamp", **options):
        with website(answer) as (base, seen):
            got = fetch.fetch(base + path, allow_private=True, **options)
        return got, seen

    def test_plain_page(self):
        got, seen = self.open(page())
        self.assertEqual((got.html, got.via, got.credits, got.warning), (TEXT, "direct", None, None))
        self.assertIn("extractAI", seen[0][1]["User-Agent"])

    def test_compressed_pages(self):
        for name, body in {"gzip": gzip.compress(TEXT.encode()), "deflate": zlib.compress(TEXT.encode())}.items():
            with self.subTest(name):
                self.assertEqual(self.open(page(body, Content_Encoding=name))[0].html, TEXT)

    def test_letters_survive(self):
        for name, body, headers in (("server says", "Müller".encode("latin-1"), {"Content-Type": "text/html; charset=iso-8859-1"}),
                                    ("page says", b'<meta charset="windows-1254">\xddstanbul', {"Content-Type": "text/html"}),
                                    ("nobody says", "Çamlık".encode(), {"Content-Type": "text/html"}),
                                    ("nobody says, not UTF-8", b"caf\xe9", {"Content-Type": "text/html"})):
            with self.subTest(name):
                html = self.open(lambda *_: (200, headers, body))[0].html
                self.assertIn({"server says": "Müller", "page says": "İstanbul", "nobody says": "Çamlık"}.get(name, "café"), html)

    def test_addresses_with_letters(self):
        _, seen = self.open(page(), "/caffè latte?q=ü")
        self.assertEqual(seen[0][0], "/caff%C3%A8%20latte?q=%C3%BC")

    def test_refusals_have_a_code_and_a_way_out(self):
        wall = b"<html><body>Are you a robot? Solve the captcha.</body></html>"
        for name, answer, code in (("404", page(status=404), "not_found"), ("403", page(status=403), "blocked"),
                                   ("robot check", page(wall), "blocked"),
                                   ("pdf", lambda *_: (200, {"Content-Type": "application/pdf"}, b"%PDF"), "not_html")):
            with self.subTest(name), self.assertRaises(fetch.FetchError) as e:
                self.open(answer)
            self.assertEqual(e.exception.code, code)
            if code == "blocked":
                self.assertIn("extractai token", e.exception.hint)

    def test_an_empty_shell_is_reported(self):
        shell = ("<html><body><div id=root></div><script>" + "x" * 3000 + "</script></body></html>").encode()
        self.assertIn("JavaScript", self.open(page(shell))[0].warning)

    def test_private_addresses_are_refused(self):
        for url in ("http://127.0.0.1:1/", "http://localhost/", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data",
                    "http://[::1]/", "http://192.168.1.1/"):
            with self.subTest(url), self.assertRaises(fetch.FetchError) as e:
                fetch.fetch(url)
            self.assertEqual(e.exception.code, "private_address")

    def test_a_redirect_into_the_network_is_refused(self):
        redirect = fetch._Redirects(allow_private=False)
        with self.assertRaises(fetch.FetchError) as e:
            redirect.redirect_request(mock.Mock(), None, 302, "", {}, "http://169.254.169.254/")
        self.assertEqual(e.exception.code, "private_address")
        with self.assertRaises(fetch.FetchError):
            redirect.redirect_request(mock.Mock(), None, 302, "", {}, "file:///etc/passwd")

    def test_bad_addresses(self):
        for url in ("lamp", "ftp://example.com/x", "file:///etc/passwd", "https://", "https://[::1", "https://example.com:port/",
                    "https://%s.example.com/" % ("ü" * 70), "https://.ü.com/"):
            with self.subTest(url), self.assertRaises(fetch.FetchError) as e:
                fetch.fetch(url)
            self.assertEqual(e.exception.code, "bad_url")

    def test_a_connection_that_is_cut(self):
        chunk = b"%x\r\n%s\r\n" % (len(TEXT), TEXT.encode())                 # one piece, and never the last one
        for name, headers, body in (("announced", {"Content-Length": "9000"}, TEXT.encode()),
                                    ("in pieces", {"Transfer-Encoding": "chunked", "Content-Length": None}, chunk)):
            with self.subTest(name), self.assertRaises(fetch.FetchError) as e:
                self.open(lambda *_: (200, {**HTML, **headers}, body))
            self.assertEqual((e.exception.code, "cut halfway" in e.exception.message), ("fetch_failed", True))

    def test_a_page_that_takes_too_long(self):
        def slow(*_):
            time.sleep(1)
            return 200, HTML, TEXT.encode()
        with self.assertRaises(fetch.FetchError) as e:
            self.open(slow, timeout=0.2)
        self.assertEqual(e.exception.code, "timeout")

    def test_a_redirect_to_nowhere(self):
        for where in ("http://[broken", "https://example.com:port/", "ftp://example.com/"):
            with self.subTest(where), self.assertRaises(fetch.FetchError) as e:
                self.open(lambda *_: (302, {"Location": where}, b""))
            self.assertEqual(e.exception.code, "fetch_failed")

    def test_the_country_in_the_settings_is_for_scrape_do(self):
        with mock.patch.dict(os.environ, {"EXTRACTAI_COUNTRY": "de"}):
            self.assertEqual(self.open(page())[0].via, "direct")

    def test_a_website_that_does_not_exist(self):
        with self.assertRaises(fetch.FetchError) as e:
            fetch.fetch("https://no-such-shop.invalid/lamp", allow_private=True)
        self.assertIn("no-such-shop.invalid was not found", e.exception.message)

    def test_scrape_do_options_need_a_token(self):
        for options in ({"render": True}, {"country": "us"}, {"residential": True}, {"mode": "scrapedo"}):
            with self.subTest(options), self.assertRaises(fetch.FetchError) as e:
                fetch.fetch("https://example.com/", **options)
            self.assertEqual(e.exception.code, "no_token")


class ScrapeDo(HomeCase):
    """Against a stand-in for the Scrape.do API: what is sent, what is retried, what it costs."""

    def setUp(self):
        super().setUp()
        os.environ["SCRAPE_DO_TOKEN"] = "secret-token"
        patch = mock.patch("extractai.fetch.time.sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def run_with(self, *answers, **options):
        """answers: (status, body, cost) one after the other."""
        left = list(answers)

        def answer(path, _):
            status, body, cost = left.pop(0) if len(left) > 1 else left[0]
            return status, {**HTML, "Scrape.do-Request-Cost": str(cost), "Scrape.do-Resolved-Url": "https://shop.example.com/final"}, body.encode()
        with website(answer) as (base, seen), mock.patch.object(fetch, "API", base + "/"):
            try:
                return fetch.fetch("https://shop.example.com/lamp", **options), [p for p, _ in seen]
            except fetch.FetchError as e:
                return e, [p for p, _ in seen]

    def test_the_cheapest_request_first(self):
        got, seen = self.run_with((200, TEXT, 1))
        self.assertEqual((got.via, got.credits, got.url), ("scrape.do", 1, "https://shop.example.com/final"))
        self.assertEqual(len(seen), 1)
        self.assertNotIn("super", seen[0])
        self.assertNotIn("render", seen[0])

    def test_a_blocked_page_gets_a_residential_try(self):
        got, seen = self.run_with((403, "no", 0), (200, TEXT, 10))
        self.assertEqual((got.credits, len(seen)), (10, 2))
        self.assertIn("super=true", seen[1])

    def test_the_caller_can_say_no_to_that(self):
        got, seen = self.run_with((403, "no", 0), (200, TEXT, 10), residential=False)
        self.assertEqual((got.code, len(seen)), ("blocked", 1))

    def test_options_reach_the_api(self):
        _, seen = self.run_with((200, TEXT, 25), render=True, residential=True, country="US", timeout=60)
        for part in ("render=true", "super=true", "geoCode=us", "timeout=60000"):
            self.assertIn(part, seen[0])

    def test_the_country_in_the_settings(self):
        with mock.patch.dict(os.environ, {"EXTRACTAI_COUNTRY": "DE"}):
            self.assertIn("geoCode=de", self.run_with((200, TEXT, 1))[1][0])
            self.assertIn("geoCode=us", self.run_with((200, TEXT, 1), country="us")[1][0])

    def test_what_a_blocked_page_cost(self):
        wall = "<html><body>Are you a robot? Solve the captcha.</body></html>"
        got, _ = self.run_with((200, wall, 1), (200, wall, 10))
        self.assertEqual((got.code, got.credits), ("blocked", 11))

    def test_too_many_at_once_is_repeated(self):
        got, seen = self.run_with((429, "", 0), (502, "", 0), (200, TEXT, 1))
        self.assertEqual((got.credits, len(seen)), (1, 3))

    def test_no_credits(self):
        got, seen = self.run_with((401, "", 0))
        self.assertEqual((got.code, len(seen)), ("no_credits", 1))

    def test_a_wrong_token(self):
        """Asked about a token that does not exist, the API answers 200 with zeros."""
        def info(active, credits):
            body = json.dumps({"IsActive": active, "ConcurrentRequest": 5 * active, "MaxMonthlyRequest": credits,
                               "RemainingConcurrentRequest": 5 * active, "RemainingMonthlyRequest": credits})
            return website(lambda *_: (200, {"Content-Type": "application/json"}, body.encode()))
        with info(False, 0) as (base, _), mock.patch.object(fetch, "API", base + "/"), self.assertRaises(fetch.FetchError) as e:
            fetch.account("wrong-token")
        self.assertEqual(e.exception.code, "bad_token")
        self.assertNotIn("wrong-token", e.exception.message + e.exception.hint)
        with info(True, 1000) as (base, seen), mock.patch.object(fetch, "API", base + "/"):
            self.assertEqual(fetch.account("abc123")["credits_left"], 1000)

    def test_the_token_is_never_in_a_message(self):
        with mock.patch.object(fetch, "API", "http://127.0.0.1:9/"), self.assertRaises(fetch.FetchError) as e:
            fetch.fetch("https://shop.example.com/lamp")
        self.assertNotIn("secret-token", str(e.exception) + e.exception.hint)
        self.assertNotIn("secret-token", str(fetch.FetchError("x", "failed: https://api.scrape.do/?token=secret-token&url=")))


if __name__ == "__main__":
    unittest.main()
