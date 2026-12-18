"""A small client for scrape-ai's HTTP service (minimal/), shared by the guides in docs/stacks/. Standard library only.

    from scrape_ai_client import Client, record
    ai = Client()                                     # settings from the environment (below)
    answer = ai.parse(html, url, "news_article")      # POST /v1/parse
    row = record(answer, url)                         # one flat record per page, ready to store

Settings (environment variables):
  SCRAPE_AI_URL        http://127.0.0.1:8080  the service; with SCRAPE_AI_ENDPOINTS, the one for page types not listed
  SCRAPE_AI_ENDPOINTS  (empty)                one service per model: "news_article=http://article:8080,event=http://event:8080"
  SCRAPE_AI_TOKEN      (empty)                Bearer token, the service's SDOAI_API_TOKEN
  SCRAPE_AI_TIMEOUT    300                    seconds per request: a request also waits for the parses queued before it
  SCRAPE_AI_RETRIES    3                      extra tries for the errors in RETRY_STATUS and for connection errors
  SCRAPE_AI_MIN_CONF   0.8                    record(): fields under this confidence are listed for review (0.8 is
                                              the service's own bar, OVERLAP_MIN_CONF and REQUIRED_LAYA_CONF)

Retried: connection errors and timeouts, 429, 502, 504, and 503 while the models load. Not retried: 400 (bad body or
unknown page type), 401, 403, 413, 500, and 503 "no model serves X here" or "no model for X is installed here" (this
process does not serve that page type).
"""
import json
import os
import random
import time
import urllib.error
import urllib.request

RETRY_STATUS = {429, 502, 503, 504}


class ScrapeAIError(Exception):
    def __init__(self, status, detail, retryable):
        super().__init__(f"HTTP {status}: {detail}" if status else f"no answer: {detail}")
        self.status, self.detail, self.retryable = status, detail, retryable


def _endpoints(text):
    out = {}
    for pair in (text or "").split(","):
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k.strip()] = v.strip().rstrip("/")
    return out


class Client:
    def __init__(self, url=None, endpoints=None, token=None, timeout=None, retries=None):
        env = os.environ.get
        self.url = (url or env("SCRAPE_AI_URL") or "http://127.0.0.1:8080").rstrip("/")
        self.endpoints = endpoints if endpoints is not None else _endpoints(env("SCRAPE_AI_ENDPOINTS"))
        self.token = token if token is not None else env("SCRAPE_AI_TOKEN", "")
        self.timeout = float(timeout or env("SCRAPE_AI_TIMEOUT") or 300)
        self.retries = int(retries if retries is not None else env("SCRAPE_AI_RETRIES") or 3)

    def base(self, page_type):
        return self.endpoints.get(page_type, self.url)

    def parse(self, html, url, page_type, **extra):
        """POST /v1/parse. extra: use_markup; for listing_page also entity, engine, confidence, include_lids."""
        return self._post(page_type, "/v1/parse", {"page_type": page_type, "url": url, "html": html, **extra})

    def scrape(self, html, url, page_type="auto"):
        """POST /v1/scrape (the autoparser tier): a per-site parser answers once one is built; "auto" lets the
        service pick the page type (needs the router in that process)."""
        return self._post(page_type, "/v1/scrape", {"page_type": page_type, "url": url, "html": html})

    def healthz(self, page_type=None):
        try:
            with urllib.request.urlopen(self.base(page_type) + "/healthz", timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def wait_ready(self, page_type=None, timeout=600):
        """Block until /healthz answers 200 (models load in 10-50 s, longer on a CPU or a slow disk)."""
        end = time.time() + timeout
        while True:
            try:
                status, body = self.healthz(page_type)
                if status == 200:
                    return body
            except OSError:
                pass
            if time.time() > end:
                raise TimeoutError(f"{self.base(page_type)} not ready after {timeout} s")
            time.sleep(2)

    def _post(self, page_type, path, body):
        data = json.dumps(body).encode("utf-8")
        headers = {"content-type": "application/json"}
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        for attempt in range(self.retries + 1):
            try:
                req = urllib.request.Request(self.base(page_type) + path, data=data, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                raw = e.read()
                try:
                    body_err = json.loads(raw)            # "error" and "detail" (a service of before: one of them)
                    detail = body_err.get("error") or body_err.get("detail") or raw[:300].decode("utf-8", "replace")
                except (ValueError, AttributeError):
                    detail = raw[:300].decode("utf-8", "replace")
                loading = e.code == 503 and "loading" in str(detail)
                retryable = e.code in RETRY_STATUS and (e.code != 503 or loading)
                err = ScrapeAIError(e.code, detail, retryable)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                err = ScrapeAIError(None, f"{type(e).__name__}: {getattr(e, 'reason', e)}", True)
            if not err.retryable or attempt == self.retries:
                raise err
            time.sleep(min(30, 2 ** attempt) + random.random())


def record(answer, url=None, min_conf=None):
    """One flat record per page for storage: the values, where they came from, and what to review."""
    min_conf = float(min_conf if min_conf is not None else os.environ.get("SCRAPE_AI_MIN_CONF") or 0.8)
    meta = answer.get("metadata") or {}
    review = []
    if meta.get("page_type_mismatch"):
        review.append("page_type_mismatch")
    if answer.get("page_type") == "listing_page" or "lists" in (answer.get("data") or {}):
        conf = answer.get("confidence")                       # list pages: sure, likely, flagged or unrated
        if conf == "flagged":
            review.append("list_flagged")
    else:
        conf = meta.get("fieldConfidence") or {}
        review += [f"low:{k}" for k, v in sorted(conf.items()) if v is not None and v < min_conf]
    return {"url": url or meta.get("url"), "page_type": meta.get("page_type") or answer.get("page_type"),
            "model": meta.get("model"), "route": meta.get("route"), "data": answer.get("data"),
            "confidence": conf, "sources": meta.get("sources"), "review": review,
            "page_type_mismatch": meta.get("page_type_mismatch"), "ms": (meta.get("ms") or {}).get("total")}
