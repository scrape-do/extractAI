"""Every threshold and switch of the autoparser, in one place.

Order: defaults < environment (AP_<NAME>) < data/settings.json (written by POST /v1/settings).
"""
import json
import os
import threading

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # autoparser/
DATA = os.environ.get("AP_DATA_DIR", os.path.join(HERE, "data"))
SCRAPE_AI = os.path.dirname(HERE)  # scrape-ai/
AI_DIR = os.path.join(SCRAPE_AI, "ai")

DEFAULTS = {
    # learning and building
    "KEY_MODE": "host",          # host: one parser per site + page type; pattern: one per URL pattern (finer, more keys)
    "N_LEARN": 10,               # samples on a key's stack before a writer job builds a parser
    "AGREEMENT_ACCEPT": 0.85,    # parser vs Laya's confident fields on every stack sample, to accept a parser
    "AGREEMENT_SCOPE": "covered",  # covered: judged on the fields the parser covers (+ COVERAGE_MIN); all: every field
    "COVERAGE_MIN": 0.5,         # share of Laya's confident values that the parser's fields must cover
    "LAYA_CONFIDENT": 0.5,       # a Laya field counts as confident at or above this confidence
    "MAX_JOBS_PER_KEY": 4,       # writer jobs (create + repair) per key before the key stays on Laya
    "STACK_MAX": 40,             # samples held per key (with HTML, in memory): every one validates a new parser
    # acceptance of a parser (all must hold, on every sample held when the job ends)
    "REQUIRED_FILL_MIN": 1.0,    # required fields filled on this share of the pages that show them
    "REQUIRED_LAYA_CONF": 0.8,   # Laya confidence that counts as "the page shows this field" (JSON-LD/meta always count)
    "SOURCE_CONFLICT_MAX": 0.0,  # share of values where two sources of one field disagree on a page
    "EXCLUDE_MAX": 0.3,          # share of samples the writer may set aside as not product pages (redirects, 404s)
    "VISUAL_CHECK": True,        # screenshots with the parser's elements outlined, judged by the writer
    "VISUAL_PAGES": 3,           # pages rendered and judged per job (diverse templates)
    "VISUAL_MIN_OK": 1.0,        # share of judged fields on the screenshots that must be confirmed ok
    "BACKEND_CHECK": "auto",     # auto: site's public JSON endpoint as a referee (cache only in replay) | live | off
    "BACKEND_MAX_REQUESTS": 6,   # endpoint requests per job (1 credit each through Scrape.do)
    "ENDPOINT_FIRST": False,     # serve parser requests from a validated endpoint recipe instead of the page
    "ROLLBACK_CHECKS": 5,        # checks after a new version goes live during which it can roll back to the last one
    # active routing and the K ladder
    "K_START": 25,
    "K_LADDER": [10, 25, 50, 100, 200],
    "K_AFTER_REPAIR": 10,
    "OVERLAP_HIGH": 0.95,        # a good check
    "GOOD_STREAK_UP": 3,         # good checks in a row move K one rung up
    "OVERLAP_LOW": 0.80,         # below: K = lowest rung, state DEGRADED
    "OVERLAP_BREAK": 0.50,       # below once: repair
    "BAD_STREAK_REPAIR": 2,      # below OVERLAP_LOW this many times in a row: repair
    "OVERLAP_SCOPE": "parser",   # parser: overlap over the parser's fields; all: over every field of the page type
    "OVERLAP_MIN_CONF": 0.8,     # Laya values below this confidence are left out of the overlap (0 = every value)
    "OVERLAP_LAYA_EMPTY": "skip",  # skip: a field Laya left empty is not judged; count: it is a disagreement (spec)
    # the writer (core/writer.py): the model that writes parsers, on an OpenAI-compatible server (WRITER_BASE_URL)
    "PARSER_BRAIN": "api",       # api: the writer model's API | agent: coding agents answer the turns (agent_brain.py)
    "AGENT_TURN_TIMEOUT_S": 1800,  # agent mode: a turn not answered in this time fails the job
    "WRITER_MODEL": "qwen3.5-27b",  # any model the server at WRITER_BASE_URL serves
    "WRITER_EFFORT": "xhigh",      # build/repair jobs: accuracy over speed (for providers that take an effort)
    "WRITER_MAX_TOKENS": 32000,
    "WRITER_MAX_ATTEMPTS": 4,      # spec versions per job (each one validated and judged on screenshots)
    "WRITER_HTML_SAMPLES": 5,      # samples whose reduced HTML goes into the prompt (all samples are validated)
    "WRITER_HTML_CHARS": 30000,    # cap per reduced HTML sample
    "WRITER_RETRY_LOW_OVERLAP": True,  # also retry an accepted spec whose overlap on the samples is under OVERLAP_HIGH
    "WRITER_BUDGET_USD": 25.0,     # no new writer job once the spend since the last reset reaches this
    # fetching
    "MODE": "replay",            # live | record | replay
    "SCRAPEDO_ESCALATE": True,   # retry a blocked page with super=true (10 credits)
    "SCRAPEDO_PARAMS": {},       # extra Scrape.do params for every request, e.g. {"geoCode": "us"}
    "FETCH_TIMEOUT_S": 90,
    # Laya
    "USE_MARKUP": True,          # True: both readers (Laya + the page's own JSON-LD/meta); False: Laya alone, markup hidden
    # storage
    "STORE_HTML": False,         # gzip every sample's HTML under data/html/
    # Laya failure sites: training data from sites where the verified parser shows Laya was wrong (core/failures.py)
    "FAILURE_CAPTURE": True,     # grade Laya against every accepted parser; keep failure sites' pages for training
    "FAILURE_LAYA_ACC": 0.85,    # Laya right on fewer of the site's values than this = a failure site
    "FAILURE_MAX_PAGES": 300,    # pages kept per failure site (build pages + later traffic + harvest)
    "FAILURE_HARVEST_PAGES": 100,  # extra product pages fetched from the site's sitemaps (1 credit each in live mode)
    "FAILURE_PAGE_TYPES": "ecommerce_product",  # page types whose failure sites are kept; real-estate pages carry agents'
    #   names and phones (personal data under GDPR/KVKK): add real_estate_listing only after a PII review
    # sites added live from the UI (core/custom.py)
    "CUSTOM_COLLECT": "auto",    # auto: the site's sitemaps first, a coding agent when they fall short | agent: always the agent
    "CUSTOM_URLS": 50,           # pages collected per added site
    "CUSTOM_MIN_URLS": 15,       # fewer than this from the sitemaps: the agent takes over
    # demo driver started from the UI
    "DEMO_URLS": "demo_urls.json",
    "DEMO_CONCURRENCY": 32,      # parallel requests: live fetches wait on the network; Laya calls queue on the one GPU
    "DEMO_FOCUS": 6,             # domains in play at first, picked at random; 0 = every domain at once, round-robin
    "DEMO_FOCUS_MAX": 20,        # most domains in play at once
    "DEMO_STAGGER": 40,          # one more domain joins every N requests (until DEMO_FOCUS_MAX)
    "DEMO_ROUNDS": 3,            # passes over each domain's URLs (replay makes repeats free)
    "DEMO_DELAY_MS": 20,         # pause per worker between requests
}

DESCRIPTIONS = {
    "KEY_MODE": "Parser per: host (site + page type) | pattern (URL pattern)",
    "N_LEARN": "Samples per key before the writer builds a parser",
    "AGREEMENT_ACCEPT": "Agreement with Laya needed to accept a parser",
    "AGREEMENT_SCOPE": "Agreement judged on: covered | all fields",
    "COVERAGE_MIN": "Share of Laya's confident values a parser must cover",
    "OVERLAP_SCOPE": "Overlap over: parser | all fields",
    "OVERLAP_LAYA_EMPTY": "Field Laya left empty: skip | count",
    "LAYA_CONFIDENT": "Laya confidence that makes a field 'confident'",
    "MAX_JOBS_PER_KEY": "Writer jobs per key before it stays on Laya",
    "STACK_MAX": "Samples held per key (all validate a parser)",
    "REQUIRED_FILL_MIN": "Required fields filled on pages that show them",
    "REQUIRED_LAYA_CONF": "Laya confidence that proves a page shows a field",
    "SOURCE_CONFLICT_MAX": "Allowed share of disagreeing sources",
    "EXCLUDE_MAX": "Share of samples the writer may set aside (not products)",
    "VISUAL_CHECK": "Screenshot check of the parser by the writer",
    "VISUAL_PAGES": "Pages per screenshot check",
    "VISUAL_MIN_OK": "Share of judged fields confirmed on screenshots",
    "BACKEND_CHECK": "Backend endpoint referee: auto | live | off",
    "BACKEND_MAX_REQUESTS": "Endpoint requests per job",
    "ENDPOINT_FIRST": "Serve from a validated endpoint (no page fetch)",
    "ROLLBACK_CHECKS": "Checks during which a new version can roll back",
    "K_START": "K when a new parser goes live",
    "K_LADDER": "K rungs (check every K-th request)",
    "K_AFTER_REPAIR": "K when a repaired parser goes live",
    "OVERLAP_HIGH": "Good check (counts toward K up)",
    "GOOD_STREAK_UP": "Good checks in a row to move K up",
    "OVERLAP_LOW": "Below: K to lowest rung, DEGRADED",
    "OVERLAP_BREAK": "Below once: repair",
    "BAD_STREAK_REPAIR": "Low checks in a row that trigger repair",
    "OVERLAP_MIN_CONF": "Laya fields under this confidence skip the overlap",
    "PARSER_BRAIN": "Who writes parsers: api (the writer model's API) | agent (coding agents)",
    "AGENT_TURN_TIMEOUT_S": "Agent mode: seconds to answer one builder turn",
    "WRITER_MODEL": "Model id of the writer (served at WRITER_BASE_URL)",
    "WRITER_EFFORT": "Effort of the writer (providers that take one)",
    "WRITER_MAX_TOKENS": "Max output tokens per writer call",
    "WRITER_MAX_ATTEMPTS": "Spec versions per writer job",
    "WRITER_HTML_SAMPLES": "Samples shown to the writer as HTML",
    "WRITER_HTML_CHARS": "Reduced HTML cap per sample (chars)",
    "WRITER_RETRY_LOW_OVERLAP": "Retry accepted specs with low overlap",
    "WRITER_BUDGET_USD": "Stop starting writer jobs at this spend (since reset)",
    "MODE": "Fetch mode: live, record or replay",
    "SCRAPEDO_ESCALATE": "Retry blocked pages with super proxy",
    "SCRAPEDO_PARAMS": "Extra Scrape.do parameters",
    "FETCH_TIMEOUT_S": "Fetch timeout (s)",
    "USE_MARKUP": "Let Laya read the page's JSON-LD/meta",
    "STORE_HTML": "Keep sample HTML on disk (gzip)",
    "FAILURE_CAPTURE": "Keep pages of sites where Laya failed (training data)",
    "FAILURE_LAYA_ACC": "Laya accuracy on a site below which it is a failure site",
    "FAILURE_MAX_PAGES": "Pages kept per failure site",
    "FAILURE_HARVEST_PAGES": "Extra sitemap pages fetched per failure site",
    "FAILURE_PAGE_TYPES": "Page types kept as failure sites (comma-separated)",
    "CUSTOM_COLLECT": "Pages for an added site: auto (sitemaps, then agent) | agent",
    "CUSTOM_URLS": "Pages collected per added site",
    "CUSTOM_MIN_URLS": "Fewer sitemap pages than this: the agent takes over",
    "DEMO_URLS": "URL list for the demo run",
    "DEMO_CONCURRENCY": "Parallel demo requests",
    "DEMO_FOCUS": "Domains in play at first (0 = all at once)",
    "DEMO_FOCUS_MAX": "Most domains in play at once",
    "DEMO_STAGGER": "One more domain joins every N requests",
    "DEMO_ROUNDS": "Passes over the URL list",
    "DEMO_DELAY_MS": "Pause per worker between requests (ms)",
}

_lock = threading.Lock()
_values = None
SETTINGS_FILE = os.path.join(DATA, "settings.json")


def _coerce(name, raw):
    """Turn an env/JSON value into the default's type. Raises ValueError on a bad value."""
    d = DEFAULTS[name]
    if isinstance(raw, str) and not isinstance(d, str):
        raw = raw.strip()
        if isinstance(d, bool):
            if raw.lower() in ("1", "true", "yes", "on"):
                return True
            if raw.lower() in ("0", "false", "no", "off"):
                return False
            raise ValueError(f"{name}: expected true/false")
        if isinstance(d, (list, dict)):
            raw = json.loads(raw)
        elif isinstance(d, int):
            return int(raw)
        elif isinstance(d, float):
            return float(raw)
    if isinstance(d, bool):
        return bool(raw)
    if isinstance(d, int) and not isinstance(raw, bool):
        return int(raw)
    if isinstance(d, float):
        return float(raw)
    if isinstance(d, list):
        v = [int(x) for x in raw]
        if not v or v != sorted(v):
            raise ValueError(f"{name}: needs a rising list of numbers")
        return v
    if isinstance(d, dict):
        if not isinstance(raw, dict):
            raise ValueError(f"{name}: needs an object")
        return {str(k): str(v) for k, v in raw.items()}
    if name == "MODE" and raw not in ("live", "record", "replay"):
        raise ValueError("MODE: live, record or replay")
    if name == "AGREEMENT_SCOPE" and raw not in ("covered", "all"):
        raise ValueError("AGREEMENT_SCOPE: covered or all")
    if name == "KEY_MODE" and raw not in ("host", "pattern"):
        raise ValueError("KEY_MODE: host or pattern")
    if name == "OVERLAP_LAYA_EMPTY" and raw not in ("skip", "count"):
        raise ValueError("OVERLAP_LAYA_EMPTY: skip or count")
    if name == "OVERLAP_SCOPE" and raw not in ("parser", "all"):
        raise ValueError("OVERLAP_SCOPE: parser or all")
    if name == "BACKEND_CHECK" and raw not in ("auto", "live", "off"):
        raise ValueError("BACKEND_CHECK: auto, live or off")
    if name == "PARSER_BRAIN" and raw not in ("api", "agent"):
        raise ValueError("PARSER_BRAIN: api or agent")
    if name == "CUSTOM_COLLECT" and raw not in ("auto", "agent"):
        raise ValueError("CUSTOM_COLLECT: auto or agent")
    if name == "WRITER_EFFORT" and raw not in ("low", "medium", "high", "xhigh", "max"):
        raise ValueError("WRITER_EFFORT: low, medium, high, xhigh or max")
    return str(raw)


def _load():
    vals = dict(DEFAULTS)
    for name in DEFAULTS:
        env = os.environ.get("AP_" + name)
        if env is not None:
            vals[name] = _coerce(name, env)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        for name, v in saved.items():
            if name in DEFAULTS:
                vals[name] = _coerce(name, v)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return vals


def get(name=None):
    global _values
    with _lock:
        if _values is None:
            _values = _load()
        return dict(_values) if name is None else _values[name]


def update(changes, persist=True):
    """Apply {name: value}; returns the new settings. Unknown names or bad values raise ValueError."""
    global _values
    with _lock:
        if _values is None:
            _values = _load()
        new = dict(_values)
        for name, v in changes.items():
            if name not in DEFAULTS:
                raise ValueError(f"unknown setting {name}")
            new[name] = _coerce(name, v)
        if new["OVERLAP_BREAK"] > new["OVERLAP_LOW"] or new["OVERLAP_LOW"] > new["OVERLAP_HIGH"]:
            raise ValueError("need OVERLAP_BREAK <= OVERLAP_LOW <= OVERLAP_HIGH")
        _values = new
        if persist:
            os.makedirs(DATA, exist_ok=True)
            changed = {k: v for k, v in new.items() if v != DEFAULTS[k]}
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(changed, f, indent=1)
        return dict(new)


def reset_to_defaults():
    global _values
    with _lock:
        try:
            os.remove(SETTINGS_FILE)
        except FileNotFoundError:
            pass
        _values = None
    return get()
