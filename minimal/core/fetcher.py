"""Fetch a page through Scrape.do (only when a request arrives without its HTML).

Trimmed from autoparser/core/fetcher.py: the demo's replay/record page cache is gone; a fetch is always live (one
Scrape.do call, `super=true` once more when the page looks blocked and SCRAPEDO_ESCALATE is on). The backend referee's
endpoint cache stays (data/cache/endpoints/): it keeps a parser build from paying twice for the same endpoint.
Credits: every Scrape.do response's `scrape.do-request-cost` header is added to data/credits.json.
The token is read from the environment or the .env file and never logged; errors pass through secrets_env.redact().
"""
import gzip
import hashlib
import json
import os
import re
import threading
import time

import httpx

from . import settings
from .secrets_env import redact, secret

API = "https://api.scrape.do/"
CACHE = os.path.join(settings.DATA, "cache")
CREDITS_FILE = os.path.join(settings.DATA, "credits.json")
BLOCKED = re.compile(r"captcha|access denied|robot check|are you a (?:human|robot)|px-captcha|cf-chl|verify you are human"
                     r"|unusual traffic|request unsuccessful|pardon our interruption", re.I)

_lock = threading.Lock()
_client = None


class FetchError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(redact(msg))
        self.status = status


def _http():
    global _client
    if _client is None:
        _client = httpx.Client(timeout=settings.get("FETCH_TIMEOUT_S"), follow_redirects=True)
    return _client


def credits_used():
    try:
        with open(CREDITS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"credits": 0, "requests": 0}


def _add_credits(cost):
    with _lock:
        c = credits_used()
        c["credits"] = c.get("credits", 0) + cost
        c["requests"] = c.get("requests", 0) + 1
        os.makedirs(settings.DATA, exist_ok=True)
        with open(CREDITS_FILE, "w", encoding="utf-8") as f:
            json.dump(c, f)


def scrapedo_get(url, extra=None):
    """One Scrape.do call. Returns (status, body, cost). Never raises with the token in the message."""
    token = secret("SCRAPE_DO_TOKEN")
    if not token:
        raise FetchError("SCRAPE_DO_TOKEN not found in the environment or .env file")
    params = {"token": token, "url": url, **settings.get("SCRAPEDO_PARAMS"), **(extra or {})}
    try:
        r = _http().get(API, params=params)
    except httpx.HTTPError as e:
        raise FetchError(f"Scrape.do request failed: {type(e).__name__}: {e}") from None
    cost = int(r.headers.get("scrape.do-request-cost", "0") or 0)
    _add_credits(cost)
    return r.status_code, r.text, cost


def is_blocked(status, body):
    return status != 200 or len(body) < 2000 or (len(body) < 60000 and bool(BLOCKED.search(body)))


def fetch(url):
    """-> {"html", "source": "live", "status", "cost", "ms", "level"}; raises FetchError."""
    t0 = time.time()
    levels = [("plain", None)] + ([("super", {"super": "true"})] if settings.get("SCRAPEDO_ESCALATE") else [])
    total, status, body = 0, None, ""
    for name, extra in levels:
        status, body, cost = scrapedo_get(url, extra)
        total += cost
        if not is_blocked(status, body):
            return {"html": body, "source": "live", "status": status, "cost": total, "level": name,
                    "ms": int((time.time() - t0) * 1000)}
        if status in (404, 410) and not BLOCKED.search(body or ""):
            break  # a dead page: escalating only burns credits
    raise FetchError(f"blocked or failed (HTTP {status}, {len(body)} bytes)", status=status or 502)


EP_CACHE = os.path.join(CACHE, "endpoints")
_ep_lock = threading.Lock()


def _ep_file(url):
    return os.path.join(EP_CACHE, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json.gz")


def fetch_endpoint(url, live=True):
    """A site's public JSON endpoint (backend referee): endpoint cache first, then one plain Scrape.do GET when live.
    Never raises. -> {"status", "json" (parsed or None), "source": cache|live|miss|error, "cost", "error"}
    Cache: data/cache/endpoints/<sha1(url)>.json.gz + index.jsonl (also 404s, so a replay never asks twice)."""
    path = _ep_file(url)
    if os.path.exists(path):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                rec = json.load(f)
            return {"status": rec.get("status"), "json": rec.get("json"), "source": "cache", "cost": 0, "error": None}
        except (OSError, ValueError):
            pass
    if not live:
        return {"status": None, "json": None, "source": "miss", "cost": 0, "error": None}
    try:
        status, body, cost = scrapedo_get(url)
    except FetchError as e:
        return {"status": None, "json": None, "source": "error", "cost": 0, "error": str(e)}
    try:
        data = json.loads(body) if status == 200 else None
    except ValueError:
        data = None
    if status in (200, 404, 410):
        os.makedirs(EP_CACHE, exist_ok=True)
        with _ep_lock:
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump({"url": url, "status": status, "json": data, "ts": time.time()}, f)
            with open(os.path.join(EP_CACHE, "index.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"url": url, "file": os.path.basename(path), "status": status, "cost": cost,
                                    "ts": time.time()}) + "\n")
    return {"status": status, "json": data, "source": "live", "cost": cost,
            "error": None if data is not None else f"HTTP {status}, not JSON" if status == 200 else f"HTTP {status}"}


def account_info():
    """Scrape.do /info: remaining credits etc. (no secret in the result)."""
    token = secret("SCRAPE_DO_TOKEN")
    r = _http().get(API + "info", params={"token": token})
    try:
        return r.json()
    except ValueError:
        return {"status": r.status_code}
