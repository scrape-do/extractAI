"""The autoparser: fetch -> key -> route (Laya | parser | both) -> respond, plus stacks, writer jobs and checks.

State lives in memory (KEYS) and is written through to SQLite on every change; sample HTML is held in memory as gzip
(the last STACK_MAX samples per key: every one of them validates a new parser) and written to data/html/ only when
STORE_HTML is on. A parser answers per field from its first source with a value; a field every source left empty takes
Laya's value on check requests and is listed in metadata.missing otherwise. A new version keeps the previous one as a
rollback for its first ROLLBACK_CHECKS checks.
"""
import collections
import concurrent.futures
import gzip
import json
import os
import queue
import re
import statistics
import threading
import time

from . import backend, checks, custom, events, failures, fetcher, laya, writer, overlap, parser_runtime, routing, settings, store
from .routing import ACTIVE, BUILDING, DEGRADED, LAYA_ONLY, LEARNING, REPAIRING, KeyState
from .secrets_env import redact
from .urlkey import key_of, split_key

HTML_DIR = os.path.join(settings.DATA, "html")
LOCK = threading.RLock()
KEYS = {}
GEN = [0]  # bumped by reset(): results of jobs started before a reset are dropped
JOBS = concurrent.futures.ThreadPoolExecutor(max_workers=int(os.environ.get("AP_WRITER_PARALLEL", "6")), thread_name_prefix="writer")
HARVEST = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="harvest")  # failure-site page harvests
LAT = {"laya": collections.deque(maxlen=500), "parser": collections.deque(maxlen=500), "both": collections.deque(maxlen=500)}
RUNNING_JOBS = {}


class Key:
    """Everything the service knows about one key (counters are persisted, samples are memory)."""

    def __init__(self, key):
        self.key = key
        self.host, self.page_type, self.pattern = split_key(key)
        s = settings.get()
        self.ks = KeyState(k=s["K_START"])
        self.n_laya = self.n_parser = self.n_checks = 0
        self.last_overlap = None
        self.overlaps = collections.deque(maxlen=40)
        self.samples = collections.deque(maxlen=max(s.get("STACK_MAX", 40), 2 * s["N_LEARN"]))
        self.spec = None
        self.rollback = None       # {"version", "spec"}: the version before the active one, while it can take over
        self.failure = None        # failure-site record (core/failures.py) when the verified parser showed Laya wrong here
        self.checks_since_activation = 0
        self.agreement = None
        self.field_stats = {}      # field -> [agreed, judged]: validation + checks
        self.recent_fails = collections.deque(maxlen=6)
        self.note = ""
        self.created = time.time()
        self.job = None            # {"reason", "started"} while a writer job runs
        self.last_k_change = None

    def row(self):
        d = self.ks.to_dict()
        return {"key": self.key, "host": self.host, "page_type": self.page_type, "pattern": self.pattern,
                "n_laya": self.n_laya, "n_parser": self.n_parser, "n_checks": self.n_checks,
                "last_overlap": self.last_overlap, "note": self.note, "created_ts": self.created, **d}

    def view(self, s):
        sp = self.spec or {}
        ck = sp.get("checks") or {}
        vis = ck.get("visual") or {}
        return {**self.row(), "stack": len(self.samples), "n_learn": s["N_LEARN"], "overlaps": list(self.overlaps),
                "agreement": self.agreement, "job": self.job,
                "fields": {n: round(a / t, 3) for n, (a, t) in self.field_stats.items() if t},
                "validated_on": sp.get("validated_on"), "visual": {"ok": vis.get("ok"), "judged": vis.get("judged"),
                                                                  "pages": vis.get("pages")} if vis else None,
                "endpoint": {"platform": (sp.get("endpoint") or {}).get("platform"),
                             "validated": (sp.get("endpoint") or {}).get("validated")} if sp.get("endpoint") else None,
                "rollback_version": (self.rollback or {}).get("version"),
                "laya_grade": {x: sp["laya_grade"].get(x) for x in ("acc", "judged", "proven_wrong")} if sp.get("laya_grade") else None,
                "laya_failure": {"acc": (self.failure.get("grade") or {}).get("acc"), "pages": self.failure.get("pages", 0),
                                 "by_source": self.failure.get("by_source", {}), "harvest": self.failure.get("harvest")}
                if self.failure else None,
                "starred": self.host in custom.starred_hosts()}


def _flush_events(k):
    for ev in k.ks.events:
        kind, a, b, why = ev
        if kind == "state":
            events.emit("state.changed", key=k.key, frm=a, to=b, why=why)
        elif kind == "k":
            k.last_k_change = (a, b)
            events.emit("k.changed", key=k.key, frm=a, to=b, why=why)
    k.ks.events.clear()


def _save(k):
    store.upsert_key(k.row())


def get_key(key):
    with LOCK:
        k = KEYS.get(key)
        if k is None:
            k = KEYS[key] = Key(key)
            _save(k)
            events.emit("key.new", key=key, host=k.host, page_type=k.page_type, pattern=k.pattern)
        return k


# ---------------------------------------------------------------- samples

def _put_sample(k, rid, url, html, lres):
    path = None
    if settings.get("STORE_HTML"):
        os.makedirs(HTML_DIR, exist_ok=True)
        path = os.path.join(HTML_DIR, f"{rid}.html.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(html)
    store.add_sample(k.key, rid, url, path)
    k.samples.append({"rid": rid, "url": url, "gz": gzip.compress(html.encode("utf-8"), 5), "laya": lres["data"],
                      "conf": lres["confidence"], "locators": lres.get("locators", {})})
    k.ks.samples_seen += 1


def _job_samples(k, n=None):
    """The key's samples with their HTML (the last n, or every one held), one per URL (the latest)."""
    held = list(k.samples)
    if n:
        held = held[-n:]
    by_url = {}
    for smp in held:
        by_url[smp["url"]] = smp
    return [{**{x: smp[x] for x in ("rid", "url", "laya", "conf", "locators")},
             "html": gzip.decompress(smp["gz"]).decode("utf-8")} for smp in by_url.values()]


def _samples_now(key):
    """Every sample the key holds right now (requests that arrived while a job ran included)."""
    with LOCK:
        k = KEYS.get(key)
        if k is None:
            return []
        held = list(k.samples)
    by_url = {}
    for smp in held:
        by_url[smp["url"]] = smp
    return [{**{x: smp[x] for x in ("rid", "url", "laya", "conf", "locators")},
             "html": gzip.decompress(smp["gz"]).decode("utf-8")} for smp in by_url.values()]


# ---------------------------------------------------------------- writer jobs

def _start_job(k, reason):
    s = settings.get()
    k.job = {"reason": reason, "started": time.time()}
    gen = GEN[0]
    samples = _job_samples(k)  # every sample held, not only the last N_LEARN
    old_spec = k.spec if reason == "repair" else None
    failing = list(k.recent_fails) if reason == "repair" else None
    events.emit("writer.started", key=k.key, reason=reason, samples=len(samples), version=k.ks.parser_version)
    fut = JOBS.submit(_run_job, k.key, reason, samples, old_spec, failing, gen)
    RUNNING_JOBS[k.key] = fut


def _run_job(key, reason, samples, old_spec, failing, gen):
    s = settings.get()
    k = KEYS.get(key)
    jid = store.start_job(key, reason, len(samples))
    t0 = time.time()
    res, err = None, None
    spent = store.writer_spend()[0]
    if spent >= s["WRITER_BUDGET_USD"] and s.get("PARSER_BRAIN") != "agent":  # agent builds spend no API money
        err = f"Writer budget reached (${spent:.2f} of ${s['WRITER_BUDGET_USD']:.2f} since the last reset)"
    else:
        try:
            res = writer.run_job(key, k.page_type if k else split_key(key)[1], samples, s, old_spec, failing,
                               on_event=lambda t, **f: events.emit(t, key=key, **f),
                               samples_fn=lambda: _samples_now(key), tag=f"job{jid}")
        except Exception as e:  # API error, bad JSON, ...
            err = redact(f"{type(e).__name__}: {e}")
    secs = round(time.time() - t0, 1)
    if gen != GEN[0] or KEYS.get(key) is not k:
        store.end_job(jid, status="dropped (reset)", error="reset during job", **_usage(res))
        return
    kept = None
    fail_held = None
    if not (res and res["ok"]) and reason == "repair" and old_spec and not old_spec.get("broken"):
        kept = _old_still_good(key, k.page_type, old_spec, s)
    with LOCK:
        ok = bool(res and res["ok"])
        version = 0
        rep = (res or {}).get("report") or {}
        if ok:
            version = store.max_version(key) + 1
            prev = {"version": k.ks.parser_version, "spec": k.spec} if k.spec and not k.spec.get("broken") else None
            held = _samples_now_locked(k)
            spec = {"key": key, "version": version, "page_type": k.page_type, "format": 2, **res["spec"],
                    "created_by": "writer", "model": res["model"], "reason": reason,
                    "agreement": round(res["agreement"], 4), "coverage": round(res.get("coverage", 1.0), 4),
                    "validated_on": rep.get("n"), "validated_requests": [x["rid"] for x in held][-60:],
                    "field_rates": res.get("field_rates", {}), "checks": rep, "job_id": jid,
                    "visual": {k_: (res.get("visual") or {}).get(k_) for k_ in ("pages", "verdicts", "errors")},
                    "rollback_version": prev["version"] if prev else None}
            if s.get("FAILURE_CAPTURE"):
                # Laya graded against the parser that just passed every check: the site's verified answers
                # run_job's report is a summary; the per-page outputs come separately (res["outputs"])
                grade_rep = {**rep, "outputs": res.get("outputs") or rep.get("outputs") or []}
                spec["laya_grade"] = failures.grade(spec, grade_rep, held, k.page_type)
                keep_type = k.page_type in [x.strip() for x in s["FAILURE_PAGE_TYPES"].split(",")]
                fail_held = held if keep_type and failures.is_failure(spec["laya_grade"], s) else None
            store.add_parser(key, version, spec, reason, res["agreement"], res["tokens_in"] + res["cache_read"] + res["cache_write"],
                             res["tokens_out"], res["cost_usd"])
            k.spec = spec
            k.agreement = res["agreement"]
            k.rollback = prev
            k.checks_since_activation = 0
            k.field_stats = {n: list(v) for n, v in res.get("field_rates", {}).items()}
            vis = rep.get("visual") or {}
            k.note = (f"v{version} by the writer: {len(res['spec']['fields'])} fields, validated on {rep.get('n')} requests"
                      + (f", screenshots {vis.get('ok')}/{vis.get('judged')} ok" if vis.get("judged") else ""))
        elif kept:
            version = k.ks.parser_version
            k.note = f"repair not accepted; v{version} kept: it still passes on {kept['n']} samples"
        else:
            why = err or "; ".join(rep.get("why") or [])[:200] or "checks failed"
            k.note = f"{reason} failed: {why}"
        routing.on_job_done(k.ks, ok or bool(kept), reason, version, s)
        if not ok and not kept and k.ks.jobs >= s["MAX_JOBS_PER_KEY"]:
            k.ks.state = LAYA_ONLY
            k.note += " - job budget used, Laya keeps serving"
        k.job = None
        RUNNING_JOBS.pop(key, None)
        _flush_events(k)
        _save(k)
    store.end_job(jid, status="ok" if ok else ("kept old" if kept else "failed"), agreement=res["agreement"] if res else None,
                  attempts=res["attempts"] if res else 0, version=version or None, model=res["model"] if res else None,
                  error=err or (None if ok else "; ".join(rep.get("why") or [])[:500] or "below threshold"),
                  coverage=res.get("coverage") if res else None,
                  attempt_log=store.dumps(res.get("attempt_log")) if res else None,
                  checks=store.dumps(rep) if res else None, visual=store.dumps(res.get("visual")) if res else None,
                  backend=store.dumps(res.get("backend")) if res else None, validated_on=rep.get("n") if res else None,
                  **_usage(res))
    if ok:
        events.emit("parser.activated", key=key, version=version, reason=reason, agreement=round(res["agreement"], 3),
                    k=k.ks.k, secs=secs, cost_usd=round(res["cost_usd"], 4), fields=list(res["spec"]["fields"]),
                    validated_on=rep.get("n"), visual=rep.get("visual"))
        if fail_held is not None:
            _record_failure(k, k.spec, {**rep, "outputs": res.get("outputs") or rep.get("outputs") or []}, fail_held)
    elif kept:
        events.emit("parser.kept", key=key, version=version, n=kept["n"], agreement=round(kept["agreement"], 3))
    else:
        events.emit("writer.failed", key=key, reason=reason, error=err or "; ".join(rep.get("why") or [])[:200], secs=secs,
                    agreement=round(res["agreement"], 3) if res else None, cost_usd=round(res["cost_usd"], 4) if res else 0)


def _record_failure(k, spec, rep, held):
    """A failure site (Laya wrong against the verified parser): keep the build's pages with both answers, then harvest
    more pages in the background. Disk work only; call outside LOCK."""
    s = settings.get()
    g = spec.get("laya_grade") or {}
    meta = failures.mark(k.key, k.page_type, spec.get("version"), g, rep)
    outs = {o["url"]: o["data"] for o in rep.get("outputs") or []}
    for smp in held:
        if smp["url"] in outs:
            failures.save_page(k.key, smp["url"], gzip.decompress(smp["gz"]).decode("utf-8"), outs[smp["url"]],
                               spec.get("version"), "build", laya=smp.get("laya"), laya_conf=smp.get("conf"), rid=smp.get("rid"), s=s)
    k.failure = failures.load(k.key) or meta
    acc = g.get("acc")
    k.note += f" · Laya {acc:.0%} here: failure site, {k.failure.get('pages', 0)} pages kept" if acc is not None else ""
    _save(k)
    events.emit("laya.failure", key=k.key, acc=acc, fields=g.get("fields"), proven_wrong=g.get("proven_wrong"),
                pages=k.failure.get("pages", 0))
    if s["FAILURE_HARVEST_PAGES"] > 0:
        HARVEST.submit(_harvest, k.key, spec, [x["url"] for x in held])


def _fetch_text(url):
    try:
        return fetcher.fetch(url)["html"]
    except Exception:
        return None


def _harvest(key, spec, urls):
    k = KEYS.get(key)
    try:
        n = failures.harvest(key, spec, urls, _fetch_text, lambda sp, html, u: parser_runtime.run(sp, html, u)["data"],
                             on_event=lambda t, **f: events.emit(t, key=key, **f))
    except Exception as e:  # a harvest never breaks serving
        events.emit("failure.harvest_error", key=key, error=redact(str(e))[:200])
        return
    if k is not None and KEYS.get(key) is k:
        k.failure = failures.load(key) or k.failure
        k.note = re.sub(r"\d+ pages kept", f"{(k.failure or {}).get('pages', 0)} pages kept", k.note)


def _samples_now_locked(k):
    by_url = {}
    for smp in list(k.samples):
        by_url[smp["url"]] = smp
    return list(by_url.values())


def _old_still_good(key, page_type, old_spec, s):
    """A repair that was not accepted: does the current version still pass the checks (no screenshots) on the
    latest samples? Then it stays (the bad checks were Laya's noise) instead of Laya serving."""
    try:
        rep = checks.validate(old_spec, _samples_now(key), page_type, {**s, "VISUAL_CHECK": False})
    except Exception:
        return None
    return {"n": rep["n"], "agreement": rep["agreement"]} if rep["accepted"] else None


def _usage(res):
    if not res:
        return {}
    return {x: res[x] for x in ("tokens_in", "tokens_out", "cache_read", "cache_write", "cost_usd")}


# ---------------------------------------------------------------- the request path

def _parser_conf(k, data):
    out = {}
    for n, v in data.items():
        if v is None:
            out[n] = None
            continue
        a, t = k.field_stats.get(n, (0, 0))
        out[n] = round(a / t, 3) if t else None
    return out


def _monitored(spec, s, page_type):
    """Fields a check compares with Laya: the parser's own (or all), minus those the build proved Laya wrong on."""
    names = (overlap.covered_fields(spec) if s["OVERLAP_SCOPE"] == "parser"
             else {x["name"] for x in laya.fields_for(page_type)})
    return sorted(names - set(((spec or {}).get("monitor") or {}).get("skip_laya") or []))


def _endpoint_first(k, url, s):
    """ENDPOINT_FIRST: a parser request answered from the site's validated endpoint recipe, without the page.
    -> parser result dict, or None (no recipe, fetch failed, or a required field the spec covers came back empty)."""
    ep = (k.spec or {}).get("endpoint") or {}
    if not (s.get("ENDPOINT_FIRST") and ep.get("validated")):
        return None
    vals = backend.fetch_values(ep, url, live=s.get("MODE") != "replay")
    if not vals:
        return None
    try:
        res = parser_runtime.run(k.spec, None, url, endpoint=vals)
    except parser_runtime.SpecError:
        return None
    need = [f for f in checks.required_fields(k.page_type) if f in k.spec["fields"] and f != "original_price"]
    if any(parser_runtime.empty(res["data"].get(f)) for f in need):
        return None
    return res


def scrape(url, page_type, mode=None):
    """The API's POST /v1/scrape. -> (http_status, body)"""
    t0 = time.time()
    s = settings.get()
    if page_type not in laya.PAGE_TYPES:
        return 400, {"error": f"page_type must be one of {list(laya.PAGE_TYPES)}"}
    key = key_of(url, page_type, s.get("KEY_MODE", "pattern"))
    k = get_key(key)
    rid = store.add_request(ts=t0, key=key, url=url, status="pending")
    events.emit("request", rid=rid, key=key, url=url)
    epres = None
    if s.get("ENDPOINT_FIRST") and k.spec and routing.peek(k.ks) == "parser":
        epres = _endpoint_first(k, url, s)
    if epres is not None:
        f = {"html": None, "source": "endpoint", "ms": int((time.time() - t0) * 1000), "cost": 1, "level": "endpoint"}
    else:
        try:
            f = fetcher.fetch(url, mode=mode)
        except fetcher.FetchError as e:
            ms = int((time.time() - t0) * 1000)
            store.update_request(rid, status="fetch_failed", error=str(e), total_ms=ms)
            k.note = f"last fetch failed: {e}"
            events.emit("fetch.failed", rid=rid, key=key, error=str(e))
            return (e.status if e.status in (404, 502) else 502), {"error": str(e), "metadata": {"key": key, "page_type": page_type}}
    events.emit("fetch.done", rid=rid, key=key, source=f["source"], ms=f["ms"], cost=f["cost"], level=f["level"])

    with LOCK:
        route = routing.route(k.ks)
        spec = k.spec
        version, kk = k.ks.parser_version, k.ks.k
        if route in ("parser", "both") and not spec:
            route = "laya"  # defensive: no spec in memory
        if epres is not None and route != "parser":
            epres = None  # the route moved under us (a check is due): the page is fetched after all
        if route != "parser":
            k.n_laya += 1
        if route != "laya":
            k.n_parser += 1
        if route == "both":
            k.n_checks += 1
        _save(k)
    if epres is None and f["html"] is None:
        try:
            f = fetcher.fetch(url, mode=mode)
        except fetcher.FetchError as e:
            store.update_request(rid, status="fetch_failed", error=str(e), total_ms=int((time.time() - t0) * 1000))
            return 502, {"error": str(e), "metadata": {"key": key, "page_type": page_type}}
    events.emit("route", rid=rid, key=key, route=route, k=kk, version=version, state=k.ks.state)

    laya_ms = parser_ms = None
    data, conf, ov = None, None, None
    pres, meta_p = None, None
    if route in ("parser", "both"):
        try:
            pres = epres or parser_runtime.run(spec, f["html"], url, all_sources=(route == "both"))
            parser_ms = pres["ms"]
            data = dict(pres["data"])
            conf = _parser_conf(k, data)
            meta_p = {"used": dict(pres["used"]), "source": dict(pres["source"]), "missing": [],
                      "fallback": sorted(pres.get("fallback") or {}), "filled_from_laya": []}
            events.emit("parser.done", rid=rid, key=key, ms=parser_ms, version=version)
        except Exception as e:
            events.emit("parser.error", rid=rid, key=key, error=redact(str(e)))
            pres = None
            route = "both"  # fall back to Laya for this request
    lres = None
    if route in ("laya", "both"):
        try:
            lres = laya.parse(f["html"], url, page_type)
        except Exception as e:
            ms = int((time.time() - t0) * 1000)
            store.update_request(rid, status="laya_failed", error=redact(str(e)), total_ms=ms)
            events.emit("laya.error", rid=rid, key=key, error=redact(str(e)))
            if pres is None:
                return 500, {"error": f"Laya failed: {redact(e)}"}
        if lres:
            laya_ms = lres["ms"]
            store.add_output(rid, "laya", lres["data"], lres["confidence"])
            events.emit("laya.done", rid=rid, key=key, ms=laya_ms)
            if pres is None:
                data, conf = lres["data"], lres["confidence"]
    if pres is not None:
        # every source empty: Laya's value when Laya ran on this request (and is confident, and was not proven wrong on
        # this field by the build's screenshots / backend), else the field is reported missing
        untrusted = set(((spec or {}).get("monitor") or {}).get("skip_laya") or [])
        for n in sorted(pres.get("fallback") or {}):
            lv = (lres or {}).get("data", {}).get(n)
            lc = ((lres or {}).get("confidence") or {}).get(n) or 0
            if lres is not None and not parser_runtime.empty(lv) and n not in untrusted and lc >= s["LAYA_CONFIDENT"]:
                data[n] = lv
                conf[n] = (lres.get("confidence") or {}).get(n)
                meta_p["used"][n], meta_p["source"][n] = "laya", "laya"
                meta_p["filled_from_laya"].append(n)
        meta_p["missing"] = [n for n in checks.required_fields(page_type)
                             if parser_runtime.empty(data.get(n)) and n != "original_price"]
        store.add_output(rid, "parser", pres["data"], conf, meta=meta_p)

    job = None
    with LOCK:
        if lres is not None:
            _put_sample(k, rid, url, f["html"], lres)
            events.emit("sample", rid=rid, key=key, stack=len(k.samples), n_learn=s["N_LEARN"], state=k.ks.state)
        if lres is not None and pres is not None:
            names = _monitored(spec, s, page_type)
            ov, per = overlap.overlap(pres["data"], lres["data"], lres["confidence"], fields=names,
                                      min_conf=s["OVERLAP_MIN_CONF"], laya_empty=s["OVERLAP_LAYA_EMPTY"])
            ov = _cross_check(spec, pres, per, ov)
            store.add_comparison(rid, key, ov, per, version)
            k.last_overlap = round(ov, 4)
            k.overlaps.append(round(ov, 3))
            for n, r in per.items():
                if r["ok"] is not None:
                    st = k.field_stats.setdefault(n, [0, 0])
                    st[0] += int(r["ok"])
                    st[1] += 1
            bad = {n: r for n, r in per.items() if r["ok"] is False}
            if bad:
                k.recent_fails.append({"url": url, "fields": bad})
            events.emit("check", rid=rid, key=key, overlap=round(ov, 3), k=k.ks.k, version=version,
                        bad=sorted(bad), state=k.ks.state)
            k.checks_since_activation += 1
            rolled = False
            if (ov < s["OVERLAP_LOW"] and k.rollback and k.ks.parser_version == version
                    and k.checks_since_activation <= s.get("ROLLBACK_CHECKS", 5)):
                rolled = _try_rollback(k, f["html"], url, lres, s, ov)
            if not rolled and k.ks.state in routing.PARSER_STATES and k.ks.parser_version == version:
                if routing.on_check(k.ks, ov, s) == "repair":
                    job = "repair"
                    events.emit("repair.triggered", key=key, overlap=round(ov, 3), version=version)
                    if len(k.samples) < s["N_LEARN"]:
                        routing.defer_repair(k.ks)  # stack emptied by a restart: Laya refills it first
                        job = None
                        k.note = f"repair waits for {s['N_LEARN']} samples ({len(k.samples)} held)"
        budget_ok = s.get("PARSER_BRAIN") == "agent" or store.writer_spend()[0] < s["WRITER_BUDGET_USD"]
        if job == "repair" and not budget_ok:
            k.ks.events.append(("state", k.ks.state, LAYA_ONLY, "Writer budget reached"))
            k.ks.state, job = LAYA_ONLY, None
            k.ks.jobs -= 1
            k.note = "Writer budget reached: Laya keeps serving"
        if lres is not None and job is None and budget_ok and not k.job:
            job = routing.wants_job(k.ks, len(k.samples), s)
        elif lres is not None and not budget_ok and k.ks.state == LEARNING and len(k.samples) >= s["N_LEARN"]:
            k.note = "stack full, writer budget reached: Laya keeps serving"
        if job:
            _start_job(k, job)
        _flush_events(k)
        _save(k)

    if k.failure is not None and pres is not None and f.get("html") and not epres:
        # a failure site keeps every page it serves (until FAILURE_MAX_PAGES), the verified parser's answer as label
        if failures.save_page(key, url, f["html"], pres["data"], version, "check" if lres is not None else "traffic",
                              laya=(lres or {}).get("data"), laya_conf=(lres or {}).get("confidence"), rid=rid, s=s):
            k.failure["pages"] = k.failure.get("pages", 0) + 1

    total = int((time.time() - t0) * 1000)
    LAT[route].append(total)
    store.update_request(rid, route=route, fetch_ms=f["ms"], laya_ms=laya_ms, parser_ms=parser_ms, total_ms=total,
                         status="ok", fetch_source=f["source"], credits=f["cost"], parser_version=version or None, k=kk)
    meta = {"route": route, "page_type": page_type, "key": key, "parser_version": version or None, "K": k.ks.k,
            "state": k.ks.state, "fieldConfidence": conf, "fetch": {"source": f["source"], "ms": f["ms"], "credits": f["cost"]},
            "ms": {"total": total, "laya": laya_ms, "parser": parser_ms}, "request_id": rid}
    if meta_p is not None:
        meta["sources"] = meta_p["used"]
        meta["missing"] = meta_p["missing"]
        if meta_p["filled_from_laya"]:
            meta["filledFromLaya"] = meta_p["filled_from_laya"]
    if ov is not None:
        meta["overlap"] = round(ov, 4)
    if meta_p is None and lres is not None:
        meta["sources"] = {n: str(v) for n, v in (lres.get("source") or {}).items() if v is not None and data.get(n) is not None}
    # the body exactly as the client receives it, for the UI's "last response" panel and the request inspector
    store.add_output(rid, "response", data, conf, meta=meta)
    events.emit("done", rid=rid, key=key, route=route, ms=total, overlap=meta.get("overlap"),
                fields=sum(1 for v in (data or {}).values() if v not in (None, "", [])))
    return 200, {"data": data, "metadata": meta}


def _cross_check(spec, pres, per, ov):
    """Fields Laya does not check on this site (spec.monitor.skip_laya) are checked by their own sources instead: two
    sources with a value must agree. Adds them to `per` and returns the overlap over everything judged."""
    skip = ((spec or {}).get("monitor") or {}).get("skip_laya") or []
    added = False
    for f in skip:
        rows = [x for x in (pres.get("per_source") or {}).get(f, []) if not parser_runtime.empty(x["value"])]
        if len(rows) < 2:
            continue
        kind = (spec["fields"].get(f) or {}).get("kind", "text")
        ok = all(checks.agree(kind, rows[0]["value"], x["value"]) for x in rows[1:])
        per[f] = {"parser": rows[0]["value"], "laya": None, "ok": ok, "check": "sources agree" if ok else "sources disagree",
                  "sources": {x["source"]: x["value"] for x in rows}}
        added = True
    if not added:
        return ov
    judged = [r for r in per.values() if r.get("ok") is not None]
    return sum(1 for r in judged if r["ok"]) / len(judged) if judged else 1.0


def _try_rollback(k, html, url, lres, s, ov):
    """A new version failed a check soon after going live: when the previous version passes the same check, it
    takes over again (call under LOCK). -> True when rolled back."""
    rb = k.rollback
    try:
        out = parser_runtime.run(rb["spec"], html, url)["data"]
    except Exception:
        return False
    ov_r, _ = overlap.overlap(out, lres["data"], lres["confidence"], fields=_monitored(rb["spec"], s, k.page_type),
                              min_conf=s["OVERLAP_MIN_CONF"], laya_empty=s["OVERLAP_LAYA_EMPTY"])
    if ov_r < s["OVERLAP_HIGH"]:
        return False
    bad_v = k.ks.parser_version
    store.set_active(k.key, rb["version"])
    k.spec, k.rollback = rb["spec"], None
    k.agreement = rb["spec"].get("agreement")
    k.ks.parser_version = rb["version"]
    k.ks.k, k.ks.n_since_check, k.ks.good_streak, k.ks.bad_streak = s["K_AFTER_REPAIR"], 0, 0, 0
    if k.ks.state != routing.ACTIVE:
        k.ks.events.append(("state", k.ks.state, routing.ACTIVE, f"rolled back to v{rb['version']}"))
        k.ks.state = routing.ACTIVE
    k.note = f"v{bad_v} failed a check ({ov:.2f}); rolled back to v{rb['version']} ({ov_r:.2f} on the same page)"
    events.emit("parser.rolled_back", key=k.key, frm=bad_v, to=rb["version"], overlap=round(ov, 3),
                overlap_rollback=round(ov_r, 3))
    return True


# ---------------------------------------------------------------- state, reset, demo controls

def state():
    s = settings.get()
    with LOCK:
        ks = [k.view(s) for k in KEYS.values()]
    tot_req = sum(k["n_requests"] for k in ks)
    laya_calls = sum(k["n_laya"] for k in ks)
    parser_calls = sum(k["n_parser"] for k in ks)
    parser_only = sum(k["n_parser"] - k["n_checks"] for k in ks)
    jobs_cost, jobs_n = store.writer_spend()
    jr = store.q("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
    med = {r: (int(statistics.median(v)) if v else None) for r, v in LAT.items()}
    return {
        "laya": {**laya.STATUS, "models": laya.model_dirs()},
        "mode": s["MODE"], "store_html": s["STORE_HTML"],
        "totals": {"requests": tot_req, "laya_calls": laya_calls, "parser_calls": parser_calls,
                   "laya_saved_pct": round(100 * parser_only / tot_req, 1) if tot_req else 0.0,
                   "writer_jobs": jobs_n, "writer_running": len(RUNNING_JOBS), "writer_cost_usd": round(jobs_cost, 4),
                   "writer_cost_all_time_usd": writer.ledger_total(), "jobs_by_status": {r["status"]: r["n"] for r in jr},
                   "median_ms": med, "credits": fetcher.credits_used()},
        "keys": ks,
        "settings": s, "descriptions": settings.DESCRIPTIONS,
        "demo": demo_status(),
    }


def key_detail(key):
    with LOCK:
        k = KEYS.get(key)
        if not k:
            return None
        view = k.view(settings.get())
    view["parsers"] = [{**p, "spec": json.loads(p["spec"])} for p in store.q("SELECT * FROM parsers WHERE key=? ORDER BY version", (key,))]
    view["parser_check"] = parser_check(view["parsers"])
    view["comparisons"] = store.q("SELECT request_id, overlap, per_field, parser_version, ts FROM comparisons WHERE key=? ORDER BY ts DESC LIMIT 20", (key,))
    for c in view["comparisons"]:
        c["per_field"] = json.loads(c["per_field"])
    view["jobs"] = store.q("SELECT id, key, reason, status, started_ts, ended_ts, n_samples, attempts, agreement, version, model,"
                           " tokens_in, tokens_out, cache_read, cache_write, cost_usd, error, coverage, checks, validated_on"
                           " FROM jobs WHERE key=? ORDER BY id", (key,))
    for j in view["jobs"]:
        j["checks"] = json.loads(j["checks"]) if j.get("checks") else None
    view["samples"] = [{"rid": x["rid"], "url": x["url"]} for x in list(KEYS[key].samples)]
    view["recent_requests"] = store.q("SELECT id, ts, url, route, total_ms, status FROM requests WHERE key=? ORDER BY id DESC LIMIT 15", (key,))
    return view


def parser_check(parsers):
    """The active parser's build checks for the UI: validation count, required fields, screenshot verdicts and
    thumbnails, the sources of every field, the backend recipe and the rollback version."""
    act = next((p for p in reversed(parsers) if p.get("active")), None)
    if not act:
        return None
    sp = act["spec"]
    fields = []
    for n, r in sorted((sp.get("fields") or {}).items()):
        fields.append({"name": n, "kind": r.get("kind"), "fallback": r.get("fallback"),
                       "sources": [parser_runtime.source_label(x) if (x.get("type") or "dom") != "dom"
                                   else "dom: " + ", ".join((x.get("xpath") or []) + (x.get("css") or []))[:160]
                                   for x in parser_runtime.sources_of(r)]})
    return {"version": act["version"], "reason": act["reason"], "validated_on": sp.get("validated_on"),
            "checks": sp.get("checks"), "visual": sp.get("visual"), "fields": fields, "endpoint": sp.get("endpoint"),
            "monitor": sp.get("monitor"), "excluded": sp.get("excluded"), "rollback_version": sp.get("rollback_version"),
            "cost_usd": act.get("cost_usd"), "format": sp.get("format", 1)}


def reset():
    demo_stop()
    with LOCK:
        GEN[0] += 1
        KEYS.clear()
        RUNNING_JOBS.clear()
        for v in LAT.values():
            v.clear()
        store.reset()
        if os.path.isdir(HTML_DIR):
            for fn in os.listdir(HTML_DIR):
                if fn.endswith(".html.gz"):
                    os.remove(os.path.join(HTML_DIR, fn))
    events.emit("reset")
    return {"ok": True}


def retry_key(key):
    """A site that used its build attempts (LAYA_ONLY) learns again: the next full stack starts a new build."""
    with LOCK:
        k = KEYS.get(key)
        if not k:
            return {"ok": False, "error": "unknown key"}
        k.ks.jobs, k.ks.retry_at = 0, 0
        if k.ks.state == LAYA_ONLY or (k.ks.state == LEARNING and not k.spec):
            k.ks.events.append(("state", k.ks.state, LEARNING, "build attempts reset"))
            k.ks.state = LEARNING
        k.note = "build attempts reset: the next full stack starts a build"
        _flush_events(k)
        _save(k)
    return {"ok": True, "state": k.ks.state}


def break_parser(key, check_next=True):
    """Demo control: corrupt the active parser spec (selectors point at nothing) to show a repair."""
    with LOCK:
        k = KEYS.get(key)
        if not k or not k.spec or k.ks.state not in routing.PARSER_STATES:
            return {"ok": False, "error": "no active parser on this key"}
        spec = json.loads(json.dumps(k.spec))
        broken = []
        for n, r in spec["fields"].items():
            if n in ("currency",):
                continue
            r["xpath"] = ["//*[@data-broken-by-demo]"]
            r["css"] = []
            if r.get("sources"):  # format 2: every source of the field points at nothing (no backup survives)
                r["sources"] = [{"type": "dom", "xpath": ["//*[@data-broken-by-demo]"], "css": [], "attr": None,
                                 "regex": None, "bool_mode": None}]
            broken.append(n)
        spec["broken"] = True
        k.spec = spec
        store.set_parser_spec(key, k.ks.parser_version, spec)
        if check_next:
            k.ks.n_since_check = max(0, k.ks.k - 1)
        k.note = f"v{k.ks.parser_version} broken on purpose (demo)"
        _save(k)
    events.emit("parser.broken", key=key, version=k.ks.parser_version, fields=broken, check_next=check_next)
    return {"ok": True, "fields": broken}


def load_from_db():
    """Rebuild KEYS after a restart. Sample HTML survives only when it was stored (STORE_HTML)."""
    s = settings.get()
    for r in store.keys():
        k = Key(r["key"])
        for f in ("state", "k", "n_requests", "n_since_check", "parser_version", "good_streak", "bad_streak", "jobs",
                  "samples_seen", "retry_at"):
            if r.get(f) is not None:
                setattr(k.ks, f, r[f])
        k.n_laya, k.n_parser, k.n_checks = r["n_laya"] or 0, r["n_parser"] or 0, r["n_checks"] or 0
        k.last_overlap, k.note, k.created = r["last_overlap"], r["note"] or "", r["created_ts"] or time.time()
        p = store.active_parser(r["key"])
        if p:
            k.spec, k.agreement = p["spec"], p["agreement"]
            rv = p["spec"].get("rollback_version")
            if rv:
                rs = store.parser_spec(r["key"], rv)
                if rs and not rs.get("broken"):
                    k.rollback = {"version": rv, "spec": rs}
            k.checks_since_activation = store.q("SELECT COUNT(*) AS n FROM comparisons WHERE key=? AND parser_version=?",
                                                (r["key"], p["version"]))[0]["n"]
            k.field_stats = {n: list(v) for n, v in (p["spec"].get("field_rates") or {}).items()}
            for c in store.q("SELECT per_field FROM comparisons WHERE key=? AND parser_version=?", (r["key"], p["version"])):
                for n, x in json.loads(c["per_field"]).items():
                    if x.get("ok") is not None:
                        st = k.field_stats.setdefault(n, [0, 0])
                        st[0] += int(x["ok"])
                        st[1] += 1
        if s.get("FAILURE_CAPTURE"):
            k.failure = failures.load(r["key"])  # the failure registry lives on disk
        if k.ks.state in (BUILDING, REPAIRING):
            k.ks.state = LEARNING  # the job died with the old process: retry when the stack is full again
            k.ks.retry_at = 0
        for c in store.q("SELECT overlap FROM comparisons WHERE key=? ORDER BY ts DESC LIMIT 40", (r["key"],))[::-1]:
            k.overlaps.append(round(c["overlap"], 3))
        for smp in store.q("SELECT s.request_id, s.url, s.html_path, o.data, o.confidence FROM samples s JOIN outputs o "
                           "ON o.request_id = s.request_id AND o.source='laya' WHERE s.key=? ORDER BY s.ts DESC LIMIT ?",
                           (r["key"], k.samples.maxlen))[::-1]:
            if smp["html_path"] and os.path.exists(smp["html_path"]):
                with gzip.open(smp["html_path"], "rt", encoding="utf-8") as fh:
                    html = fh.read()
                k.samples.append({"rid": smp["request_id"], "url": smp["url"], "gz": gzip.compress(html.encode("utf-8"), 5),
                                  "laya": json.loads(smp["data"]), "conf": json.loads(smp["confidence"] or "{}"), "locators": {}})
        KEYS[r["key"]] = k


# ---------------------------------------------------------------- demo runner (started from the UI)

_demo = {"thread": None, "stop": threading.Event(), "pause": threading.Event(), "status": {"running": False},
         "priority": queue.Queue(), "base": None}


# ---------------------------------------------------------------- sites added live (core/custom.py)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"


def _site_text(url):
    """robots.txt and sitemaps: a direct GET first (free), Scrape.do when the site blocks it."""
    import httpx
    try:
        r = httpx.get(url, timeout=15, follow_redirects=True, headers={"User-Agent": UA})
        if r.status_code == 200 and r.text:
            return r.text
        if r.status_code in (404, 410):
            return None
    except Exception:
        pass
    try:
        return fetcher.fetch(url, mode="live")["html"]
    except Exception:
        return None


def _custom_mode():
    return "record" if settings.get("MODE") == "replay" else None  # an added site's pages are not cached: fetch and keep them


def _page_type_of(url):
    """The page type the page itself declares in its markup (fetched once; recorded so the demo replays it)."""
    try:
        html = fetcher.fetch(url, mode=_custom_mode() or settings.get("MODE"))["html"]
        from candidates import Page  # ai/ is on the path once core.laya is imported
        st, _why = laya.engine.structured_type(Page(html, url), url)
        return None if not st or st.startswith("listing?") else st
    except Exception:
        return None


def custom_add(text, page_type):
    r, new = custom.add(text, page_type)
    if new:
        threading.Thread(target=_custom_collect, args=(r,), daemon=True, name="custom-" + r["host"]).start()
    return custom.public(r)


def _custom_collect(r):
    s = settings.get()
    if s["CUSTOM_COLLECT"] == "agent":
        custom.set_status(r, "needs_agent", "waiting for a coding agent to find the pages")
        return
    try:
        urls, note = custom.collect_fast(r, _site_text, _page_type_of, s)
    except Exception as e:
        urls, note = [], f"sitemap read failed: {redact(str(e))[:120]}"
    if len(urls) >= s["CUSTOM_MIN_URLS"]:
        custom.deliver(r["id"], urls, by="sitemap")
        _custom_start(r, note)
    else:
        custom.set_status(r, "needs_agent", note + "; a coding agent takes over")


def custom_claim(rid, who="agent"):
    r = custom.SITES.get(rid)
    if r is None:
        raise KeyError(rid)
    if r["status"] != "needs_agent":
        return {"ok": False, "status": r["status"]}
    custom.set_status(r, "agent_working", f"{who} is finding the pages")
    return {"ok": True, "site": custom.public(r)}


def custom_urls(rid, urls, by="agent", note=""):
    r = custom.deliver(rid, urls, by=by)
    _custom_start(r, note or f"{r['n_urls']} pages found by the {by}")
    return custom.public(r)


def custom_fail(rid, why):
    r = custom.SITES.get(rid)
    if r is None:
        raise KeyError(rid)
    custom.set_status(r, "failed", why[:300])
    return custom.public(r)


def _custom_start(r, note):
    """The site's pages join the running demo ahead of its queue, or start a run of their own."""
    import demo_run
    s = settings.get()
    jobs = demo_run.custom_jobs(r["page_type"], r["urls"], s["DEMO_ROUNDS"], mode=_custom_mode())
    running = bool(_demo["thread"] and _demo["thread"].is_alive())
    if running:
        for j in jobs:
            _demo["priority"].put(j)
        _demo["status"]["total"] = _demo["status"].get("total", 0) + len(jobs)
        how = f"{len(jobs)} requests joined the running demo"
    else:
        res = demo_start(_demo["base"] or "http://127.0.0.1:8077", jobs=jobs)
        started = bool(_demo["thread"] and _demo["thread"].is_alive())  # res["ok"] is the run's ok-request counter (0 at start)
        how = f"started a run of {len(jobs)} requests" if started else f"could not start: {res.get('error')}"
    custom.set_status(r, "testing", f"{note} · {how}")


def demo_status():
    return {**_demo["status"], "paused": _demo["pause"].is_set() and bool(_demo["status"].get("running"))}


def demo_pause(on):
    """Pause: workers finish the request in hand and wait; resume: they carry on from the same place in the order."""
    (_demo["pause"].set if on else _demo["pause"].clear)()
    events.emit("demo.paused" if on else "demo.resumed", sent=_demo["status"].get("sent", 0))
    return {"ok": True, "paused": on}


def demo_start(base_url, urls_file=None, concurrency=None, rounds=None, delay_ms=None, mode=None, jobs=None):
    """jobs: run this job list instead of the URL file (a site added while no demo was running)."""
    import demo_run  # autoparser/demo_run.py (the same runner as the CLI)
    if _demo["thread"] and _demo["thread"].is_alive():
        return {"ok": False, "error": "already running"}
    s = settings.get()
    _demo["base"] = base_url
    path = urls_file or s["DEMO_URLS"]
    if not os.path.isabs(path):
        path = os.path.join(settings.HERE, path)
    if jobs is None:
        if not os.path.isfile(path):   # the release ships no URL list: write your own ({page type: {site: [urls]}})
            return {"ok": False, "error": f"no demo URL list at {os.path.basename(path)}: write one as {{page type: {{site: [urls]}}}} "
                    "(DEMO_URLS setting) or add a site"}
        jobs = demo_run.load_urls(path)
    else:
        rounds, path = 1, "added sites"
    _demo["stop"] = threading.Event()
    _demo["pause"].clear()
    if _demo["priority"].empty():
        _demo["priority"] = queue.Queue()
    _demo["status"] = {"running": True, "sent": 0, "ok": 0, "failed": 0, "total": len(jobs) * (rounds or s["DEMO_ROUNDS"]),
                       "started": time.time(), "urls": len(jobs), "file": os.path.basename(path)}

    def run():
        try:
            demo_run.run(base_url, jobs, concurrency=concurrency or s["DEMO_CONCURRENCY"], rounds=rounds or s["DEMO_ROUNDS"],
                         delay_ms=s["DEMO_DELAY_MS"] if delay_ms is None else delay_ms, mode=mode, stop=_demo["stop"],
                         status=_demo["status"], quiet=True, focus=s.get("DEMO_FOCUS", 0), pause=_demo["pause"],
                         focus_max=s.get("DEMO_FOCUS_MAX", 0), stagger=s.get("DEMO_STAGGER", 0), priority=_demo["priority"])
        finally:
            _demo["status"]["running"] = False
            events.emit("demo.stopped", **{k: v for k, v in _demo["status"].items() if k != "running"})

    _demo["thread"] = threading.Thread(target=run, daemon=True, name="demo")
    _demo["thread"].start()
    events.emit("demo.started", urls=len(jobs), rounds=rounds or s["DEMO_ROUNDS"])
    return {"ok": True, **_demo["status"]}


def requests_for(key, limit=300, offset=0):
    """Every request of one key, newest first, with its route, timings and the overlap of its check (if any)."""
    rows = store.q("SELECT r.id, r.ts, r.url, r.route, r.fetch_ms, r.laya_ms, r.parser_ms, r.total_ms, r.status, r.fetch_source,"
                   " r.credits, r.parser_version, r.k, r.error, c.overlap FROM requests r LEFT JOIN comparisons c ON c.request_id = r.id"
                   " WHERE r.key=? ORDER BY r.id DESC LIMIT ? OFFSET ?", (key, limit, offset))
    n = store.q("SELECT COUNT(*) AS n FROM requests WHERE key=?", (key,))[0]["n"]
    return {"key": key, "total": n, "requests": rows}


def request_detail(rid):
    """One request: its row, the Laya and parser outputs (with confidences), the field-by-field check, and the parser
    spec it ran on."""
    rows = store.q("SELECT * FROM requests WHERE id=?", (rid,))
    if not rows:
        return None
    r = rows[0]
    outs = {}
    for o in store.q("SELECT source, data, confidence, meta FROM outputs WHERE request_id=?", (rid,)):
        outs[o["source"]] = {"data": json.loads(o["data"]) if o["data"] else None,
                             "confidence": json.loads(o["confidence"]) if o["confidence"] else None,
                             "meta": json.loads(o["meta"]) if o.get("meta") else None}
    cmp_ = store.q("SELECT overlap, per_field, parser_version FROM comparisons WHERE request_id=?", (rid,))
    check = None
    if cmp_:
        check = {"overlap": cmp_[0]["overlap"], "per_field": json.loads(cmp_[0]["per_field"]), "parser_version": cmp_[0]["parser_version"]}
    spec = None
    if r.get("parser_version"):
        ps = store.q("SELECT spec FROM parsers WHERE key=? AND version=?", (r["key"], r["parser_version"]))
        spec = json.loads(ps[0]["spec"]) if ps else None
    return {"request": r, "outputs": outs, "check": check, "parser_spec": spec}


def demo_stop():
    _demo["pause"].clear()
    _demo["stop"].set()
    t = _demo["thread"]
    if t and t.is_alive():
        t.join(timeout=30)
    return {"ok": True}
