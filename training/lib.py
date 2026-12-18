"""Shared helpers for the training loop (training/*.py). Imports the repo's own code, never copies it.

Paths, registrable domains (offline public-suffix snapshot), URL normalisation, platform-template ids for the
split, real-estate PII masking, sha256, JSONL io and the policy file.

The run folder (training and evaluation data, rounds): SCRAPE_AI_RUN from the environment or the repo's .env; when
neither sets it, <repo>/data/run (RUN_DEFAULT, inside the git-ignored data/ folder).
"""
import hashlib
import json
import os
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
AI = os.path.join(REPO, "ai")
BENCH = os.path.join(REPO, "bench")
AUTOPARSER = os.path.join(REPO, "autoparser")
POLICY = os.path.join(HERE, "policy.json")
GATES = os.path.join(HERE, "gates.json")
PAGE_TYPES = ("ecommerce_product", "real_estate_listing")
RUN_DEFAULT = os.path.join(REPO, "data", "run")   # the run folder when SCRAPE_AI_RUN is not set (data/ is git-ignored)


def add_paths(autoparser=False):
    """Make ai/, bench/ (and autoparser/) importable, the way the existing scripts do."""
    for p in ([AUTOPARSER] if autoparser else []) + [BENCH, AI]:
        if p not in sys.path:
            sys.path.insert(0, p)


def run_root():
    """SCRAPE_AI_RUN from the environment or the repo's .env (not a secret), else RUN_DEFAULT (<repo>/data/run)."""
    if os.environ.get("SCRAPE_AI_RUN"):
        return os.environ["SCRAPE_AI_RUN"]
    sys.path.insert(0, AUTOPARSER)
    try:
        from core.secrets_env import read_env_key
        v = read_env_key("SCRAPE_AI_RUN")
    except Exception:
        v = None
    return v or RUN_DEFAULT


def expand(path, **extra):
    """${SCRAPE_AI_RUN}, ${REPO} and any ${NAME} given in extra."""
    if not isinstance(path, str):
        return path
    vals = {"SCRAPE_AI_RUN": run_root(), "REPO": REPO, **extra}
    return re.sub(r"\$\{(\w+)\}", lambda m: str(vals.get(m.group(1), m.group(0))), path)


# ---------------------------------------------------------------- domains and URLs
_EXTRACT = None


def _extractor():
    global _EXTRACT
    if _EXTRACT is None:
        import tldextract
        # suffix_list_urls=() -> the snapshot bundled with the package: never fetches the list over the network
        _EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)
    return _EXTRACT


def host(url):
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def domain(url_or_host):
    """Registrable domain (shop.co.uk, example.com.ar, foo.myshopify.com). Falls back to the host."""
    h = host(url_or_host) if "/" in url_or_host else url_or_host.lower().removeprefix("www.")
    r = _extractor()(h)
    d = getattr(r, "top_domain_under_public_suffix", None) or r.registered_domain
    return d or h


TRACKING = re.compile(r"^(utm_\w+|gclid|gbraid|wbraid|fbclid|msclkid|mc_cid|mc_eid|_ga|_gl|ref|ref_|srsltid|yclid|igshid|"
                      r"spm|_pos|_sid|_ss|_psq|_v|sc_cid|trk|tracking|affiliate|aff|clickid)$", re.I)


def norm_url(url):
    """Lower-case host without www, no fragment, tracking parameters removed, the rest sorted. Variant ids stay."""
    p = urlparse(url.strip())
    q = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k))
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunparse((p.scheme.lower() or "https", host(url), path, "", urlencode(q), ""))


def strip_query_for_export(url, keep=("variant", "id", "sku", "pid", "listingid", "mls", "p", "product_id")):
    """Customer URLs can carry personal or session data in the query: keep only parameters that pick the page."""
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() in keep]
    return urlunparse((p.scheme, p.netloc, p.path, "", urlencode(q), ""))


# ---------------------------------------------------------------- platform templates (split unit)
_THEMES = [
    ("shopify", re.compile(r'Shopify\.theme\s*=\s*\{[^}]*?"schema_name"\s*:\s*"([^"]{2,60})"')),
    ("shopify", re.compile(r'Shopify\.theme\s*=\s*\{[^}]*?"name"\s*:\s*"([^"]{2,60})"')),
    ("wordpress", re.compile(r"/wp-content/themes/([a-z0-9_\-]{2,60})/", re.I)),
    ("magento", re.compile(r"/static/(?:version\d+/)?frontend/([A-Za-z0-9_]+/[A-Za-z0-9_\-]+)/")),
    ("prestashop", re.compile(r"/themes/([a-z0-9_\-]{2,60})/assets/", re.I)),
    ("opencart", re.compile(r"catalog/view/theme/([a-z0-9_\-]{2,60})/", re.I)),
]
# real-estate site vendors (IDX / agent-site builders): one vendor's template often serves hundreds of agencies
_RE_VENDORS = [(n, re.compile(p, re.I)) for n, p in [
    ("kvcore", r"kvcore|insiderealestate"), ("boomtown", r"boomtownroi"), ("sierra", r"sierrainteractive"),
    ("placester", r"placester"), ("realtyna", r"realtyna|/wpl_"), ("idxbroker", r"idxbroker"),
    ("showcaseidx", r"showcaseidx"), ("ihomefinder", r"ihomefinder"), ("union_street_media", r"unionstreetmedia|usm-"),
    ("luxurypresence", r"luxurypresence"), ("agentfire", r"agentfire"), ("realgeeks", r"realgeeks"),
    ("lofty", r"chime\.me|lofty\.com"), ("ylopo", r"ylopo"), ("buyingbuddy", r"buyingbuddy"),
]]


def template_id(raw_html):
    """'shopify:dawn', 'wordpress:astra', 're:kvcore' ... or None when no shared template is recognisable."""
    head = raw_html[:400_000]
    for platform, rx in _THEMES:
        m = rx.search(head)
        if m:
            name = re.sub(r"[^a-z0-9/]+", "-", m.group(1).lower()).strip("-")
            name = re.sub(r"-(copy|backup|live|new|old|\d+)$", "", name)  # "Dawn - copy" is still Dawn
            return f"{platform}:{name}"
    for name, rx in _RE_VENDORS:
        if rx.search(head):
            return f"re:{name}"
    return None


# ---------------------------------------------------------------- real-estate PII
PHONE_KEYWORDS = r"\b(?:phone|tel|telephone|call|mobile|cell|fax|office|direct|whatsapp|text|telefon|tel[eé]fono|t[eé]l[eé]phone)"
_PHONE_FORMS = [
    re.compile(r"(?<![\w/=.-])\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?(?:[\s.\-]?\d{2,4}){2,4}(?![\w-])"),  # international, leading +
    re.compile(r"(?<![\w/=.$€£-])\(\d{3}\)\s?\d{3}[\s.\-]\d{4}(?![\w-])"),                       # (555) 010-1234
    re.compile(r"(?<![\w/=.$€£,-])\d{3}[.\-]\d{3}[.\-]\d{4}(?![\w-])"),                           # 555-010-1234
]
_PHONE_AFTER_WORD = re.compile(PHONE_KEYWORDS + r"\s*[:.#]?\s*(\+?[\d(][\d\s().\-]{6,18}\d)", re.I)
_TEL_HREF = re.compile(r"(href=[\"']?(?:tel|sms|callto):)[^\"'\s>]+", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}")
_MAILTO = re.compile(r"(href=[\"']?mailto:)[^\"'\s>]+", re.I)
_NAME_AFTER = re.compile(r"(\b(?i:listed by|listing agent|listing courtesy of|courtesy of|presented by|agent|broker|realtor|"
                         r"contact|listing provided by|listing office)\s*[:\-]?\s*(?:<[^>]+>\s*)*)"
                         r"((?:[A-Z][a-zA-Z'\-]*\.?\s){1,3}[A-Z][a-zA-Z'\-]+)")  # middle initials allowed
# a text node shaped like a person's name inside an element whose class names an agent, realtor or broker
_AGENT_BLOCK = re.compile(r'class="[^"]*(?:agent|realtor|broker)[^"]*"[^>]*>', re.I)
_NAME_NODE = re.compile(r">(\s*)([A-Z][a-z'\-]+(?:\s[A-Z]\.?)?(?:\s[A-Z][a-zA-Z'\-]+){1,2})(\s*)<")
_PERSON_KEYS = ("agent", "broker", "seller", "listingagent", "realestateagent", "author", "contactpoint", "employee",
                "accountablePerson".lower(), "provider")
_LD = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def person_names(raw_html):
    """Names of people the page's own markup declares (agents, brokers, sellers): masked in the training copy."""
    names = set()

    def walk(o, person_ctx=False):
        if isinstance(o, dict):
            t = o.get("@type")
            t = " ".join(t) if isinstance(t, list) else str(t or "")
            is_person = person_ctx or any(x in t for x in ("Person", "RealEstateAgent"))
            if is_person and isinstance(o.get("name"), str):
                n = o["name"].strip()
                if 4 <= len(n) <= 60 and " " in n:
                    names.add(n)
            for k, v in o.items():
                walk(v, k.lower().replace("_", "") in _PERSON_KEYS)
        elif isinstance(o, list):
            for v in o:
                walk(v, person_ctx)
    for m in _LD.finditer(raw_html or ""):
        try:
            walk(json.loads(m.group(1)))
        except ValueError:
            continue
    return names


def mask_text(s, names=()):
    """Phones, e-mails and the given names -> placeholders. Returns (text, counts)."""
    c = {"phone": 0, "email": 0, "name": 0}
    if not isinstance(s, str) or not s:
        return s, c

    def sub(rx, rep, key, text):
        new, n = rx.subn(rep, text)
        c[key] += n
        return new
    s = sub(_TEL_HREF, r"\1[phone]", "phone", s)
    s = sub(_MAILTO, r"\1[email]", "email", s)
    s = sub(_EMAIL, "[email]", "email", s)
    s = sub(_PHONE_AFTER_WORD, lambda m: m.group(0).replace(m.group(1), "[phone]"), "phone", s)
    for rx in _PHONE_FORMS:
        s = sub(rx, "[phone]", "phone", s)
    for n in sorted(names, key=len, reverse=True):
        if n in s:
            c["name"] += s.count(n)
            s = s.replace(n, "[agent]")
    s = sub(_NAME_AFTER, r"\1[agent]", "name", s)
    out, last = [], 0
    for m in _AGENT_BLOCK.finditer(s):
        if m.end() < last:
            continue
        end = min(len(s), m.end() + 600)
        seg, n = _NAME_NODE.subn(r">\1[agent]\3<", s[m.end():end])
        c["name"] += n
        out.append(s[last:m.end()] + seg)
        last = end
    if out:
        s = "".join(out) + s[last:]
    return s, c


def mask_pii(html, raw_html=None):
    """Real-estate pages: mask agent names, phones and e-mails in the HTML a model will be trained on."""
    return mask_text(html, person_names(raw_html or html))


# ---------------------------------------------------------------- io
def sha256_file(path, chunk=8 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            n += 1
    return n


def write_json(path, obj):
    """Atomic: a reader never sees a half-written file (the manifest is read by a live server)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
        f.write("\n")
    os.replace(tmp, path)


def load_policy(path=POLICY):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def git_commit():
    try:
        import subprocess
        return subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except Exception:
        return None


def stable_bucket(key, n=100):
    return int(hashlib.md5(key.encode("utf-8")).hexdigest(), 16) % n
