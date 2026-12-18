"""Shared helpers for the listing specialist research (phase 1).

Paths: code lives in scrape-ai/listing, every page, gold file, prediction and checkpoint under RUN (<run folder>/listing).
Canonical DOM: lxml.html of the stored raw HTML; every element gets data-lid = its preorder index, so gold, predictions and
every approach name the same element with one integer (the lid). Nothing here prints a secret.
"""
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode

from lxml import html as lhtml, etree

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
RUN_ROOT = os.environ.get("SCRAPE_AI_RUN") or os.path.join(REPO, "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
RUN = os.environ.get("LISTING_RUN", os.path.join(RUN_ROOT, "listing"))      # eval pages, gold, first shots (read)
# new writes (10 Nov, D: page file filled the disk): <LISTING_OUT>, 1 GB budget; reads fall back to RUN
OUT = os.environ.get("LISTING_OUT", os.path.join(tempfile.gettempdir(), "scrape-ai-listing"))
PAGES = os.path.join(RUN, "pages")
# which sealed eval set approaches run on and are scored against: eval1 (phase 1, 90 pages, now "seen") or eval2
# (fresh, 11 Nov 2026); LISTING_EVAL=eval2 switches gold, page folder and summary
EVAL = os.environ.get("LISTING_EVAL", "eval1")
if EVAL == "eval2":
    GOLD = os.path.join(RUN, "gold2", "materialised")
    GOLD_SPECS = os.path.join(RUN, "gold2", "specs")
    EVAL_SUB = "eval2_pages"
    SUMMARY = os.path.join(OUT, "eval2_summary.json")
elif EVAL == "eval3":  # third sealed set (11 Nov 2026 evening, model-family comparison); everything on C:
    GOLD = os.path.join(OUT, "gold3", "materialised")
    GOLD_SPECS = os.path.join(OUT, "gold3", "specs")
    EVAL_SUB = "eval3_pages"
    SUMMARY = os.path.join(OUT, "eval3_summary.json")
else:
    GOLD = os.path.join(RUN, "gold")
    GOLD_SPECS = os.path.join(RUN, "gold", "specs")
    EVAL_SUB = "pages"
    SUMMARY = os.path.join(RUN, "gold", "_summary.json")
PREDS = os.path.join(OUT, "preds" if os.environ.get("LISTING_EVAL", "eval1") == "eval1" else "preds_" + os.environ["LISTING_EVAL"])
SHOTS = os.environ.get("LISTING_SHOTS", os.path.join(OUT, "shots"))
LEDGER = os.path.join(OUT, "ledger.jsonl")
CREDIT_CAP = 10 ** 9   # no credit cap; spend is still logged as information
USD_CAP = 10.0

for p in (os.path.join(REPO, "ai"), os.path.join(REPO, "autoparser")):
    if p not in sys.path:
        sys.path.insert(0, p)


def secret(name):
    """The environment first, then the repo's .env (autoparser/core/secrets_env.py); never printed."""
    from core.secrets_env import secret as _s
    return _s(name)


# ---------- spend ledger (credits and $ used by this research only) ----------

def ledger_add(kind, url, cost, **extra):
    os.makedirs(RUN, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "url": url, "cost": cost, **extra}
    # several teams append at once (12 Nov 2026). Windows appends are seek + write, not atomic, so concurrent writers
    # tear or overwrite lines: take a byte lock on a side file around the append.
    data = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
    with open(LEDGER + ".lock", "a+b") as lf:
        locked = _lock(lf)
        try:
            with open(LEDGER, "ab") as f:
                f.write(data)
        finally:
            if locked:
                _unlock(lf)


def _lock(f, wait_s=30.0):
    """Exclusive lock on the first byte of f; False when it could not be taken in time (the caller writes anyway)."""
    t0 = time.time()
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.time() - t0 > wait_s:
                return False
            time.sleep(0.005)


def _unlock(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def ledger_totals():
    credits, usd, n = 0, 0.0, 0
    if os.path.exists(LEDGER):
        for line in open(LEDGER, encoding="utf-8", errors="replace"):
            try:
                r = json.loads(line)
            except ValueError:      # a torn line from a concurrent writer must not stop every fetch
                continue
            if not isinstance(r, dict) or "kind" not in r:
                continue
            n += 1
            if r["kind"] == "scrapedo":
                credits += int(r.get("cost") or 0)
            else:
                usd += float(r.get("cost") or 0)
    return {"credits": credits, "usd": round(usd, 4), "calls": n}


# ---------- page store ----------

def page_id(url):
    host = (urlparse(url).hostname or "x").removeprefix("www.")
    return re.sub(r"[^a-z0-9.]+", "-", host.lower()) + "_" + hashlib.sha1(url.encode()).hexdigest()[:10]


def page_path(pid, sub="pages"):
    for root in (OUT, RUN):
        p = os.path.join(root, sub, pid + ".html.gz")
        if os.path.exists(p):
            return p
    return os.path.join(OUT, sub, pid + ".html.gz")


SAVE_ROOT = os.environ.get("LISTING_SAVE_ROOT", OUT)  # big fetches may go to RUN (D:) when C: is short


def save_page(pid, html, meta, sub="pages"):
    os.makedirs(os.path.join(SAVE_ROOT, sub), exist_ok=True)
    with gzip.open(os.path.join(SAVE_ROOT, sub, pid + ".html.gz"), "wt", encoding="utf-8") as f:
        f.write(html)
    with open(os.path.join(SAVE_ROOT, sub, pid + ".json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)


def load_page(pid, sub="pages"):
    with gzip.open(page_path(pid, sub), "rt", encoding="utf-8") as f:
        html = f.read()
    meta_p = os.path.join(os.path.dirname(page_path(pid, sub)), pid + ".json")
    meta = json.load(open(meta_p, encoding="utf-8")) if os.path.exists(meta_p) else {}
    return html, meta


# ---------- canonical DOM ----------

_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)


def parse_doc(raw):
    """lxml tree of the raw HTML with data-lid on every element (preorder). Same input, same lids."""
    raw = _XML_DECL.sub("", raw or "") or "<html></html>"
    try:
        doc = lhtml.fromstring(raw)
    except (etree.ParserError, ValueError):
        doc = lhtml.fromstring("<html><body></body></html>")
    if doc.tag != "html":  # fragments: wrap so paths start at html
        root = doc.getroottree().getroot()
        doc = root
    i = 0
    for el in doc.iter():
        if isinstance(el.tag, str):
            el.set("data-lid", str(i))
            i += 1
    return doc


def lid(el):
    v = el.get("data-lid") if el is not None else None
    return int(v) if v is not None else None


def by_lid(doc):
    return {int(e.get("data-lid")): e for e in doc.iter() if isinstance(e.tag, str) and e.get("data-lid") is not None}


SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "head", "meta", "link", "iframe", "path", "defs", "use", "g"}


def ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def text_of(el, limit=None):
    """Visible-ish text: skips script/style/svg/noscript/template subtrees."""
    parts = []

    def walk(e):
        if not isinstance(e.tag, str):
            if e.tail:
                parts.append(e.tail)
            return
        if e.tag in SKIP_TAGS:
            if e.tail:
                parts.append(e.tail)
            return
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
            if limit and sum(len(p) for p in parts) > limit * 2:
                break
        if e.tail:
            parts.append(e.tail)

    if el.text:
        parts.append(el.text)
    for c in el:
        walk(c)
    t = ws(" ".join(parts))
    return t[:limit] if limit else t


def norm_text(s):
    return ws(s).casefold()


# ---------- URLs ----------

TRACKING = re.compile(r"^(utm_|gclid|fbclid|mc_|ref$|ref_|_ga|spm|scm|pd_rd|pf_rd|qid$|sr$|crid$|sprefix$|dib|keywords$|"
                      r"tag$|srsltid|trk|trackingId|refId|position$|pageNum$|from$|src$|sid$)", re.I)


def canon_url(u, base=None):
    if not u:
        return None
    u = u.strip()
    if u.startswith(("javascript:", "mailto:", "tel:", "#", "data:")):
        return None
    if base:
        u = urljoin(base, u)
    p = urlparse(u)
    if p.scheme not in ("http", "https"):
        return None
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
    host = (p.hostname or "").removeprefix("www.")
    path = re.sub(r"/+$", "", p.path) or "/"
    return urlunparse(("https", host, path, "", urlencode(sorted(q)), ""))


def reg_domain(url_or_host):
    h = urlparse(url_or_host).hostname if "://" in url_or_host else url_or_host
    h = (h or "").lower().removeprefix("www.")
    parts = h.split(".")
    if len(parts) >= 3 and (parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu", "ne", "or", "gob") and len(parts[-1]) == 2):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def brand_of(url_or_host):
    """amazon.de and amazon.com share a brand: used to keep a brand out of training when it is in the eval set."""
    return reg_domain(url_or_host).split(".")[0]


def jdump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def jload(path, default=None):
    if not os.path.exists(path):
        return default
    return json.load(open(path, encoding="utf-8"))


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
