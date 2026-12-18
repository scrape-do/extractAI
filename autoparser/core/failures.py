"""Laya failure sites (25 Oct 2026): when the writer, with the screenshots, finds Laya inaccurate on a site, those
results and many more pages from that site are saved and used in the next training round.

After a parser passes every check (screenshots, backend referee, every request the site sent), its output is the
verified answer for the site. Laya's own answers on the same pages are graded against it; a site where Laya is below
FAILURE_LAYA_ACC, or where screenshots / the backend proved Laya wrong on a field, is a failure site. Its pages are kept
on disk as training data: the build's pages now, every later page the site serves (with the parser's answer as the
label), and up to FAILURE_HARVEST_PAGES more product pages found in the site's sitemaps; at most FAILURE_MAX_PAGES a site.

Layout (the registry is the disk, so it survives resets and restarts):
  data/failures/<host>__<page_type>/meta.json    grade, parser version, counts
  data/failures/<host>__<page_type>/pages.jsonl  one row per page: url, labels (verified parser output), laya, provenance
  data/failures/<host>__<page_type>/html/<sha1(url)>.html.gz
tools/export_failures.py turns them into training tasks (sealed and eval sites excluded).
"""
import gzip
import hashlib
import json
import os
import random
import re
import threading
import time
from urllib.parse import urljoin, urlparse

from . import checks, settings
from .laya import fields_for

ROOT = os.path.join(settings.DATA, "failures")
_lock = threading.Lock()
GRADE_SKIP = {"breadcrumbs", "description", "image"}  # long or many-valued: graded loosely elsewhere, not a training signal


def site_dir(key):
    host, page_type = key.split("|")[0], key.split("|")[1]
    return os.path.join(ROOT, re.sub(r"[^\w.-]+", "_", host) + "__" + page_type)


def grade(spec, report, samples, page_type):
    """Laya vs the verified parser on the build's pages. samples: [{url, laya}] -> dict(acc, judged, fields{f: [right, n]},
    proven_wrong[...]). A field counts where the parser has a value; Laya empty there is a miss."""
    kinds = {f["name"]: f["kind"] for f in fields_for(page_type)}
    outs = {o["url"]: o["data"] for o in report.get("outputs") or []}
    fields = [f for f in (spec.get("fields") or {}) if f in kinds and f not in GRADE_SKIP]
    per = {f: [0, 0] for f in fields}
    for smp in samples:
        out = outs.get(smp["url"])
        if out is None:
            continue  # set aside by the writer (not a product page)
        laya = smp.get("laya") or {}
        for f in fields:
            a = out.get(f)
            if checks.empty(a):
                continue
            per[f][1] += 1
            per[f][0] += int(not checks.empty(laya.get(f)) and bool(checks.agree_laya(kinds[f], a, laya.get(f))))
    right, n = sum(r for r, _ in per.values()), sum(t for _, t in per.values())
    return {"acc": round(right / n, 4) if n else None, "judged": n, "fields": {f: v for f, v in per.items() if v[1]},
            "proven_wrong": sorted(report.get("laya_unreliable") or []), "pages": len(outs)}


def is_failure(g, s):
    if not g or not g.get("judged"):
        return False
    return (g["acc"] is not None and g["acc"] < s["FAILURE_LAYA_ACC"]) or bool(g.get("proven_wrong"))


def load(key):
    """The site's failure record (meta.json) or None."""
    try:
        with open(os.path.join(site_dir(key), "meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _write_meta(d, meta):
    tmp = os.path.join(d, "meta.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(d, "meta.json"))


def mark(key, page_type, version, g, report):
    """Record (or refresh) a failure site; returns its meta."""
    d = site_dir(key)
    with _lock:
        os.makedirs(os.path.join(d, "html"), exist_ok=True)
        meta = load(key) or {"key": key, "page_type": page_type, "first_ts": time.time(), "pages": 0, "by_source": {}}
        vis = report.get("visual") or {}
        meta.update(parser_version=version, grade=g, updated_ts=time.time(),
                    verified={"validated_on": report.get("n"), "screenshots_ok": vis.get("ok"), "screenshots_judged": vis.get("judged"),
                              "endpoint_agree": (report.get("endpoint") or {}).get("agree"),
                              "endpoint_judged": (report.get("endpoint") or {}).get("judged")})
        _write_meta(d, meta)
        return meta


def _saved_urls(d):
    p = os.path.join(d, "pages.jsonl")
    if not os.path.exists(p):
        return set()
    with open(p, encoding="utf-8") as f:
        return {json.loads(line)["url"] for line in f if line.strip()}


def save_page(key, url, html, labels, version, source, laya=None, laya_conf=None, rid=None, tenant="demo", s=None):
    """Keep one page of a failure site (dedupe by URL, cap FAILURE_MAX_PAGES). -> True when written."""
    s = s or settings.get()
    d = site_dir(key)
    if not html or not labels:
        return False
    with _lock:
        meta = load(key)
        if meta is None or meta.get("pages", 0) >= s["FAILURE_MAX_PAGES"]:
            return False
        if url in _saved_urls(d):
            return False
        name = hashlib.sha1(url.encode("utf-8")).hexdigest() + ".html.gz"
        os.makedirs(os.path.join(d, "html"), exist_ok=True)
        with gzip.open(os.path.join(d, "html", name), "wt", encoding="utf-8") as f:
            f.write(html)
        row = {"url": url, "rid": rid, "ts": time.time(), "html": name, "labels": labels,
               "laya": laya, "laya_conf": laya_conf,
               # provenance (security research, 25 Oct): where the label came from and who asked for the page
               "provenance": {"label": "parser-verified", "parser_version": version, "source": source, "tenant": tenant}}
        with open(os.path.join(d, "pages.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        meta["pages"] = meta.get("pages", 0) + 1
        meta["by_source"][source] = meta["by_source"].get(source, 0) + 1
        _write_meta(d, meta)
        return True


# ---------------------------------------------------------------- harvest: more product pages from the site's sitemaps

_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", re.I)


def _shape(url):
    p = [x for x in urlparse(url).path.split("/") if x]
    return (p[0] if len(p) > 1 else "", len(p))


def sitemap_urls(sample_urls, fetch, want, seen, max_files=12):
    """Product-page URLs shaped like the site's known ones (same first path segment and depth +-1), from robots.txt
    sitemaps or /sitemap.xml. fetch(url) -> text or None."""
    if not sample_urls:
        return []
    u0 = urlparse(sample_urls[0])
    origin = f"{u0.scheme}://{u0.netloc}"
    shapes = {_shape(u) for u in sample_urls}
    firsts = {a for a, _ in shapes}
    depths = {b for _, b in shapes}
    site = u0.netloc.lower().removeprefix("www.")

    def own(u):  # robots.txt is the site's to write: only sitemaps on the site's own domain are fetched (no SSRF hop)
        p = urlparse(u)
        h = (p.hostname or "").lower().removeprefix("www.")
        return p.scheme in ("http", "https") and (h == site or h.endswith("." + site))
    queue = []
    robots = fetch(origin + "/robots.txt") or ""
    queue += [m.strip() for m in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots) if own(m.strip())]
    if not queue:
        queue = [origin + "/sitemap.xml", origin + "/sitemap_index.xml"]
    found, files = [], 0
    while queue and files < max_files and len(found) < want * 4:
        sm = queue.pop(0)
        files += 1
        xml = fetch(sm) or ""
        for loc in _LOC.findall(xml):
            loc = urljoin(sm, loc.strip())
            if urlparse(loc).netloc.lower().removeprefix("www.") != u0.netloc.lower().removeprefix("www."):
                continue
            if re.search(r"\.xml(\.gz)?$|sitemap", loc, re.I):
                if not loc.endswith(".gz") and own(loc):
                    (queue.insert(0, loc) if re.search(r"product|item|listing|property", loc, re.I) else queue.append(loc))
                continue
            a, b = _shape(loc)
            if loc in seen or (firsts - {""} and a not in firsts) or not any(abs(b - x) <= 1 for x in depths):
                continue
            found.append(loc)
    random.Random(len(found)).shuffle(found)
    return found[:want]


def harvest(key, spec, sample_urls, fetch_page, run_parser, s=None, on_event=None):
    """Fetch up to FAILURE_HARVEST_PAGES more pages of a failure site and keep those the parser reads as product pages
    (title and price, or the page type's first two required fields). fetch_page(url) -> html or None. -> pages kept."""
    s = s or settings.get()
    emit = on_event or (lambda *a, **k: None)
    want = s["FAILURE_HARVEST_PAGES"]
    if want <= 0:
        return 0
    d = site_dir(key)
    seen = _saved_urls(d) | set(sample_urls)
    urls = sitemap_urls(sample_urls, fetch_page, want, seen)
    need = [f for f in checks.required_fields(key.split("|")[1]) if f in (spec.get("fields") or {})][:2]
    kept = tried = 0
    for url in urls:
        meta = load(key) or {}
        if meta.get("pages", 0) >= s["FAILURE_MAX_PAGES"]:
            break
        tried += 1
        html = fetch_page(url)
        if not html:
            continue
        try:
            out = run_parser(spec, html, url)
        except Exception:
            continue
        if need and any(checks.empty(out.get(f)) for f in need):
            continue  # not a product page (category, 404 page) by the site's own parser
        kept += save_page(key, url, html, out, spec.get("version"), "harvest", s=s)
    with _lock:
        meta = load(key)
        if meta is not None:
            meta["harvest"] = {"found": len(urls), "fetched": tried, "kept": kept, "ts": time.time()}
            _write_meta(d, meta)
    emit("failure.harvested", found=len(urls), fetched=tried, kept=kept)
    return kept


def summary():
    """Every failure site on disk: [{key, acc, pages, by_source, fields}]."""
    out = []
    if not os.path.isdir(ROOT):
        return out
    for name in sorted(os.listdir(ROOT)):
        try:
            with open(os.path.join(ROOT, name, "meta.json"), encoding="utf-8") as f:
                m = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, NotADirectoryError):
            continue
        out.append({"key": m.get("key"), "acc": (m.get("grade") or {}).get("acc"), "pages": m.get("pages", 0),
                    "by_source": m.get("by_source", {}), "proven_wrong": (m.get("grade") or {}).get("proven_wrong", []),
                    "harvest": m.get("harvest")})
    return out
