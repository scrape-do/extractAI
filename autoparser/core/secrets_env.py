"""Read secrets from a .env file without ever printing them.

Values are read with a line-anchored pattern that cannot cross into the next line (an empty `KEY=` never yields the
next line's secret). `redact()` masks any fragment of a loaded secret in text that is about to be logged or shown.
"""
import os
import re

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scrape-ai/
# AP_ENV_FILE when set; else the repo's own .env (.env.example lists the names). The environment always wins (secret()).
ENV_FILES = [os.environ["AP_ENV_FILE"]] if os.environ.get("AP_ENV_FILE") else [os.path.join(_REPO, ".env")]
ENV_FILE = ENV_FILES[0]

_cache = {}


def read_env_key(name, path=None):
    """Value of `name` in the .env file (quotes stripped), or None. Never logs. Without `path`: the first of ENV_FILES
    that has a value."""
    if path is None:
        for p in ENV_FILES:
            v = read_env_key(name, p)
            if v:
                return v
        return None
    ck = (path, name)
    if ck in _cache:
        return _cache[ck]
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    val = None
    for line in text.splitlines():
        m = re.match(r"^[ \t]*(?:export[ \t]+)?" + re.escape(name) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", line.rstrip("\r"))
        if m:
            v = m.group(1)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            val = v or None
    _cache[ck] = val
    return val


def secret(name):
    """Environment variable first, then the .env file."""
    return os.environ.get(name) or read_env_key(name)


def _loaded():
    return [v for v in _cache.values() if v] + [os.environ[k] for k in ("SCRAPE_DO_TOKEN", "WRITER_API_KEY") if os.environ.get(k)]


def redact(text):
    """Mask every loaded secret, including truncated fragments (first 6 chars + the rest of its charset)."""
    s = str(text)
    for v in _loaded():
        if len(v) < 8:
            continue
        s = s.replace(v, "<secret>")
        s = re.sub(re.escape(v[:6]) + r"[A-Za-z0-9_\-]*", "<secret>", s)
    s = re.sub(r"(token=)[^&\s\"']+", r"\1<secret>", s)
    return s
