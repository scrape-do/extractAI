"""One page from start to finish: get the HTML, detect the type, read the fields. Used by the command line, the HTTP
service and the MCP server, so all three give the same answer.

    {
      "url": "https://...",
      "type": "product",
      "data": {"title": "...", "price": 89.95, ...},
      "confidence": {"title": 0.99, "price": 0.97, ...},
      "meta": {"fetched_with": "scrape.do", "credits": 1, "fetch_ms": 900, "read_ms": 700, ...}
    }
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Union

from . import fetch as fetching
from .page_types import AUTO, resolve
from .pool import Pool

NO_URL = "https://unknown.invalid/"             # the models want an address; a file may not have one
UNSURE = 0.75                                   # on about 70 real pages: 3 of 7 types wrong under this, 2 wrong above it
A_PAGE = {"article": "an article", "event": "an event"}


def read(pool: Pool, url: Optional[str] = None, html: Optional[str] = None, page_type: str = AUTO, fetch: str = "auto",
         render: bool = False, residential: Union[bool, None] = None, country: Optional[str] = None,
         details: bool = False, timeout: int = 120, allow_private: bool = False) -> Dict[str, Any]:
    """Raises pool.ReadError or fetch.FetchError; both have .code, .message and .hint. ValueError: unknown page type."""
    page_type = resolve(page_type)
    meta: Dict[str, Any] = {}
    if html is None:
        if not url:
            raise fetching.FetchError("bad_request", "send a url, or the html of a page")
        got = fetching.fetch(url, fetch, render, residential, country, timeout, allow_private)
        html, url = got.html, got.url
        meta.update(fetched_with=got.via, fetch_ms=got.ms)
        if got.credits is not None:
            meta["credits"] = got.credits
        if got.warning:
            meta["warning"] = got.warning
    elif not html.strip():
        raise fetching.FetchError("bad_request", "the page is empty", "If curl downloaded it, add -L: then it follows redirects.")
    answer = pool.read(html, url or NO_URL, page_type)
    meta.update(answer["meta"])
    confidence = {k: round(v, 3) for k, v in answer["confidence"].items() if isinstance(v, (int, float))}
    result = {"url": url, "type": answer["type"], "data": answer["data"], "confidence": confidence, "meta": meta}
    if answer["type"] is None:
        meta["note"] = "This page is none of the 11 page types extractAI reads."
    elif (meta.get("type_confidence") or 1) < UNSURE and "warning" not in meta:
        meta["warning"] = "Not sure that this is %s page. Name the type if you know it%s." % (
            A_PAGE.get(answer["type"], "a " + answer["type"]), "" if url else ", or say which address the page came from")
    if details:
        result["source"] = {k: origin(v) for k, v in answer["source"].items() if v is not None}
    return result


def origin(source: Any) -> str:
    """Where a value came from, in the words of the docs. The engine's own notes are finer (laya:0.97, agree:0.99)."""
    note = str(source).split(":")[0]
    if note == "laya-fill":                         # the model found none convincing: its best candidate for a main field
        return "guess"
    return {"laya": "model", "model": "model", "agree": "both", "structured": "page data"}.get(note.split("-")[0], "rule")
