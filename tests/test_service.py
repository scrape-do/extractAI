"""The HTTP service and the Python client against each other, over a real connection."""
import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from extractai import ExtractAI, ExtractAIError
from extractai.config import SetupError
from extractai.fetch import FetchError
from extractai.pool import Pool

from .support import PRODUCT, HomeCase

try:
    import uvicorn

    from extractai import service
except ImportError:
    service = None


@unittest.skipUnless(service, "needs the engine's packages (extractai setup)")
class Service(HomeCase):
    def start(self, *installed, want=(), wait=True, **options):
        self.pretend(*installed)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = service.create(list(want), pool=Pool(device="cpu", max_loaded=4), **options)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
        self.addCleanup(stop)
        ai = ExtractAI("http://127.0.0.1:%d" % port, options.get("api_key"), timeout=20)
        end = time.time() + 20
        while time.time() < end:
            try:
                if ai.health()["status"] == "ready" or not wait:
                    return ai
            except ExtractAIError:
                pass
            time.sleep(0.02)
        self.fail("the service did not get ready")

    def raw(self, ai, path, body=None, **headers):
        request = urllib.request.Request(ai.base_url + path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(request, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_a_page_from_start_to_finish(self):
        ai = self.start("product", "article", "router")
        page = ai.parse("https://shop.example.com/lamp", html=PRODUCT)
        self.assertEqual((page.type, page["title"], page["price"], page.url),
                         ("product", "Halden Desk Lamp", 89.95, "https://shop.example.com/lamp"))
        self.assertEqual(page.confidence["price"], 0.97)
        self.assertEqual(page.get("image", "none"), "none")
        with self.assertRaises(KeyError):
            page["color"]
        self.assertEqual(page.source, {})
        self.assertEqual(ai.parse(html=PRODUCT, details=True).source, {"title": "model"})
        self.assertEqual(ai.health()["loaded"], ["detector", "product", "article"])
        self.assertEqual([t["type"] for t in ai.types() if t["installed"]], ["product", "article"])

    def test_errors_arrive_with_code_status_and_hint(self):
        ai = self.start("product", "router")
        for options, code, status in (({"html": PRODUCT, "type": "job"}, "model_not_installed", 409),
                                      ({"html": PRODUCT, "type": "recipe"}, "bad_request", 400),
                                      ({}, "bad_request", 400), ({"url": "lamp"}, "bad_url", 400),
                                      ({"url": "http://127.0.0.1/"}, "private_address", 400),
                                      ({"url": "https://example.com/", "render": True}, "no_token", 400)):
            with self.subTest(options), self.assertRaises(ExtractAIError) as e:
                ai.parse(**options)
            self.assertEqual((e.exception.code, e.exception.status), (code, status))

    def test_requests_that_are_not_ours(self):
        ai = self.start("product")
        ask = json.dumps({"html": PRODUCT}).encode()
        for name, body, headers, status in (("not JSON", b"{", {"Content_Type": "application/json"}, 400),
                                            ("a form", ask, {"Content_Type": "text/plain"}, 415),
                                            ("another host", ask, {"Content_Type": "application/json", "Host": "evil.example.com"}, 400),
                                            ("wrong field type", b'{"render": "maybe"}', {"Content_Type": "application/json"}, 400)):
            with self.subTest(name):
                got, answer = self.raw(ai, "/v1/parse", body, **headers)
                self.assertEqual(got, status)
                self.assertTrue(answer["error"]["message"])

    def test_every_error_has_the_same_form(self):
        ai = self.start("product")
        for method, path, status in (("GET", "/nothing", 404), ("GET", "/v1/parse", 405)):
            with self.subTest(path):
                got, answer = self.raw(ai, path)
                self.assertEqual((got, answer["error"]["message"]), (status, "this service has no %s %s" % (method, path)))
                self.assertIn("/v1/parse", answer["error"]["hint"])

    def test_a_request_that_is_too_large(self):
        ai = self.start("product")
        body = json.dumps({"html": "x" * 5000}).encode()
        pieces = (body[i:i + 1000] for i in range(0, len(body), 1000))           # sent without saying how much is coming
        with mock.patch.object(service, "MAX_BODY", 2000):
            for name, data in (("announced", body), ("in pieces", pieces)):
                with self.subTest(name):
                    got, answer = self.raw(ai, "/v1/parse", data, content_type="application/json")
                    self.assertEqual((got, answer["error"]["code"]), (413, "too_large"))

    def test_a_sender_is_not_cut_off_in_the_middle(self):
        ai = self.start("product")
        host, port = ai.base_url.rsplit("/", 1)[1].split(":")
        head = "POST /v1/parse HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Type: application/json\r\n%s\r\n\r\n"
        for name, line, pieces in (("announced", "Content-Length: 5000", [b"x" * 1000] * 5),
                                   ("in pieces", "Transfer-Encoding: chunked", [b"3e8\r\n" + b"x" * 1000 + b"\r\n"] * 5 + [b"0\r\n\r\n"])):
            with self.subTest(name), mock.patch.object(service, "MAX_BODY", 2000), \
                    socket.create_connection((host, int(port)), timeout=10) as sender:
                sender.sendall((head % line).encode())
                for piece in pieces:                                             # slow enough for an early answer to hang up
                    sender.sendall(piece)
                    time.sleep(0.05)
                self.assertTrue(sender.recv(4096).startswith(b"HTTP/1.1 413"))

    def test_an_error_nobody_thought_of(self):
        ai = self.start("product")
        with mock.patch.object(service.reader, "read", side_effect=RuntimeError("boom")), self.assertRaises(ExtractAIError) as e:
            ai.parse(html=PRODUCT)
        self.assertEqual((e.exception.code, e.exception.status, e.exception.message), ("unexpected", 500, "RuntimeError: boom"))
        self.assertIn("report it", e.exception.hint)

    def test_what_a_failed_page_cost(self):
        ai = self.start("product")
        with mock.patch.object(service.reader, "read", side_effect=FetchError("blocked", "refused", credits=10)), self.assertRaises(ExtractAIError) as e:
            ai.parse("https://example.com/")
        self.assertEqual((e.exception.code, e.exception.credits), ("blocked", 10))

    def test_the_way_pages_are_opened_comes_from_the_settings(self):
        ai = self.start("product")
        with mock.patch.dict("os.environ", {"EXTRACTAI_FETCH": "direct"}), \
                mock.patch.object(service.reader, "read", return_value={"url": None, "type": None, "data": {}, "confidence": {}, "meta": {}}) as read:
            ai.parse("https://example.com/")
            ai.parse("https://example.com/", fetch="scrapedo")
        self.assertEqual([c.args[4] for c in read.call_args_list], ["direct", "scrapedo"])

    def test_a_setting_that_does_not_exist(self):
        status, body = self.raw(self.start("product"), "/v1/parse", json.dumps({"html": PRODUCT, "typ": "product"}).encode(),
                                content_type="application/json")
        self.assertEqual((status, body["error"]["message"]), (400, "there is no setting called 'typ'"))
        self.assertIn("type", body["error"]["hint"])

    def test_a_page_does_not_wait_for_the_other_models(self):
        with mock.patch.dict("os.environ", {"SLOW_TO_LOAD": "job_posting"}):
            ai, answered = self.start("product", "job", "router", wait=False), False
            end = time.time() + 1.5
            while time.time() < end and not answered:
                try:
                    answered = ai.parse(html=PRODUCT).type == "product"
                except ExtractAIError as e:
                    self.assertEqual(e.code, "busy")
            self.assertTrue(answered)
            self.assertEqual(ai.health()["status"], "loading")      # what a load balancer still hears

    def test_the_key(self):
        ai = self.start("product", api_key="open sesame")
        self.assertEqual(ai.parse(html=PRODUCT).type, "product")
        ai.api_key = "wrong"
        with self.assertRaises(ExtractAIError) as e:
            ai.parse(html=PRODUCT)
        self.assertEqual((e.exception.code, e.exception.status), ("unauthorized", 401))
        self.assertEqual(ai.health()["status"], "ready")

    def test_busy_while_it_downloads(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        with mock.patch.object(service.packs, "install", lambda *_: hold.wait(10)):
            ai = self.start(want=["product"], wait=False)
            time.sleep(0.1)
            self.assertEqual(ai.health()["status"], "downloading")
            with self.assertRaises(ExtractAIError) as e:
                ai.parse(html=PRODUCT)
            self.assertEqual((e.exception.code, e.exception.status), ("busy", 503))

    def test_a_start_that_failed_says_why(self):
        with mock.patch.object(service.packs, "install", side_effect=SetupError("the disk is full", "Make room.")), \
                self.assertLogs("extractai", "ERROR"):
            ai = self.start(want=["product"], wait=False)
            end = time.time() + 5
            while ai.health()["status"] != "failed" and time.time() < end:
                time.sleep(0.02)
            with self.assertRaises(ExtractAIError) as e:
                ai.parse(html=PRODUCT)
        self.assertEqual((e.exception.code, e.exception.status), ("start_failed", 503))
        self.assertEqual(str(e.exception), "the service could not start: the disk is full Make room.")

    def test_many_pages_keep_their_order(self):
        ai = self.start("product")
        with mock.patch("extractai.reader.fetching.fetch") as fetch:
            fetch.side_effect = lambda url, *_: mock.Mock(html="<h1>%s</h1>" % url[-1], url=url, via="direct", ms=1, credits=None, warning=None)
            urls = ["https://example.com/%d" % i for i in range(6)]
            self.assertEqual([p["title"] for p in ai.parse_many(urls, type="product")], list("012345"))
        failed = list(ai.parse_many(["lamp"]))[0]
        self.assertEqual(failed.error.code, "bad_url")
        self.assertIsNone(failed.get("price"))


class Client(unittest.TestCase):
    def test_nobody_home(self):
        with self.assertRaises(ExtractAIError) as e:
            ExtractAI("http://127.0.0.1:9").parse("https://example.com/")
        self.assertEqual(e.exception.code, "unreachable")
        self.assertIn("extractai serve", str(e.exception))

    def test_settings_from_the_environment(self):
        with mock.patch.dict("os.environ", {"EXTRACTAI_URL": "http://box:9000/", "EXTRACTAI_API_KEY": "k"}):
            ai = ExtractAI()
        self.assertEqual((ai.base_url, ai.api_key), ("http://box:9000", "k"))


if __name__ == "__main__":
    unittest.main()
