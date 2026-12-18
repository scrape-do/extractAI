"""The key a request is routed by: host + page_type + URL pattern.

The pattern is the URL path with its variable parts generalised, so every product page of a shop lands on one key:
  /products/blue-wool-runner          -> /products/{slug}
  /us/en/p/poang-armchair-s69305810/  -> /us/en/p/{slug}
  /homedetails/1404-Verdana-Dr-Austin-TX-78753/124843289_zpid/ -> /homedetails/{slug}/{id}
Rules, per path segment (query string and fragment are ignored):
  - segments with "=" (Amazon's ref=...) and empty segments are dropped
  - only digits, a UUID, or a token of 6+ characters that mixes letters and digits without word breaks -> {id}
  - anything with a word break (- _ . +) or longer than 24 characters -> {slug}; a file extension is kept ({slug}.html)
  - the last segment of a detail page is its identity and is always generalised
  - everything else (short words like products, p, dp, en-us) stays as written, lowercased
"""
import re
from urllib.parse import urlparse

UUID = re.compile(r"^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$", re.I)
LOCALE = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2,4})?$", re.I)
EXT = re.compile(r"^(.*?)(\.(?:html?|php|aspx?|jsp))$", re.I)


def host_of(url):
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _segment(seg, last):
    m = EXT.match(seg)
    base, ext = (m.group(1), m.group(2).lower()) if m else (seg, "")
    if not base:
        return seg.lower()
    if base.isdigit() or UUID.match(base):
        return "{id}" + ext
    has_digit = any(c.isdigit() for c in base)
    has_alpha = any(c.isalpha() for c in base)
    breaks = re.search(r"[-_.+~%]", base)
    if not breaks and has_digit and len(base) >= 6:
        return "{id}" + ext
    if has_digit and has_alpha and re.fullmatch(r"\d+[_-][a-z]+|[a-z]+[_-]?\d+", base, re.I) and not LOCALE.match(base):
        return "{id}" + ext  # 124843289_zpid, p12345, sku-123
    if breaks and not LOCALE.match(base) or len(base) > 24:
        return "{slug}" + ext
    if last:
        return ("{id}" if has_digit and not has_alpha else "{slug}") + ext
    return base.lower() + ext


def pattern_of(url):
    path = urlparse(url).path or "/"
    segs = [s for s in path.split("/") if s and "=" not in s]
    if not segs:
        return "/"
    out = [_segment(s, i == len(segs) - 1) for i, s in enumerate(segs)]
    return "/" + "/".join(out)


def key_of(url, page_type, mode="pattern"):
    """mode "host": one key per site + page type (24 Oct rehearsal: per-pattern keys split 10 of 50 sites into stacks
    that never reached N_LEARN); "pattern": one key per URL pattern.
    This is the key of the first template; core/templates.py adds "|t2", "|t3" ... for more templates."""
    return f"{host_of(url)}|{page_type}|{'/*' if mode == 'host' else pattern_of(url)}"


_TEMPLATE = re.compile(r"\|t(\d+)$")


def template_of(key):
    """1 for host|type|pattern, N for host|type|pattern|tN."""
    m = _TEMPLATE.search(key)
    return int(m.group(1)) if m else 1


def base_of(key):
    """host|type|pattern (the key without its template suffix)."""
    return _TEMPLATE.sub("", key)


def with_template(base, n):
    return base if n <= 1 else f"{base}|t{n}"


def split_key(key):
    """-> (host, page_type, pattern); a template suffix (|tN) is not part of the pattern."""
    host, page_type, pattern = base_of(key).split("|", 2)
    return host, page_type, pattern
