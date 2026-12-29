"""Playground state shared by mock and live mode: the model list, the config (data/config.json), the provider keys
(data/keys.json, never echoed, never logged), the event bus behind GET /pg/events and the counters behind /pg/state.

Keys: written only to playground/data/keys.json (gitignored), read only by core/providers.py when the user's chosen
provider is called, shown everywhere as a mask ("sk-a...9xQ"). Our own .env keys are never read here.
"""
import asyncio
import collections
import copy
import itertools
import json
import os
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # playground/
DATA = os.path.abspath(os.environ.get("PG_DATA_DIR") or os.path.join(HERE, "data"))
CONFIG_FILE = os.path.join(DATA, "config.json")
KEYS_FILE = os.path.join(DATA, "keys.json")
PROVIDERS = ("openai", "google", "local")

# The 12 models (id = the engine's page type; the router has its own id). Fields: the engine's lists (ai/fields.py).
MODELS = [
    {"id": "ecommerce_product", "name": "Product", "kind": "page_type",
     "fields": ["title", "price", "original_price", "currency", "in_stock", "rating", "review_count", "brand", "sku",
                "description", "image", "breadcrumbs"]},
    {"id": "real_estate_listing", "name": "Real-estate listing", "kind": "page_type",
     "fields": ["title", "price", "currency", "bedrooms", "bathrooms", "area", "address", "description", "image"]},
    {"id": "listing_page", "name": "List pages", "kind": "page_type",
     "fields": ["title", "description", "items"]},
    {"id": "news_article", "name": "Article", "kind": "page_type",
     "fields": ["title", "author", "published", "section", "description", "image"]},
    {"id": "job_posting", "name": "Job posting", "kind": "page_type",
     "fields": ["title", "company", "location", "salary", "currency", "remote", "date_posted", "description"]},
    {"id": "vehicle_listing", "name": "Vehicle ad", "kind": "page_type",
     "fields": ["title", "price", "currency", "mileage", "year", "dealer", "description", "image"]},
    {"id": "hotel_or_travel", "name": "Hotel or stay", "kind": "page_type",
     "fields": ["title", "price", "currency", "rating", "review_count", "address", "description", "image"]},
    {"id": "local_business", "name": "Business or place", "kind": "page_type",
     "fields": ["title", "rating", "review_count", "address", "phone", "price_range", "description"]},
    {"id": "reviews", "name": "Reviews", "kind": "page_type",
     "fields": ["reviews", "author", "rating", "date", "text"]},
    {"id": "event", "name": "Event", "kind": "page_type",
     "fields": ["title", "start_date", "venue", "price", "currency", "organizer", "description"]},
    {"id": "discussion", "name": "Discussion", "kind": "page_type",
     "fields": ["title", "author", "published", "reply_count", "description"]},
    {"id": "router", "name": "Page-type router", "kind": "router",
     "fields": ["page_type"]},
]
MODEL_IDS = [m["id"] for m in MODELS]
# router classes -> the model that reads the page ("none" -> no model: the page is not one of the 11 types)
ROUTER_TO_MODEL = {"ecommerce_product": "ecommerce_product", "real_estate_listing": "real_estate_listing",
                   "list_page": "listing_page", "news_article": "news_article", "job_posting": "job_posting",
                   "vehicle_listing": "vehicle_listing", "hotel_or_travel": "hotel_or_travel",
                   "local_business": "local_business", "reviews": "reviews", "event": "event",
                   "discussion": "discussion", "none": None}

DEFAULT_LLM_MODELS = {  # from the providers' model pages, December 2026 (skills/parser-writer/SKILL.md, Providers)
    "openai": "gpt-6.3-astra",
    "google": "gemini-4-carbon",
    "local": "qwen3.5-27b",
}

DEFAULT_CONFIG = {
    "router": {"enabled": True},
    "models": {m["id"]: True for m in MODELS},
    "use_markup": True,
    "fetch": {"mode": "live"},  # live: plain HTTP GET from this machine | replay: stored pages only | html: the caller's
    "autoparser": {
        "n_learn": 10,
        "k_start": 25,
        "k_ladder": [10, 25, 50, 100, 200],
        "double_check": {"enabled": False, "at_request": None, "method": "both"},
        "screenshots": {"enabled": True, "pages": 3},
    },
    "llm": {
        "provider": "local",
        "models": dict(DEFAULT_LLM_MODELS),
        "base_url": "http://127.0.0.1:11434/v1",
        "effort": "high",
        "max_output_tokens": 32000,
        "local_thinking": False,  # local: let a thinking model (Qwen3-family) think before it answers (slower)
        "max_images": 2,          # local: screenshots per request the server accepts (vLLM --limit-mm-per-prompt)
    },
    "replay": {"speed": 1.0, "loop": False},
}

_lock = threading.RLock()
_config = None


def _merge(base, part):
    out = copy.deepcopy(base)
    for k, v in (part or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigError(ValueError):
    pass


def _validate(c):
    if not isinstance(c["router"].get("enabled"), bool):
        raise ConfigError("router.enabled must be true or false")
    for mid, on in c["models"].items():
        if mid not in MODEL_IDS:
            raise ConfigError(f"unknown model {mid!r}; known: {MODEL_IDS}")
        if not isinstance(on, bool):
            raise ConfigError(f"models.{mid} must be true or false")
    if c["fetch"].get("mode") not in ("live", "replay", "html"):
        raise ConfigError("fetch.mode must be live, replay or html")
    ap = c["autoparser"]
    for name in ("n_learn", "k_start"):
        v = ap.get(name)
        if not isinstance(v, int) or isinstance(v, bool) or v < 1 or v > 10000:
            raise ConfigError(f"autoparser.{name} must be a whole number from 1 to 10000")
    lad = ap.get("k_ladder")
    if (not isinstance(lad, list) or not lad or any(not isinstance(x, int) or isinstance(x, bool) or x < 1 for x in lad)
            or lad != sorted(lad)):
        raise ConfigError("autoparser.k_ladder must be a rising list of whole numbers")
    dc = ap.get("double_check") or {}
    if dc.get("method") not in ("backend", "laya", "both"):
        raise ConfigError("autoparser.double_check.method must be backend, laya or both")
    if dc.get("at_request") is not None and (not isinstance(dc["at_request"], int) or dc["at_request"] < 1):
        raise ConfigError("autoparser.double_check.at_request must be a whole number (or null)")
    sh = ap.get("screenshots") or {}
    if not isinstance(sh.get("pages"), int) or not 0 <= sh["pages"] <= 10:
        raise ConfigError("autoparser.screenshots.pages must be 0 to 10")
    llm = c["llm"]
    if llm.get("provider") not in PROVIDERS:
        raise ConfigError(f"llm.provider must be one of {list(PROVIDERS)}")
    for p, m in (llm.get("models") or {}).items():
        if p not in PROVIDERS or not isinstance(m, str) or not m.strip() or len(m) > 200:
            raise ConfigError(f"llm.models.{p} must be a model name")
    bu = llm.get("base_url")
    if bu is not None and (not isinstance(bu, str) or not bu.startswith(("http://", "https://"))):
        raise ConfigError("llm.base_url must start with http:// or https://")
    rp = c.get("replay") or {}
    if not isinstance(rp.get("speed"), (int, float)) or not 0.1 <= rp["speed"] <= 20:
        raise ConfigError("replay.speed must be 0.1 to 20")


def _load():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        saved = {}
    saved.pop("keys", None)
    (saved.get("llm") or {}).pop("keys", None)
    c = _merge(DEFAULT_CONFIG, saved)
    try:
        _validate(c)
    except ConfigError:
        c = copy.deepcopy(DEFAULT_CONFIG)
    return c


def get_config():
    global _config
    with _lock:
        if _config is None:
            _config = _load()
        return copy.deepcopy(_config)


def update_config(part):
    """Merge `part` into the config, validate, save. Keys never go through here (POST /pg/keys)."""
    global _config
    if not isinstance(part, dict):
        raise ConfigError("the body must be a JSON object")
    part = copy.deepcopy(part)
    llm = part.get("llm")
    if isinstance(llm, dict) and "keys" in llm:
        llm.pop("keys")  # keys are written by POST /pg/keys only
    with _lock:
        new = _merge(get_config(), part)
        _validate(new)
        _config = new
        os.makedirs(DATA, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(new, f, indent=1)
        return copy.deepcopy(new)


def reset_config():
    global _config
    with _lock:
        _config = copy.deepcopy(DEFAULT_CONFIG)
        try:
            os.remove(CONFIG_FILE)
        except FileNotFoundError:
            pass
        return copy.deepcopy(_config)


def public_config():
    """The config as GET /pg/config returns it: llm.keys holds masks, never a key."""
    c = get_config()
    c["llm"]["keys"] = {p: mask(read_key(p)) for p in PROVIDERS}
    return c


# ---------------------------------------------------------------- keys

def _keys():
    try:
        with open(KEYS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def read_key(provider):
    with _lock:
        v = _keys().get(provider)
    return v if isinstance(v, str) and v else None


def mask(key):
    if not key:
        return None
    if len(key) <= 10:
        return "*" * len(key)
    return f"{key[:4]}...{key[-3:]}"


def set_key(provider, key):
    if provider not in PROVIDERS:
        raise ConfigError(f"provider must be one of {list(PROVIDERS)}")
    if not isinstance(key, str) or not key.strip() or len(key) > 400 or any(ch.isspace() for ch in key.strip()):
        raise ConfigError("key must be one line of text (no spaces)")
    with _lock:
        d = _keys()
        d[provider] = key.strip()
        os.makedirs(DATA, exist_ok=True)
        tmp = KEYS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, KEYS_FILE)
        try:
            os.chmod(KEYS_FILE, 0o600)
        except OSError:
            pass
    return mask(key.strip())


def delete_key(provider):
    if provider not in PROVIDERS:
        raise ConfigError(f"provider must be one of {list(PROVIDERS)}")
    with _lock:
        d = _keys()
        d.pop(provider, None)
        if os.path.exists(KEYS_FILE) or d:
            os.makedirs(DATA, exist_ok=True)
            with open(KEYS_FILE, "w", encoding="utf-8") as f:
                json.dump(d, f)


_EXTRA_SECRETS = []  # public mode (core/public.py): the server's own secrets (Scrape.do token, writer key, ...)
_TOKEN_PARAM = None


def add_secret(value):
    """Public mode: one more value scrub() removes from every response, event, log line and error text (with any
    fragment of 8+ of its first characters, and token=... in URLs). Private mode never calls this."""
    global _TOKEN_PARAM
    import re
    if isinstance(value, str) and len(value) >= 8 and value not in _EXTRA_SECRETS:
        _EXTRA_SECRETS.append(value)
        _EXTRA_SECRETS.sort(key=len, reverse=True)
    _TOKEN_PARAM = re.compile(r"((?<![A-Za-z0-9_])(?:token|api_key)=)[^&\s\"'<>\\]+", re.I)


def scrub(text):
    """Every stored key replaced by its mask (for errors and logs)."""
    s = str(text)
    for p in PROVIDERS:
        k = read_key(p)
        if k and k in s:
            s = s.replace(k, mask(k))
    if _EXTRA_SECRETS:  # public mode only
        import re
        for v in _EXTRA_SECRETS:
            if v[:8] in s:
                s = s.replace(v, "[secret]")
                s = re.sub(re.escape(v[:8]) + r"[A-Za-z0-9_\-.~+/=]*", "[secret]", s)
        s = _TOKEN_PARAM.sub(r"\1[secret]", s)
    return s


# ---------------------------------------------------------------- events (SSE)

class Bus:
    """Events for GET /pg/events: {seq, t, type, run_id, request_id, key, data}. Producers are threads; subscribers are
    asyncio queues fed with call_soon_threadsafe. The last 1,000 events stay for ?since=<seq> reconnects."""

    def __init__(self):
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._recent = collections.deque(maxlen=1000)
        self._subs = []
        self.listeners = []  # callables(ev), run in the producer's thread (the state reducer)

    def emit(self, type_, data=None, run_id=None, request_id=None, key=None, t=None):
        ev = {"seq": next(self._seq), "t": round(t if t is not None else time.time(), 3), "type": type_,
              "run_id": run_id, "request_id": request_id, "key": key, "data": data or {}}
        ev = json.loads(scrub(json.dumps(ev, ensure_ascii=False, default=str)))
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception:
                pass
        with self._lock:
            self._recent.append(ev)
            subs = list(self._subs)
        for loop, qu in subs:
            try:
                loop.call_soon_threadsafe(_put, qu, ev)
            except RuntimeError:
                pass
        return ev

    def subscribe(self, loop, since=None):
        qu = asyncio.Queue()
        with self._lock:
            self._subs.append((loop, qu))
            back = [e for e in self._recent if since is not None and e["seq"] > since]
        return qu, back

    def unsubscribe(self, qu):
        with self._lock:
            self._subs[:] = [(lp, x) for lp, x in self._subs if x is not qu]

    def recent(self, n=200):
        with self._lock:
            return list(self._recent)[-n:]

    def clear(self):
        with self._lock:
            self._recent.clear()


def _put(qu, ev):
    if qu.qsize() < 5000:
        qu.put_nowait(ev)


BUS = Bus()


# ---------------------------------------------------------------- the /pg/state view, built from the events

class Tally:
    """Counters and per-site cards, folded from the event stream (the same in mock and live mode)."""

    def __init__(self):
        self.lock = threading.RLock()  # reentrant: a run.reset event resets from inside the listener
        self.reset()

    def reset(self):
        with self.lock:
            self.counters = {"requests": 0, "laya": 0, "parser": 0, "both": 0, "saved_pct": 0.0, "jobs": 0,
                             "jobs_ok": 0, "cost_usd": 0.0, "checks": 0, "repairs": 0, "errors": 0}
            self.sites = {}

    def site(self, key, data=None):
        s = self.sites.get(key)
        if s is None:
            host, page_type = (key.split("|") + ["", ""])[:2]
            s = self.sites[key] = {"key": key, "host": host, "page_type": page_type, "state": "LEARNING", "n": 0,
                                   "stack": 0, "n_learn": None, "k": None, "overlap": [], "laya_n": 0, "parser_n": 0,
                                   "checks_n": 0, "parser_version": 0, "job": None, "last_url": None, "cost_usd": 0.0,
                                   "fields": [], "note": ""}
        return s

    def __call__(self, ev):
        t, key, d = ev["type"], ev.get("key"), ev.get("data") or {}
        with self.lock:
            c = self.counters
            if t == "run.reset":
                self.reset()
                return
            if t == "request.start":
                c["requests"] += 1  # live: the key is known only after the router (result carries it)
            if not key:
                return
            s = self.site(key)
            if t == "request.start":
                s["n"] += 1
                s["last_url"] = d.get("url")
            elif t == "result":
                if d.get("n") is not None and d["n"] > s["n"]:
                    s["n"] = d["n"]
                if d.get("url"):
                    s["last_url"] = d["url"]
                route = d.get("route")
                if route in ("laya", "both"):
                    c["laya"] += 1
                    s["laya_n"] += 1
                if route in ("parser", "both"):
                    c["parser"] += 1
                    s["parser_n"] += 1
                if route == "both":
                    c["both"] += 1
                if d.get("k") is not None:
                    s["k"] = d["k"]
                if d.get("state"):
                    s["state"] = d["state"]
            elif t == "stack.update":
                s["stack"] = d.get("n", s["stack"])
                s["n_learn"] = d.get("n_learn", s["n_learn"])
                if d.get("state"):
                    s["state"] = d["state"]
            elif t == "writer.start":
                c["jobs"] += 1
                s["job"] = {"reason": d.get("reason"), "provider": d.get("provider"), "model": d.get("model"),
                            "started": ev["t"]}
                s["state"] = "BUILDING" if d.get("reason") == "create" else "REPAIRING"
            elif t == "writer.attempt":
                cost = float(d.get("cost_usd") or 0)
                c["cost_usd"] = round(c["cost_usd"] + cost, 4)
                s["cost_usd"] = round(s["cost_usd"] + cost, 4)
            elif t == "writer.done":
                s["job"] = None
                if d.get("ok"):
                    c["jobs_ok"] += 1
                else:
                    s["state"] = d.get("state") or ("ACTIVE" if s["parser_version"] else "LEARNING")
                    s["note"] = d.get("error") or ""
            elif t == "parser.active":
                s["parser_version"] = d.get("version", s["parser_version"])
                s["k"] = d.get("k", s["k"])
                s["state"] = "ACTIVE"
                s["fields"] = d.get("fields") or s["fields"]
            elif t == "laya.check":
                c["checks"] += 1
                s["checks_n"] += 1
                if d.get("overlap") is not None:
                    s["overlap"] = (s["overlap"] + [d["overlap"]])[-40:]
            elif t == "k.change":
                s["k"] = d.get("to", s["k"])
            elif t == "repair.start":
                c["repairs"] += 1
                s["state"] = "DEGRADED"
            elif t == "error":
                c["errors"] += 1
                s["note"] = str(d.get("message") or d.get("error") or "")[:300]
            req = c["requests"]
            only_parser = c["parser"] - c["both"]
            c["saved_pct"] = round(100 * only_parser / req, 1) if req else 0.0

    def view(self):
        with self.lock:
            return {"counters": dict(self.counters), "sites": [dict(s) for s in self.sites.values()]}


TALLY = Tally()
BUS.listeners.append(TALLY)
