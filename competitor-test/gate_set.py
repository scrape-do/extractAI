"""Fresh gate set for the product model: shops that no data of this project has seen, three product pages each.

Our side only. It draws the shops, verifies three product pages per shop today with corpus_tools/product_seeds.py
(check_page, fetched through that tool's own Scrape.do ladder) and stores the raw HTML. No model reads the pages, no
extraction service is called, and no answer keys are written: titles, prices and other field values never leave
check_page's verdict.

Output folder (GATE_OUT, default <run folder>/gate_product_2026-12):
  PREREG.md      written before the first fetch: exclusion sources and counts, candidate source, seed, quota rule
  shops.jsonl    one line per accepted shop (gid g01 ...)
  pages.jsonl    one line per stored page (uid g01-1 ...)
  html/          <uid>.html.gz, the raw body exactly as fetched
  rejects.jsonl  every candidate decided against, in draw order, and why
  ledger.jsonl   every Scrape.do call, written by product_seeds.sdo
  summary.json   counts of the run
  work/          exclusions.json, excluded_domains.txt, candidates.jsonl, order.txt, params.json, holdouts.json
                 (today's scan of the held-out sets), surplus.jsonl, run.log, STOP (create it to stop cleanly)

From the repo root (resumable: the same command continues where it stopped):
  .venv\\Scripts\\python.exe -I competitor-test/gate_set.py run
  .venv\\Scripts\\python.exe -I competitor-test/gate_set.py run --target 80     # extend, same draw order
  .venv\\Scripts\\python.exe -I competitor-test/gate_set.py status

The Scrape.do token is read inside product_seeds.sdo through autoparser/core/secrets_env.py and never printed;
errors are logged by type only.
"""
import argparse
import collections
import concurrent.futures as cf
import csv
import datetime as dt
import glob
import gzip
import hashlib
import io
import json
import logging
import os
import random
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request

_RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
OUT = os.environ.get("GATE_OUT", os.path.join(_RUN, "gate_product_2026-12"))
os.environ["SEEDS_OUT"] = OUT   # product_seeds takes its folder (ledger.jsonl, work/) from this when it is imported
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "corpus_tools"))
import product_seeds as ps  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)   # its INFO lines carry request URLs

RUN = ps.RUN
SEED_DIR = os.path.join(RUN, "product_seeds_2026-11-24")
JOB = os.path.join(RUN, "training", "2026-12-product-v12", "stage-v13", "job-bake")
TRAIN_ROWS = os.path.join(JOB, "train_all_pd_rv2.jsonl")
EVAL_ROWS = os.path.join(JOB, "eval_rows.jsonl")
FRESH_GLOB = os.path.join(RUN, "training", "2026-11-product-v10", "fresh*", "*_raw.jsonl")
B_SITES = os.path.join(REPO, "competitor-test", "data", "b", "sites.json")
FORBIDDEN = os.path.join(REPO, "competitor-test", "data", "b", "forbidden_hosts.json")

WORK = os.path.join(OUT, "work")
HTML = os.path.join(OUT, "html")
PREREG = os.path.join(OUT, "PREREG.md")
SHOPS = os.path.join(OUT, "shops.jsonl")
PAGES = os.path.join(OUT, "pages.jsonl")
REJECTS = os.path.join(OUT, "rejects.jsonl")
SUMMARY = os.path.join(OUT, "summary.json")
EXCL_JSON = os.path.join(WORK, "exclusions.json")
EXCL_TXT = os.path.join(WORK, "excluded_domains.txt")
CANDS = os.path.join(WORK, "candidates.jsonl")
CAND_STATS = os.path.join(WORK, "candidate_stats.json")
ORDER = os.path.join(WORK, "order.txt")
PARAMS = os.path.join(WORK, "params.json")
SURPLUS = os.path.join(WORK, "surplus.jsonl")
RUN_LOG = os.path.join(WORK, "run.log")
STOP_FILE = os.path.join(WORK, "STOP")

MIN_D = 4.0e9            # stop when D: has less free
FLOOR_DRIVE = os.environ.get("GATE_FLOOR_DRIVE", "")  # the drive the floor checks (17 Dec: switch, default D: unchanged)
MAX_OUT = 100e6          # the whole output folder stays under this
MAX_FLIGHT = 15          # Scrape.do calls in flight, hard cap (the line is shared with other jobs)
WDC_TOTAL = 1658         # Product parts of the 2024-12 release (the seed harvest's logs)
SHOP_SECS = 300          # one shop may take this long, then it is rejected as shop-time-cap
STOP_NOW = threading.Event()
_loglock = threading.Lock()


def log(msg):
    line = f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with _loglock:
        with open(RUN_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def clock():
    """(UTC, local) read from the clock now."""
    u = dt.datetime.now(dt.timezone.utc)
    return u.strftime("%Y-%m-%dT%H:%M:%SZ"), u.astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def disk_ok():
    try:
        return not FLOOR_DRIVE or shutil.disk_usage(FLOOR_DRIVE).free >= MIN_D
    except OSError:
        return False


def out_bytes():
    return sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(OUT) for f in fs)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------ exclusions

STATE_URL = re.compile(rb'^\{"state":\s*\{"url":\s*"(https?://[^"\\]+)"')
LINE_URL = re.compile(rb'^\{"url":\s*"(https?://[^"\\]+)"')
HOSTISH = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$")
SKIP_DIRS = {"html", "raw", "calls", "docs", "pack", "models", "logs", "__pycache__", "ckpt", "checkpoints"}


LINE_DOMAIN = re.compile(rb'^\{"domain":\s*"([^"\\]+)"')
_REG = {}


def _add(s, v):
    v = v.strip()
    d = _REG.get(v)
    if d is None:
        try:
            d = ps.reg_domain(v)
        except Exception:
            d = ""
        if len(_REG) < 3_000_000:
            _REG[v] = d
    if d and "." in d and len(d) < 200:
        s.add(d)


def rows_state_url(path):
    """Registrable domains (and the number of hosts and rows) of state.url in a rows file."""
    doms, hosts, n = set(), set(), 0
    with open(path, "rb") as f:
        for line in f:
            if not line.strip():
                continue
            n += 1
            m = STATE_URL.match(line[:4000])
            if m:
                u = m.group(1).decode("utf-8", "replace")
            else:
                try:
                    u = (json.loads(line).get("state") or {}).get("url") or ""
                except (ValueError, AttributeError):
                    u = ""
            if u:
                hosts.add(ps.host_of(u))
                _add(doms, u)
    return doms, len(hosts), n


def rows_url_field(path):
    doms, n = set(), 0
    with open(path, "rb") as f:
        for line in f:
            if not line.strip():
                continue
            n += 1
            m = LINE_URL.match(line[:4000])
            u = m.group(1).decode("utf-8", "replace") if m else ""
            if not u:
                try:
                    u = json.loads(line).get("url") or ""
                except (ValueError, AttributeError):
                    u = ""
            if u:
                _add(doms, u)
    return doms, n


def scan_head(path, into, head=800):
    """The seed tool's holdout scan: url / host keys near the start of each line."""
    with open(path, "rb") as f:
        for line in f:
            h = line[:head]
            m = ps.URL_KEY.search(h)
            if m:
                _add(into, m.group(1).decode("utf-8", "ignore"))
            m = LINE_DOMAIN.match(h)
            if m:
                _add(into, m.group(1).decode("utf-8", "ignore"))
            for m in ps.HOST_KEY.finditer(h):
                _add(into, m.group(1).decode("utf-8", "ignore"))


def scan_whole(path, into):
    with open(path, "rb") as f:
        raw = f.read()
    for m in ps.ANY_URL.finditer(raw):
        _add(into, m.group(1).decode("utf-8", "ignore"))
    for m in ps.HOST_KEY.finditer(raw):
        _add(into, m.group(1).decode("utf-8", "ignore"))


def scan_csv(path, into):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        rd = csv.DictReader(f)
        cols = [c for c in (rd.fieldnames or []) if c and re.search(r"domain|host|url", c, re.I)]
        for r in rd:
            for c in cols:
                v = (r.get(c) or "").strip()
                if v and " " not in v:
                    _add(into, v)


def walk_strings(node, into, depth=0):
    """Host-shaped strings anywhere in a JSON value (keys and values)."""
    if depth > 6:
        return
    if isinstance(node, str):
        s = node.lower().strip()
        if "://" in s or HOSTISH.match(s):
            _add(into, s)
    elif isinstance(node, list):
        for x in node:
            walk_strings(x, into, depth + 1)
    elif isinstance(node, dict):
        for k, v in node.items():
            walk_strings(k, into, depth + 1)
            walk_strings(v, into, depth + 1)


def scan_any(path, into):
    low = path.lower()
    if low.endswith(".jsonl"):
        scan_head(path, into)
    elif low.endswith(".json"):
        scan_whole(path, into)
    elif low.endswith(".csv"):
        scan_csv(path, into)


def list_files(root, max_depth, kinds=(".jsonl", ".json", ".csv")):
    out = []
    if not os.path.isdir(root):
        return out
    base = root.rstrip("\\/").count(os.sep)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d.lower() not in SKIP_DIRS]
        if dp.count(os.sep) - base >= max_depth:
            dns[:] = []
        for fn in fns:
            low = fn.lower()
            if not low.endswith(kinds):
                continue
            p = os.path.join(dp, fn)
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            if low.endswith(".json") and sz > 50e6:
                continue
            out.append((p, sz))
    return out


def broad_scan(budget_s):
    """Cheap sweep of the run folder's other data: October's data and crawls, the demo lists, every training round's
    rows, today's type-seed harvest. Same url/host keys as the seed tool's holdout scan. Stops at the time budget."""
    groups = [("october-data", os.path.join(RUN, "data"), 1),
              ("october-crawls", os.path.join(RUN, "prod"), 3),
              ("october-crawls", os.path.join(RUN, "pod_keep"), 4),
              ("october-crawls", os.path.join(RUN, "gold"), 3),
              ("october-crawls", os.path.join(RUN, "fresh"), 3),
              ("type-seeds-today", os.path.join(RUN, "type_seeds_2026-12-15"), 2),
              ("training-rounds", os.path.join(RUN, "training"), 6)]
    files = []
    for name, root, depth in groups:
        kinds = (".jsonl",) if name == "training-rounds" else (".jsonl", ".json", ".csv")
        for p, sz in list_files(root, depth, kinds):
            files.append((name, p, sz))
    for p in glob.glob(os.path.join(RUN, "demo_*.json")):
        if os.path.getsize(p) <= 80e6:
            files.append(("demo-lists", p, os.path.getsize(p)))
    prio = {"demo-lists": 0, "october-data": 1, "october-crawls": 2, "type-seeds-today": 3, "training-rounds": 4}
    files.sort(key=lambda x: (prio[x[0]], -os.path.getmtime(x[1]) if os.path.exists(x[1]) else 0))
    sets = collections.defaultdict(set)
    info = collections.defaultdict(lambda: {"files": 0, "mb": 0.0, "skipped_files": 0, "skipped_mb": 0.0, "errors": 0})
    lock = threading.Lock()
    t_end = time.time() + budget_s

    def one(item):
        name, p, sz = item
        if time.time() > t_end:
            with lock:
                info[name]["skipped_files"] += 1
                info[name]["skipped_mb"] += sz / 1e6
            return
        local = set()
        try:
            scan_any(p, local)
        except Exception:
            with lock:
                info[name]["errors"] += 1
            return
        with lock:
            sets[name] |= local
            info[name]["files"] += 1
            info[name]["mb"] += sz / 1e6

    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(one, files))
    for v in info.values():
        v["mb"], v["skipped_mb"] = round(v["mb"]), round(v["skipped_mb"])
    return sets, {k: dict(v) for k, v in info.items()}


def build_exclusions(a):
    src = []   # (key, what, set, note)

    def put(key, what, s, note=""):
        src.append((key, what, set(s), note))
        log(f"exclusion source {key}: {len(s)} domains {note}")

    doms, n_hosts, n_rows = rows_state_url(TRAIN_ROWS)
    put("1-training-rows", "stage-v13 job-bake train_all_pd_rv2.jsonl, state.url", doms, f"({n_rows} rows, {n_hosts} hosts)")

    seed_hold = os.path.join(SEED_DIR, "work", "holdouts.json")
    with open(seed_hold, encoding="utf-8") as f:
        put("2a-holdouts-seed-file", "product_seeds_2026-11-24/work/holdouts.json (written 24 Nov)", set(json.load(f)))
    done = {}

    def fresh_holdouts():
        try:
            ps.cmd_holdouts(None)   # same scan, today's files -> <gate folder>/work/holdouts.json
            with open(ps.HOLDOUTS, encoding="utf-8") as f:
                done["set"] = set(json.load(f))
        except Exception as e:
            done["err"] = type(e).__name__

    th = threading.Thread(target=fresh_holdouts, daemon=True)
    th.start()
    th.join(a.holdout_secs)
    if "set" in done:
        put("2b-holdouts-scan-today", "product_seeds.py holdouts run today (product_dev/test/fresh/wdc, crux v4, lockbox, "
            "competitor-test data in the repo and the run folder)", done["set"])
    else:
        put("2b-holdouts-scan-today", "product_seeds.py holdouts run today", set(),
            f"NOT COVERED: {done.get('err') or 'not finished in %d s' % a.holdout_secs}")
    s, n_files, n_rows = set(), 0, 0
    for p in sorted(glob.glob(FRESH_GLOB)):
        d, n = rows_url_field(p)
        s |= d
        n_files += 1
        n_rows += n
    put("2c-v10-fresh-sets", "training/2026-11-product-v10/fresh*/*_raw.jsonl, url", s, f"({n_files} files, {n_rows} rows)")
    s = set()
    with open(B_SITES, encoding="utf-8") as f:
        for x in json.load(f):
            if isinstance(x, dict) and x.get("host"):
                _add(s, x["host"])
    put("2d-competitor-b-sites", "competitor-test/data/b/sites.json, host", s)
    if os.path.exists(EVAL_ROWS):
        doms, n_hosts, n_rows = rows_state_url(EVAL_ROWS)
        put("2e-stage-v13-eval-rows", "stage-v13 job-bake eval_rows.jsonl, state.url", doms, f"({n_rows} rows)")

    s = set()
    scan_csv(os.path.join(SEED_DIR, "ecommerce_domains.csv"), s)
    put("3a-seed-corpus-csv", "product_seeds_2026-11-24/ecommerce_domains.csv (domain and product URLs)", s)
    s, n_files = set(), 0
    extra = [os.path.join(SEED_DIR, "no_markup_domains.csv"), os.path.join(SEED_DIR, "ecommerce_product_urls.csv"),
             os.path.join(SEED_DIR, "work", "domains.jsonl")]
    extra += sorted(glob.glob(os.path.join(SEED_DIR, "work", "cands_*.jsonl"))) + [p for p, _ in ps.DEFAULT_INPUTS]
    for p in extra:
        if os.path.exists(p):
            scan_any(p, s)
            n_files += 1
    put("3b-seed-corpus-tried-and-candidates", "every domain the seed run tried or held as a candidate (work/domains.jsonl, "
        "work/cands_*.jsonl, the two October WDC harvests, no_markup_domains.csv)", s, f"({n_files} files)")

    s = set()
    if os.path.exists(FORBIDDEN):
        with open(FORBIDDEN, encoding="utf-8") as f:
            walk_strings(json.load(f), s)
    put("4a-october-forbidden-hosts", "competitor-test/data/b/forbidden_hosts.json (28 Oct: every host seen in training, dev, "
        "test, calibration, gold, lockbox data and the demo sites)", s)
    sets, info = broad_scan(a.broad_secs)
    for name in ("demo-lists", "october-data", "october-crawls", "type-seeds-today", "training-rounds"):
        i = info.get(name, {})
        note = f"({i.get('files', 0)} files, {i.get('mb', 0)} MB read"
        if i.get("skipped_files"):
            note += f"; NOT READ in the time budget: {i['skipped_files']} files, {i['skipped_mb']} MB"
        if i.get("errors"):
            note += f"; {i['errors']} files unreadable"
        what = {"demo-lists": "<run folder>/demo_*.json (demo candidates and URLs)",
                "october-data": "<run folder>/data/*.jsonl (October sets, demo v5 pages, tasks)",
                "october-crawls": "<run folder>/prod, pod_keep, gold, fresh (October crawls)",
                "type-seeds-today": "<run folder>/type_seeds_2026-12-15 (the harvest running today), as far as written",
                "training-rounds": "every *.jsonl under <run folder>/training (v9, v10, v11, bake-off, v12 rows and sets)"}[name]
        put("4b-" + name, what + ", url/host keys in the first 800 bytes of each line", sets.get(name, set()), note + ")")

    # a later gate: the earlier gates' own files (shops, rejects, candidates, surplus), so no shop is drawn twice
    also = [p for p in os.environ.get("GATE_ALSO_EXCLUDE", "").split(",") if p]
    if also:
        s = set()
        for p in also:
            scan_any(p, s)
        put("5-earlier-gates", "earlier gate sets, every shop they drew, checked or held as a candidate: " + ", ".join(also), s, f"({len(also)} files)")

    union, rows = set(), []
    for key, what, s, note in src:
        new = len(s - union)
        union |= s
        rows.append({"key": key, "what": what, "domains": len(s), "new_to_union": new, "note": note})
    with open(EXCL_TXT, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(union)) + "\n")
    info = {"built_at": clock()[0], "union": len(union), "sources": rows}
    with open(EXCL_JSON, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1, ensure_ascii=False)
    log(f"exclusions: {len(union)} registrable domains in the union")
    return union, info


def load_exclusions():
    with open(EXCL_TXT, encoding="utf-8") as f:
        union = {x.strip() for x in f if x.strip()}
    with open(EXCL_JSON, encoding="utf-8") as f:
        return union, json.load(f)


# ------------------------------------------------------------------------------------------------ candidates (WDC)

def parts_used():
    used = {}
    for fn in ("harvest_parts_done.txt", "harvest_parts_done_com.txt"):
        p = os.path.join(SEED_DIR, "work", fn)
        used[fn] = set(int(x) for x in open(p).read().split()) if os.path.exists(p) else set()
    return used


def stream_part(k, excluded, have, want):
    """Detail pages (1 or 2 Product entities, as product_seeds.harvest_part) of one part file, in stream order, until
    `want` new domains are held. The file is never stored. -> (domains, stats) or (None, None)."""
    url = f"{ps.WDC}/part_{k}.gz"
    for attempt in range(4):
        if attempt:
            time.sleep(30 * attempt)   # the WDC server refuses more than a few parallel downloads per client
        doms, st, seen_ex, seen_all = collections.OrderedDict(), collections.Counter(), set(), set()
        cur, n = None, 0

        def flush(page, n):
            if not page:
                return False
            st["product_pages"] += 1
            if n > 2:
                st["listing_pages"] += 1
                return False
            if not page.startswith(("http://", "https://")):
                return False
            h = ps.host_of(page)
            if not h or re.fullmatch(r"[\d.:]+", h):
                return False
            d = ps.reg_domain(h)
            if "." not in d or ps.tld_of(d) in ("gov", "edu", "mil"):
                return False
            st["detail_pages"] += 1
            seen_all.add(d)
            if d in excluded:
                seen_ex.add(d)
                return False
            if d in have:
                return False
            rec = doms.get(d)
            if rec is None:
                if len(doms) >= want:
                    return True
                rec = doms[d] = {"domain": d, "hosts": collections.Counter(), "urls": [], "paths": set(), "n_detail": 0}
            sp = urllib.parse.urlsplit(page)
            rec["n_detail"] += 1
            rec["hosts"][(sp.scheme, sp.netloc.lower())] += 1
            if sp.path not in ("", "/") and sp.path not in rec["paths"] and len(rec["urls"]) < 40:
                rec["paths"].add(sp.path)
                rec["urls"].append(page)
            return False

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "scrape-ai-corpus/1.0"})
            early = False
            with urllib.request.urlopen(req, timeout=120) as r:
                for line in io.TextIOWrapper(gzip.GzipFile(fileobj=r), encoding="utf-8", errors="replace"):
                    st["lines"] += 1
                    if "schema.org/Product>" not in line:
                        continue
                    m = ps.TYPE_RE.match(line)
                    if not m:
                        continue
                    page = m.group(1)
                    if page != cur:
                        if flush(cur, n):
                            early = True
                            break
                        cur, n = page, 0
                    n += 1
                else:
                    flush(cur, n)
            st["stopped_early"] = int(early)
            st["domains_with_detail_pages"] = len(seen_all)
            st["domains_excluded"] = len(seen_ex)
            return doms, dict(st)
        except Exception as e:
            log(f"WDC part {k} attempt {attempt + 1} failed: {type(e).__name__} {getattr(e, 'code', '')}")
    return None, None


def build_candidates(a, excluded):
    used = parts_used()
    all_used = set().union(*used.values())
    if a.parts:
        picks = [int(x) for x in a.parts.split(",")]
    else:   # later part numbers the seed harvest did not stream
        picks = [k for k in range(WDC_TOTAL - 1, -1, -1) if k not in all_used][:6]
    bad = [k for k in picks if k in all_used]
    if bad:
        sys.exit(f"parts {bad} were streamed by the seed harvest")
    per_part = -(-a.cands // 2)
    cands, part_stats, n_ok = collections.OrderedDict(), [], 0
    for k in picks:
        if len(cands) >= a.cands or n_ok >= 2:
            break
        if not disk_ok():
            sys.exit("D: has under 4 GB free")
        want = min(per_part, a.cands - len(cands)) if n_ok == 0 else a.cands - len(cands)
        log(f"streaming WDC Product part {k} until {want} new domains")
        doms, st = stream_part(k, excluded, cands, want)
        if doms is None:
            part_stats.append({"part": k, "failed": True})
            continue
        n_ok += 1
        kept = 0
        for d, rec in doms.items():
            if not rec["urls"]:
                continue
            (scheme, netloc), _ = rec["hosts"].most_common(1)[0]
            urls = list(rec["urls"])
            random.Random(f"{a.seed}:{d}").shuffle(urls)
            cands[d] = {"domain": d, "tld": ps.tld_of(d), "root": f"{scheme}://{netloc}", "urls": urls[:8],
                        "wdc_detail_pages_seen": rec["n_detail"], "part": k}
            kept += 1
        st.update(part=k, kept=kept)
        part_stats.append(st)
        log(f"part {k}: {json.dumps(st)}")
    with open(CANDS, "w", encoding="utf-8") as f:
        for c in cands.values():
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    info = {"built_at": clock()[0], "parts": part_stats, "candidates": len(cands),
            "seed_parts_done": {k: len(v) for k, v in used.items()},
            "by_tld": dict(collections.Counter(c["tld"] for c in cands.values()).most_common())}
    with open(CAND_STATS, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    return cands, info


def load_candidates():
    cands = collections.OrderedDict((r["domain"], r) for r in ps.load_jsonl(CANDS))
    with open(CAND_STATS, encoding="utf-8") as f:
        return cands, json.load(f)


# ------------------------------------------------------------------------------------------------ pre-registration

def write_prereg(a, excl, cinfo, order):
    n_ledger = sum(1 for _ in open(ps.LEDGER, encoding="utf-8")) if os.path.exists(ps.LEDGER) else 0
    if n_ledger or os.path.exists(SHOPS) or os.path.exists(PAGES):
        sys.exit("a ledger or results exist without PREREG.md: refusing to pre-register after the fact")
    order_sha = hashlib.sha256("\n".join(order).encode("utf-8")).hexdigest()
    with open(ORDER, "w", encoding="utf-8") as f:
        f.write("\n".join(order) + "\n")
    utc, local = clock()
    src_rows = "\n".join(f"| {r['key']} | {r['what']} | {r['domains']} | {r['new_to_union']} | {r['note']} |"
                         for r in excl["sources"])
    part_rows = []
    for p in cinfo["parts"]:
        if p.get("failed"):
            part_rows.append(f"| {p['part']} | download failed | | | | | |")
        else:
            part_rows.append(f"| {p['part']} | {p.get('lines', 0)} | {p.get('detail_pages', 0)} | "
                             f"{p.get('domains_with_detail_pages', 0)} | {p.get('domains_excluded', 0)} | {p['kept']} | "
                             f"{'yes' if p.get('stopped_early') else 'no (whole part read)'} |")
    tlds = list(cinfo["by_tld"].items())
    tld_line = ", ".join(f"{k} {v}" for k, v in tlds[:25]) + (f", and {len(tlds) - 25} more" if len(tlds) > 25 else "")
    used = cinfo["seed_parts_done"]
    txt = f"""# Pre-registration: fresh gate set for the product model (our side)

Written {utc} (UTC; local {local}), read from the clock when this file was written.
At that moment `ledger.jsonl` had 0 rows: no page had been fetched and no Scrape.do call had been made.
The time of the first call is the first row of `ledger.jsonl`; `summary.json` repeats both.

## What this is

{a.target} online shops that no data of this project has seen, three product pages each, fetched today and stored as
raw HTML. No model reads these pages here, no extraction service is called, no answer keys are written.
Script: `competitor-test/gate_set.py`. Checks and fetches: `corpus_tools/product_seeds.py` (unchanged).

## Exclusion sources

A shop is out when its registrable domain (public suffix list, as `product_seeds.reg_domain`) is in any of these.

| Source | What | Domains | New to the union | Note |
|---|---|---:|---:|---|
{src_rows}

Union: **{excl['union']} registrable domains** (`work/excluded_domains.txt`).

Not covered: the listing-page model's data (`<run folder>/listing`, `listing-out`), `flywheel`, `push`, `release`,
`models`, `brand_names`, and anything that lives only on a pod or another machine. Sources marked 4b are a sweep of
url/host keys near the start of each line, not a full parse; a file with another shape adds nothing.

## Candidate source

Web Data Commons, release 2024-12 (October 2024 crawl), class-specific Product quads, the same source the seed corpus
used: `{ps.WDC}/part_<k>.gz`. Parts streamed here: **{', '.join(str(p['part']) for p in cinfo['parts'])}**. None of
them is in the seed harvest's lists of streamed parts (`harvest_parts_done.txt`: {used.get('harvest_parts_done.txt', 0)}
parts, `harvest_parts_done_com.txt`: {used.get('harvest_parts_done_com.txt', 0)} parts). The two October harvests did
not record their part numbers; their domains are excluded by file (source 3b).

Kept: pages that declare 1 or 2 Product entities (detail pages, the seed harvest's rule), any ending except gov, edu,
mil, registrable domain not in the exclusion union. Streaming stopped as soon as the wanted number of new domains was
held ({a.cands} in all). The files were never stored.

| Part | Lines read | Detail pages | Domains with detail pages | of them excluded | Kept | Stopped early |
|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(part_rows)}

Candidates: **{cinfo['candidates']} domains** (`work/candidates.jsonl`, up to 8 detail URLs each, a seeded pick from the
first 40 distinct paths seen). By ending: {tld_line}.
A part file is a few alphabetical runs of host names, so candidate names cluster on a few prefixes.

## The draw

Random seed **{a.seed}**. `order = sorted(candidate domains)`, then `random.Random({a.seed}).shuffle(order)`.
The order is in `work/order.txt` ({len(order)} domains, sha256 `{order_sha}`), written with this file.
Candidates are verified in that order. Up to {MAX_FLIGHT} fetches run at a time, but decisions are committed strictly
in draw order: a candidate's fate depends only on its own check and on the shops accepted before it.

## Quota rule

- **{a.target} shops.**
- **At most {a.max_tld} per top-level domain** (last label of the registrable domain). A candidate whose ending is
  already full is rejected without being fetched.
- **At most {a.max_platform} on one shop platform** (`product_seeds.platform_of`, majority of the three pages).
  `custom` means no platform fingerprint, so it is not one platform and has no cap.
- **At least {a.min_tlds} different top-level domains:** once the open slots are no more than the endings still
  missing to reach {a.min_tlds}, only a shop on an ending not yet in the set is accepted.
- **One shop per name:** a candidate whose name (the registrable domain without its public suffix: `next` for
  next.co.uk and next.ie) equals the name of a shop already accepted is rejected without being fetched
  (`same-name-other-ending`). A part file lists one retailer's endings next to each other.
- **Marketplaces with more than a few million pages: not applied.** The tool has no page-count signal. The number of
  Product detail pages each domain had in the streamed part is recorded (`wdc_detail_pages_seen`) and not used.

## When a shop passes

Three of its product URLs each pass today:

1. fetched with `product_seeds.fetch_page`, the tool's own ladder (plain; render for a thin JavaScript shell; super
   for a block; super+render last). A page that still ends as a bot check fails. Nothing else is tried.
2. `product_seeds.check_page` returns ok: exactly one product declared, a shop signal, not a home, search, list,
   category, error, parked, login or age-gate page.
3. the product is declared in markup (label source jsonld, microdata or og-meta). A page that passes only on the
   tool's no-markup fallback fails as `no-markup`.
4. the final URL is on the same registrable domain.
5. a different product: its URL path differs from the pages already taken, and so does the product name that
   check_page reports (two paths or variants of one product fail as `duplicate-path` or `same-product-name`).

URLs tried per shop, at most 11: up to 5 of its WDC URLs, then, when fewer than three passed and the site answered,
the tool's `discover()` (Shopify products.json, else the product sitemap, else product-shaped home-page links), then
the remaining WDC URLs. A shop that ends on a 429 after the tool's retries, or takes over {SHOP_SECS} s, is rejected
with that reason.

## What is stored

`html/<uid>.html.gz`: the body bytes of the passing fetch itself, whole, gzip level 6. `pages.jsonl`, `shops.jsonl`,
`rejects.jsonl` carry URLs, fetch levels, sizes, hashes, platform, language and check_page's reasons. No title, price
or other field value is written anywhere.

## Stops

{a.target} shops accepted; candidates used up; the time box of the run (`--minutes`); a `work/STOP` file; D: under
4 GB free; the output over 100 MB; Scrape.do rejecting the token. A stopped run continues with the same command.
"""
    with open(PREREG, "w", encoding="utf-8") as f:
        f.write(txt)
    params = {"seed": a.seed, "target": a.target, "max_tld": a.max_tld, "max_platform": a.max_platform,
              "min_tlds": a.min_tlds, "one_per_name": True, "prereg_written_at": utc,
              "prereg_sha256": sha256_file(PREREG),
              "order_sha256": order_sha, "amendments": []}
    with open(PARAMS, "w", encoding="utf-8") as f:
        json.dump(params, f, indent=1)
    log(f"PREREG.md written at {utc}; order sha256 {order_sha[:16]}")
    return params


def name_label(domain):
    """The shop's name: the registrable domain without its public suffix (next for next.co.uk and next.ie)."""
    e = ps._TLDX(domain)
    return (e.domain or domain.split(".")[0]).lower()


def amend_if_changed(a, params, cands):
    keys = ("target", "max_tld", "max_platform", "min_tlds")
    new = {k: getattr(a, k) for k in keys}
    old = {k: params[k] for k in keys}
    utc, local = clock()
    notes = []
    if new != old:
        notes.append((f"Quota changed from {old} to {new}. Same seed, same order; shops already accepted stay.",
                      {"from": old, "to": new}))
        params.update(new)
    if not params.get("one_per_name"):
        # a folder pre-registered before this rule existed (15 Dec 2026: the first run found one retailer on many
        # endings in its candidate list and stopped to add it); new folders carry the rule in PREREG.md itself
        shops = ps.load_jsonl(SHOPS)
        labs = collections.Counter(name_label(s["domain"]) for s in shops)
        dup = sorted(k for k, v in labs.items() if v > 1)
        multi = collections.Counter(name_label(d) for d in cands)
        top = ", ".join(f"`{k}` on {v}" for k, v in multi.most_common(3) if v > 1)
        notes.append((f"**One shop per name**, added after {len(shops)} shops were accepted and before any further fetch. "
                      f"A candidate whose name (the registrable domain without its public suffix: `next` for next.co.uk "
                      f"and next.ie) equals the name of a shop already accepted is rejected without being fetched "
                      f"(`same-name-other-ending`). Why: the candidate list holds one retailer on many endings ({top}), "
                      f"and the per-ending cap does not stop that. Found by reading the candidate list, not page "
                      f"contents and not any model output. Shops accepted before this amendment that share a name: "
                      f"{', '.join(dup) if dup else 'none'}; they stay as accepted.",
                      {"one_per_name": True, "accepted_before": len(shops), "same_name_before": dup}))
        params["one_per_name"] = True
    if not notes:
        return params
    with open(PREREG, "a", encoding="utf-8") as f:
        for text, _ in notes:
            f.write(f"\n## Amendment {utc} (UTC, from the clock; local {local})\n\n{text}\n")
    for _, rec in notes:
        params["amendments"].append(dict(rec, at=utc))
    params["prereg_sha256_after_amendment"] = sha256_file(PREREG)
    with open(PARAMS, "w", encoding="utf-8") as f:
        json.dump(params, f, indent=1)
    log(f"PREREG.md amended at {utc}: {len(notes)} note(s)")
    return params


# ------------------------------------------------------------------------------------------------ one shop

def name_key(s):
    s = re.sub(r"\s+", " ", s or "").strip().casefold()
    return s if len(s) >= 3 else ""


def verify_shop(cand):
    """Three passing product pages of one shop, or why not. Page bodies stay in memory until the shop is accepted."""
    t0 = time.time()
    d = cand["domain"]
    dom = ps.Dom({"domain": d, "root": cand["root"], "urls": cand["urls"], "source": "wdc-2024"}, "")
    pages, checks, paths, names = [], [], set(), set()
    note = ""

    def late():
        return time.time() - t0 > SHOP_SECS

    def check(url, src):
        if url in dom.tried or STOP_NOW.is_set():
            return None
        dom.tried.add(url)
        try:
            resp, v, level, tries = ps.fetch_page(dom, url, "verify")
        except Exception as e:   # by type only: a message could carry the request
            rec = {"url": url, "src": src, "ok": False, "reason": "exception-" + type(e).__name__}
            checks.append(rec)
            return rec
        final = resp["final"] or url
        rec = {"url": url, "final_url": final, "src": src, "ok": False, "level": level, "status": resp["status"],
               "tries": tries, "at": ps.now()}
        if v:
            ok, reason = bool(v["ok"]), v["reason"]
            labels = list(v.get("labels") or [])
            pk = urllib.parse.urlsplit(final).path.rstrip("/") or "/"
            nk = name_key(v.get("title"))
            if ok and ps.reg_domain(final) != d:
                ok, reason = False, "moved-domain"
            if ok and not (set(labels) - {"none"}):
                ok, reason = False, "no-markup"
            if ok and pk in paths:
                ok, reason = False, "duplicate-path"
            if ok and nk and nk in names:
                ok, reason = False, "same-product-name"
            rec["ok"], rec["reason"] = ok, reason
            if ok:
                paths.add(pk)
                if nk:
                    names.add(nk)
                pages.append(dict(rec, ctype=resp["ctype"], body=resp["body"], labels=labels, n_main=v.get("n_main"),
                                  listed=v.get("listed"), lang=v.get("lang"), platform=v.get("platform")))
                dom.ok.append({"url": url, "final_url": final})
        else:
            rec["reason"] = f"status-{resp['status']}" if resp["status"] else f"error-{resp['err']}"
        checks.append(rec)
        return rec

    try:
        n_bad = 0
        for u in cand["urls"][:5]:
            if len(pages) >= 3 or dom.dead_hits >= 2 or late():
                break
            r = check(u, "wdc")
            if r and not r["ok"]:
                n_bad += 1
                if n_bad >= 3 and not pages:
                    break   # the two-year-old URLs look dead: the site's own lists next
        unreachable = dom.dead_hits >= 2 and not dom.alive
        if len(pages) < 3 and not unreachable and (dom.alive or pages) and not late() and not STOP_NOW.is_set():
            urls, kind = ps.discover(dom, 3 - len(pages))
            n_bad = 0
            for u in urls:
                if len(pages) >= 3 or len(dom.tried) >= 11 or late():
                    break
                r = check(u, kind)
                if r and not r["ok"]:
                    n_bad += 1
                    if (n_bad >= 4 and not pages) or n_bad >= 6:
                        break
            for u in cand["urls"][5:]:
                if len(pages) >= 3 or len(dom.tried) >= 11 or late():
                    break
                check(u, "wdc")
    except Exception as e:
        note = "exception-" + type(e).__name__
    ok = len(pages) >= 3
    why = collections.Counter(c.get("reason") or "" for c in checks if not c["ok"])
    if ok:
        reason = ""
    elif STOP_NOW.is_set():
        reason = "aborted"
    elif note:
        reason = note
    elif dom.rate_limited:
        reason = "rate-limited-429"
    elif late():
        reason = "shop-time-cap"
    elif dom.dead_hits >= 2 and not dom.alive:
        reason = "site-unreachable"
    else:
        reason = f"only-{len(pages)}-of-3"
    plats = [p["platform"] for p in pages[:3] if p.get("platform")]
    return {"domain": d, "ok": ok, "reason": reason, "aborted": reason == "aborted", "fetched": True,
            "pages": pages[:3] if ok else [], "n_ok": len(pages), "checks": checks, "why": dict(why),
            "platform": (ps.majority(plats) if plats else (dom.platforms.most_common(1)[0][0] if dom.platforms else "")),
            "language": ps.majority([ps.fix_lang(p.get("lang")) for p in pages[:3]]),
            "credits": dom.credits, "secs": round(time.time() - t0, 1), "alive": dom.alive}


# ------------------------------------------------------------------------------------------------ the run

def cmd_run(a):
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(HTML, exist_ok=True)
    t_run = time.time()
    workers = max(1, min(a.workers, MAX_FLIGHT))
    if not disk_ok():
        sys.exit("D: has under 4 GB free")
    ps.guard.wait_ok(label="gate_set")
    if not ps.secret("SCRAPE_DO_TOKEN"):
        sys.exit("SCRAPE_DO_TOKEN not found")
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    log(f"gate_set run: target {a.target}, time box {a.minutes} min, {workers} in flight, folder {OUT}")

    if os.path.exists(EXCL_TXT) and os.path.exists(EXCL_JSON):
        excluded, excl = load_exclusions()
    else:
        excluded, excl = build_exclusions(a)
    if os.path.exists(CANDS) and os.path.exists(CAND_STATS):
        cands, cinfo = load_candidates()
    else:
        cands, cinfo = build_candidates(a, excluded)
    leak = [d for d in cands if d in excluded]
    if leak:
        sys.exit(f"{len(leak)} candidates are in the exclusion union")
    if os.path.exists(PREREG) and os.path.exists(ORDER) and os.path.exists(PARAMS):
        with open(ORDER, encoding="utf-8") as f:
            order = [x.strip() for x in f if x.strip()]
        with open(PARAMS, encoding="utf-8") as f:
            params = json.load(f)
        params = amend_if_changed(a, params, cands)
    else:
        order = sorted(cands)
        random.Random(a.seed).shuffle(order)
        params = write_prereg(a, excl, cinfo, order)
    if a.prepare_only:
        log("prepared (exclusions, candidates, PREREG.md); no page fetched")
        return
    target, max_tld, max_plat, min_tlds = params["target"], params["max_tld"], params["max_platform"], params["min_tlds"]

    shops, rejects = ps.load_jsonl(SHOPS), ps.load_jsonl(REJECTS)
    decided = sorted([s["draw"] for s in shops] + [r["draw"] for r in rejects])
    if decided != list(range(len(decided))):
        sys.exit("shops.jsonl and rejects.jsonl do not cover a gapless start of the draw order")
    tld_n = collections.Counter(s["tld"] for s in shops)
    plat_n = collections.Counter(s["platform"] for s in shops)
    n_acc = [len(shops)]
    n_fetched = [sum(1 for r in rejects if r.get("fetched")) + len(shops)]
    size = [out_bytes()]
    ps.GATE.set(workers)
    deadline = t_run + a.minutes * 60
    state = {"next_commit": len(decided), "why_stop": ""}

    names_acc = {name_label(s["domain"]) for s in shops}
    one_per_name = bool(params.get("one_per_name"))

    def pre_reject(d):
        t = ps.tld_of(d)
        if one_per_name and name_label(d) in names_acc:
            return "same-name-other-ending"
        if tld_n[t] >= max_tld:
            return "quota-tld-full"
        if t in tld_n and target - n_acc[0] <= min_tlds - len(tld_n):
            return "quota-tld-diversity"
        return ""

    def reject(i, d, res, reason):
        ps.append(REJECTS, {"draw": i, "domain": d, "tld": ps.tld_of(d), "reason": reason,
                            "fetched": bool(res.get("fetched")), "n_ok": res.get("n_ok", 0), "why": res.get("why", {}),
                            "platform": res.get("platform", ""), "checks": res.get("checks", []),
                            "credits": res.get("credits", 0), "secs": res.get("secs", 0), "at": ps.now()})

    def commit(i, res):
        d = order[i]
        t = ps.tld_of(d)
        if not res.get("ok"):
            return reject(i, d, res, res.get("reason") or "failed")
        plat = res["platform"] or "custom"
        q = pre_reject(d)
        if not q and plat != "custom" and plat_n[plat] >= max_plat:
            q = "quota-platform-full"
        if q:
            return reject(i, d, res, q)
        gid = f"g{n_acc[0] + 1:02d}"
        rows = []
        for k, p in enumerate(res["pages"], 1):
            uid = f"{gid}-{k}"
            path = os.path.join(HTML, uid + ".html.gz")
            data = gzip.compress(p["body"], 6, mtime=0)
            with open(path, "wb") as f:
                f.write(data)
            size[0] += len(data)
            rows.append({"uid": uid, "gid": gid, "url": p["url"], "final_url": p["final_url"], "domain": d,
                         "level": p["level"], "status": p["status"], "ctype": p["ctype"], "bytes": len(p["body"]),
                         "gz_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                         "sha256_html": hashlib.sha256(p["body"]).hexdigest(), "file": f"html/{uid}.html.gz",
                         "fetched_at": p["at"], "src": p["src"], "markup": p["labels"], "n_main": p["n_main"],
                         "listed": p["listed"], "tries": p["tries"]})
        for r in rows:
            ps.append(PAGES, r)
        c = cands[d]
        ps.append(SHOPS, {"gid": gid, "domain": d, "tld": t, "platform": plat, "language": res.get("language") or "",
                          "urls": [r["final_url"] for r in rows], "fetch_levels": [r["level"] for r in rows],
                          "url_sources": [r["src"] for r in rows], "draw": i, "root": c["root"],
                          "wdc_part": c["part"], "wdc_detail_pages_seen": c["wdc_detail_pages_seen"],
                          "urls_checked": len(res["checks"]), "credits": res["credits"], "accepted_at": ps.now()})
        n_acc[0] += 1
        tld_n[t] += 1
        plat_n[plat] += 1
        names_acc.add(name_label(d))
        log(f"accepted {gid} {d} ({plat}, {'/'.join(r['level'] for r in rows)}) | {n_acc[0]}/{target}")

    pending, results = {}, {}
    next_submit = state["next_commit"]
    stop_submit, t_stop, t_print = False, 0.0, 0.0
    ex = cf.ThreadPoolExecutor(workers)
    try:
        while True:
            halted = False
            while state["next_commit"] in results and n_acc[0] < target:
                res = results[state["next_commit"]]
                if res.get("aborted"):
                    halted = True
                    break
                if not disk_ok() or size[0] > MAX_OUT * 0.95:
                    state["why_stop"] = "disk floor or output cap"
                    halted = True
                    break
                results.pop(state["next_commit"])
                if res.get("fetched"):
                    n_fetched[0] += 1
                commit(state["next_commit"], res)
                state["next_commit"] += 1
            if n_acc[0] >= target:
                state["why_stop"] = f"{target} shops accepted"
                break
            if halted:
                state["why_stop"] = state["why_stop"] or "stopped"
                break
            if not stop_submit:
                why = ("time box" if time.time() > deadline else "STOP file" if os.path.exists(STOP_FILE) else
                       "token rejected" if ps.ABORT.is_set() else "D: under 4 GB" if not disk_ok() else "")
                if why:
                    stop_submit, t_stop, state["why_stop"] = True, time.time(), why
                    log(f"[stop] {why}: no new candidates, finishing {len(pending)} in flight")
            if not stop_submit:
                window = min(workers, max(4, 4 * (target - n_acc[0])))
                while len(pending) < window and next_submit < len(order):
                    d = order[next_submit]
                    q = pre_reject(d)
                    if q:
                        results[next_submit] = {"ok": False, "reason": q, "fetched": False}
                    else:
                        pending[next_submit] = ex.submit(verify_shop, cands[d])
                    next_submit += 1
            if stop_submit and (time.time() - t_stop > 150 or ps.ABORT.is_set()):
                STOP_NOW.set()
            if not pending:
                if state["next_commit"] in results:
                    continue
                if stop_submit or next_submit >= len(order):
                    state["why_stop"] = state["why_stop"] or "candidates used up"
                    break
                continue
            cf.wait(list(pending.values()), timeout=5, return_when=cf.FIRST_COMPLETED)
            for i, f in list(pending.items()):
                if f.done():
                    try:
                        results[i] = f.result()
                    except Exception as e:
                        results[i] = {"ok": False, "reason": "exception-" + type(e).__name__, "fetched": True}
                    del pending[i]
            if time.time() - t_print > 30:
                t_print = time.time()
                st = ps.STATS
                log(f"{(time.time() - t_run) / 60:5.1f} min | decided {state['next_commit']} | accepted {n_acc[0]}/{target} "
                    f"| in flight {len(pending)} | calls {st.get('req', 0)} credits {st.get('credits', 0)} "
                    f"429 {st.get('s429', 0)} conn {st.get('conn', 0)} | folder {size[0] / 1e6:.1f} MB")
    finally:
        STOP_NOW.set()
        for f in pending.values():
            f.cancel()
        ex.shutdown(wait=True)
    # verified but not decided: later in the order than the last decision (a longer run decides them afresh)
    for i, f in pending.items():
        if f.done() and not f.cancelled():
            try:
                results[i] = f.result()
            except Exception as e:
                results[i] = {"ok": False, "reason": "exception-" + type(e).__name__, "fetched": True}
    for i in sorted(results):
        r = results[i]
        if r.get("fetched") and not r.get("aborted"):
            ps.append(SURPLUS, {"draw": i, "domain": order[i], "passed": bool(r.get("ok")), "reason": r.get("reason", ""),
                                "credits": r.get("credits", 0), "note": "checked, not decided", "at": ps.now()})
    log(f"run ended: {state['why_stop']} | accepted {n_acc[0]}/{target}, decided {state['next_commit']} of {len(order)} "
        f"candidates, {(time.time() - t_run) / 60:.1f} min")
    summarize(True)


# ------------------------------------------------------------------------------------------------ summary, status

def summarize(write):
    C = collections.Counter
    shops, pages, rejects = ps.load_jsonl(SHOPS), ps.load_jsonl(PAGES), ps.load_jsonl(REJECTS)
    params = json.load(open(PARAMS, encoding="utf-8")) if os.path.exists(PARAMS) else {}
    excl = json.load(open(EXCL_JSON, encoding="utf-8")) if os.path.exists(EXCL_JSON) else {}
    cinfo = json.load(open(CAND_STATS, encoding="utf-8")) if os.path.exists(CAND_STATS) else {}
    led = ps.ledger_totals()
    first = last = ""
    by_status, calls_by_level, calls_by_purpose = C(), C(), C()
    if os.path.exists(ps.LEDGER):
        for r in ps.load_jsonl(ps.LEDGER):
            first = first or r.get("ts", "")
            last = r.get("ts", "") or last
            by_status[str(r.get("status"))] += 1
            calls_by_level[r.get("level")] += 1
            calls_by_purpose[r.get("purpose")] += 1
    missing = [p["uid"] for p in pages if not os.path.exists(os.path.join(OUT, p["file"]))]
    bad_hash = [p["uid"] for p in pages if p["uid"] not in missing and sha256_file(os.path.join(OUT, p["file"])) != p["sha256"]]
    s = {"at": clock()[0], "folder": OUT, "params": params,
         "prereg_written_at": params.get("prereg_written_at"), "first_api_call_at": first, "last_api_call_at": last,
         "excluded_union": excl.get("union"),
         "excluded_by_source": {r["key"]: r["domains"] for r in excl.get("sources", [])},
         "candidates": cinfo.get("candidates"), "wdc_parts": [p.get("part") for p in cinfo.get("parts", [])],
         "decided": len(shops) + len(rejects),
         "shops_fetched": len(shops) + sum(1 for r in rejects if r.get("fetched")),
         "rejected_without_fetch": sum(1 for r in rejects if not r.get("fetched")),
         "accepted": len(shops), "pages": len(pages),
         "html_missing": missing, "html_hash_mismatch": bad_hash,
         "html_gz_mb": round(sum(p["gz_bytes"] for p in pages) / 1e6, 2),
         "html_raw_mb": round(sum(p["bytes"] for p in pages) / 1e6, 2),
         "output_mb": round(out_bytes() / 1e6, 2),
         "api_calls": led["requests"], "credits": led["credits"], "credits_by_level": led["credits_by_level"],
         "calls_by_level": dict(calls_by_level), "calls_by_purpose": dict(calls_by_purpose),
         "calls_by_status": dict(by_status.most_common(12)),
         "by_tld": dict(C(x["tld"] for x in shops).most_common()),
         "by_platform": dict(C(x["platform"] for x in shops).most_common()),
         "by_language": dict(C(x["language"] or "?" for x in shops).most_common()),
         "by_page_level": dict(C(p["level"] for p in pages).most_common()),
         "by_shop_top_level": dict(C(max(x["fetch_levels"], key=lambda l: ps.RANK.get(l, 0)) for x in shops).most_common()),
         "by_url_source": dict(C(p["src"] for p in pages).most_common()),
         "by_markup": dict(C("+".join(p["markup"]) for p in pages).most_common()),
         "by_wdc_part": dict(C(str(x["wdc_part"]) for x in shops).most_common()),
         "reject_reasons": dict(C(r["reason"] for r in rejects).most_common()),
         "url_fail_reasons": dict(C(k for r in rejects for k, n in (r.get("why") or {}).items() for _ in range(n)).most_common(15)),
         "surplus_checked_not_decided": len(ps.load_jsonl(SURPLUS))}
    if write:
        with open(SUMMARY, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=1, ensure_ascii=False)
    print(json.dumps(s, indent=1, ensure_ascii=False), flush=True)
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--target", type=int, default=60)
    r.add_argument("--max-tld", type=int, default=8)
    r.add_argument("--max-platform", type=int, default=20)
    r.add_argument("--min-tlds", type=int, default=12)
    r.add_argument("--seed", type=int, default=20261215, help="fixed once PREREG.md exists")
    r.add_argument("--cands", type=int, default=1500, help="candidate domains to stream for (first run only)")
    r.add_argument("--parts", default="", help="WDC Product parts to stream, comma list (default: the highest part "
                                               "numbers the seed harvest did not use)")
    r.add_argument("--workers", type=int, default=MAX_FLIGHT, help=f"fetches in flight, capped at {MAX_FLIGHT}")
    r.add_argument("--minutes", type=float, default=30, help="time box of this run")
    r.add_argument("--broad-secs", type=int, default=120, help="time budget of the broad exclusion sweep")
    r.add_argument("--holdout-secs", type=int, default=150, help="time allowed for today's holdouts scan")
    r.add_argument("--prepare-only", action="store_true", help="exclusions, candidates and PREREG.md, no fetch")
    sub.add_parser("status")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.makedirs(WORK, exist_ok=True)
    try:
        if a.cmd == "run":
            cmd_run(a)
        else:
            summarize(False)
    except KeyboardInterrupt:
        STOP_NOW.set()
        print("interrupted", flush=True)
    except Exception as e:   # by type and place only: a message could carry a request URL
        STOP_NOW.set()
        print(f"[error] {type(e).__name__}", flush=True)
        print("".join(traceback.format_tb(e.__traceback__)), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
