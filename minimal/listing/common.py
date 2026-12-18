"""Shared helpers of the listing engine: the canonical DOM (lxml tree, data-lid = preorder index on every element),
text and URL helpers, and the page store.

The page store is memory only here: lserve.py puts the request's page under a one-off id (MEM) and the copied
code reads it back with load_page(), exactly as the research code reads a stored page from disk. Nothing is
written to disk, and nothing here reads a secret.
Copied by tools/listing_sync.py from scrape-ai/listing/common.py: only the definitions the serving path needs, each
character for character and in source order (15 kept; left out: HERE, REPO, RUN_ROOT, RUN, OUT, PAGES, EVAL, PREDS, SHOTS, LEDGER, CREDIT_CAP, USD_CAP, secret, ledger_add, _lock, _unlock, ledger_totals, page_path, SAVE_ROOT, save_page, load_page, read_jsonl).
"""
import hashlib
import json
import os
import re
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode

from lxml import html as lhtml, etree

OUT = RUN = ""   # the research folders: unused here (kept because p2.py builds a default path from OUT)
MEM = {}           # page id -> (raw html, {"url", "entity"}): the request's page while it is parsed


def load_page(pid, sub="pages"):
    """The page of the running request (the research code loads a stored page here)."""
    return MEM[pid]


def page_id(url):
    host = (urlparse(url).hostname or "x").removeprefix("www.")
    return re.sub(r"[^a-z0-9.]+", "-", host.lower()) + "_" + hashlib.sha1(url.encode()).hexdigest()[:10]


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
