"""Getting the HTML of a page: through Scrape.do, or with a plain request from this machine.

extractAI reads HTML; it does not care where the HTML comes from. This file is the only place that touches the network
for a page, and it is skipped when the caller sends the HTML along.

Scrape.do (needs a token): opens the page from another address, retries, runs JavaScript when asked. The first try is
the cheapest kind of request; only a blocked page is tried again through residential and mobile addresses.
Direct: one plain request that says who is asking. Many shops refuse those.
"""
from __future__ import annotations

import gzip
import http.client
import ipaddress
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Dict, NamedTuple, Optional, Tuple, Union

from . import config

API = "https://api.scrape.do/"
AGENT = "Mozilla/5.0 (compatible; extractAI/1.0; +https://aiwebscraping.com)"
MAX_BYTES = 25 * 1024 ** 2
CUT = "the connection was cut halfway"
FREE_TOKEN = "Get a free Scrape.do token at https://dashboard.scrape.do/signup, then run: extractai token"
_WALL = re.compile(r"captcha|access denied|robot check|are you a (?:human|robot)|px-captcha|cf-chl|verify you are human"
                   r"|unusual traffic|request unsuccessful|pardon our interruption", re.I)
_TAGS = re.compile(r"<(script|style|noscript|template|svg)\b.*?</\1\s*>|<!--.*?-->|<[^>]+>", re.I | re.S)


class FetchError(Exception):
    """`code` is stable (for programs), the message and the hint are for people."""

    def __init__(self, code: str, message: str, hint: str = "", status: Optional[int] = None, credits: int = 0):
        message = config.hide_token(message)
        super().__init__(message)
        self.code, self.message, self.hint, self.status, self.credits = code, message, hint, status, credits


class Fetched(NamedTuple):
    html: str
    url: str                    # after redirects
    via: str                    # "scrape.do" or "direct"
    credits: Optional[int]      # what Scrape.do charged; None for a direct request
    ms: int
    warning: Optional[str]


def fetch(url: str, mode: str = "auto", render: bool = False, residential: Union[bool, None] = None,
          country: Optional[str] = None, timeout: int = 120, allow_private: bool = False) -> Fetched:
    """mode: "auto" (Scrape.do when there is a token), "scrapedo" or "direct". residential: True always, False never,
    None only when the first try is blocked. country: left out, Scrape.do uses the one from the settings."""
    if not _is_address(url):
        raise FetchError("bad_url", "%r is not a web address" % url, "Start it with https://")
    token = config.token()
    mode = (mode or "auto").lower().replace(".", "").replace("-", "").replace("_", "")
    if mode not in ("auto", "scrapedo", "direct"):
        raise FetchError("bad_request", "fetch must be auto, scrapedo or direct")
    if mode == "scrapedo" and not token:
        raise FetchError("no_token", "there is no Scrape.do token yet", FREE_TOKEN)
    started = time.time()
    if mode == "direct" or not token:
        if render or residential or country:
            raise FetchError("no_token", "rendering, residential addresses and countries need Scrape.do", FREE_TOKEN)
        html, final = _direct(url, min(timeout, 60), allow_private)
        return Fetched(html, final, "direct", None, _ms(started), _thin(html, "Rendering it needs Scrape.do."))
    html, final, credits = _scrapedo(url, token, render, residential, country or config.load()["country"], timeout)
    return Fetched(html, final, "scrape.do", credits, _ms(started), _thin(
        html, "Rendering did not change that." if render else "Try again with rendering on."))


def _is_address(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname and _ascii(url)) and parts.port != 0
    except ValueError:                              # half an IPv6 address, a port with letters, a host name that is too long
        return False


def _ms(started: float) -> int:
    return int((time.time() - started) * 1000)


def visible_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAGS.sub(" ", html)).strip()


def _thin(html: str, advice: str) -> Optional[str]:
    """A page that is only a shell for JavaScript gives a model nothing to read: say so."""
    if len(html) > 1500 and len(visible_text(html)) < 200:
        return "This page has almost no text until its JavaScript runs. " + advice
    return None


# ---------------------------------------------------------------- Scrape.do

def _scrapedo(url: str, token: str, render: bool, residential: Optional[bool], country: Optional[str],
              timeout: int) -> Tuple[str, str, int]:
    base: Dict[str, Any] = {"token": token, "url": url, "timeout": max(5, min(timeout, 120)) * 1000}
    if render:
        base["render"] = "true"
    if country:
        base["geoCode"] = country.lower()
    tries = [True] if residential else [False] if residential is False else [False, True]
    credits, last = 0, None
    for super_ in tries:
        status, body, final, cost = _call({**base, **({"super": "true"} if super_ else {})}, timeout)
        credits += cost
        if status == 200 and not _is_wall(body):
            return body, final or url, credits
        if status == 401:
            raise FetchError("no_credits", "Scrape.do refused the request: the token is wrong or has no credits left",
                             "Check it with: extractai doctor", 401, credits)
        if status in (404, 410):
            raise FetchError("not_found", "the page does not exist (HTTP %d)" % status, "", status, credits)
        last = status
    raise FetchError("blocked", "the site did not give the page to Scrape.do (HTTP %s)" % last,
                     "" if render else "Some sites only answer a real browser: try again with rendering on.",
                     last, credits)


def _call(params: Dict[str, Any], timeout: int) -> Tuple[int, str, Optional[str], int]:
    """One request to the API. Too many at once (429) and a failed attempt (502) cost nothing and are repeated."""
    request = urllib.request.Request(API + "?" + urllib.parse.urlencode(params), headers={"Accept-Encoding": "gzip"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=timeout + 15) as r:
                return r.status, _text(r), r.headers.get("Scrape.do-Resolved-Url"), _int(r.headers)
        except urllib.error.HTTPError as e:
            if e.code in (429, 502) and attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                continue
            return e.code, "", None, _int(e.headers)
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", None) or e
            if isinstance(reason, TimeoutError):
                raise FetchError("timeout", "Scrape.do did not bring the page within %d seconds" % (timeout + 15)) from None
            raise FetchError("fetch_failed", "Scrape.do could not be reached: %s" % (CUT if isinstance(e, http.client.IncompleteRead) else reason or type(e).__name__),
                             "Check the internet connection of this machine.") from None
    raise AssertionError("unreachable")


def _int(headers: Any) -> int:
    try:
        return int(headers.get("Scrape.do-Request-Cost") or 0)
    except ValueError:
        return 0


def _is_wall(body: str) -> bool:
    return len(body) < 500 or (len(body) < 60000 and bool(_WALL.search(body)) and len(visible_text(body)) < 3000)


def account(token: str) -> Dict[str, Any]:
    """{"credits_left", "credits_month", "concurrency"} of a token. Raises FetchError when it does not work."""
    try:
        with urllib.request.urlopen(API + "info?" + urllib.parse.urlencode({"token": token}), timeout=20) as r:
            import json
            info = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise FetchError("busy", "Scrape.do answers this question 10 times a minute", "Wait a minute.") from None
        raise FetchError("bad_token", "Scrape.do does not know this token (HTTP %d)" % e.code,
                         "Copy it again from https://dashboard.scrape.do") from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        raise FetchError("fetch_failed", "Scrape.do could not be reached: %s" % type(e).__name__) from None
    if not info.get("IsActive"):                    # what it answers for a token that does not exist, too
        raise FetchError("bad_token", "Scrape.do says this token is wrong or not active", "Copy it again from https://dashboard.scrape.do")
    return {"credits_left": info.get("RemainingMonthlyRequest"), "credits_month": info.get("MaxMonthlyRequest"),
            "concurrency": info.get("ConcurrentRequest")}


# ---------------------------------------------------------------- a plain request from this machine

def _refuse_private(host: str) -> None:
    """The service must not be a way into the network it runs in: only public addresses, on every redirect."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except socket.gaierror:
        raise FetchError("fetch_failed", "%s was not found" % host, "Check the address.") from None
    for address in found:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise FetchError("private_address", "%s is an address inside a private network" % host,
                             "Send the HTML along instead, or start with: extractai serve --allow-private")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private: bool):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):      # noqa: ANN001 (the parent's signature)
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme not in ("http", "https"):
            raise FetchError("fetch_failed", "the page redirects to something that is not a web page")
        if not self.allow_private:
            _refuse_private(parts.hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _direct(url: str, timeout: int, allow_private: bool) -> Tuple[str, str]:
    if not allow_private:
        _refuse_private(urllib.parse.urlsplit(url).hostname or "")
    request = urllib.request.Request(_ascii(url), headers={"User-Agent": AGENT, "Accept": "text/html,application/xhtml+xml",
                                                           "Accept-Language": "en", "Accept-Encoding": "gzip, deflate"})
    advice = "Scrape.do opens pages like this one. " + FREE_TOKEN
    try:
        with urllib.request.build_opener(_Redirects(allow_private)).open(request, timeout=timeout) as r:
            kind = r.headers.get_content_type()
            if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
                raise FetchError("not_html", "the address is a %s file, not a web page" % kind)
            html, final = _text(r), r.geturl()
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise FetchError("not_found", "the page does not exist (HTTP %d)" % e.code, "", e.code) from None
        raise FetchError("blocked", "the site refused a plain request (HTTP %d)" % e.code, advice, e.code) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        reason = getattr(e, "reason", None) or e
        if isinstance(reason, socket.gaierror):
            raise FetchError("fetch_failed", "%s was not found" % urllib.parse.urlsplit(url).hostname, "Check the address, and your connection.") from None
        if isinstance(reason, TimeoutError):
            raise FetchError("timeout", "the page did not open within %d seconds" % timeout) from None
        raise FetchError("fetch_failed", "the page could not be loaded: %s" % (CUT if isinstance(e, http.client.IncompleteRead) else reason or type(e).__name__)) from None
    except ValueError:                              # urllib gives up on the address
        raise FetchError("fetch_failed", "the page redirects to something that is not a web address") from None
    if len(html) < 60000 and _WALL.search(html) and len(visible_text(html)) < 3000:
        raise FetchError("blocked", "the site answered with a robot check instead of the page", advice)
    return html, final


def _ascii(url: str) -> str:
    """https://exämple.com/caffè -> an address urllib accepts."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        host = host.encode("idna").decode("ascii")
    quote = lambda s, safe: urllib.parse.quote(s, safe=safe + "%")          # noqa: E731
    return urllib.parse.urlunsplit((parts.scheme, host, quote(parts.path, "/:@!$&'()*+,;=~-._"),
                                    quote(parts.query, "/?:@!$&'()*+,;=~-._[]"), ""))


# ---------------------------------------------------------------- bytes to text

def _text(response: Any) -> str:
    raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise FetchError("too_large", "the page is larger than %d MB" % (MAX_BYTES // 1024 ** 2))
    if getattr(response, "length", None):           # http.client says nothing when less arrives than was announced
        raise FetchError("fetch_failed", CUT)
    how = (response.headers.get("Content-Encoding") or "").lower()
    try:
        if how == "gzip":
            raw = gzip.decompress(raw)
        elif how == "deflate":
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, EOFError, zlib.error):
        raise FetchError("fetch_failed", "the page arrived damaged") from None
    return decode(raw, response.headers.get_content_charset())


def decode(raw: bytes, charset: Optional[str] = None) -> str:
    """The page's text: the charset the server names, else the one the page names, else UTF-8, else Windows-1252."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):    # what > writes in Windows PowerShell
        return raw.decode("utf-16", "replace")
    named = re.search(rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([\w-]+)", raw[:4096], re.I)
    for name in (charset, named.group(1).decode("ascii") if named else None, "utf-8"):
        try:
            if name:
                return raw.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace")
