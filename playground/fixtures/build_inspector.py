"""The site inspector's recorded fixture for mock mode, built from the October autoparser demo.

  python playground/fixtures/build_inspector.py [--sheets DIR] [--check]

Reads autoparser/data/autoparser.db read-only (65 parsers written by a coding agent, their jobs, attempt logs,
checks and screenshot checks, the sample stacks, 9,649 requests with Laya and parser outputs) and writes:

  playground/fixtures/inspector/recorded.db.gz   a gzipped SQLite file with minimal's exact schema (the tables of
                                                 minimal/core/store.py) holding only the picked sites' rows, plus a
                                                 `meta` table (source, built, hosts, note)
  playground/fixtures/inspector/shots/<host>/job<id>-<name>.jpg
                                                 the screenshot tiles those jobs reference (plain and outlined),
                                                 960 px wide at most, JPEG quality 72

The screenshot paths inside jobs.visual and jobs.attempt_log are rewritten to `<host>/job<id>-<name>.jpg` (relative to
fixtures/inspector/shots/); a tile that is missing or was dropped is taken out of its list, so the UI never shows a
broken image. Ids (requests, jobs) are the October ones.

Personal data (names, phones and e-mails of people stay out of demo fixtures; other pages are picked, values are never
altered): every value the inspector can show is scanned (outputs, comparisons, the jobs' failures, verdicts and notes).
A request with an e-mail address, a phone number or a person's name is left out with its outputs, check and sample row;
a site whose job carries one is left out whole. Screenshot tiles were looked at one by one: DROP_SHOTS lists the ones
left out and why. --sheets DIR writes contact sheets of the kept tiles for that review (outside the repo).

Load it back: c = sqlite3.connect(":memory:"); c.deserialize(gzip.decompress(open(path, "rb").read())).
"""
import argparse
import datetime
import gzip
import json
import os
import re
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))                  # playground/fixtures
ROOT = os.path.dirname(os.path.dirname(HERE))                       # the repo
SRC = os.path.join(ROOT, "autoparser", "data")
SRC_DB = os.path.join(SRC, "autoparser.db")
SRC_SHOTS = os.path.join(SRC, "shots")
OUT = os.path.join(HERE, "inspector")
OUT_DB = os.path.join(OUT, "recorded.db.gz")
OUT_SHOTS = os.path.join(OUT, "shots")
MAX_W, QUALITY = 960, 72
TABLES = ("keys", "requests", "outputs", "parsers", "comparisons", "samples", "jobs")
# The recorded run of sites with several structures (18 Dec 01:27): eBay (products, cars in two templates, list
# pages) and kleinanzeigen.de (cars, flats and list pages on one URL pattern). minimal's store with the new key and
# resolution columns; merged when INSPECTOR_MIXED_RUN names its folder (the run is not in the repo; unset or "none"
# skips it).
MIXED_RUN = os.environ.get("INSPECTOR_MIXED_RUN") or "none"
MIXED_LABEL = ("Recorded run (18 Dec 2026, sites with several structures: one key per page type and template; "
               "the parser is a test writer that reads the title only)")

# Big, well-known shops first, then the states the inspector must show: ACTIVE with checks and K moves, ACTIVE with
# every request still on Laya (the parser went live at the end), several writer attempts (lyko.com: 3, amazon.com,
# trendyol.com, langkilde-flagga.se: 2), a rejected build (empik.com, LEARNING), DEGRADED (langkilde-flagga.se), and
# one real estate site (junehomes.com: rental units, no agent on the page). cecotec.es, lucardi.nl and junehomes.com
# are also the three shops of the playground's "real" replay fixture.
HOSTS = ["amazon.com", "trendyol.com", "msi.com", "reebok.com.ar", "cecotec.es", "lucardi.nl", "lyko.com",
         "polene-paris.com", "empik.com", "langkilde-flagga.se", "junehomes.com"]

# Sites looked at and left out (personal data that picking other pages cannot remove).
LEFT_OUT = {
    "groupon.fr": "deal pages named after a person (a practitioner's full name in the URL and the title, also in "
                  "the writer's failure list and the screenshot check's pages)",
    "foxtons.co.uk": "every screenshot tile shows a branch phone number ('Or call us on ...', 'Call Foxtons ...')",
    "remax.com, coldwellbankerhomes.com, longandfoster.com, sothebysrealty.com":
        "private home listings (street addresses, agent cards on the pages); sothebysrealty.com also has phone "
        "numbers in descriptions",
}

# Requests left out by hand (a private person's name in a shown value; the automatic scan below finds e-mails and
# phone numbers). None needed for the sites above: the people named in them are public (see KEEP_NOTES).
DROP_REQUESTS = {}

# Screenshot tiles left out after looking at every kept tile (source path under autoparser/data/shots/ -> reason).
_LS = "langkilde-flagga.se_ecommerce_product/job499/"
_FOOTER = "footer with the shop's phone number and e-mail address"
DROP_SHOTS = {
    "cecotec.es_ecommerce_product/job509/B-plain-t2.png": "footer: a person-like e-mail address (the newsletter "
                                                           "field's example) and a WhatsApp number",
    "lyko.com_ecommerce_product/job542/A-plain-t2.png": "a customer review signed with the reviewer's name",
    "lyko.com_ecommerce_product/job542/C-plain-t2.png": "a customer review signed with the reviewer's name",
    _LS + "A-plain-t2.png": _FOOTER + ", and a review signed with the reviewer's name",
    _LS + "B-plain-t2.png": _FOOTER,
    _LS + "C-plain-t2.png": _FOOTER,
    _LS + "D-a1-t1.png": _FOOTER,
    _LS + "D-a2-t1.png": _FOOTER,
    _LS + "E-a2-t1.png": _FOOTER,
    _LS + "F-a2-t1.png": "a customer review signed with the reviewer's name",
}

# The rule followed: private people's names, phones and e-mails are out (reviewers, agents, a practitioner trading
# under her own name: groupon.fr). Names of public figures in the shops' own catalog stay, listed here; to leave them
# out too, take empik.com and lyko.com out of HOSTS (their names also sit in the writer's checks, so dropping the
# requests alone would not remove them).
KEEP_NOTES = ["empik.com sells poster prints titled with their artists (Toulouse-Lautrec, Degas, Winslow Homer, "
              "William Morris, Renoir) and one of an actor (Christopher Walken)",
              "lyko.com: brands named after people (Charles Worthington) and Fenty Beauty's copy naming its founder",
              "brand names made from a founder's name, on any shop, are brands, not people"]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\w/=.-])\+?\(?\d[\d\s().-]{5,}\d(?![\w/])")
YEARS = re.compile(r"(19|20)\d\d\s*[-/]\s*(19|20)\d\d")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}.*")
CODE_FIELDS = {"sku", "gtin", "gtin13", "ean", "mpn", "upc", "id", "product_id", "item_id", "model", "isbn"}
PERSON_FIELD = re.compile(r"^(agent|agent_name|contact|contact_name|broker|realtor|seller|author|listed_by|"
                          r"listing_agent|owner|landlord|reviewer|phone|email|telephone)$", re.I)
PNG = re.compile(r"^[\w.\-]+/job\d+/[\w.\-]+\.png$")


# ---------------------------------------------------------------- personal data scan

def _phones(text):
    out = []
    for m in PHONE.finditer(text):
        t = m.group(0).strip()
        digits = re.sub(r"\D", "", t)
        if not 7 <= len(digits) <= 15:
            continue
        groups = re.findall(r"\d+", t)
        if len(groups) < 2 and not t.startswith("+"):
            continue  # one run of digits, bare or in brackets: an id, an EAN, an article number
        if DATE.fullmatch(t) or YEARS.fullmatch(t):
            continue
        out.append(t)
    return out


SLOTS = {"parser", "laya", "ok", "value", "values", "expected", "shown_value", "note", "check", "ref", "used", "kind",
         "skipped", "sources", "page", "verdict", "url"}


def scan(value, field=None):
    """[(field, reason)] for every personal-data hit inside value (any JSON shape). The field a value belongs to is
    the item's "field" (verdicts, failures), else the dict key, except slot keys (parser, laya, value...) that keep the
    field of the level above (a check's {"sku": {"parser": ..., "laya": ...}})."""
    hits = []
    if isinstance(value, dict):
        ctx = value.get("field") if isinstance(value.get("field"), str) else None  # verdict / failure items
        for k, v in value.items():
            hits += scan(v, ctx or (field if k in SLOTS and field else k))
    elif isinstance(value, list):
        for v in value:
            hits += scan(v, field)
    elif isinstance(value, str):
        f = (field or "").lower()
        if PERSON_FIELD.match(f) and value.strip():
            hits.append((field, "a person field with a value"))
        if "://" in value and " " not in value.strip():
            return hits  # a URL
        if EMAIL.search(value):
            hits.append((field, "an e-mail address"))
        if f not in CODE_FIELDS and _phones(value):
            hits.append((field, "a phone number"))
    return hits


def _js(text):
    return json.loads(text) if text else None


def request_hits(src, rid):
    hits = []
    for o in src.execute("SELECT source, data, meta FROM outputs WHERE request_id=?", (rid,)):
        for col in ("data", "meta"):
            hits += [(f"{o['source']}.{col}.{f}", why) for f, why in scan(_js(o[col]))]
    for cm in src.execute("SELECT per_field FROM comparisons WHERE request_id=?", (rid,)):
        hits += [(f"check.{f}", why) for f, why in scan(_js(cm["per_field"]))]
    r = src.execute("SELECT error FROM requests WHERE id=?", (rid,)).fetchone()
    if r and r["error"]:
        hits += [("request.error", why) for _, why in scan(r["error"])]
    return hits


def job_hits(job):
    hits = []
    ck = _js(job["checks"]) or {}
    hits += [(f"checks.failures.{f}", why) for f, why in scan(ck.get("failures"))]
    for a in _js(job["attempt_log"]) or []:
        rep = a.get("report") or {}
        n = a.get("attempt")
        hits += [(f"attempt{n}.failures.{f}", why) for f, why in scan(rep.get("failures"))]
        hits += [(f"attempt{n}.verdicts.{f}", why) for f, why in scan(a.get("verdicts"))]
        hits += [(f"attempt{n}.notes", why) for _, why in scan(a.get("notes"), "notes")]
    vis = _js(job["visual"]) or {}
    hits += [(f"visual.verdicts.{f}", why) for f, why in scan(vis.get("verdicts"))]
    hits += [("job.error", why) for _, why in scan(job["error"] or "", "error")]
    return hits


# ---------------------------------------------------------------- screenshots

def shot_paths(obj):
    """Every screenshot path (source form) inside a JSON value."""
    out = set()
    if isinstance(obj, dict):
        for v in obj.values():
            out |= shot_paths(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= shot_paths(v)
    elif isinstance(obj, str) and PNG.match(obj):
        out.add(obj)
    return out


def new_name(host, path):
    job, name = path.split("/")[-2:]
    return f"{host}/{job}-{os.path.splitext(name)[0]}.jpg"


def rewrite(obj, mapping):
    """The value with every screenshot path replaced by its new path; paths with no new path leave their list."""
    if isinstance(obj, dict):
        return {k: rewrite(v, mapping) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rewrite(v, mapping) for v in obj
                if not (isinstance(v, str) and PNG.match(v) and v not in mapping)]
    if isinstance(obj, str) and PNG.match(obj):
        return mapping.get(obj)
    return obj


def convert(src_path, dst_path):
    from PIL import Image
    with Image.open(src_path) as im:
        im = im.convert("RGB")
        if im.width > MAX_W:
            im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        im.save(dst_path, "JPEG", quality=QUALITY, optimize=True, progressive=True)


# ---------------------------------------------------------------- build

def route_counts(rows):
    """{requests, laya, parser, checks} of request rows: a check request (route both) is a Laya call and a parser
    call, as minimal's counters count them."""
    n = {"requests": 0, "laya": 0, "parser": 0, "checks": 0}
    for r in rows:
        n["requests"] += 1
        route = r["route"]
        n["laya"] += route in ("laya", "both")
        n["parser"] += route in ("parser", "both")
        n["checks"] += route == "both"
    return n


def left_out_entry(all_rows, drop_ids, shots_personal):
    """What the overlay needs to say about rows and tiles left out for personal data: the run as recorded and the part
    not shown."""
    gone = [r for r in all_rows if r["id"] in drop_ids]
    return {"recorded": route_counts(all_rows), "left_out": {**route_counts(gone), "shots": shots_personal,
                                                             "why": "personal data"}}


def build():
    src = sqlite3.connect(f"file:{SRC_DB}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(":memory:")
    ddl = src.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                      "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, name").fetchall()
    for row in ddl:
        if row["type"] == "table" and row["name"] not in TABLES:
            continue
        dst.execute(row["sql"])
    dst.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")

    if os.path.isdir(OUT_SHOTS):
        shutil.rmtree(OUT_SHOTS)
    os.makedirs(OUT_SHOTS, exist_ok=True)

    report, dropped_sites, kept_hosts = [], [], []
    for host in HOSTS:
        krow = src.execute("SELECT * FROM keys WHERE host=? ORDER BY key", (host,)).fetchall()
        if len(krow) != 1:
            dropped_sites.append((host, f"{len(krow)} keys in the October DB (expected 1)"))
            continue
        krow = krow[0]
        key = krow["key"]
        jobs = src.execute("SELECT * FROM jobs WHERE key=? ORDER BY id", (key,)).fetchall()
        jh = [(j["id"], f, why) for j in jobs for f, why in job_hits(j)]
        if jh:
            dropped_sites.append((host, f"personal data in a job: {jh[:3]}"))
            continue
        rids = [r["id"] for r in src.execute("SELECT id FROM requests WHERE key=? ORDER BY id", (key,))]
        drop_req = {}
        for rid in rids:
            if rid in DROP_REQUESTS:
                drop_req[rid] = [("value", DROP_REQUESTS[rid])]
                continue
            h = request_hits(src, rid)
            if h:
                drop_req[rid] = sorted(set(h))
        keep = [r for r in rids if r not in drop_req]
        keep_set = set(keep)

        cols = lambda t: [c[1] for c in src.execute(f"PRAGMA table_info({t})")]  # noqa: E731
        def put(table, rows):
            cs = cols(table)
            dst.executemany(f"INSERT INTO {table} ({', '.join(cs)}) VALUES ({', '.join('?' * len(cs))})",
                            [tuple(r[c] for c in cs) for r in rows])

        put("keys", [krow])
        put("requests", [r for r in src.execute("SELECT * FROM requests WHERE key=? ORDER BY id", (key,))
                         if r["id"] in keep_set])
        outs = [o for o in src.execute("SELECT o.* FROM outputs o JOIN requests r ON r.id = o.request_id "
                                       "WHERE r.key=? ORDER BY o.request_id, o.source", (key,))
                if o["request_id"] in keep_set]
        put("outputs", outs)
        cmps = [c for c in src.execute("SELECT * FROM comparisons WHERE key=? ORDER BY request_id", (key,))
                if c["request_id"] in keep_set]
        put("comparisons", cmps)
        pars = src.execute("SELECT * FROM parsers WHERE key=? ORDER BY version", (key,)).fetchall()
        put("parsers", pars)
        smps = [dict(s) for s in src.execute("SELECT * FROM samples WHERE key=? ORDER BY ts, request_id", (key,))
                if s["request_id"] in keep_set]
        for s in smps:
            s["html_path"] = None
        put("samples", smps)

        # screenshots: every tile a job references (its final screenshot check and each attempt's)
        shots_kept, shots_dropped, mapping = 0, {}, {}
        jrows = []
        for j in jobs:
            paths = shot_paths(_js(j["visual"])) | shot_paths(_js(j["attempt_log"]))
            for p in sorted(paths):
                if p in DROP_SHOTS:
                    shots_dropped[p] = DROP_SHOTS[p]
                    continue
                sp = os.path.join(SRC_SHOTS, *p.split("/"))
                if not os.path.isfile(sp):
                    shots_dropped[p] = "missing on disk"
                    continue
                nn = new_name(host, p)
                convert(sp, os.path.join(OUT_SHOTS, *nn.split("/")))
                mapping[p] = nn
                shots_kept += 1
            jd = dict(j)
            for col in ("visual", "attempt_log"):
                if jd[col]:
                    jd[col] = json.dumps(rewrite(json.loads(jd[col]), mapping), ensure_ascii=False)
            jrows.append(jd)
        put("jobs", jrows)

        kept_hosts.append(host)
        all_rows = src.execute("SELECT id, route FROM requests WHERE key=? ORDER BY id", (key,)).fetchall()
        personal_shots = sum(1 for why in shots_dropped.values() if why != "missing on disk")
        report.append({"host": host, "key": key, "page_type": krow["page_type"], "state": krow["state"],
                       "requests": len(keep), "dropped": {r: drop_req[r] for r in sorted(drop_req)},
                       "jobs": len(jobs), "parsers": len(pars), "comparisons": len(cmps), "samples": len(smps),
                       "shots": shots_kept, "shots_dropped": shots_dropped,
                       **left_out_entry(all_rows, set(drop_req), personal_shots)})

    mixed = merge_mixed(dst)
    for h in mixed["hosts"]:
        if h not in kept_hosts:
            kept_hosts.append(h)
    report += mixed["report"]

    note = ("Requests with an e-mail address, a phone number or a person's name in a shown value were left out "
            f"({sum(len(r['dropped']) for r in report)} of {sum(len(r['dropped']) + r['requests'] for r in report)}); "
            f"screenshot tiles showing one were left out ({sum(len(r['shots_dropped']) for r in report)}).")
    meta = {"source": "autoparser/data/autoparser.db (October 2026 autoparser demo)",
            "built": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "hosts": json.dumps(kept_hosts), "note": note + " Sites left out for personal data: "
            + "; ".join(f"{h} ({why})" for h, why in LEFT_OUT.items()) + ".",
            "kept_names": " ".join(KEEP_NOTES),
            "shots": "fixtures/inspector/shots/<host>/job<id>-<name>.jpg (paths in jobs.visual and jobs.attempt_log)",
            **{f"label:{h}": MIXED_LABEL for h in mixed["hosts"]},
            **{f"run_notes:{h}": json.dumps(mixed["notes"], sort_keys=True) for h in mixed["hosts"] if mixed["notes"]},
            # per key: the run as recorded, and what was left out for personal data (the overlay says both)
            "recorded_counts": json.dumps({r["key"]: r["recorded"] for r in report}, sort_keys=True),
            "left_out": json.dumps({r["key"]: r["left_out"] for r in report
                                    if r["left_out"]["requests"] or r["left_out"]["shots"]}, sort_keys=True),
            **({"mixed_source": mixed["source"]} if mixed["hosts"] else {})}
    dst.executemany("INSERT INTO meta (k, v) VALUES (?, ?)", sorted(meta.items()))
    dst.commit()
    neutral_writer(dst)
    raw = dst.serialize()
    os.makedirs(OUT, exist_ok=True)
    with open(OUT_DB, "wb") as f:
        with gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as gz:
            gz.write(raw)
    return report, dropped_sites


def neutral_writer(dst):
    """The writer as the inspector names it, in every table it shows (inspector/recorded.db.gz went through it): a job
    with no metered tokens or cost that is not the test writer is a coding agent on a subscription (model
    `coding-agent`, in its specs too); a spec not made by Laya rules says created_by `writer`; a key's note says
    `vN by the writer`; the parsers' token columns are writer_tokens_in/out (minimal/core/store.py). VACUUM last, so no
    earlier value stays in a free page."""
    agents = [r[0] for r in dst.execute(
        "SELECT DISTINCT model FROM jobs WHERE model IS NOT NULL AND model != 'coding-agent' "
        "AND model NOT LIKE 'fake-writer%' AND COALESCE(tokens_in, 0) = 0 AND COALESCE(cost_usd, 0) = 0")]
    for m in agents:
        dst.execute("UPDATE jobs SET model = 'coding-agent' WHERE model = ?", (m,))
    for key, version, spec in dst.execute("SELECT key, version, spec FROM parsers").fetchall():
        new = re.sub(r'"created_by": "(?!laya-rules")[^"]*"', '"created_by": "writer"', spec or "")
        for m in agents:
            new = new.replace(f'"model": {json.dumps(m)}', '"model": "coding-agent"')
        if new != (spec or ""):
            dst.execute("UPDATE parsers SET spec = ? WHERE key = ? AND version = ?", (new, key, version))
    for key, note in dst.execute("SELECT key, note FROM keys WHERE note IS NOT NULL").fetchall():
        new = re.sub(r"^(v\d+) by (?!Laya rules)[^:]*:", r"\1 by the writer:", note)
        if new != note:
            dst.execute("UPDATE keys SET note = ? WHERE key = ?", (new, key))
    for col in [r[1] for r in dst.execute("PRAGMA table_info(parsers)")]:
        m = re.fullmatch(r"([a-z]+)_tokens_(in|out)", col)
        if m and m.group(1) != "writer":
            dst.execute(f"ALTER TABLE parsers RENAME COLUMN {col} TO writer_tokens_{m.group(2)}")
    dst.commit()
    dst.execute("VACUUM")


def mixed_notes(run_dir):
    """Two honesty lines for the multi-structure run's header, from the run's own files (18 Dec):
    summary.json (key mode, the recorded Laya and router times) and bench_overhead.json (the measured step times)."""
    def load(name):
        try:
            with open(os.path.join(run_dir, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    summ, bench = load("summary.json"), load("bench_overhead.json")
    notes = {}
    if summ.get("key_mode") == "host":
        notes["pattern"] = ("whole site (keyed by host on purpose, to show that structure and URL words alone "
                            "separate the types)")
    laya = summ.get("laya_ms_median_by_type") or {}
    if summ.get("laya_recorded") or os.path.isfile(os.path.join(run_dir, "record_models.py")):
        med = lambda d, k: (d.get(k) or {}).get("median")  # noqa: E731
        measured = [("parser", med(bench, "parser_runtime")), ("fingerprint", med(bench, "signature")),
                    ("key resolution", med(bench, "resolution")), ("router", summ.get("router_ms_median")),
                    ("Laya on car pages", laya.get("vehicle_listing")),
                    ("Laya on product pages", laya.get("ecommerce_product"))]
        notes["latency"] = {"replayed": True,
                            "note": ("Laya's and the router's answers in this run were replayed from recordings, so "
                                     "its latencies are replay times, not model times"),
                            "measured": [{"step": n, "ms": round(v, 1) if v < 100 else round(v)} for n, v in measured
                                         if v is not None],
                            "on": "CPU", "runs": bench.get("n")}
    return notes


def merge_mixed(dst):
    """Lane P's multi-structure run, as recorded (no screenshots: its test writer takes none). Its extra key and
    request columns are added to the fixture's tables (NULL for the October rows); a request with a person's data in
    a shown value is left out, as for the October sites. Ids do not overlap (October requests 41906+, jobs 472+)."""
    out = {"hosts": [], "report": [], "source": None, "notes": {}}
    db = os.path.join(MIXED_RUN, "autoparser.db")
    if MIXED_RUN == "none" or not os.path.isfile(db):
        return out
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    for t in TABLES:
        have = {r[1] for r in dst.execute(f"PRAGMA table_info({t})")}
        for _, name, typ, *_rest in src.execute(f"PRAGMA table_info({t})"):
            if name not in have:
                dst.execute(f'ALTER TABLE {t} ADD COLUMN "{name}" {typ or ""}')
    ids = {t: {r[0] for r in dst.execute(f"SELECT id FROM {t}")} for t in ("requests", "jobs")}
    for krow in src.execute("SELECT * FROM keys ORDER BY key"):
        key = krow["key"]
        rids = [r["id"] for r in src.execute("SELECT id FROM requests WHERE key=? ORDER BY id", (key,))]
        drop = {rid: request_hits(src, rid) for rid in rids}
        drop = {rid: h for rid, h in drop.items() if h}
        keep = [rid for rid in rids if rid not in drop]
        assert not (set(keep) & ids["requests"]), f"request ids of {key} overlap the October rows"

        def put(table, rows):
            rows = [dict(r) for r in rows]
            for r in rows:
                cols = list(r)
                dst.execute(f'INSERT INTO {table} ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES '
                            f'({", ".join("?" * len(cols))})', [r[c] for c in cols])
            return len(rows)
        put("keys", [krow])
        ph = ",".join("?" * len(keep)) or "NULL"
        put("requests", src.execute(f"SELECT * FROM requests WHERE id IN ({ph}) ORDER BY id", keep))
        put("outputs", src.execute(f"SELECT * FROM outputs WHERE request_id IN ({ph}) ORDER BY request_id, source", keep))
        n_cmp = put("comparisons", src.execute(f"SELECT * FROM comparisons WHERE request_id IN ({ph}) ORDER BY "
                                               "request_id", keep))
        smps = [dict(r, html_path=None) for r in src.execute(f"SELECT * FROM samples WHERE key=? AND request_id IN "
                                                              f"({ph}) ORDER BY ts", [key] + keep)]
        n_smp = put("samples", smps)
        n_par = put("parsers", src.execute("SELECT * FROM parsers WHERE key=? ORDER BY version", (key,)))
        jobs = [dict(r) for r in src.execute("SELECT * FROM jobs WHERE key=? ORDER BY id", (key,))]
        assert not ({j["id"] for j in jobs} & ids["jobs"]), f"job ids of {key} overlap the October rows"
        n_job = put("jobs", jobs)
        host = krow["host"]
        if host not in out["hosts"]:
            out["hosts"].append(host)
        all_rows = src.execute("SELECT id, route FROM requests WHERE key=? ORDER BY id", (key,)).fetchall()
        out["report"].append({"host": host, "key": key, "page_type": krow["page_type"], "state": krow["state"],
                              "requests": len(keep), "dropped": {r: drop[r] for r in sorted(drop)}, "jobs": n_job,
                              "parsers": n_par, "comparisons": n_cmp, "samples": n_smp, "shots": 0,
                              "shots_dropped": {}, **left_out_entry(all_rows, set(drop), 0)})
    out["notes"] = mixed_notes(os.path.dirname(os.path.abspath(MIXED_RUN)))
    # the run's folder is on the machine that recorded it: name the run, not its path
    out["source"] = "the recorded run of sites with several structures (18 Dec 2026), autoparser.db; not in the repo"
    src.close()
    return out


# ---------------------------------------------------------------- check (minimal's own queries on the fixture)

def check():
    c = sqlite3.connect(":memory:")
    with open(OUT_DB, "rb") as f:
        c.deserialize(gzip.decompress(f.read()))
    c.row_factory = sqlite3.Row
    q = lambda sql, a=(): [dict(r) for r in c.execute(sql, a)]  # noqa: E731
    problems = []
    for k in q("SELECT key FROM keys ORDER BY key"):
        key = k["key"]
        # minimal/core/service.py: key_detail, requests_for, request_detail
        for p in q("SELECT * FROM parsers WHERE key=? ORDER BY version", (key,)):
            json.loads(p["spec"])
        for cm in q("SELECT request_id, overlap, per_field, parser_version, ts FROM comparisons WHERE key=? "
                    "ORDER BY ts DESC LIMIT 20", (key,)):
            json.loads(cm["per_field"])
        jobs = q("SELECT id, key, reason, status, started_ts, ended_ts, n_samples, attempts, agreement, version, model,"
                 " tokens_in, tokens_out, cache_read, cache_write, cost_usd, error, coverage, checks, validated_on"
                 " FROM jobs WHERE key=? ORDER BY id", (key,))
        rows = q("SELECT r.id, r.ts, r.url, r.route, r.fetch_ms, r.laya_ms, r.parser_ms, r.total_ms, r.status, "
                 "r.fetch_source, r.credits, r.parser_version, r.k, r.error, c.overlap FROM requests r LEFT JOIN "
                 "comparisons c ON c.request_id = r.id WHERE r.key=? ORDER BY r.id DESC LIMIT ? OFFSET ?",
                 (key, 300, 0))
        for r in rows:
            rid = r["id"]
            if not q("SELECT * FROM requests WHERE id=?", (rid,)):
                problems.append(f"{key}: request {rid} missing")
            for o in q("SELECT source, data, confidence, meta FROM outputs WHERE request_id=?", (rid,)):
                for col in ("data", "confidence", "meta"):
                    if o[col]:
                        json.loads(o[col])
        for j in q("SELECT id, visual, attempt_log FROM jobs WHERE key=?", (key,)):
            for col in ("visual", "attempt_log"):
                v = _js(j[col])
                for s in _all_strings(v):
                    if s.endswith(".jpg") and "/job" in s and not os.path.isfile(os.path.join(OUT_SHOTS, *s.split("/"))):
                        problems.append(f"{key}: job {j['id']} {col} names a missing shot {s}")
                    if s.endswith(".png") and "/job" in s:
                        problems.append(f"{key}: job {j['id']} {col} still names a source png {s}")
        state = (q("SELECT state FROM keys WHERE key=?", (key,)) or [{}])[0].get("state")
        if not jobs and state != "LEARNING":  # a key still learning has had no writer job yet (the recorded run has two)
            problems.append(f"{key}: no jobs")
    meta = {r["k"]: r["v"] for r in q("SELECT k, v FROM meta")}
    return problems, meta


def _all_strings(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _all_strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _all_strings(x)
    elif isinstance(v, str):
        yield v


def sheets(folder, per=6, tile_w=520):
    """Contact sheets of the kept tiles (for the personal-data review), one host after another."""
    from PIL import Image, ImageDraw
    os.makedirs(folder, exist_ok=True)
    for host in sorted(os.listdir(OUT_SHOTS)):
        files = sorted(os.listdir(os.path.join(OUT_SHOTS, host)))
        for i in range(0, len(files), per):
            chunk = files[i:i + per]
            ims = []
            for fn in chunk:
                im = Image.open(os.path.join(OUT_SHOTS, host, fn)).convert("RGB")
                im = im.resize((tile_w, round(im.height * tile_w / im.width)))
                ims.append((fn, im))
            cols = 3
            rows = (len(ims) + cols - 1) // cols
            h = max(im.height for _, im in ims) + 24
            sheet = Image.new("RGB", (cols * (tile_w + 8), rows * h), "white")
            d = ImageDraw.Draw(sheet)
            for n, (fn, im) in enumerate(ims):
                x, y = (n % cols) * (tile_w + 8), (n // cols) * h
                d.text((x + 4, y + 4), fn, fill="black")
                sheet.paste(im, (x, y + 20))
            sheet.save(os.path.join(folder, f"{host}-{i // per + 1:02d}.jpg"), quality=80)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheets", help="write contact sheets of the kept tiles to this folder (outside the repo)")
    ap.add_argument("--check", action="store_true", help="only load the built fixture back and check it")
    a = ap.parse_args()
    if not a.check:
        report, dropped_sites = build()
        for r in report:
            reasons = {}
            for hits in r["dropped"].values():
                for f, why in hits:
                    reasons[f"{f}: {why}"] = reasons.get(f"{f}: {why}", 0) + 1
            print(f"{r['host']:22} {r['page_type']:20} {r['state']:9} requests {r['requests']:3} "
                  f"(dropped {len(r['dropped'])}) jobs {r['jobs']} parsers {r['parsers']} checks {r['comparisons']:3} "
                  f"samples {r['samples']:3} shots {r['shots']:2} (dropped {len(r['shots_dropped'])})")
            for k, n in sorted(reasons.items()):
                print(f"    dropped request field {k} x{n}")
            for p, why in sorted(r["shots_dropped"].items()):
                print(f"    dropped shot {p}: {why}")
        for host, why in dropped_sites:
            print(f"SITE LEFT OUT {host}: {why}")
    problems, meta = check()
    size_db = os.path.getsize(OUT_DB)
    size_shots = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(OUT_SHOTS) for f in fs)
    print(f"recorded.db.gz {size_db / 1e6:.2f} MB, shots {size_shots / 1e6:.2f} MB, total "
          f"{(size_db + size_shots) / 1e6:.2f} MB; hosts {meta.get('hosts')}")
    if a.sheets:
        sheets(a.sheets)
        print(f"contact sheets in {a.sheets}")
    if problems:
        print("PROBLEMS:\n  " + "\n  ".join(problems))
        sys.exit(1)
    print("check: ok (minimal's key_detail / requests_for / request_detail queries ran on every key; every shot "
          "path exists)")


if __name__ == "__main__":
    main()
