"""Shared by every model in the bake-off: the tasks, the hidden input, and the scoring.

A task = one page whose OWN structured data (JSON-LD / microdata / meta) gives the answers.
Every model sees the page with that data stripped out ("hidden"), and is scored against it.
"""
import gzip
import json
import os
import re
import sys
import threading
import time
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "ai"))
from candidates import Page, structured  # noqa: E402
from fields import FIELDS, SITE_TYPES  # noqa: E402
from eval import same, visible  # noqa: E402
import engine  # noqa: E402
from multilabel import consensus  # noqa: E402

LISTINGS = {"ecommerce_listing", "real_estate_search", "job_search", "news_index"}
SCALAR_KINDS = {"title", "price", "rating", "count", "person", "org", "date", "address", "code", "beds", "baths", "area",
                "mileage", "year", "phone", "duration", "servings", "percent", "version", "bigmoney"}

HIDE = [
    (re.compile(r"<script[^>]*application/ld\+json[^>]*>.*?</script>", re.I | re.S), ""),
    (re.compile(r"<meta\b(?![^>]*(?:charset|viewport))[^>]*>", re.I), ""),
    (re.compile(r'\s(?:itemprop|itemscope|itemtype|itemid|property|typeof|vocab|resource)(?:="[^"]*"|=\'[^\']*\'|(?=[\s>]))', re.I), ""),
]


def hide(html):
    for rx, rep in HIDE:
        html = rx.sub(rep, html)
    return html


def plausible(kind, value):
    """A label that cannot be right for its kind is dropped (a breadcrumb 'Accueil' given as the address)."""
    s = str(value)
    if kind == "address":
        return len(s) >= 6 and bool(re.search(r"\d", s))  # a street number or a postcode
    if kind == "phone":
        return 7 <= len(re.sub(r"\D", "", s)) <= 15
    if kind == "rating":
        try:
            return 0 < float(value) <= 10
        except (TypeError, ValueError):
            return False
    if kind in ("price", "count"):
        try:
            return float(value) > 0
        except (TypeError, ValueError):
            return False
    if kind == "image":
        return s.startswith("http") and len(s) > 12
    if kind == "text":
        return len(s) >= 30
    if kind == "currency":
        return bool(re.fullmatch(r"[A-Z]{3}", s))
    if kind == "bool":
        return isinstance(value, bool)
    return True


PRODUCT_EXTRA = ("currency", "in_stock", "image", "description", "original_price")  # labels added 24 Oct 2026


def _norm_text(s):
    import html as _html
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", str(s)))).strip()


def product_extra_truth(page, truth):
    """The product fields the October key never labelled, from the page's own markup (JSON-LD / meta / itemprop):
    currency, availability, main image, description; plus a weak original price: the one struck-through / old-price
    value on the page that is above the labelled price."""
    from candidates import structured
    import product_finders as pf
    out = {}
    fields = {f["name"]: f for f in FIELDS["ecommerce_product"]}
    for name in ("currency", "in_stock", "image", "description"):
        v, _ = structured(page, fields[name])
        if v is None:
            continue
        if name == "image":
            v = pf.norm_image(v if isinstance(v, str) else (v[0] if isinstance(v, list) and v else None))
        elif name == "description":
            v = _norm_text(v)[:300]
        elif name == "currency":
            v = str(v).strip().upper()[:3]
        if v not in (None, ""):
            out[name] = v
    price = truth.get("price")
    if isinstance(price, (int, float)):
        olds = {c["value"]["value"] for c in pf.strike_prices(page) if c["value"]["value"] > price * 1.01}
        if len(olds) == 1:
            out["original_price"] = olds.pop()
    return out


def visible_kind(kind, v, text, hidden):
    """visible() for the kinds it does not cover: a photo is visible when its file is referenced in the page, a
    description when its opening appears in the text, a currency when its code or symbol does."""
    if kind == "image":
        stem = str(v).rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return len(stem) >= 4 and stem in hidden
    if kind == "text":
        head = _norm_text(v)[:60].lower()
        return len(head) >= 30 and head in re.sub(r"\s+", " ", text.lower())
    if kind == "currency":
        from candidates import CUR
        syms = [s for s, c in CUR.items() if c == str(v).upper()]
        return str(v).upper() in text or any(s in text for s in syms)
    if kind == "bool":
        return True
    return visible(v, text)


NAV_WORDS = {"home", "homepage", "главная", "inicio", "startseite", "accueil", "início", "anasayfa", "ana sayfa", "strona główna",
             "головна", "shop", "store", "products", "all products", "catalog", "catalogue"}


def junk_brand(v, title):
    """A markup brand that is really the product name, a menu word or a social handle (screenshot check, 25 Oct: 16% of
    training brand labels were wrong, mostly these)."""
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    low = s.lower()
    if not s or low in NAV_WORDS or s.startswith("@") or len(s) > 40:
        return True
    t = re.sub(r"\s+", " ", str(title or "")).strip().lower()
    return bool(t) and len(low) > 12 and (low == t or low in t and len(low) > 0.6 * len(t))


def clean_truth(task, visible_only=False):
    """Drop implausible labels; with visible_only, also those whose value the page (structured data hidden) never shows.
    Returns how many labels were dropped."""
    kinds = {f["name"]: f["kind"] for f in FIELDS.get(task["site_type"], [])}
    text = Page(task["hidden"], task["url"]).text(10**7) if visible_only else ""
    drop = [k for k, v in task["truth"].items()
            if not plausible(kinds.get(k), v) or (visible_only and not visible_kind(kinds.get(k), v, text, task["hidden"]))
            or (k == "brand" and junk_brand(v, task["truth"].get("title")))]
    for k in drop:
        del task["truth"][k]
        task.get("label_sources", {}).pop(k, None)
    return len(drop)


def _task(args):
    url, path, need_fields = args
    try:
        raw = (gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.endswith(".gz") else open(path, encoding="utf-8", errors="replace")).read()
        page = Page(raw, url)
        st, why = engine.structured_type(page, url)
        if not st or st.startswith("listing?") or not why.startswith("ld:"):
            return None  # only pages whose type the site itself declares
        # truth = CONFIDENT multi-source labels (site's own data + open-source parsers that agree)
        truth, sources = {}, {}
        lab = consensus(raw, url, st, page)
        wanted = {f["name"] for f in FIELDS.get(st, []) if f["kind"] in SCALAR_KINDS and f.get("question")}
        for name, l in lab.items():
            if name in wanted and l["confident"] and not isinstance(l["value"], (list, dict)):
                truth[name], sources[name] = l["value"], l["sources"]
        if need_fields and not truth and st not in LISTINGS:
            return None
        if st == "ecommerce_product" and os.environ.get("PRODUCT_EXTRA_LABELS", "1") != "0":
            for k, v in product_extra_truth(page, truth).items():
                truth[k], sources[k] = v, ["markup" if k != "original_price" else "struck-price"]
        return {"url": url, "site_type": st, "truth": truth, "label_sources": sources, "hidden": hide(raw)}
    except Exception:
        return None


def host_of(url):
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "").removeprefix("www.")


def in_bucket(url, spec):
    """spec 'k/n': keep hosts whose md5 % n == k; '!k/n': the complement. A fixed, reproducible host split."""
    if not spec:
        return True
    import hashlib
    neg = spec.startswith("!")
    k, n = (int(x) for x in spec.lstrip("!").split("/"))
    hit = int(hashlib.md5(host_of(url).encode()).hexdigest(), 16) % n == k
    return hit != neg


def load_tasks(corpus, limit=0, need_fields=True, workers=None, bucket=""):
    """corpus: one dir or several comma-separated, each with manifest.jsonl (bulk) or manifest.json (small).
    Returns tasks with truth. bucket: optional host split ('0/7' = test hosts, '!0/7' = the rest).
    Labelling runs in parallel (workers = all cores by default)."""
    rows = []
    for cdir in str(corpus).split(","):
        if os.path.exists(os.path.join(cdir, "manifest.jsonl")):
            for l in open(os.path.join(cdir, "manifest.jsonl"), encoding="utf-8"):
                r = json.loads(l)
                if r.get("ok") and in_bucket(r["url"], bucket):
                    rows.append((r["url"], os.path.join(cdir, "html", r["file"]), need_fields))
        else:
            for r in json.load(open(os.path.join(cdir, "manifest.json"), encoding="utf-8")):
                if r.get("ok") and in_bucket(r["url"], bucket):
                    rows.append((r["url"], os.path.join(cdir, r["industry"], r["host"], r["file"]), need_fields))
    if limit:
        rows = rows[: int(limit * 1.6)]  # some pages carry no declared type; over-read then cut
    # pods report the host's cores (96) but are capped by a cgroup quota (8.5 vCPU): LABEL_WORKERS sets the real number
    workers = workers or int(os.environ.get("LABEL_WORKERS", "0")) or min(32, os.cpu_count() or 4)
    if workers > 1 and len(rows) > 20:
        import multiprocessing as mp
        with mp.get_context("spawn").Pool(workers) as pool:
            tasks = [t for t in pool.imap(_task, rows, chunksize=8) if t]
    else:
        tasks = [t for t in map(_task, rows) if t]
    return tasks[:limit] if limit else tasks


def type_ok(got, exp):
    return got == exp or (got in LISTINGS and exp in LISTINGS and False)


class GpuSampler:
    """Peak GPU memory (MiB) and mean utilisation while a run is going."""
    def __init__(self):
        self.peak, self.util, self._stop = 0, [], False

    def _loop(self):
        while not self._stop:
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout.strip().splitlines()[0]
                m, u = (int(x) for x in out.split(","))
                self.peak, _ = max(self.peak, m), self.util.append(u)
            except Exception:
                pass
            time.sleep(1)

    def __enter__(self):
        threading.Thread(target=self._loop, daemon=True).start()
        return self

    def __exit__(self, *a):
        self._stop = True


def pct(a, p):
    s = sorted(a)
    return s[min(len(s) - 1, int(len(s) * p))] if s else None


def score(tasks, preds, wall_s, gpu, meta):
    """preds[i] = {site_type, fields:{name: value}, ms}. Returns the summary dict."""
    n = len(tasks)
    t_ok = sum(1 for t, p in zip(tasks, preds) if p and p.get("site_type") == t["site_type"])
    f_tot = f_ok = f_filled = 0
    per_field = {}
    for t, p in zip(tasks, preds):
        for name, truth in t["truth"].items():
            got = (p or {}).get("fields", {}).get(name)
            ok = got is not None and same(got, truth)
            f_tot += 1
            f_ok += ok
            f_filled += got is not None
            d = per_field.setdefault(name, [0, 0])
            d[0] += 1
            d[1] += ok
    lat = [p["ms"] for p in preds if p and p.get("ms") is not None]
    return {
        **meta, "pages": n,
        "site_type_acc": round(t_ok / n, 4) if n else None,
        "field_acc": round(f_ok / f_tot, 4) if f_tot else None,
        "field_coverage": round(f_filled / f_tot, 4) if f_tot else None,
        "fields_judged": f_tot,
        "latency_ms_p50": pct(lat, 0.5), "latency_ms_p95": pct(lat, 0.95), "latency_ms_max": max(lat) if lat else None,
        "throughput_pages_s": round(n / wall_s, 2) if wall_s else None,
        "gpu_peak_mib": gpu.peak if gpu else None, "gpu_util_mean": round(sum(gpu.util) / len(gpu.util), 1) if gpu and gpu.util else None,
        "per_field": {k: round(v[1] / v[0], 3) for k, v in sorted(per_field.items(), key=lambda kv: -kv[1][0])},
        "errors": sum(1 for p in preds if not p or p.get("error")),
    }


def all_fields():
    """Union of scalar fields across site types: what a one-shot LLM is asked to fill."""
    out = {}
    for st, fs in FIELDS.items():
        for f in fs:
            if f["kind"] in SCALAR_KINDS and f.get("question"):
                out.setdefault(f["name"], f)
    return out


NUMERIC = {"price", "rating", "count", "beds", "baths", "mileage", "year", "servings", "percent"}
