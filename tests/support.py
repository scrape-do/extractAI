"""Shared pieces: a throwaway home folder with pretend models, and a small web server."""
import contextlib
import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from extractai import packs, pool

PRODUCT = '<html><body data-kind="ecommerce_product"><h1>Halden Desk Lamp</h1><p>$89.95</p></body></html>'


class HomeCase(unittest.TestCase):
    """Every test gets its own empty home folder and none of the user's settings or tokens."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("EXTRACTAI_", "SCRAPE_", "NO_COLOR"))}
        for patch in (mock.patch.dict(os.environ, {**clean, "EXTRACTAI_HOME": str(self.home), "EXTRACTAI_DEVICE": "cpu"}, clear=True),
                      mock.patch("extractai.config._env_file", side_effect=self._own_env_only),
                      mock.patch.object(pool, "WORKER", [sys.executable, str(Path(__file__).with_name("fake_worker.py"))])):
            patch.start()
            self.addCleanup(patch.stop)

    def _own_env_only(self, path, name, _real=__import__("extractai.config", fromlist=["x"])._env_file):
        return _real(path, name) if self.home in Path(path).parents else None

    def pretend(self, *names):
        """Put a folder in place that counts as an installed model."""
        for name in names:
            where = packs.folder(name)
            where.mkdir(parents=True, exist_ok=True)
            (where / "model.bin").write_bytes(b"x")
            (where / "SHA256SUMS").write_text("0" * 64 + "  model.bin\n", encoding="utf-8")


@contextlib.contextmanager
def website(answer):
    """answer(path, headers) -> (status, headers, body). Yields the address and the list of requests it saw."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            status, headers, body = answer(self.path, self.headers)
            self.send_response(status)
            for k, v in headers.items():
                if v is not None:                   # None: a header this server leaves out
                    self.send_header(k, v)
            if "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(body)

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()
