import contextlib
import csv
import io
import json
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

from extractai import ExtractAIError, cli, config, fetch, packs, runtime, show, wizard

from .support import PRODUCT, HomeCase


class Cli(HomeCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(runtime, "engine_missing", lambda: []), mock.patch.object(cli, "_running", lambda cfg: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        fake_in = io.TextIOWrapper(io.BytesIO(stdin.encode()), encoding="utf-8")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", fake_in):
            try:
                code = cli.main(list(args))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def file(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    # -- reading pages

    def test_a_saved_page(self):
        self.pretend("product")
        code, out, _ = self.run_cli("parse", self.file("lamp.html", PRODUCT), "--url", "https://shop.example.com/lamp")
        answer = json.loads(out)
        self.assertEqual((code, answer["type"], answer["data"]["price"], answer["url"]), (0, "product", 89.95, "https://shop.example.com/lamp"))

    def test_a_page_through_a_pipe(self):
        self.pretend("product")
        code, out, _ = self.run_cli("parse", "-", stdin=PRODUCT)
        self.assertEqual((code, json.loads(out)["data"]["title"]), (0, "Halden Desk Lamp"))

    def test_an_empty_page_through_a_pipe(self):
        self.pretend("product")
        code, out, _ = self.run_cli("parse", "-", stdin="\n")
        self.assertEqual((code, json.loads(out)["error"]["message"]), (1, "the page is empty"))

    def test_a_folder_becomes_a_table(self):
        self.pretend("product")
        for i in range(3):
            self.file("pages/%d.html" % i, "<h1>Nr %d</h1>" % i)
        code, _, err = self.run_cli("parse", str(self.home / "pages"), "--out", str(self.home / "out.csv"))
        self.assertEqual(code, 0, err)
        rows = list(csv.DictReader(io.StringIO((self.home / "out.csv").read_text(encoding="utf-8-sig"))))
        self.assertEqual([r["title"] for r in rows], ["Nr 0", "Nr 1", "Nr 2"])
        self.assertIn("3 pages read, 0 failed", err)

    def test_one_failed_page_does_not_stop_the_others(self):
        self.pretend("product")

        def opened(url, *_, **__):
            if "bad" in url:
                raise fetch.FetchError("blocked", "the site refused")
            return fetch.Fetched("<h1>ok</h1>", url, "direct", None, 1, None)
        with mock.patch("extractai.reader.fetching.fetch", opened):
            code, _, _ = self.run_cli("parse", self.file("urls.txt", "https://example.com/1\n\n# a note\nhttps://example.com/bad\nhttps://example.com/2\n"),
                                      "--out", str(self.home / "out.jsonl"))
        answers = [json.loads(x) for x in (self.home / "out.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([a.get("error", {}).get("code") for a in answers], [None, "blocked", None])
        self.assertEqual(code, 1)

    def test_where_the_answers_go_is_checked_before_the_first_page(self):
        self.pretend("product")
        (self.home / "folder.csv").mkdir()
        for name, words in (("out.xlsx", "ends in .csv, .json or .jsonl"), ("nowhere/out.csv", "does not exist"), ("folder.csv", "cannot be written")):
            with self.subTest(name), mock.patch("extractai.reader.fetching.fetch") as opened:
                code, _, err = self.run_cli("parse", "https://example.com/1", "--out", str(self.home / name))
                self.assertEqual((code, opened.call_count), (2, 0))
                self.assertIn(words, err)

    def many(self, answer, *more):
        """Read https://example.com/0 to /5, one after the other. `answer`: number of the page -> HTML, or an exception."""
        def opened(url, *_, **__):
            got = answer(int(url.rsplit("/", 1)[1]))
            if isinstance(got, BaseException):
                raise got
            return fetch.Fetched(got, url, "direct", None, 1, None)
        links = self.file("urls.txt", "".join("https://example.com/%d\n" % i for i in range(6)))
        with mock.patch("extractai.reader.fetching.fetch", opened):
            code, _, err = self.run_cli("parse", links, "--out", str(self.home / "out.csv"), "--workers", "1", *more)
        left = self.home / "out.left.txt"
        return code, err, left.read_text(encoding="utf-8").split() if left.exists() else None

    def rows(self, name="out.csv"):
        return list(csv.DictReader(io.StringIO((self.home / name).read_text(encoding="utf-8-sig"))))

    def test_addresses_worth_another_try_are_kept(self):
        self.pretend("product")
        bad = {1: fetch.FetchError("blocked", "the site refused"), 4: fetch.FetchError("not_found", "the page does not exist")}
        code, err, left = self.many(lambda n: bad.get(n, "<h1>ok</h1>"))
        self.assertEqual((code, left), (1, ["https://example.com/1"]))
        self.assertIn("4 pages read, 2 failed", err)
        self.assertIn("Worth another try: 1 address, saved in", err)
        self.assertEqual([r["error"] for r in self.rows()], ["", "the site refused", "", "", "the page does not exist", ""])

    def test_nothing_is_left_when_every_page_was_read(self):
        self.pretend("product")
        code, err, left = self.many(lambda n: "<h1>ok</h1>")
        self.assertEqual((code, left), (0, None), err)

    def test_stopping_keeps_what_was_read(self):
        self.pretend("product")
        code, err, left = self.many(lambda n: KeyboardInterrupt() if n == 2 else "<h1>Nr %d</h1>" % n)
        self.assertEqual((code, left), (130, ["https://example.com/%d" % n for n in (2, 3, 4, 5)]))
        self.assertIn("Stopped. 2 pages read, 0 failed", err)
        self.assertIn("Not read yet: 4 addresses", err)
        self.assertEqual([r["title"] for r in self.rows()], ["Nr 0", "Nr 1"])

    def test_the_rest_does_not_replace_what_was_read_before(self):
        self.pretend("product")
        self.many(lambda n: fetch.FetchError("blocked", "refused") if n == 1 else "<h1>first</h1>")
        rest = str(self.home / "out.left.txt")
        with mock.patch("extractai.reader.fetching.fetch", return_value=fetch.Fetched("<h1>second</h1>", "https://example.com/1", "direct", None, 1, None)):
            code, _, err = self.run_cli("parse", rest, "--out", str(self.home / "out.csv"))
            self.assertEqual(code, 2)
            self.assertIn("--out %s" % (self.home / "out-2.csv"), err)
            self.assertEqual(self.run_cli("parse", rest, "--out", str(self.home / "out-2.csv"))[0], 0)
        self.assertEqual([len(self.rows()), self.rows("out-2.csv")[0]["title"]], [6, "second"])

    def test_a_file_that_is_opened_in_excel_meanwhile(self):
        self.pretend("product")
        real = Path.write_text

        def locked(path, *a, **k):
            if path.name == "out.csv":
                raise PermissionError(13, "Permission denied")
            return real(path, *a, **k)
        with mock.patch.object(Path, "write_text", locked):
            code, err, _ = self.many(lambda n: "<h1>ok</h1>")
        self.assertEqual((code, len(self.rows("out-2.csv"))), (0, 6))
        self.assertIn("out-2.csv", err)

    def test_the_table_names_values_the_model_is_unsure_of(self):
        text = show.as_csv([{"url": "https://example.com/1", "type": "product", "data": {"title": "Lamp", "price": 5, "brand": None, "sku": "A1"},
                             "confidence": {"title": 0.99, "price": 0.31, "brand": 0.2, "sku": 0.4}},
                            {"url": "https://example.com/2", "type": None, "data": {}, "error": {"code": "blocked", "message": "refused"}},
                            {"url": "https://example.com/3", "type": "article", "data": {"title": "News", "author": "Ana"}, "confidence": {"title": 0.9}}])
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ["url", "type", "title", "price", "brand", "sku", "author", "unsure", "error"])
        self.assertEqual([r[-2:] for r in rows[1:]], [["price, sku", ""], ["", "refused"], ["", ""]])

    def test_the_table_has_a_row_for_every_page(self):
        """Also for one without items, and one that is none of the types. Items have addresses of their own."""
        text = show.as_csv([{"url": "https://example.com/1", "type": "list", "data": {"items": [{"title": "Lamp", "url": "https://example.com/lamp"}]}},
                            {"url": "https://example.com/2", "type": "list", "data": {"items": []}, "meta": {}},
                            {"url": "https://example.com/3", "type": None, "data": {}, "meta": {"note": "none of the types"}},
                            {"url": "https://example.com/4", "type": "article", "data": {"title": "News"}, "meta": {"warning": "Not sure"}}])
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["page_url"][-1] for r in rows], list("1234"))
        self.assertEqual([r["url"] for r in rows], ["https://example.com/lamp", "", "", ""])
        self.assertEqual([r["note"] for r in rows], ["", "no items found", "none of the types", "Not sure"])

    def test_list_pages_give_a_row_per_item(self):
        self.pretend("list")
        self.run_cli("parse", self.file("a.html", "x"), "--type", "list", "--out", str(self.home / "out.csv"))
        rows = list(csv.DictReader(io.StringIO((self.home / "out.csv").read_text(encoding="utf-8-sig"))))
        self.assertEqual([(r["position"], r["title"], r["price"]) for r in rows], [("1", "One", "5"), ("2", "Two", "")])

    def test_an_address_without_https(self):
        self.assertEqual(cli._pages(["example.com/lamp"], None), [("https://example.com/lamp", None)])

    def test_a_list_of_addresses_is_known_by_its_content(self):
        want = [("https://example.com/1", None), ("https://example.com/2", None)]
        lines = "https://example.com/1\r\n# a note\r\nhttps://example.com/2\r\n"
        for name, raw in (("urls.txt", b"example.com/1\n\n  example.com/2"), ("urls", lines.encode()), ("urls.csv", lines.encode("utf-8-sig")),
                          ("powershell.txt", lines.encode("utf-16"))):
            with self.subTest(name):
                (self.home / name).write_bytes(raw)
                self.assertEqual(cli._pages([str(self.home / name)], None), want)
        with self.assertRaises(config.SetupError) as e:
            cli._pages([self.file("table.csv", "name,link\nLamp,https://example.com/1\n")], None)
        self.assertIn("one address per line", e.exception.hint)

    def test_something_unexpected_is_an_answer_too(self):
        self.pretend("product")
        code, err, left = self.many(lambda n: RuntimeError("boom") if n == 1 else "<h1>ok</h1>")
        self.assertEqual((code, left), (1, ["https://example.com/1"]), err)
        self.assertEqual([r["error"] for r in self.rows()], ["", "RuntimeError: boom", "", "", "", ""])

    def test_what_a_failed_page_cost(self):
        self.pretend("product")
        with mock.patch("extractai.reader.fetching.fetch", side_effect=fetch.FetchError("blocked", "refused", credits=10)):
            _, out, _ = self.run_cli("parse", "https://example.com/1", "--json")
        self.assertEqual(json.loads(out)["error"], {"code": "blocked", "message": "refused", "credits": 10})

    def test_mistakes_get_a_sentence_not_a_traceback(self):
        for args, words in ((("parse", "nothing-here"), "is not a web address"), (("parse", "https://example.com/", "--type", "recipe"), "recipe"),
                            (("models", "add"), "which one"), (("parse", self.file("a.html", PRODUCT)), "no model is installed"),
                            (("setup",), "not a terminal")):
            with self.subTest(args):
                code, out, err = self.run_cli(*args)
                self.assertNotEqual(code, 0)
                self.assertIn(words, out + err)
                self.assertNotIn("Traceback", out + err)

    # -- models and token

    def test_adding_a_second_type_brings_the_detector(self):
        self.pretend("product")
        added = []
        with mock.patch.object(packs, "install", lambda name, bar=None: (added.append(name), self.pretend(name))):
            code, out, _ = self.run_cli("models", "add", "job")
        self.assertEqual((code, added), (0, ["job", "router"]))
        self.assertIn("detector", out)
        self.assertEqual(config.load()["types"], ["product", "job"])

    def test_removing_one(self):
        self.pretend("product", "job")
        self.assertEqual(self.run_cli("models", "remove", "job")[0], 0)
        self.assertEqual(packs.installed(), ["product"])

    def test_the_token_is_checked_saved_and_never_shown(self):
        with mock.patch.object(fetch, "account", return_value={"credits_left": 900, "credits_month": 1000, "concurrency": 5}):
            code, out, err = self.run_cli("token", "--stdin", stdin="abc123secret\n")
            self.assertEqual(code, 0, err)
            self.assertEqual(config.token(), "abc123secret")
            _, doctor, _ = self.run_cli("doctor")
        self.assertNotIn("abc123secret", out + err + doctor)
        self.assertIn("900 credits", doctor)
        if os.name != "nt":
            self.assertEqual((self.home / ".env").stat().st_mode & 0o777, 0o600)
        self.run_cli("token", "--remove")
        self.assertIsNone(config.token())

    # -- the service on this computer

    def test_a_service_with_a_key_of_its_own_is_left_alone(self):
        service = mock.Mock(base_url="http://127.0.0.1:8080")
        with mock.patch.object(cli, "_running", lambda cfg: service):
            self.assertIs(cli._service({}), service)
            service.types.side_effect = ExtractAIError("unauthorized", "this service needs its API key")
            self.assertIsNone(cli._service({}))
            self.assertIn("set EXTRACTAI_API_KEY here too", self.run_cli("doctor")[1])

    def test_a_port_from_kubernetes_is_not_ours(self):
        """It sets EXTRACTAI_PORT by itself when a service in the cluster is called extractai."""
        with mock.patch.dict(os.environ, {"EXTRACTAI_PORT": "tcp://10.0.0.7:80"}):
            self.assertEqual(config.load()["port"], 8080)
        with mock.patch.dict(os.environ, {"EXTRACTAI_PORT": "9000"}):
            self.assertEqual(config.load()["port"], 9000)

    def test_updating_keeps_the_folder(self):
        self.assertTrue(cli._installer(self.home, True).startswith('$env:EXTRACTAI_HOME = "%s"; irm https://' % self.home))
        self.assertTrue(cli._installer(self.home, False).endswith('install.sh | EXTRACTAI_HOME="%s" bash' % self.home))
        for powershell in (True, False):
            self.assertNotIn("EXTRACTAI_HOME", cli._installer(Path.home() / ".extractai", powershell))
        self.assertIn("pip install --upgrade", self.run_cli("update")[1])
        (self.home / "install.json").write_text("{}", encoding="utf-8")
        self.assertIn(cli._installer(self.home, os.name == "nt"), self.run_cli("update")[1])

    def test_the_first_request_shown_has_the_key_only_when_there_is_one(self):
        for powershell, start in ((False, "curl "), (True, "(irm ")):
            for key in (False, True):
                line = cli._example("http://127.0.0.1:8080", key, powershell)
                self.assertTrue(line.startswith(start + "http://127.0.0.1:8080/v1/parse"))
                self.assertEqual("Authorization" in line, key)

    def test_a_taken_port_is_noticed(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            with self.assertRaises(config.SetupError) as e:
                cli._check_port("127.0.0.1", s.getsockname()[1])
        self.assertIn("taken", e.exception.message)

    def test_a_port_that_was_just_closed_is_free(self):
        server = socket.socket()
        if os.name != "nt":
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)        # as uvicorn does
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port))
        server.accept()[0].close()                  # the service hangs up first, so its side stays in TIME_WAIT
        client.close()
        server.close()
        cli._check_port("127.0.0.1", port)

    def test_an_address_of_another_computer(self):
        with self.assertRaises(config.SetupError) as e:
            cli._check_port("192.0.2.1", 8080)
        self.assertIn("not an address of this computer", e.exception.message)


class Setup(HomeCase):
    def test_unattended(self):
        steps = []
        with mock.patch.object(runtime, "install_engine", lambda device, bar=None: steps.append(device)), \
                mock.patch.object(packs, "install", lambda name, bar=None: (steps.append(name), self.pretend(name))), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = wizard.run(types="product,job", device="cpu", yes=True)
        self.assertEqual((code, steps), (0, ["cpu", "product", "job", "router"]), out.getvalue())
        self.assertEqual(config.load()["types"], ["product", "job"])
        self.assertIn("extractAI is ready", out.getvalue())

    def test_uninstall_leaves_what_is_not_ours(self):
        for by_installer in (False, True):
            with self.subTest(by_installer=by_installer):
                self.pretend("product")
                config.save(types=["product"])
                if by_installer:
                    (self.home / "install.json").write_text("{}", encoding="utf-8")
                (self.home / "my-notes.txt").write_text("keep me", encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(wizard.uninstall(yes=True), 0)
                self.assertEqual([p.name for p in self.home.iterdir()], ["my-notes.txt"])
                self.assertEqual("pip uninstall extractai" in out.getvalue(), not by_installer)

    def test_uninstall_on_windows_deletes_the_token_at_once(self):
        """The running program stays until the user pastes a command. That command names nothing that is not ours."""
        for others in (False, True):
            with self.subTest(others=others):
                self.pretend("product")
                config.save_token("abc123")
                (self.home / "venv").mkdir(exist_ok=True)
                if others:
                    (self.home / "my-notes.txt").write_text("keep me", encoding="utf-8")
                out = io.StringIO()
                with contextlib.redirect_stdout(out), mock.patch.object(wizard, "_locked", return_value=True):
                    self.assertEqual(wizard.uninstall(yes=True), 0)
                self.assertEqual({p.name for p in self.home.iterdir()}, {"venv", "my-notes.txt"} if others else {"venv"})
                self.assertIn('"%s"' % (self.home / "venv" if others else self.home), out.getvalue())


class Installers(unittest.TestCase):
    """Both installers must fetch the same version with the same checksum."""

    def test_they_agree(self):
        root = Path(__file__).resolve().parent.parent
        sh, ps = (root / "install.sh").read_text(encoding="utf-8"), (root / "install.ps1").read_text(encoding="utf-8")
        from extractai import __version__

        def value(text, name):
            line = next(ln for ln in text.splitlines() if ln.strip().startswith((name + "=", "$" + name + " =")))
            return line.split("=", 1)[1].strip().strip("\"'")
        self.assertEqual((value(sh, "VERSION"), value(ps, "Version")), (__version__, __version__))
        self.assertEqual(value(sh, "WHEEL_SHA256"), value(ps, "WheelSha256"))
        self.assertEqual(value(sh, "UV_VERSION"), value(ps, "UvVersion"))
        self.assertNotIn("\r", sh)


if __name__ == "__main__":
    unittest.main()
