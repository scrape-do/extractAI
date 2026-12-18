"""Local HTTP service around the Laya engine.  POST /parse  {html, url, memory?, question?}  GET /health
Started by server.mjs; port SCRAPE_AI_LAYA_PORT (default 8766)."""
import json
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import engine  # noqa: E402

LOCK = threading.Lock()  # one model, one request at a time
PORT = int(os.environ.get("SCRAPE_AI_LAYA_PORT", "8766"))


class H(BaseHTTPRequestHandler):
    def _send(self, code, body):
        b = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            import torch
            return self._send(200, {"ok": True, "device": "cuda" if torch.cuda.is_available() else "cpu",
                                    "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
                                    "loaded": engine._router is not None, "checkpoint": engine.MODEL})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/parse":
            return self._send(404, {"error": "not found"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            with LOCK:
                out = engine.parse(req["html"], req["url"], memory=req.get("memory"), question=req.get("question"), verify=bool(req.get("verify")))
            self._send(200, out)
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    with LOCK:
        engine.router()  # load weights before taking traffic
    print(f"laya service on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
