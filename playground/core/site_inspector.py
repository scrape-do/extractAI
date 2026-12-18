"""The site inspector's data (lane I, phase 8): every site the playground knows, each with its keys, its requests in
order, its parser builds and its screenshots. The overlay that shows it is playground/ui/_shared/inspector.js.

Named site_inspector, not inspect: core/switches.py runs as a script (core/ first on sys.path), and a core/inspect.py
there replaced the stdlib inspect for torch and the engine (switch snapshot failed in live mode, 18 Dec 01:17).

Where the data comes from (one shape for all three: the endpoints below answer the same fields whatever the source):
  live      minimal's own store, <PG_DATA_DIR>/minimal/autoparser.db, opened read-only. The router's decision and
            Laya's options per field are not stored there: they come from the run's event stream, matched by URL and
            time.
  recorded  fixtures/inspector/recorded.db.gz (mock mode): the October 2026 autoparser demo, 11 real sites in
            minimal's schema (fixtures/build_inspector.py builds it read-only from autoparser/data/autoparser.db).
  run       the replay that is playing (mock mode), folded from the event stream: the made-up shops of the generic
            fixture, or the real fixture's shops. Only what has played so far shows.

Endpoints (server.py registers ROUTER before its UI catch-all routes):
  GET /pg/sites                        every site with its counters
  GET /pg/sites/{host}                 the header: keys with state, K, calls, checks, % of Laya calls saved, cost
  GET /pg/sites/{host}/requests        requests in order, ?key= &route= &limit= &offset=
  GET /pg/sites/{host}/build           per key: sample stack, writer jobs, checks, screenshot check, specs, K ladder
  GET /pg/sites/{host}/shots           screenshots of the site's pages
  GET /pg/requests/{rid}               one request: the response JSON as returned, Laya vs parser per field, router,
                                       how the key was chosen, Laya's options, the page's screenshot
  GET /pg/inspect/shots/{src}/{path}   screenshot files (recorded: the fixture's, live: minimal's)
The component's files (ui/_shared/) are served at /_shared/ by server.py's UI routes (core/uis.py ASSET_DIRS).
?source=live|recorded|run picks the source when a host is in more than one (the real fixture's shops are both a
replay and recorded sites).
"""
import difflib
import gzip
import importlib.util
import json
import os
import re
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from . import state

HERE = state.HERE                                              # playground/
FIX = os.path.join(HERE, "fixtures", "inspector")
RECORDED_DB = os.path.join(FIX, "recorded.db.gz")
RECORDED_SHOTS = os.path.join(FIX, "shots")
SHARED_UI = os.path.join(HERE, "ui", "_shared")
OCT_LADDER = [10, 25, 50, 100, 200]                            # the October run's settings (minimal's defaults)
SHOT_EXT = (".png", ".jpg", ".jpeg", ".webp", ".svg")
ROUTES = ("laya", "parser", "both")
ROUTE_LABEL = {"laya": "Laya", "parser": "parser", "both": "parser + Laya check", "none": "no model", None: "pending"}

router = APIRouter()


def _mock():
    srv = sys.modules.get("server") or sys.modules.get("__main__")
    if srv is not None and hasattr(srv, "MOCK"):
        return bool(srv.MOCK)
    return os.environ.get("PG_MOCK", "0") == "1"


def _json(obj, status=200):
    return JSONResponse(json.loads(state.scrub(json.dumps(obj, ensure_ascii=False, default=str))), status_code=status)


def _loads(s, default=None):
    if s is None or s == "":
        return default
    if isinstance(s, (dict, list)):
        return s
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def _empty(v):
    return v is None or v == "" or (isinstance(v, (list, dict)) and not v)


def _norm(v):
    if isinstance(v, str):
        return " ".join(v.split()).strip().lower()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def _saved(n_req, n_parser, n_checks):
    return round(100.0 * max(0, (n_parser or 0) - (n_checks or 0)) / n_req, 1) if n_req else 0.0


def _test_writer(model):
    return "fake-writer" in (model or "").lower()


def _provider_of(model):
    m = (model or "").lower()
    if _test_writer(m):
        return "none: the test suites' writer (no model call)"
    if m == "coding-agent":
        return "a coding agent on a subscription (no cost metered per job)"
    if m.startswith(("gpt", "o1", "o3", "o4")):
        return "openai"
    if m.startswith("gemini"):
        return "google"
    return "local" if m else None


def _key_parts(key):
    """host, page_type, pattern of a key. Lane P (p8-P.md): a site's further templates end in |t2, |t3...; the
    template is read with _template_of."""
    parts = (key or "").split("|")
    while len(parts) < 3:
        parts.append("")
    return [parts[0], parts[1], parts[2]]


def _template_of(key, row=None):
    parts = (key or "").split("|")
    t = str(row["template"]) if row and row.get("template") not in (None, "") else (
        parts[3] if len(parts) > 3 and parts[3] else "t1")
    return t if t.startswith("t") else f"t{t}"  # minimal's store keeps the number (1), the key and metadata "t1"


CHOSEN_BY = {"pattern": "the URL pattern (one template on it, and the page matched it)",
             "signature": "the page's structure (several templates share the pattern; the closest one won)",
             "url_hint": "the site's URL words, which named the page type",
             "router": "the page-type router, which read the page",
             "new": "nothing: no key matched, so a new template key was made"}
TYPE_FROM = {"given": "the caller sent it", "signature": "the page's structure", "url_hint": "the site's URL words",
             "router": "the page-type router"}
LANE_P_KEY = ("base_key", "template", "type_source", "split_from", "signature", "resolution_counts", "n_guarded",
              "n_mismatch", "sig", "res_counts", "n_router_ok")
LANE_P_REQ = ("given_type", "page_type", "template", "chosen_by", "type_from", "similarity", "router_type",
              "router_score", "router_ms", "mismatch", "guard_ok", "sig_ms")


def _choice(key, extra=None, meta=None, row=None):
    """How the key was chosen: host + page type + URL pattern, and with lane P's templates (p8-P.md) the resolution
    step that picked it, the structural similarity and its guard, the runner-up and any page-type mismatch."""
    host, page_type, pattern = _key_parts(key)
    extra, meta, row = extra or {}, meta or {}, row or {}
    res = _loads(meta.get("resolution"), None) or _loads(row.get("resolution"), None)
    out = {"key": key, "host": host, "page_type": page_type, "pattern": pattern,
           "template": _template_of(key, extra) if (len((key or "").split("|")) > 3 or extra.get("template") or
                                                   (meta.get("key_parts") or {}).get("template") or res) else None,
           "mode": "host" if pattern == "/*" else "pattern",
           "why": ("one key per site and page type (KEY_MODE host): every page of this type on the site shares one "
                   "parser" if pattern == "/*" else
                   f"one key per URL pattern (KEY_MODE pattern): the path generalised to {pattern}")}
    if res or len((key or "").split("|")) > 3 or extra.get("template"):
        out["why"] = ("one key per site, page type and template" + (" (KEY_MODE host)" if pattern == "/*" else
                      f" on the URL pattern {pattern}") + ": pages of one type and one structure share a parser")
    kp = meta.get("key_parts")
    if isinstance(kp, dict) and kp.get("template"):
        out["template"] = kp["template"]
    if isinstance(res, dict):
        out["resolution"] = res
        cb = res.get("chosen_by")
        if cb:
            out["chosen_by"], out["chosen_by_text"] = cb, CHOSEN_BY.get(cb, cb)
        if res.get("type_from"):
            out["type_from"], out["type_from_text"] = res["type_from"], TYPE_FROM.get(res["type_from"],
                                                                                       res["type_from"])
    elif row.get("chosen_by"):
        out["chosen_by"], out["chosen_by_text"] = row["chosen_by"], CHOSEN_BY.get(row["chosen_by"], row["chosen_by"])
        if row.get("type_from"):
            out["type_from"], out["type_from_text"] = row["type_from"], TYPE_FROM.get(row["type_from"],
                                                                                       row["type_from"])
    mm = meta.get("page_type_mismatch") or row.get("page_type_mismatch")
    if mm:
        out["mismatch"] = _loads(mm, mm)
    more = {k: _loads(extra[k], extra[k]) for k in LANE_P_KEY if not _empty(extra.get(k))}
    more.update({f"request.{k}": row[k] for k in LANE_P_REQ if not _empty(row.get(k))})
    if more:
        out["extra"] = more
    return out


# ---------------------------------------------------------------- the event stream (run source, and live's extras)

def _run_events():
    """The current run's events: everything since the last run.start / run.reset."""
    evs = state.BUS.recent(1000)
    start = 0
    for i, e in enumerate(evs):
        if e["type"] in ("run.start", "run.reset"):
            start = i
    return evs[start:]


def _host(url):
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


class RunFold:
    """The run's events folded into sites, keys, requests and builds (the same shapes the SQL sources give)."""

    def __init__(self, events):
        self.reqs = {}        # request_id -> dict
        self.order = []
        self.keys = {}        # key -> dict
        self.jobs = {}        # key -> [job]
        self.parsers = {}     # key -> [{version, fields, sources, k, ts}]
        self.kchanges = {}    # key -> [..]
        self.checks = {}      # key -> [..]
        self.shots = {}       # key -> [..]
        self.samples = {}     # key -> [..]
        self.ladder = None
        for e in events:
            if e.get("type") == "run.start":
                self.ladder = ((e.get("data") or {}).get("config") or {}).get("k_ladder") or self.ladder
            try:
                self._fold(e)
            except Exception:  # noqa: BLE001 - one odd event must not take the inspector down
                pass

    def _key(self, key):
        k = self.keys.get(key)
        if k is None:
            host, page_type, pattern = _key_parts(key)
            k = self.keys[key] = {"key": key, "host": host, "page_type": page_type, "pattern": pattern,
                                  "state": "LEARNING", "k": None, "parser_version": 0, "n_requests": 0, "n_laya": 0,
                                  "n_parser": 0, "n_checks": 0, "cost": 0.0, "jobs": 0, "last_overlap": None,
                                  "note": "", "stack": 0, "n_learn": None, "created_ts": None}
        return k

    def _fold(self, e):
        t, d, rid, key = e["type"], e.get("data") or {}, e.get("request_id"), e.get("key")
        if rid and t == "request.start":
            r = {"id": f"run:{rid}", "rid": rid, "ts": e["t"], "url": d.get("url"), "host": d.get("host") or
                 _host(d.get("url")), "key": key, "route": None, "status": "pending", "ev": {}}
            self.reqs[rid] = r
            self.order.append(rid)
            return
        r = self.reqs.get(rid) if rid else None
        if r is not None:
            if key and not r["key"]:
                r["key"] = key
            if t in ("fetch.done", "router.scores", "model.options", "model.pick", "result", "laya.check",
                     "stack.update", "error"):
                r["ev"][t] = d
            if t == "result":
                r["route"], r["status"] = d.get("route") or "none", "ok"
                r["t_done"] = e["t"]
            if t == "error":
                r["status"] = "error"
        if not key:
            return
        k = self._key(key)
        if k["created_ts"] is None:
            k["created_ts"] = e["t"]
        if t == "result":
            k["n_requests"] += 1
            route = d.get("route")
            if route in ("laya", "both"):
                k["n_laya"] += 1
            if route in ("parser", "both"):
                k["n_parser"] += 1
            if d.get("state"):
                k["state"] = d["state"]
            if d.get("k") is not None:
                k["k"] = d["k"]
        elif t == "stack.update":
            k["stack"], k["n_learn"] = d.get("n") or k["stack"], d.get("n_learn") or k["n_learn"]
            if d.get("state"):
                k["state"] = d["state"]
            if rid and rid in self.reqs:
                self.samples.setdefault(key, []).append({"request_id": f"run:{rid}", "url": self.reqs[rid]["url"],
                                                         "ts": e["t"]})
        elif t == "writer.start":
            k["state"] = d.get("state") or ("REPAIRING" if d.get("reason") == "repair" else "BUILDING")
            k["jobs"] += 1
            self.jobs.setdefault(key, []).append({
                "id": f"run:{key}:{len(self.jobs.get(key, [])) + 1}", "reason": d.get("reason"), "status": "running",
                "provider": d.get("provider"), "model": d.get("model"), "skill": d.get("skill"),
                "started_ts": e["t"], "ended_ts": None, "n_samples": d.get("samples"), "attempts": [],
                "checks": [], "shots": [], "cost_usd": 0.0, "version": None, "agreement": None, "coverage": None,
                "error": None})
        elif t == "writer.attempt":
            job = (self.jobs.get(key) or [None])[-1]
            if job is not None:
                job["attempts"].append({"attempt": d.get("attempt"), "agreement": d.get("agreement"),
                                        "coverage": d.get("coverage"), "accepted": d.get("ok"), "n": d.get("checked"),
                                        "fields": d.get("fields"), "cost_usd": d.get("cost_usd"),
                                        "tokens_in": d.get("tokens_in"), "tokens_out": d.get("tokens_out"),
                                        "why": d.get("why") or ([] if d.get("ok") else [d.get("error")] if
                                                                d.get("error") else [])})
                job["cost_usd"] = round(job["cost_usd"] + (d.get("cost_usd") or 0), 4)
        elif t == "check.result":
            job = (self.jobs.get(key) or [None])[-1]
            if job is not None:
                job["checks"].append(d)
        elif t == "shot.ready":
            item = {"url": d.get("url"), "page_url": d.get("page_url"), "letter": d.get("letter"),
                    "outlined": d.get("outlined"), "attempt": d.get("attempt"), "kind": "outlined" if
                    d.get("outlined") else "plain", "key": key}
            self.shots.setdefault(key, []).append(item)
            job = (self.jobs.get(key) or [None])[-1]
            if job is not None:
                job["shots"].append(item)
        elif t == "writer.done":
            job = (self.jobs.get(key) or [None])[-1]
            if job is not None:
                job.update(status="ok" if d.get("ok") else "failed", ended_ts=e["t"], version=d.get("version"),
                           agreement=d.get("agreement"), error=d.get("error"),
                           cost_usd=d.get("cost_usd") if d.get("cost_usd") is not None else job["cost_usd"],
                           secs=d.get("secs"), validated_on=d.get("validated_on"))
                if d.get("attempts") and not job["attempts"]:
                    job["attempts"] = [{"attempt": i + 1} for i in range(d["attempts"])]
            k["cost"] = round(k["cost"] + (d.get("cost_usd") or 0), 4)
        elif t == "parser.active":
            k["parser_version"] = d.get("version") or k["parser_version"]
            k["state"] = "ACTIVE"
            if d.get("k") is not None:
                k["k"] = d["k"]
            self.parsers.setdefault(key, []).append({"version": d.get("version"), "fields": d.get("fields"),
                                                     "sources": d.get("sources") or {}, "k": d.get("k"),
                                                     "created_ts": e["t"]})
        elif t == "laya.check":
            k["n_checks"] += 1
            k["last_overlap"] = d.get("overlap")
            if d.get("state"):
                k["state"] = d["state"]
            self.checks.setdefault(key, []).append({"request_id": f"run:{rid}" if rid else None, "ts": e["t"],
                                                    "overlap": d.get("overlap"), "parser_version": d.get("version"),
                                                    "k": d.get("k"), "bad": d.get("bad") or []})
        elif t == "k.change":
            k["k"] = d.get("to")
            ov = (self.checks.get(key) or [{}])[-1].get("overlap")
            self.kchanges.setdefault(key, []).append({"ts": e["t"], "request_id": f"run:{rid}" if rid else None,
                                                      "frm": d.get("frm"), "to": d.get("to"), "why": d.get("why"),
                                                      "overlap": ov})
        elif t == "repair.start":
            k["state"] = "REPAIRING"
            k["note"] = f"repair: check overlap {d.get('overlap')}, off on {', '.join(d.get('bad') or []) or '-'}"
        elif t == "state.change":
            if d.get("to"):
                k["state"] = d["to"]


# ---------------------------------------------------------------- SQL sources (minimal's schema)

class Sql:
    """Read-only queries over minimal's schema: the recorded fixture (in memory) or minimal's live store."""

    def __init__(self, name):
        self.name = name
        self._lock = threading.Lock()
        self._conn = None
        self._sig = None

    def _open(self):
        if self.name == "recorded":
            if self._conn is None and os.path.isfile(RECORDED_DB):
                c = sqlite3.connect(":memory:", check_same_thread=False)
                with open(RECORDED_DB, "rb") as f:
                    c.deserialize(gzip.decompress(f.read()))
                c.row_factory = sqlite3.Row
                self._conn = c
            return self._conn
        p = live_db_path()
        if not os.path.isfile(p):
            return None
        sig = (p, os.path.getmtime(p))
        if self._conn is None or self._sig[0] != p:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, check_same_thread=False, timeout=5)
            c.row_factory = sqlite3.Row
            self._conn, self._sig = c, sig
        return self._conn

    def q(self, sql, args=()):
        with self._lock:
            c = self._open()
            if c is None:
                return []
            try:
                return [dict(r) for r in c.execute(sql, args)]
            except sqlite3.OperationalError:
                return []

    def meta(self):
        rows = self.q("SELECT k, v FROM meta") if self.name == "recorded" else []
        return {r["k"]: r["v"] for r in rows}

    def shot_url(self, path):
        """The URL of a stored screenshot, or None when the file is not on this machine (a checkout without the
        fixture's shop screenshots, or a store whose shots were cleaned): the page then says no screenshot was kept
        instead of showing a broken image."""
        if not path or os.path.isabs(path):
            return None
        rel = "/".join(path.replace("\\", "/").split("/"))
        base = RECORDED_SHOTS if self.name == "recorded" else live_shots_dir()
        if not os.path.isfile(os.path.join(base, *rel.split("/"))):
            return None
        return f"/pg/inspect/shots/{self.name}/" + rel


def live_db_path():
    return os.path.join(state.DATA, "minimal", "autoparser.db")


def live_shots_dir():
    return os.path.join(state.DATA, "minimal", "shots")  # minimal's visual.py writes <data>/shots/<key>/<job>/


RECORDED, LIVE = Sql("recorded"), Sql("live")


def _sql_sources():
    return [RECORDED] if _mock() else [LIVE]


# ---------------------------------------------------------------- normalised shapes

def _key_obj(row, ladder, source, extra_state=None):
    n_req = row.get("n_requests_rows") if row.get("n_requests_rows") is not None else row.get("n_requests") or 0
    extra = {k: v for k, v in row.items() if k not in (
        "key", "host", "page_type", "pattern", "state", "k", "n_requests", "n_since_check", "parser_version",
        "good_streak", "bad_streak", "n_laya", "n_parser", "n_checks", "jobs", "samples_seen", "retry_at",
        "last_overlap", "note", "created_ts", "updated_ts", "n_requests_rows", "cost", "writer_model", "writer_jobs",
        "metered", "stack", "n_learn", "n_counter")}
    extra = {k: _loads(v, v) if isinstance(v, str) and v[:1] in "{[" else v for k, v in extra.items()
             if k not in ("sig", "url_profile", "self_sims")}
    ch = _choice(row["key"], extra)
    out = {"key": row["key"], "host": row.get("host") or _key_parts(row["key"])[0],
           "page_type": row.get("page_type") or _key_parts(row["key"])[1],
           "pattern": (row.get("pattern") or _key_parts(row["key"])[2]).split("|")[0],
           "template": ch.get("template"), "type_source": extra.get("type_source"),
           "split_from": extra.get("split_from"),
           "state": row.get("state") or "LEARNING", "k": row.get("k"), "k_ladder": ladder,
           "parser_version": row.get("parser_version") or 0, "n_requests": n_req,
           "n_laya": row.get("n_laya") or 0, "n_parser": row.get("n_parser") or 0, "n_checks": row.get("n_checks") or 0,
           "laya_saved_pct": _saved(n_req, row.get("n_parser"), row.get("n_checks")),
           "writer_cost_usd": round(row.get("cost") or 0.0, 4), "writer_jobs": row.get("writer_jobs", row.get("jobs")),
           "writer_metered": row.get("metered", True), "writer_model": row.get("writer_model"),
           "last_overlap": row.get("last_overlap"), "note": row.get("note") or "", "created_ts": row.get("created_ts"),
           "stack": row.get("stack"), "n_learn": row.get("n_learn"), "source": source, "choice": ch,
           "resolution_counts": extra.get("resolution_counts") or extra.get("res_counts"),
           "n_guarded": extra.get("n_guarded"), "n_mismatch": extra.get("n_mismatch")}
    if extra:
        out["extra"] = extra
    if extra_state:
        out.update({k: v for k, v in extra_state.items() if v is not None})
    return out


def _filled(data):
    if not isinstance(data, dict):
        return 0, 0
    return sum(0 if _empty(v) else 1 for v in data.values()), len(data)


def _site_summary(host, keys, source, label):
    n_req = sum(k["n_requests"] for k in keys)
    n_parser = sum(k["n_parser"] for k in keys)
    n_checks = sum(k["n_checks"] for k in keys)
    states = {}
    for k in keys:
        states[k["state"]] = states.get(k["state"], 0) + 1
    rank = ["REPAIRING", "BUILDING", "DEGRADED", "LAYA_ONLY", "LEARNING", "ACTIVE"]
    main = min((k["state"] for k in keys), key=lambda s: rank.index(s) if s in rank else 9) if keys else None
    lo = [k.get("left_out") or {} for k in keys]
    rec = [k.get("recorded") for k in keys if k.get("recorded")]
    left_out = None
    if any(x.get("requests") or x.get("shots") for x in lo):
        left_out = {"requests": sum(x.get("requests", 0) for x in lo), "shots": sum(x.get("shots", 0) for x in lo),
                    "why": "personal data",
                    "recorded": {f: sum(r.get(f, 0) for r in rec) for f in ("requests", "laya", "parser", "checks")}
                    if len(rec) == len(keys) else None}
    return {"host": host, "source": source, "source_label": label, "keys": len(keys), "left_out": left_out,
            "page_types": sorted({k["page_type"] for k in keys}), "state": main, "states": states,
            "requests": n_req, "laya_calls": sum(k["n_laya"] for k in keys), "parser_calls": n_parser,
            "checks": n_checks, "laya_saved_pct": _saved(n_req, n_parser, n_checks),
            "writer_cost_usd": round(sum(k["writer_cost_usd"] for k in keys), 4),
            "writer_metered": all(k["writer_metered"] for k in keys)}


SOURCE_LABEL = {"recorded": "Recorded runs (real sites)", "live": "Live: the autoparser's store on this machine",
                "run": "This run (the replay playing now)"}
RECORDED_DEFAULT = "Recorded run (October 2026 autoparser demo)"


def _label(src_name, host):
    """The source label of one site: a recorded site names its own run (the fixture's meta holds label:<host>)."""
    if src_name == "recorded":
        return RECORDED.meta().get(f"label:{host}") or RECORDED_DEFAULT
    return SOURCE_LABEL[src_name]


# ---------------------------------------------------------------- SQL source: keys, requests, builds

_SIG = []


def _sigmod():
    """minimal/core/signature.py (pure: re and time only), loaded from its file under a private name, to compare a
    site's templates as minimal's key_detail does (lane P's contract: siblings' similarity, distinctive features)."""
    if not _SIG:
        p = os.path.join(os.path.dirname(HERE), "minimal", "core", "signature.py")
        mod = None
        if os.path.isfile(p):
            try:
                spec = importlib.util.spec_from_file_location("pg_template_signature", p)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception:  # noqa: BLE001 - the inspector shows the rest without it
                mod = None
        _SIG.append(mod)
    return _SIG[0]


FEATURE_KIND = {"c": "class", "t": "tag", "a": "data attribute", "i": "test id", "ld": "JSON-LD type", "og": "og:type"}


def _templates(rows):
    """Per key of one host: its template's size, the similarity of every other template of the site (both ways, the
    lower, as minimal's service computes it) and up to 12 core features no sibling on the same pattern has."""
    m = _sigmod()
    sigs = {}
    for r in rows:
        d = _loads(r.get("sig"), None) or _loads(r.get("signature"), None)
        if m is not None and isinstance(d, dict) and d.get("counts"):
            sigs[r["key"]] = m.TemplateSig.from_json(d)
    out = {}
    for k, a in sigs.items():
        def tsim(b):
            if not a.n or not b.n:
                return None
            x, y = m.similarity(a.core(), b), m.similarity(b.core(), a)
            v = [z for z in (x, y) if z is not None]
            return min(v) if v else None
        pat = _key_parts(k)[2]
        sibs = [(k2, b) for k2, b in sigs.items() if k2 != k]
        dist = m.distinctive(a, [b for k2, b in sibs if _key_parts(k2)[2] == pat])
        out[k] = {"summary": a.summary(),
                  "siblings": sorted(({"key": k2, "page_type": _key_parts(k2)[1], "template": _template_of(k2),
                                       "similarity": tsim(b)} for k2, b in sibs),
                                     key=lambda x: -(x["similarity"] or 0)),
                  "distinctive": [{"feature": f, "kind": FEATURE_KIND.get(f.split(":", 1)[0], f.split(":", 1)[0]),
                                   "name": f.split(":", 1)[-1], "pages": a.counts.get(f, 0)} for f in dist]}
    return out


def _sql_keys(src, host=None):
    rows = src.q("SELECT * FROM keys WHERE host=? ORDER BY key" if host else "SELECT * FROM keys ORDER BY host, key",
                 (host,) if host else ())
    if not rows:
        return []
    cnt, routes = {}, {}
    for r in src.q("SELECT key, route, COUNT(*) AS n FROM requests GROUP BY key, route"):
        cnt[r["key"]] = cnt.get(r["key"], 0) + r["n"]
        routes.setdefault(r["key"], {})[r["route"]] = r["n"]
    jobs = {}
    for j in src.q("SELECT key, model, cost_usd, tokens_in, tokens_out, status FROM jobs ORDER BY id"):
        a = jobs.setdefault(j["key"], {"cost": 0.0, "n": 0, "model": None, "metered": True})
        a["last_status"] = j["status"]
        a["cost"] += j["cost_usd"] or 0.0
        a["n"] += 1
        a["model"] = j["model"] or a["model"]
        if _test_writer(j["model"]):
            a["test_writer"] = True  # no model call: its $0 is a real cost of nothing
        elif (j["model"] or "") == "coding-agent" or (not j["cost_usd"] and not j["tokens_in"]):
            a["metered"] = False if j["model"] else a["metered"]
    ladder = _ladder(src)
    live_mem = _live_mem() if src.name == "live" else {}
    out = []
    for r in rows:
        r = dict(r)
        r["n_requests_rows"] = cnt.get(r["key"], 0)
        if r["key"] in routes:  # the tiles count the stored rows, so they add up with the request list's filters
            rt = routes[r["key"]]
            r["n_counter"] = {x: r.get(x) for x in ("n_requests", "n_laya", "n_parser", "n_checks")}
            r["n_laya"] = rt.get("laya", 0) + rt.get("both", 0)
            r["n_parser"] = rt.get("parser", 0) + rt.get("both", 0)
            r["n_checks"] = rt.get("both", 0)
        jb = jobs.get(r["key"]) or {}
        r["cost"], r["writer_jobs"], r["writer_model"] = jb.get("cost", 0.0), jb.get("n", 0), jb.get("model")
        r["metered"] = jb.get("metered", True)
        if jb.get("test_writer") and r.get("note"):
            # minimal's service writes "vN by the writer" whoever wrote the parser; this run's writer was the test one
            r["note"] = re.sub(r"^(v\d+) by (?!Laya rules)[^:]*:",
                               r"\1 by the test writer (no model call, reads the title):", r["note"], count=1)
        ko = _key_obj(r, ladder, src.name, live_mem.get(r["key"]))
        ko["last_job_status"] = jb.get("last_status")
        out.append(ko)
    if src.name == "recorded":  # the fixture left some rows and tiles out for personal data: say so, with the totals
        meta = src.meta()
        rec, gone = _loads(meta.get("recorded_counts"), {}) or {}, _loads(meta.get("left_out"), {}) or {}
        for ko in out:
            if ko["key"] in rec:
                ko["recorded"] = rec[ko["key"]]
            if ko["key"] in gone:
                ko["left_out"] = gone[ko["key"]]
    if host:  # the templates of one site, compared (lane P): only where minimal stored their signatures
        info = _templates(rows)
        for ko in out:
            if ko["key"] in info:
                ko["template_info"] = info[ko["key"]]
    return out


def _ladder(src):
    if src.name == "recorded":
        return OCT_LADDER
    m = _live_module()
    try:
        if m is not None and m.M is not None:
            return list(m.M.settings.get()["K_LADDER"])
    except Exception:  # noqa: BLE001
        pass
    return list(state.get_config()["autoparser"].get("k_ladder") or OCT_LADDER)


def _live_module():
    return sys.modules.get("core.live")


def _live_mem():
    """Live keys' in-memory view (stack size, running job) when minimal is booted in this process."""
    m = _live_module()
    if m is None or getattr(m, "M", None) is None:
        return {}
    out = {}
    try:
        s = m.M.settings.get()
        with m.M.service.LOCK:
            for key, k in m.M.service.KEYS.items():
                v = k.view(s)
                out[key] = {"stack": v.get("stack"), "n_learn": v.get("n_learn"), "job": v.get("job")}
    except Exception:  # noqa: BLE001
        return {}
    return out


def _sql_requests(src, host, key=None, route=None, limit=500, offset=0, recent=False):
    keys = [k["key"] for k in _sql_keys(src, host)]
    if key:
        keys = [k for k in keys if k == key]
    if not keys:
        return {"total": 0, "requests": []}
    ph = ",".join("?" * len(keys))
    where, args = f"r.key IN ({ph})", list(keys)
    if route in ROUTES:
        where += " AND r.route=?"
        args.append(route)
    total = src.q(f"SELECT COUNT(*) AS n FROM requests r WHERE {where}", args)
    rows = src.q(f"SELECT r.*, c.overlap FROM requests r LEFT JOIN comparisons c ON c.request_id = r.id WHERE {where} "
                 f"ORDER BY r.id {'DESC' if recent else ''} LIMIT ? OFFSET ?", args + [limit, offset])
    if recent:  # the newest `limit`, shown in order
        rows.reverse()
    ids = [r["id"] for r in rows]
    filled = {}
    if ids:
        ph2 = ",".join("?" * len(ids))
        for o in src.q(f"SELECT request_id, source, data FROM outputs WHERE request_id IN ({ph2})", ids):
            pri = {"response": 0, "parser": 1, "laya": 2}.get(o["source"], 3)
            cur = filled.get(o["request_id"])
            if cur is None or pri < cur[0]:
                filled[o["request_id"]] = (pri, _filled(_loads(o["data"], {})))
    out = []
    for r in rows:
        f = (filled.get(r["id"]) or (0, (0, 0)))[1]
        out.append(_req_row(r, f, src.name))
    n = total[0]["n"] if total else len(out)
    return {"total": n, "requests": out, "first_no": (n - offset - len(out) + 1) if recent else offset + 1}


def _req_row(r, filled, source):
    return {"id": r["id"], "ts": r.get("ts"), "url": r.get("url"), "route": r.get("route"),
            "route_label": ROUTE_LABEL.get(r.get("route"), r.get("route")), "key": r.get("key"),
            "fields_filled": filled[0], "fields_total": filled[1], "ms": r.get("total_ms"),
            "fetch_ms": r.get("fetch_ms"), "laya_ms": r.get("laya_ms"), "parser_ms": r.get("parser_ms"),
            "k": r.get("k"), "parser_version": r.get("parser_version"), "overlap": r.get("overlap"),
            "status": r.get("status"), "error": r.get("error"), "fetch_source": r.get("fetch_source"),
            "credits": r.get("credits"), "source": source,
            **{k: r.get(k) for k in LANE_P_REQ if k in r and k not in ("page_type",)}}


def _visual_pages(src, visual):
    pages = []
    for p in (visual or {}).get("pages") or []:
        pages.append({"letter": p.get("letter"), "url": p.get("url"),
                      "plain": [src.shot_url(x) for x in p.get("plain") or [] if src.shot_url(x)],
                      "outlined": [src.shot_url(x) for x in p.get("outlined") or [] if src.shot_url(x)],
                      "boxes": p.get("boxes") or {}})
    return pages


def _attempt(a, src):
    rep = a.get("report") or {}
    shots = []
    for url, s in (a.get("shots") or {}).items():
        shots.append({"page_url": url, "letter": s.get("letter"),
                      "outlined": [src.shot_url(x) for x in s.get("outlined") or [] if src.shot_url(x)]})
    return {"attempt": a.get("attempt"), "agreement": rep.get("agreement"), "coverage": rep.get("coverage"),
            "accepted": rep.get("accepted"), "why": rep.get("why") or [], "judged": rep.get("judged"),
            "n": rep.get("n"), "required": rep.get("required"), "visual": rep.get("visual"),
            "by_ref": rep.get("by_ref"), "failures": (rep.get("failures") or [])[:12],
            "n_failures": rep.get("n_failures", len(rep.get("failures") or [])),
            "verdicts": a.get("verdicts") or [], "pages": a.get("pages") or [], "shots": shots,
            "notes": a.get("notes"), "cost_usd": a.get("cost_usd"), "fields": a.get("fields"),
            "spec": a.get("spec")}


def _spec_fields(spec):
    out = []
    for n, r in sorted(((spec or {}).get("fields") or {}).items()):
        srcs = []
        for x in r.get("sources") or ([r] if r.get("type") else []):
            t = x.get("type") or "dom"
            if t == "dom":
                srcs.append("dom: " + ", ".join((x.get("xpath") or []) + (x.get("css") or []))[:200])
            elif t == "jsonld":
                srcs.append(f"jsonld: {x.get('path')}")
            elif t == "meta":
                srcs.append(f"meta: {x.get('name')}")
            else:
                srcs.append(f"{t}: {x.get('path') or x.get('name') or ''}".strip())
        out.append({"name": n, "kind": r.get("kind"), "fallback": r.get("fallback"), "sources": srcs})
    return out


def _diff(a, b, la, lb):
    sa = json.dumps(a, indent=1, ensure_ascii=False, sort_keys=True).splitlines()
    sb = json.dumps(b, indent=1, ensure_ascii=False, sort_keys=True).splitlines()
    lines = list(difflib.unified_diff(sa, sb, la, lb, n=2, lineterm=""))
    adds = sum(1 for x in lines if x.startswith("+") and not x.startswith("+++"))
    dels = sum(1 for x in lines if x.startswith("-") and not x.startswith("---"))
    return {"from": la, "to": lb, "added": adds, "removed": dels, "lines": lines[:600],
            "truncated": len(lines) > 600}


def _k_history(rows, comparisons, low=0.8):
    """K rungs over the key's requests (requests.k, in id order), each change with the overlap of the last check
    before it. Requests run side by side, so one may still carry the K it started with: a one-request blip back to
    the old rung is not a change."""
    seq = [(r.get("id"), r.get("ts"), r.get("k")) for r in rows if r.get("k") is not None]
    clean = [x for i, x in enumerate(seq)
             if not (0 < i < len(seq) - 1 and seq[i - 1][2] == seq[i + 1][2] != x[2])]
    checks = sorted((c["request_id"], c.get("overlap")) for c in comparisons
                    if isinstance(c.get("request_id"), int))
    out, prev = [], None
    for rid, ts, k in clean:
        if prev is not None and k != prev:
            ov = None
            for cr, o in checks:
                if isinstance(rid, int) and cr <= rid:
                    ov = o
            up = k > prev
            if up:
                why = f"good check (overlap {ov:.2f}): K moves up a rung" if ov is not None else "K moves up a rung"
            elif ov is not None and ov < low:
                why = f"check overlap {ov:.2f} is under {low:.2f}: K drops, checks come sooner"
            else:
                why = "K drops, checks come sooner"
            out.append({"ts": ts, "request_id": rid, "frm": prev, "to": k, "overlap": ov, "why": why})
        prev = k
    return out


def _sql_build(src, host, key=None):
    keys = _sql_keys(src, host)
    if key:
        keys = [k for k in keys if k["key"] == key]
    out = []
    for k in keys:
        kk = k["key"]
        samples = src.q("SELECT request_id, url, ts FROM samples WHERE key=? ORDER BY ts, request_id", (kk,))
        jobs = []
        for j in src.q("SELECT * FROM jobs WHERE key=? ORDER BY id", (kk,)):
            vis = _loads(j.get("visual"), {}) or {}
            ck = _loads(j.get("checks"), {}) or {}
            atts = [_attempt(a, src) for a in _loads(j.get("attempt_log"), []) or []]
            metered = bool(j.get("cost_usd") or j.get("tokens_in")) or _test_writer(j.get("model"))
            jobs.append({"id": j["id"], "reason": j.get("reason"), "status": j.get("status"), "model": j.get("model"),
                         "provider": _provider_of(j.get("model")), "started_ts": j.get("started_ts"),
                         "ended_ts": j.get("ended_ts"),
                         "secs": round(j["ended_ts"] - j["started_ts"], 1) if j.get("ended_ts") and
                         j.get("started_ts") else None,
                         "n_samples": j.get("n_samples"), "version": j.get("version"),
                         "agreement": j.get("agreement"), "coverage": j.get("coverage"), "error": j.get("error"),
                         "cost_usd": j.get("cost_usd"), "metered": metered, "tokens_in": j.get("tokens_in"),
                         "tokens_out": j.get("tokens_out"), "validated_on": j.get("validated_on"),
                         "attempts": atts, "checks": ck,
                         "visual": {"pages": _visual_pages(src, vis), "summary": vis.get("summary") or ck.get("visual"),
                                    "verdicts": vis.get("verdicts") or [], "errors": vis.get("errors") or []},
                         "backend": _loads(j.get("backend"), None)})
        parsers = []
        for p in src.q("SELECT key, version, spec, reason, agreement, created_ts, cost_usd, active FROM parsers "
                       "WHERE key=? ORDER BY version", (kk,)):
            spec = _loads(p["spec"], {}) or {}
            parsers.append({"version": p["version"], "reason": p["reason"], "agreement": p["agreement"],
                            "created_ts": p["created_ts"], "cost_usd": p["cost_usd"], "active": bool(p["active"]),
                            "fields": _spec_fields(spec), "spec": spec, "validated_on": spec.get("validated_on"),
                            "checks": spec.get("checks"), "monitor": spec.get("monitor"),
                            "excluded": spec.get("excluded") or [], "rollback_version": spec.get("rollback_version"),
                            "endpoint": spec.get("endpoint")})
        specs = []  # every spec in order: each writer attempt, then each parser version
        for j in jobs:
            for a in j["attempts"]:
                if a.get("spec"):
                    specs.append({"label": f"job {j['id']} attempt {a['attempt']}", "spec": a["spec"]})
        for p in parsers:
            specs.append({"label": f"parser v{p['version']}", "spec": p["spec"]})
        diffs = []  # what the parser does: its fields (the checks and counters stored beside them are left out)
        for a, b in zip(specs, specs[1:]):
            fa, fb = (a["spec"] or {}).get("fields") or {}, (b["spec"] or {}).get("fields") or {}
            if fa != fb:
                diffs.append(_diff({"fields": fa}, {"fields": fb}, a["label"], b["label"]))
        for j in jobs:
            for a in j["attempts"]:
                a.pop("spec", None)
        reqs = src.q("SELECT id, ts, k FROM requests WHERE key=? ORDER BY id", (kk,))
        comps = src.q("SELECT request_id, ts, overlap, per_field, parser_version FROM comparisons WHERE key=? "
                      "ORDER BY ts", (kk,))
        checks = []
        for c in comps:
            pf = _loads(c["per_field"], {}) or {}
            checks.append({"request_id": c["request_id"], "ts": c["ts"], "overlap": c["overlap"],
                           "parser_version": c["parser_version"],
                           "bad": sorted(f for f, x in pf.items() if isinstance(x, dict) and x.get("ok") is False),
                           "judged": sum(1 for x in pf.values() if isinstance(x, dict) and x.get("ok") is not None)})
        out.append({"key": kk, "k": k["k"], "k_ladder": k["k_ladder"], "state": k["state"],
                    "samples": [{"request_id": s["request_id"], "url": s["url"], "ts": s["ts"]} for s in samples],
                    "n_learn": k.get("n_learn"), "jobs": jobs,
                    "parsers": [{x: p[x] for x in p if x != "spec"} for p in parsers],
                    "specs": [{"label": s["label"], "spec": s["spec"]} for s in specs], "diffs": diffs,
                    "k_history": _k_history(reqs, comps), "checks": checks})
    return out


def _sql_shots(src, host):
    out, seen = [], set()
    for k in _sql_keys(src, host):
        for j in src.q("SELECT id, visual, attempt_log FROM jobs WHERE key=? ORDER BY id", (k["key"],)):
            for p in _visual_pages(src, _loads(j.get("visual"), {})):
                for kind in ("plain", "outlined"):
                    for i, u in enumerate(p[kind]):
                        if u in seen:
                            continue
                        seen.add(u)
                        out.append({"url": u, "page_url": p["url"], "letter": p["letter"], "kind": kind,
                                    "tile": i + 1, "job": j["id"], "key": k["key"]})
    return out


def _sql_request(src, rid):
    rows = src.q("SELECT * FROM requests WHERE id=?", (rid,))
    if not rows:
        return None
    r = rows[0]
    outs = {}
    for o in src.q("SELECT source, data, confidence, meta FROM outputs WHERE request_id=?", (rid,)):
        outs[o["source"]] = {"data": _loads(o["data"]), "confidence": _loads(o["confidence"]),
                             "meta": _loads(o["meta"])}
    cmp_ = src.q("SELECT overlap, per_field, parser_version FROM comparisons WHERE request_id=?", (rid,))
    check = None
    if cmp_:
        check = {"overlap": cmp_[0]["overlap"], "per_field": _loads(cmp_[0]["per_field"], {}),
                 "parser_version": cmp_[0]["parser_version"]}
    resp = outs.get("response")
    if resp:
        response = {"data": resp["data"], "metadata": resp["meta"]}
        response_note = ("the body the recorded run sent back for this request (POST /v1/scrape, 200), stored with it"
                         if src.name == "recorded" else
                         "the body the autoparser service sent back for this request (POST /v1/scrape, 200), stored with it")
    else:
        served = outs.get("parser") or outs.get("laya") or {}
        response = {"data": served.get("data"), "metadata": {"route": r.get("route")}}
        response_note = "rebuilt from the stored outputs: this request was served before responses were stored"
    lay, par = outs.get("laya") or {}, outs.get("parser") or {}
    meta = (resp or {}).get("meta") or {}
    fields = _fields(lay.get("data"), lay.get("confidence"), par.get("data"), (par.get("meta") or {}).get("used")
                     or {}, response.get("data"), meta.get("sources") or {}, (check or {}).get("per_field") or {},
                     r.get("route"), par.get("meta") or {})
    filled = _filled(response.get("data"))
    key_row = src.q("SELECT * FROM keys WHERE key=?", (r["key"],))
    extra = {k: v for k, v in (key_row[0] if key_row else {}).items()}
    det = {"request": _req_row({**r, "overlap": (check or {}).get("overlap")}, filled, src.name),
           "response": response, "response_note": response_note, "fields": fields,
           "check": {**check, "bad": sorted(f for f, x in (check["per_field"] or {}).items()
                                           if isinstance(x, dict) and x.get("ok") is False)} if check else None,
           "key_choice": _choice(r["key"], extra, meta, r),
           "outputs": {s: outs[s] for s in ("laya", "parser") if s in outs},
           "route_why": _route_why(r.get("route"), r.get("k"), r.get("parser_version")),
           "router": None, "router_note": None, "options": None, "options_note": None, "screenshot": None,
           "source": src.name}
    if src.name == "live":
        ev = _live_events_for(r)
        if ev:
            det["router"] = ev.get("router.scores")
            det["options"] = _options_of(ev.get("model.options"))
    # without the run's events, the router's answer stored with the request (lane P's resolution, or its columns)
    res = det["key_choice"].get("resolution")
    rr = res.get("router") if isinstance(res, dict) else None
    if not det["router"] and isinstance(rr, dict):
        det["router"] = {"used": True, "pick": rr.get("type"), "page_type": rr.get("type"),
                         "confidence": rr.get("score"), "ms": rr.get("ms"), "scores": {},
                         "note": "stored with the request's key resolution"}
    elif not det["router"] and r.get("router_type") is not None:
        det["router"] = {"used": True, "pick": r.get("router_type"), "page_type": r.get("router_type"),
                         "confidence": r.get("router_score"), "ms": r.get("router_ms"), "scores": {},
                         "note": "stored with the request"}
    if src.name == "recorded":
        det["router_note"] = None if det["router"] else (
            "not recorded: this run sent each page with its page type, so no router ran (the playground's live "
            "mode runs the router first)")
        det["options_note"] = "not recorded: the recorded run kept Laya's answer and confidence, not its options"
    else:
        det["router_note"] = None if det["router"] else (
            "no router decision for this request in the event stream (it came from an earlier server session, "
            "or the page type was given)")
        det["options_note"] = None if det["options"] else (
            "Laya did not run on this request" if r.get("route") == "parser" else
            "no options for this request in the event stream (an earlier server session)")
    det["screenshot"] = _shot_for(src, r["key"], r.get("url"))
    if det["screenshot"] is None:
        det["screenshot_note"] = _shot_note(src)
    return det


def _shot_note(src):
    if src.name == "recorded":
        return ("no screenshot of this page: the recorded run kept screenshots only of the pages its parser writer "
                "checked (the Parser build tab)")
    on = state.get_config()["autoparser"]["screenshots"]["enabled"]
    return ("no screenshot of this page: screenshots are taken of the pages the parser writer checks" if on else
            "screenshots are off (Settings, Autoparser, Screenshots)")


def _shot_for(src, key, url):
    for j in src.q("SELECT id, visual FROM jobs WHERE key=? ORDER BY id DESC", (key,)):
        for p in _visual_pages(src, _loads(j.get("visual"), {})):
            if p["url"] == url and (p["plain"] or p["outlined"]):
                return {"url": (p["plain"] or p["outlined"])[0], "outlined": p["outlined"][:2], "plain": p["plain"][:2],
                        "page_url": p["url"], "letter": p["letter"], "job": j["id"]}
    return None


def _route_why(route, k, version):
    if route == "laya":
        return "Laya read the page: no parser yet for this key, or it is being built or repaired"
    if route == "parser":
        return f"the key's parser v{version} answered; Laya was not called (K = {k}: Laya checks every K-th request)"
    if route == "both":
        return (f"check request: parser v{version} answered and Laya read the page beside it, to compare (every "
                f"K-th request, K = {k})")
    return "no model ran"


def _fields(laya, laya_conf, parser, parser_used, served, served_src, per_field, route, pmeta):
    laya, laya_conf, parser, served = laya or {}, laya_conf or {}, parser or {}, served or {}
    filled = set(pmeta.get("filled_from_laya") or [])
    missing = set(pmeta.get("missing") or [])
    names = []
    for src in (served, parser, laya):
        for n in src:
            if n not in names:
                names.append(n)
    out = []
    for n in names:
        pf = per_field.get(n) if isinstance(per_field.get(n), dict) else None
        lv, pv = laya.get(n), parser.get(n)
        agree = None
        if pf is not None and pf.get("ok") is not None:
            agree = bool(pf["ok"])
        elif route == "both" and n in laya and n in parser and not (_empty(lv) and _empty(pv)):
            agree = _norm(lv) == _norm(pv)
        out.append({"name": n, "laya": lv if n in laya else None, "laya_ran": bool(laya),
                    "laya_conf": laya_conf.get(n), "parser": pv if n in parser else None,
                    "parser_ran": bool(parser) or route in ("parser", "both"),
                    "parser_source": parser_used.get(n), "served": served.get(n),
                    "served_by": ("laya (filled)" if n in filled else served_src.get(n) or
                                  (route if route in ("laya",) else None)),
                    "missing": n in missing, "agree": agree,
                    "check": pf.get("check") if pf else None, "skipped": pf.get("skipped") if pf else None})
    return out


def _options_of(ev):
    if not ev:
        return None
    return {f["name"]: f.get("options") or [] for f in ev.get("fields") or [] if f.get("name")}


def _live_events_for(r):
    """The run's events of the live request that minimal stored as r (same URL, closest in time)."""
    evs = state.BUS.recent(1000)
    best, gap = None, 1e9
    for e in evs:
        if e["type"] == "result" and (e.get("data") or {}).get("url") == r.get("url"):
            g = abs((e.get("t") or 0) - (r.get("ts") or 0))
            if g < gap:
                best, gap = e.get("request_id"), g
    if best is None or gap > 900:
        return None
    return {e["type"]: e.get("data") or {} for e in evs if e.get("request_id") == best}


# ---------------------------------------------------------------- run source (the replay, mock mode)

def _run():
    return RunFold(_run_events())


def _run_keys(f, host=None):
    out = []
    ladder = f.ladder or state.get_config()["autoparser"].get("k_ladder")
    for key, k in f.keys.items():
        if host and k["host"] != host:
            continue
        jobs = f.jobs.get(key) or []
        row = {**k, "writer_jobs": len(jobs), "writer_model": (jobs[-1]["model"] if jobs else None),
               "metered": True}
        out.append(_key_obj(row, ladder, "run"))
    return sorted(out, key=lambda x: x["key"])


def _run_req_row(r):
    res = r["ev"].get("result") or {}
    ms = res.get("ms") if isinstance(res.get("ms"), dict) else {}
    fetch = (r["ev"].get("fetch.done") or {}).get("ms") or ms.get("fetch")
    lay = ms.get("laya") or (r["ev"].get("model.pick") or {}).get("ms")
    par = ms.get("parser")
    total = ms.get("total") or (sum(x for x in (fetch, lay, par) if x) or None)
    chk = r["ev"].get("laya.check") or {}
    return {"id": r["id"], "ts": r["ts"], "url": r["url"], "route": r["route"],
            "route_label": ROUTE_LABEL.get(r["route"], r["route"]), "key": r["key"],
            "fields_filled": _filled(res.get("data"))[0], "fields_total": _filled(res.get("data"))[1], "ms": total,
            "fetch_ms": fetch, "laya_ms": lay, "parser_ms": par, "k": res.get("k"),
            "parser_version": res.get("version"), "overlap": chk.get("overlap", res.get("overlap")),
            "status": r["status"], "error": (r["ev"].get("error") or {}).get("message"),
            "fetch_source": (r["ev"].get("fetch.done") or {}).get("source"), "credits": None, "source": "run"}


def _run_requests(f, host, key=None, route=None, limit=500, offset=0, recent=False):
    rows = [f.reqs[x] for x in f.order if f.reqs[x]["host"] == host or _host(f.reqs[x]["url"]) == host]
    if key:
        rows = [r for r in rows if r["key"] == key]
    if route in ROUTES:
        rows = [r for r in rows if r["route"] == route]
    part = rows[max(0, len(rows) - offset - limit):len(rows) - offset] if recent else rows[offset:offset + limit]
    return {"total": len(rows), "requests": [_run_req_row(r) for r in part],
            "first_no": (len(rows) - offset - len(part) + 1) if recent else offset + 1}


def _run_request(f, rid, kind="run"):
    r = f.reqs.get(rid[4:] if rid.startswith("run:") else rid)
    if r is None:
        return None
    ev = r["ev"]
    res, pick, chk = ev.get("result") or {}, ev.get("model.pick") or {}, ev.get("laya.check") or {}
    laya = {x["name"]: x.get("value") for x in pick.get("fields") or []} if pick else {}
    laya_conf = {x["name"]: x.get("confidence") for x in pick.get("fields") or []} if pick else {}
    pf = chk.get("per_field") or {}
    parser, used = {}, {}
    if r["route"] in ("parser", "both"):
        for n, v in (res.get("data") or {}).items():
            s = (res.get("source") or {}).get(n)
            if s and s != "laya":
                parser[n], used[n] = v, s
        for n, x in pf.items():
            parser.setdefault(n, x.get("parser"))
    response = {k: res.get(k) for k in ("route", "version", "data", "confidence", "source", "ms", "state", "k",
                                        "overlap") if k in res}
    fields = _fields(laya, laya_conf, parser, used, res.get("data"), res.get("source") or {}, pf, r["route"], {})
    row = _run_req_row(r)
    shot = None
    for s in f.shots.get(r["key"]) or []:
        if s["page_url"] == r["url"]:
            shot = {"url": s["url"], "outlined": [s["url"]] if s.get("outlined") else [], "plain": [],
                    "page_url": s["page_url"], "letter": s["letter"], "job": None}
            break
    router = ev.get("router.scores")
    return {"request": row, "response": response,
            "response_note": ("the result event of this request, exactly as the replay recorded it (mock mode: an "
                              "illustrative run, not a stored response)" if kind == "run" else
                              "the result event of this request, exactly as this page's run carries it (not a stored "
                              "response)"),
            "fields": fields,
            "check": {"overlap": chk.get("overlap"), "per_field": pf, "parser_version": chk.get("version"),
                      "bad": chk.get("bad") or []} if chk else None,
            "key_choice": _choice(r["key"]), "outputs": {},
            "route_why": _route_why(r["route"], res.get("k"), res.get("version")),
            "router": router, "router_note": None if router else "the router did not run on this request",
            "options": _options_of(ev.get("model.options")),
            "options_note": None if ev.get("model.options") else (
                "Laya did not run on this request" if r["route"] == "parser" else "no options recorded"),
            "screenshot": shot,
            "screenshot_note": None if shot else ("no screenshot of this page: the run has screenshots only of the pages "
                                                  "the parser writer checked"),
            "source": kind}


def _run_build(f, host, key=None):
    out = []
    for k in _run_keys(f, host):
        kk = k["key"]
        if key and kk != key:
            continue
        jobs = []
        for j in f.jobs.get(kk) or []:
            samples_check = next((c for c in j["checks"] if c.get("check") == "samples"), None)
            jobs.append({**{x: j[x] for x in j if x not in ("checks", "shots")},
                         "secs": j.get("secs") or (round(j["ended_ts"] - j["started_ts"], 1) if j.get("ended_ts")
                                                   else None),
                         "metered": True, "checks": samples_check or {},
                         "check_results": j["checks"],
                         "visual": {"pages": _run_pages(j["shots"]), "summary": None, "verdicts": [], "errors": []},
                         "backend": next((c for c in j["checks"] if c.get("check") == "backend"), None)})
        parsers = [{"version": p["version"], "reason": None, "agreement": None, "created_ts": p["created_ts"],
                    "cost_usd": None, "active": i == len(f.parsers.get(kk, [])) - 1,
                    "fields": [{"name": n, "kind": None, "fallback": "laya", "sources": s}
                               for n, s in sorted((p["sources"] or {}).items())]}
                   for i, p in enumerate(f.parsers.get(kk) or [])]
        specs = [{"label": f"parser v{p['version']}", "spec": {"fields": p["sources"]}} for p in f.parsers.get(kk) or []]
        diffs = [_diff(a["spec"], b["spec"], a["label"], b["label"]) for a, b in zip(specs, specs[1:])
                 if a["spec"] != b["spec"]]
        out.append({"key": kk, "k": k["k"], "k_ladder": k["k_ladder"], "state": k["state"],
                    "samples": f.samples.get(kk) or [], "n_learn": k.get("n_learn"), "jobs": jobs,
                    "parsers": parsers, "specs": specs, "diffs": diffs,
                    "k_history": [{**x, "frm": x["frm"], "to": x["to"]} for x in f.kchanges.get(kk) or []],
                    "checks": [{**c, "judged": None} for c in f.checks.get(kk) or []],
                    "spec_note": "the replay records each parser's sources, not its full spec"})
    return out


def _run_pages(shots):
    pages = {}
    for s in shots:
        p = pages.setdefault(s["letter"] or s["page_url"], {"letter": s["letter"], "url": s["page_url"], "plain": [],
                                                            "outlined": [], "boxes": {}})
        (p["outlined"] if s.get("outlined") else p["plain"]).append(s["url"])
    return list(pages.values())


# ---------------------------------------------------------------- dispatch

def _which(host, source=None):
    """(source name, extra) for a host: the asked source if it has the host, else run > live/recorded."""
    have = []
    if _mock():
        f = _run()
        if any(k["host"] == host for k in f.keys.values()):
            have.append("run")
        if RECORDED.q("SELECT 1 FROM keys WHERE host=? LIMIT 1", (host,)):
            have.append("recorded")
    else:
        if LIVE.q("SELECT 1 FROM keys WHERE host=? LIMIT 1", (host,)):
            have.append("live")
    if source:
        if source not in have:
            raise HTTPException(404, f"no {source} data for {host}")
        return source, have
    if not have:
        raise HTTPException(404, f"no site {host} in this server's data")
    return have[0], have


def _src(name):
    return {"recorded": RECORDED, "live": LIVE}[name]


@router.get("/pg/sites")
def sites():
    out, mock = [], _mock()
    if mock:
        f = _run()
        by = {}
        for k in _run_keys(f):
            by.setdefault(k["host"], []).append(k)
        out += [_site_summary(h, ks, "run", SOURCE_LABEL["run"]) for h, ks in sorted(by.items())]
    for src in _sql_sources():
        by = {}
        for k in _sql_keys(src):
            by.setdefault(k["host"], []).append(k)
        out += [_site_summary(h, ks, src.name, _label(src.name, h)) for h, ks in sorted(
            by.items(), key=lambda x: -sum(k["n_requests"] for k in x[1]))]
    meta = RECORDED.meta() if mock else {}
    return _json({"mode": "mock" if mock else "live", "sites": out,
                  "sources": {s: SOURCE_LABEL[s] for s in ({"run", "recorded"} if mock else {"live"})},
                  "recorded": {k: meta.get(k) for k in ("source", "built", "note")} if meta else None,
                  "live_store": None if mock else os.path.isfile(live_db_path())})


@router.get("/pg/sites/{host}")
def site(host: str, source: str | None = None):
    host = host.lower().removeprefix("www.")
    name, have = _which(host, source)
    keys = _run_keys(_run(), host) if name == "run" else _sql_keys(_src(name), host)
    shots = _shots(name, host)
    label = _label(name, host)
    # a recorded run's own honesty lines (lane P's run: keyed by host on purpose; replayed model answers)
    notes = _loads(RECORDED.meta().get(f"run_notes:{host}"), None) if name == "recorded" else None
    return _json({"host": host, "source": name, "source_label": label, "sources": have, "run_notes": notes,
                  "summary": _site_summary(host, keys, name, label), "keys": keys,
                  "n_shots": len(shots), "mode": "mock" if _mock() else "live",
                  "screenshots_on": state.get_config()["autoparser"]["screenshots"]["enabled"]})


@router.get("/pg/sites/{host}/requests")
def site_requests(host: str, key: str | None = None, route: str | None = None, limit: int = 500, offset: int = 0,
                  source: str | None = None, recent: bool = False):
    """Requests in order. recent=1: the newest `limit` (still oldest first); first_no is the first row's number."""
    host = host.lower().removeprefix("www.")
    if route not in (None, "", "all") and route not in ROUTES:
        raise HTTPException(400, f"route must be one of {list(ROUTES)}")
    limit, offset = max(1, min(int(limit), 2000)), max(0, int(offset))
    name, _ = _which(host, source)
    if name == "run":
        d = _run_requests(_run(), host, key, route, limit, offset, recent)
    else:
        d = _sql_requests(_src(name), host, key, route, limit, offset, recent)
    return _json({"host": host, "source": name, "key": key, "route": route or None, "limit": limit, "offset": offset,
                  **d})


@router.get("/pg/sites/{host}/build")
def site_build(host: str, key: str | None = None, source: str | None = None):
    host = host.lower().removeprefix("www.")
    name, _ = _which(host, source)
    b = _run_build(_run(), host, key) if name == "run" else _sql_build(_src(name), host, key)
    return _json({"host": host, "source": name, "keys": b})


def _fold_shots(f, host):
    out = []
    for key, ss in f.shots.items():
        if _key_parts(key)[0] != host:
            continue
        for s in ss:
            out.append({"url": s["url"], "page_url": s["page_url"], "letter": s["letter"], "kind": s["kind"],
                        "tile": 1, "job": None, "key": key, "attempt": s.get("attempt")})
    return out


def _shots(name, host):
    if name == "run":
        return _fold_shots(_run(), host)
    return _sql_shots(_src(name), host)


SOURCE_LABEL["page"] = "This page's demo (an example run on made-up shops, played in the browser)"


@router.post("/pg/sites/fold")
def site_fold(body: dict = Body(...)):
    """The in-page demo's sites: the page sends the events it has played (ui/shared/demo-run.json, played in the
    browser, so the server never saw them) and gets back what the GET endpoints give for a server run, in one bundle:
    without `host` the site list, with it {site, requests, build, shots, details: {request id: detail}}."""
    evs = body.get("events")
    if not isinstance(evs, list) or len(evs) > 20000:
        raise HTTPException(400, "events must be a list of at most 20,000 events")
    f = RunFold([e for e in evs if isinstance(e, dict) and isinstance(e.get("type"), str)])
    host = (body.get("host") or "").lower().removeprefix("www.")
    if not host:
        by = {}
        for k in _run_keys(f):
            by.setdefault(k["host"], []).append(k)
        return _json({"sites": [_site_summary(h, ks, "page", SOURCE_LABEL["page"]) for h, ks in sorted(by.items())]})
    keys = _run_keys(f, host)
    if not keys:
        raise HTTPException(404, f"no site {host} in the events sent")
    reqs = _run_requests(f, host, limit=20000)
    shots = _fold_shots(f, host)
    on = state.get_config()["autoparser"]["screenshots"]["enabled"]
    return _json({"host": host, "source": "page",
                  "site": {"host": host, "source": "page", "source_label": SOURCE_LABEL["page"], "sources": ["page"],
                           "summary": _site_summary(host, keys, "page", SOURCE_LABEL["page"]), "keys": keys,
                           "n_shots": len(shots), "mode": "mock" if _mock() else "live", "screenshots_on": on},
                  "requests": {"host": host, "source": "page", **reqs},
                  "build": {"host": host, "source": "page", "keys": _run_build(f, host)},
                  "shots": {"host": host, "source": "page", "shots": shots,
                            "note": None if shots else "no screenshots yet: the writer takes them while it checks"},
                  "details": {r["id"]: _run_request(f, r["id"], "page") for r in reqs["requests"]}})


@router.get("/pg/sites/{host}/shots")
def site_shots(host: str, source: str | None = None):
    host = host.lower().removeprefix("www.")
    name, _ = _which(host, source)
    shots = _shots(name, host)
    note = None
    if not shots:
        note = ("no screenshots yet: the parser writer takes them while it checks a parser" if
                state.get_config()["autoparser"]["screenshots"]["enabled"] else
                "screenshots are off (Settings, Autoparser, Screenshots)")
    return _json({"host": host, "source": name, "shots": shots, "note": note})


@router.get("/pg/requests/{rid}")
def request_detail(rid: str, source: str | None = None):
    if rid.startswith("run:"):
        if not _mock():
            raise HTTPException(404, "no such request")
        d = _run_request(_run(), rid)
    else:
        try:
            n = int(rid)
        except ValueError:
            raise HTTPException(404, "no such request")
        d = _sql_request(_sql_sources()[0], n)
    if d is None:
        raise HTTPException(404, "no such request")
    return _json(d)


@router.get("/pg/inspect/shots/{src}/{path:path}")
def inspect_shot(src: str, path: str):
    base = {"recorded": RECORDED_SHOTS, "live": live_shots_dir()}.get(src)
    if not base or ".." in path.replace("\\", "/").split("/") or not path.lower().endswith(SHOT_EXT):
        raise HTTPException(404, "no such screenshot")
    base = os.path.realpath(base)
    p = os.path.realpath(os.path.join(base, path))
    if not p.startswith(base + os.sep) or not os.path.isfile(p):
        raise HTTPException(404, "no such screenshot")
    ext = os.path.splitext(p)[1].lower()
    media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
             ".svg": "image/svg+xml"}[ext]
    return FileResponse(p, media_type=media, headers={"Cache-Control": "max-age=3600"})


def warm():
    """Load the recorded fixture once (mock mode), so the first click is quick."""
    if _mock():
        t = time.time()
        RECORDED.q("SELECT COUNT(*) FROM keys")
        return round(time.time() - t, 3)
    return None
