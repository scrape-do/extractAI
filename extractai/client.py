"""The Python client. No dependencies; talks to `extractai serve` or the Docker image.

    ai = ExtractAI()
    page = ai.parse("https://shop.example.com/products/trail-runner")
    page.type               "product"
    page["price"]           89.95
    page.confidence         {"title": 0.99, "price": 0.97, ...}

    for page in ai.parse_many(urls):
        print(page.url, page.get("price"))
"""
from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, Iterator, List, Optional


class ExtractAIError(Exception):
    """`code` is stable, for programs: blocked, not_found, no_credits, model_not_installed, timeout, unreachable, ...
    `message` says what happened and `hint` what to do about it."""

    def __init__(self, code: str, message: str, hint: str = "", status: Optional[int] = None, credits: int = 0):
        super().__init__(message + (" " + hint if hint else ""))
        self.code, self.message, self.hint, self.status, self.credits = code, message, hint, status, credits


class Page:
    """One answer. page["price"] and page.get("price") read its fields."""

    def __init__(self, answer: Dict[str, Any]):
        self._answer = answer
        self.url: Optional[str] = answer.get("url")
        self.type: Optional[str] = answer.get("type")
        self.data: Dict[str, Any] = answer.get("data") or {}
        self.confidence: Dict[str, float] = answer.get("confidence") or {}
        self.meta: Dict[str, Any] = answer.get("meta") or {}
        self.source: Dict[str, Any] = answer.get("source") or {}
        self.error: Optional[ExtractAIError] = None

    def __getitem__(self, field: str) -> Any:
        if field not in self.data:
            raise KeyError("%r is not a field of this page (type: %s). It has: %s" % (field, self.type, ", ".join(self.data) or "none"))
        return self.data[field]

    def get(self, field: str, default: Any = None) -> Any:
        value = self.data.get(field)
        return default if value is None else value

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"url": self.url, "type": self.type, "data": self.data, "confidence": self.confidence,
                               "meta": self.meta}
        if self.error:
            out["error"] = {"code": self.error.code, "message": self.error.message}
        return out

    def __repr__(self) -> str:
        if self.error:
            return "<Page %s error=%s>" % (self.url, self.error.code)
        return "<Page %s %s>" % (self.type, self.url)


class ExtractAI:
    """base_url and api_key also come from EXTRACTAI_URL and EXTRACTAI_API_KEY."""

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None, timeout: float = 300):
        self.base_url = (base_url or os.environ.get("EXTRACTAI_URL") or "http://127.0.0.1:8080").rstrip("/")
        self.api_key = api_key or os.environ.get("EXTRACTAI_API_KEY")
        self.timeout = timeout

    def parse(self, url: Optional[str] = None, *, html: Optional[str] = None, type: str = "auto", render: bool = False,
              country: Optional[str] = None, residential: Optional[bool] = None, fetch: str = "auto",
              details: bool = False) -> Page:
        """Read one page: a url, or html you already have (then url only completes relative links)."""
        body: Dict[str, Any] = {"url": url, "html": html, "type": type, "render": render, "country": country,
                                "residential": residential, "fetch": fetch, "details": details}
        return Page(self._call("POST", "/v1/parse", {k: v for k, v in body.items() if v is not None}))

    def parse_many(self, urls: Iterable[str], *, workers: int = 4, **options: Any) -> Iterator[Page]:
        """Read many pages at once, in the order given. A page that failed has .error set; the others go on."""
        def one(url: str) -> Page:
            try:
                return self.parse(url, **options)
            except ExtractAIError as e:
                page = Page({"url": url})
                page.error = e
                return page
        with ThreadPoolExecutor(max_workers=workers) as threads:
            yield from threads.map(one, urls)

    def types(self) -> List[Dict[str, Any]]:
        """The page types, their fields and whether each is installed."""
        return self._call("GET", "/v1/types")["types"]

    def health(self) -> Dict[str, Any]:
        """{"status": "ready", ...}; also while the service is still loading."""
        return self._call("GET", "/healthz", ok=(200, 503))

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, ok: tuple = (200,)) -> Dict[str, Any]:
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(self.base_url + path, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                answer = json.loads(text)
            except ValueError:
                answer = {}
            if e.code in ok and answer:
                return answer
            error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            raise ExtractAIError(error.get("code", "http_%d" % e.code), error.get("message", "HTTP %d" % e.code),
                                 error.get("hint", ""), e.code, error.get("credits", 0)) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e):
                raise ExtractAIError("timeout", "no answer within %g seconds" % self.timeout) from None
            raise ExtractAIError("unreachable", "extractAI does not answer at %s." % self.base_url,
                                 "Start it with: extractai serve") from None
