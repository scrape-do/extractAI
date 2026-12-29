"""An MCP server on standard input and output, so AI agents can read web pages with extractAI.

    {"mcpServers": {"extractai": {"command": "extractai", "args": ["mcp"]}}}

It speaks the current protocol (2026-07-28, no handshake) and the earlier ones that begin with `initialize`. It uses a
running `extractai serve` when there is one; otherwise it loads the models itself at the first page and lets them go
again when nobody asked for a while.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from . import __version__, config, packs, runtime
from .client import ExtractAIError
from .fetch import FetchError
from .page_types import NAMES, TYPES
from .pool import Pool, ReadError

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
SERVER = {"name": "extractai", "title": "extractAI", "version": __version__}
GUIDE = ("Use read_page when you need facts from a web page (price, address, salary, dates, search results): it returns "
         "clean JSON and costs no model tokens for the HTML. A confidence under 0.5 means: check the page yourself.")
IDLE_MINUTES = 15
TOOLS: List[Dict[str, Any]] = [
    {"name": "read_page", "title": "Read a web page",
     "description": "Open a web page and return its data as JSON: products, list pages, articles, job ads, homes, vehicles, "
                    "hotels, businesses, events, discussions and reviews. Values are picked from the page, never written. "
                    "null means the page does not show it, a confidence under 0.5 means the value may be the wrong one. "
                    "Other pages, such as documentation, have type null: read those another way.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "url": {"type": "string", "description": "The address of the page"},
             "type": {"type": "string", "enum": ["auto", *NAMES], "default": "auto",
                      "description": "The page type, when you know it. auto detects it."},
             "render": {"type": "boolean", "default": False,
                        "description": "Open the page in a real browser first. Try this when the answer is empty. Needs Scrape.do."},
             "country": {"type": "string", "description": "Open the page from this country, two letters such as us. Needs Scrape.do."},
             "html": {"type": "string", "description": "The HTML, when you already have it. Nothing is downloaded then."}},
         "required": ["url"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    {"name": "page_types", "title": "Page types",
     "description": "The page types extractAI reads, the fields of each, and which are installed here.",
     "inputSchema": {"type": "object", "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


class Reader:
    def __init__(self) -> None:
        self.pool: Optional[Pool] = None
        self.used = time.time()
        self.lock = threading.Lock()

    def page(self, a: Dict[str, Any]) -> Dict[str, Any]:
        from .cli import _service
        cfg = config.load()
        service = _service(cfg)
        if service:
            return service.parse(a["url"], html=a.get("html"), type=a.get("type", "auto"), render=bool(a.get("render")),
                                 country=a.get("country"), fetch=cfg["fetch"]).to_dict()
        if runtime.engine_missing() or not packs.installed():
            raise ReadError("not_set_up", "extractAI is not set up on this computer yet", "Run: extractai setup")
        from .reader import read
        with self.lock:
            if self.pool is None:
                self.pool = Pool()
                threading.Thread(target=self._let_go, daemon=True).start()
            pool, self.used = self.pool, time.time()
        try:
            return read(pool, a["url"], a.get("html"), a.get("type", "auto"), cfg["fetch"], bool(a.get("render")), None,
                        a.get("country"), False, cfg["timeout"])
        finally:
            self.used = time.time()

    def _let_go(self) -> None:
        while True:
            time.sleep(30)
            with self.lock:
                if self.pool and time.time() - self.used > IDLE_MINUTES * 60:
                    self.pool.close()
                    self.pool = None
                    return

    def close(self) -> None:
        if self.pool:
            self.pool.close()


def call(reader: Reader, name: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """A tools/call result. A page that cannot be read is an answer the agent can act on, not a protocol error."""
    try:
        if name == "page_types":
            answer: Any = [{"type": t.name, "reads": t.reads, "fields": [*t.fields, *config.own_fields(t.name)],
                            "installed": packs.is_installed(t.name)}
                           for t in TYPES]
        elif not isinstance(a.get("url"), str):
            raise ReadError("bad_request", "url is missing")
        else:
            answer = reader.page(a)
        return {"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}], "isError": False}
    except (ReadError, FetchError, ExtractAIError, config.SetupError) as e:
        text = "%s: %s" % (getattr(e, "code", "setup"), e.message) + (". " + e.hint if e.hint else "")
    except ValueError as e:
        text = str(e)
    return {"content": [{"type": "text", "text": text}], "isError": True}


def answer(reader: Reader, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The reply to one JSON-RPC message, None for a notification."""
    number, method = message.get("id"), message.get("method")
    params = message.get("params") or {}
    if number is None or method is None:
        return None

    def error(code: int, text: str, data: Any = None) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": number, "error": {"code": code, "message": text, **({"data": data} if data else {})}}

    def result(body: Dict[str, Any], cache: bool = False) -> Dict[str, Any]:
        if modern:
            body = {"resultType": "complete", **body, "_meta": {"io.modelcontextprotocol/serverInfo": SERVER}}
            if cache:
                body.update(ttlMs=3600000, cacheScope="private")
        return {"jsonrpc": "2.0", "id": number, "result": body}
    asked = (params.get("_meta") or {}).get(VERSION_KEY)
    modern = asked is not None or method == "server/discover"
    if asked is not None and asked != MODERN:
        return error(-32022, "Unsupported protocol version", {"supported": [MODERN], "requested": asked})
    if method == "server/discover":
        return result({"supportedVersions": [MODERN], "capabilities": {"tools": {}}, "instructions": GUIDE}, cache=True)
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return result({"protocolVersion": wanted if wanted in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                       "serverInfo": SERVER, "instructions": GUIDE})
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": TOOLS}, cache=True)
    if method == "tools/call":
        if params.get("name") not in [t["name"] for t in TOOLS]:
            return error(-32602, "Unknown tool: %s" % params.get("name"))
        return result(call(reader, params["name"], params.get("arguments") or {}))
    return error(-32601, "Method not found: %s" % method)


def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)                                   # only protocol messages may reach standard output
    sys.stdout = sys.stderr
    writing, reader = threading.Lock(), Reader()

    def handle(message: Any) -> None:
        try:
            reply = answer(reader, message) if isinstance(message, dict) else None
        except Exception as e:                      # noqa: BLE001 (the client must get a reply)
            reply = {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32603, "message": "%s: %s" % (type(e).__name__, e)}}
        if reply:
            with writing:
                out.write(json.dumps(reply, ensure_ascii=False) + "\n")
                out.flush()
    running: List[threading.Thread] = []
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except ValueError:
            with writing:
                out.write('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n')
                out.flush()
            continue
        if isinstance(message, dict) and message.get("method") == "tools/call":     # a page takes time: do not block
            thread = threading.Thread(target=handle, args=(message,), daemon=True)
            thread.start()
            running = [t for t in running if t.is_alive()] + [thread]
        else:
            handle(message)
    for thread in running:                          # the client closed the input: finish what it asked for
        thread.join(timeout=30)
    reader.close()
    return 0
