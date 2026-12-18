"""Shared helpers for the AI-parsing competitor test (scrape-ai/competitor-test).

- Secrets: read from the repo's .env with a line regex; never printed; redact() masks them in any text we log.
- Paths: everything this test writes lives under competitor-test/ (raw data under competitor-test/data/, gitignored).
- Ledger: every provider call appends one JSON line to data/calls/<provider>.jsonl (no secrets, no request URLs with keys).
- Spend caps per provider and in total, and a Scrape.do credit cap. spend() sums the ledgers; callers stop at the cap.
"""
import json
import os
import re
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRAPE_AI = os.path.dirname(HERE)
REPOS = os.path.dirname(SCRAPE_AI)
AUTOPARSER = os.path.join(SCRAPE_AI, "autoparser")
DATA = os.environ.get("CT_DATA") or os.path.join(HERE, "data")  # CT_DATA=data/b, data/c2, data/c3 for the reruns
ROOT_DATA = os.path.join(HERE, "data")
# spend caps (USD) and the Scrape.do credit cap come from the environment; unset, 0: no paid call runs
def _cap(name):
    try:
        return float(os.environ.get(name, "") or 0.0)
    except ValueError:
        return 0.0


CAPS_BC = {"total": _cap("CT_BC_CAP_TOTAL_USD"), "firecrawl": _cap("CT_BC_CAP_FIRECRAWL_USD"),
           "scrapegraphai": _cap("CT_BC_CAP_SCRAPEGRAPHAI_USD"), "default": _cap("CT_BC_CAP_PROVIDER_USD"),
           "sdo_credits": _cap("CT_BC_CAP_SDO_CREDITS")}
CALLS = os.path.join(DATA, "calls")
HTML_DIR = os.path.join(DATA, "html")
# the repo's own .env (.env.example lists the provider keys)
ENV_FILES = [os.path.join(SCRAPE_AI, ".env")]

CAP_PROVIDER_USD = _cap("CT_CAP_PROVIDER_USD")
CAP_TOTAL_USD = _cap("CT_CAP_TOTAL_USD")
CAP_SDO_CREDITS = _cap("CT_CAP_SDO_CREDITS")

_env = {}
_lock = threading.Lock()


def env(name):
    """Value of `name` in the first of ENV_FILES that has it (quotes stripped), or None. Never logs."""
    if name in _env:
        return _env[name]
    val = None
    for path in ENV_FILES:
        if val or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f.read().splitlines():
                m = re.match(r"^[ \t]*(?:export[ \t]+)?" + re.escape(name) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", line.rstrip("\r"))
                if m:
                    v = m.group(1)
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    val = v or None
    _env[name] = val
    return val


def redact(text):
    s = str(text)
    for v in list(_env.values()):
        if v and len(v) >= 8:
            s = s.replace(v, "<secret>")
            for part in re.split(r"[:]", v):
                if len(part) >= 8:
                    s = s.replace(part, "<secret>")
    s = re.sub(r"((?:token|key|api_key|apikey|x-api-key)=)[^&\s\"']+", r"\1<secret>", s, flags=re.I)
    return s


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def log_call(provider, rec):
    """Append one call record (dict, JSON-safe, no secrets) to data/calls/<provider>.jsonl."""
    os.makedirs(CALLS, exist_ok=True)
    rec = {"provider": provider, "ts": round(time.time(), 3), **rec}
    line = redact(json.dumps(rec, ensure_ascii=False))
    with _lock:
        with open(os.path.join(CALLS, provider + ".jsonl"), "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")


def read_calls(provider):
    path = os.path.join(CALLS, provider + ".jsonl")
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def spend(provider=None):
    """-> {provider: {"usd": float, "calls": int, "credits": float}} from the ledgers (usd = plan-held rate)."""
    res = {}
    names = [provider] if provider else [n[:-6] for n in os.listdir(CALLS) if n.endswith(".jsonl")] if os.path.isdir(CALLS) else []
    for p in names:
        usd = cr = 0.0
        n = 0
        for r in read_calls(p):
            usd += float(r.get("usd") or 0)
            cr += float(r.get("credits") or 0)
            n += 1
        res[p] = {"usd": round(usd, 4), "calls": n, "credits": cr}
    return res


def total_usd():
    return round(sum(v["usd"] for k, v in spend().items() if k != "scrapedo"), 4)


BC_DIRS = ["b", "c2", "c3"]


def spend_bc():
    """Spend of the B and C reruns, summed over data/b, data/c2, data/c3 ledgers (and the B vetting ledger in data/).
    -> {"by_provider": {name: usd}, "total": usd, "sdo_credits": n}"""
    by, sdo = {}, 0.0
    dirs = [os.path.join(ROOT_DATA, d, "calls") for d in BC_DIRS]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for n in os.listdir(d):
            if not n.endswith(".jsonl"):
                continue
            p = n[:-6]
            with open(os.path.join(d, n), encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if p.startswith("scrapedo"):
                        sdo += float(r.get("credits") or 0)
                    else:
                        base = p.split("_")[0]  # zyte_http, firecrawl_full, scrapegraphai_t ... count under their vendor
                        by[base] = by.get(base, 0.0) + float(r.get("usd") or 0)
    for p in ("scrapedo_b", "serpapi_b"):  # vetting, sitemaps and discovery ran with the root data dir
        path = os.path.join(ROOT_DATA, "calls", p + ".jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    if p == "scrapedo_b":
                        sdo += float(r.get("credits") or 0)
                    else:
                        by["serpapi"] = by.get("serpapi", 0.0) + float(r.get("usd") or 0)
    return {"by_provider": {k: round(v, 4) for k, v in by.items()}, "total": round(sum(by.values()), 4),
            "sdo_credits": sdo}


def cap_ok(provider):
    """The B/C caps of CAPS_BC: in total, per provider (Firecrawl and ScrapeGraphAI have their own), and Scrape.do
    credits."""
    s = spend_bc()
    base = provider.split("_")[0]
    cap = CAPS_BC.get(base, CAPS_BC["default"])
    if s["total"] >= CAPS_BC["total"] or s["by_provider"].get(base, 0) >= cap:
        return False
    return True


def sdo_ok():
    return spend_bc()["sdo_credits"] < CAPS_BC["sdo_credits"] - 50


GZ_PAGES = bool(os.environ.get("CT_DATA"))  # the B/C reruns store pages gzipped (disk C was nearly full on 28 Oct)
if GZ_PAGES:
    # disk rule, 28 Oct: all NEW raw data for B and C (pages, provider responses) goes gzipped to D:, small files stay
    BIG = os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run"), "competitor-test",
                       os.path.basename(os.path.normpath(DATA)))
    HTML_DIR = os.path.join(BIG, "html")
    RAW_DIR = os.path.join(BIG, "raw")
else:
    BIG = DATA
    RAW_DIR = os.path.join(DATA, "raw")


def disk_ok(min_gb=1.0):
    """False when C: has less than min_gb free (then stop issuing new requests and report)."""
    import shutil
    d = os.environ.get("CT_FLOOR_DRIVE", "")   # the drive to watch; unset: no floor
    return not d or shutil.disk_usage(d).free / 1e9 >= min_gb


def load_raw(provider, name):
    """A provider's saved raw response (name = uid or uid.a2), plain or gzipped; None when absent."""
    import gzip
    for p in (os.path.join(RAW_DIR, provider, name + ".json.gz"), os.path.join(RAW_DIR, provider, name + ".json")):
        if os.path.exists(p):
            opener = gzip.open if p.endswith(".gz") else open
            with opener(p, "rt", encoding="utf-8") as f:
                return json.load(f)
    return None


def html_path(uid, provider="scrapedo", ext="html"):
    p = os.path.join(HTML_DIR, provider, f"{uid}.{ext}")
    if GZ_PAGES and ext == "html":
        return p + ".gz"
    return p


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if path.endswith(".gz"):
        import gzip
        with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
            f.write(text)
        return
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def read_text(path):
    if path.endswith(".gz"):
        import gzip
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return f.read()
    with open(path, encoding="utf-8") as f:
        return f.read()
