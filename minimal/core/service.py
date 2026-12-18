"""The autoparser: (fetch) -> key -> route (Laya | parser | both) -> respond, plus stacks, writer jobs and checks.

The key is host + page type + URL pattern + template (18 Dec 2026): the page's template signature and the site's
URL words pick it, the page-type router only when they cannot (core/templates.py); page_type may be "auto"; a
parser answers only pages inside its key's template (the guard), and pages of another structure that fail its
checks split into a new template key (_try_split).

Trimmed from autoparser/core/service.py (minimal/SOURCES.md): a request may bring its page's HTML (Scrape.do already
fetched it), else the page is fetched live; the demo runner, sites added from the UI, the Break control, the reset,
failure capture (training data from AI-written parsers) and the coding-agent brain are left out.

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
import statistics
import threading
import time

from . import (backend, checks, events, fetcher, laya, writer, overlap, pagetype, parser_runtime, routing, settings,
               signature, store, templates)
from .routing import ACTIVE, BUILDING, DEGRADED, LAYA_ONLY, LEARNING, REPAIRING, KeyState
from .secrets_env import redact
from .urlkey import base_of, host_of, key_of, split_key, template_of, with_template

HTML_DIR = os.path.join(settings.DATA, "html")
LOCK = threading.RLock()
KEYS = {}
HOSTS = {}  # host -> set of its key names (an index over KEYS; a name not in KEYS is ignored)
GEN = [0]  # bumped by reset(): results of jobs started before a reset are dropped
JOBS = concurrent.futures.ThreadPoolExecutor(max_workers=int(os.environ.get("AP_WRITER_PARALLEL", "6")), thread_name_prefix="writer")
LAT = {"laya": collections.deque(maxlen=500), "parser": collections.deque(maxlen=500), "both": collections.deque(maxlen=500)}
RUNNING_JOBS = {}


class Key:
    """Everything the service knows about one key (counters are persisted, samples are memory)."""

    def __init__(self, key, type_source="given", split_from=None):
        self.key = key
        self.host, self.page_type, self.pattern = split_key(key)
        self.template = template_of(key)
        self.base_key = base_of(key)
        self.type_source = type_source   # how the key's page type was set: given | router | url_hint | signature
        self.split_from = split_from
        self.sig = signature.TemplateSig()
        self.self_sims = collections.deque(maxlen=20)
        self.url = templates.UrlProfile()
        self.n_router_ok = 0             # pages whose type the router confirmed
        self.n_guarded = 0               # matched this key but were outside its template threshold: Laya served
        self.n_mismatch = 0              # flagged page_type_mismatch and looked like this key
        self.res_counts = collections.Counter()
        self.fails = collections.deque(maxlen=12)  # failed checks: {"rid", "url", "feats", "words"} (split)
        s = settings.get()
        self.ks = KeyState(k=s["K_START"])
        self.n_laya = self.n_parser = self.n_checks = 0
        self.last_overlap = None
        self.overlaps = collections.deque(maxlen=40)
        self.samples = collections.deque(maxlen=max(s.get("STACK_MAX", 40), 2 * s["N_LEARN"]))
        self.spec = None
        self.rollback = None       # {"version", "spec"}: the version before the active one, while it can take over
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
                "last_overlap": self.last_overlap, "note": self.note, "created_ts": self.created,
                "template": self.template, "base_key": self.base_key, "type_source": self.type_source,
                "split_from": self.split_from, "n_guarded": self.n_guarded, "n_mismatch": self.n_mismatch,
                "n_router_ok": self.n_router_ok, "res_counts": json.dumps(dict(self.res_counts)),
                "self_sims": json.dumps(list(self.self_sims)), **d}

    def signature_view(self, s):
        return {**self.sig.summary(), "threshold": templates.threshold(self, s),
                "url_words": sorted(self.url.core(s["URL_MIN"]) or []), "url_pages": self.url.n}

    def view(self, s):
        sp = self.spec or {}
        ck = sp.get("checks") or {}
        vis = ck.get("visual") or {}
        return {**self.row(), "res_counts": dict(self.res_counts), "self_sims": list(self.self_sims),
                "template": f"t{self.template}", "signature": self.signature_view(s),
                "resolution_counts": dict(self.res_counts),
                "stack": len(self.samples), "n_learn": s["N_LEARN"], "overlaps": list(self.overlaps),
                "agreement": self.agreement, "job": self.job,
                "fields": {n: round(a / t, 3) for n, (a, t) in self.field_stats.items() if t},
                "validated_on": sp.get("validated_on"), "visual": {"ok": vis.get("ok"), "judged": vis.get("judged"),
                                                                  "pages": vis.get("pages")} if vis else None,
                "endpoint": {"platform": (sp.get("endpoint") or {}).get("platform"),
                             "validated": (sp.get("endpoint") or {}).get("validated")} if sp.get("endpoint") else None,
                "rollback_version": (self.rollback or {}).get("version")}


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


def get_key(key, type_source="given", split_from=None):
    with LOCK:
        k = KEYS.get(key)
        if k is None:
            k = KEYS[key] = Key(key, type_source, split_from)
            HOSTS.setdefault(k.host, set()).add(key)
            _save(k)
            events.emit("key.new", key=key, host=k.host, page_type=k.page_type, pattern=k.pattern,
                        template=f"t{k.template}", type_source=type_source, split_from=split_from)
        return k


def host_keys(host):
    """Every key of one host (any page type, pattern, template)."""
    with LOCK:
        names = HOSTS.get(host) or ()
        out = [KEYS[x] for x in names if x in KEYS]
        if len(out) != len(names):  # the index went stale (KEYS cleared or edited from outside)
            out = [k for k in KEYS.values() if k.host == host]
            HOSTS[host] = {k.key for k in out}
        return out


SELF_SIM_FROM = 5  # a key's own range counts from its 6th page (a thinner template scores its own pages too low)


def _learn(k, feats, words, record=True):
    """A page of this key (its type confirmed): its structure and URL words join the key's template (call under
    LOCK). record: its similarity before joining goes into the key's own range."""
    if feats:
        if record and k.sig.n >= SELF_SIM_FROM:
            k.self_sims.append(signature.similarity(feats, k.sig))
        k.sig.add(feats)
    if words is not None:
        k.url.add(words)
    store.set_key_sig(k.key, k.sig.to_json(), k.url.to_json())


def _new_key_name(host, page_type, pattern, s):
    """The key for a new template of host + type + pattern (None at MAX_TEMPLATES)."""
    base = f"{host}|{page_type}|{pattern}"
    have = [template_of(x.key) for x in host_keys(host) if x.base_key == base]
    if not have:
        return base
    if len(have) >= s["MAX_TEMPLATES"]:
        return None
    return with_template(base, max(have) + 1)


# ---------------------------------------------------------------- samples

def _put_sample(k, rid, url, html, lres, feats=None, words=None):
    path = None
    if settings.get("STORE_HTML"):
        os.makedirs(HTML_DIR, exist_ok=True)
        path = os.path.join(HTML_DIR, f"{rid}.html.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(html)
    store.add_sample(k.key, rid, url, path)
    k.samples.append({"rid": rid, "url": url, "gz": gzip.compress(html.encode("utf-8"), 5), "laya": lres["data"],
                      "conf": lres["confidence"], "locators": lres.get("locators", {}),
                      "feats": feats, "words": words})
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
    rules = bool(s.get("LAYA_RULES"))
    if rules:
        s = {**s, "N_LEARN": int(s.get("LAYA_RULES_N", 5))}
    spent = store.writer_spend()[0]
    if not rules and spent >= s["WRITER_BUDGET_USD"]:
        err = f"Writer budget reached (${spent:.2f} of ${s['WRITER_BUDGET_USD']:.2f}, all jobs in this database)"
    else:
        try:
            if rules:  # Laya writes the rules: induced in process from Laya's own answers (core/laya_rules.py)
                from . import laya_rules
                res = laya_rules.run_job(key, k.page_type if k else split_key(key)[1], samples, s, old_spec, failing,
                                         samples_fn=lambda: _samples_now(key), tag=f"job{jid}")
            else:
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
                    "created_by": "laya-rules" if res["model"] == "laya-rules" else "writer", "model": res["model"], "reason": reason,
                    "agreement": round(res["agreement"], 4), "coverage": round(res.get("coverage", 1.0), 4),
                    "validated_on": rep.get("n"), "validated_requests": [x["rid"] for x in held][-60:],
                    "field_rates": res.get("field_rates", {}), "checks": rep, "job_id": jid,
                    "visual": {k_: (res.get("visual") or {}).get(k_) for k_ in ("pages", "verdicts", "errors")},
                    "rollback_version": prev["version"] if prev else None}
            store.add_parser(key, version, spec, reason, res["agreement"], res["tokens_in"] + res["cache_read"] + res["cache_write"],
                             res["tokens_out"], res["cost_usd"])
            k.spec = spec
            k.agreement = res["agreement"]
            k.rollback = prev
            k.fails.clear()  # failed checks belong to the version before
            k.checks_since_activation = 0
            k.field_stats = {n: list(v) for n, v in res.get("field_rates", {}).items()}
            vis = rep.get("visual") or {}
            k.note = (f"v{version} by {'Laya rules' if res['model'] == 'laya-rules' else 'the writer'}: {len(res['spec']['fields'])} fields, validated on {rep.get('n')} requests"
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
    elif kept:
        events.emit("parser.kept", key=key, version=version, n=kept["n"], agreement=round(kept["agreement"], 3))
    else:
        events.emit("writer.failed", key=key, reason=reason, error=err or "; ".join(rep.get("why") or [])[:200], secs=secs,
                    agreement=round(res["agreement"], 3) if res else None, cost_usd=round(res["cost_usd"], 4) if res else 0)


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
    vals = backend.fetch_values(ep, url, live=True)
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


class _NeedRouter(Exception):
    pass


def _router_for(html, url, s):
    """A callable that asks the page-type router about this page (None when there is no router or it is off)."""
    if s.get("ROUTER", "auto") == "off" or not pagetype.available():
        return None

    def call():
        try:
            r = pagetype.classify(html, url)
        except Exception as e:
            events.emit("router.error", url=url, error=redact(f"{type(e).__name__}: {e}"))
            return None
        events.emit("router.called", url=url, type=r["type"], cls=r["class"], score=r["score"], ms=r["ms"])
        return r
    return call


def _resolve(url, given, html, s):
    """The page's signature and its key (core/templates.py). The router, when the resolution needs it, runs outside
    LOCK and the resolution is redone with its answer. -> (Resolution, features, URL words)"""
    feats, sig_ms = signature.of(html)
    host = host_of(url)
    router = _router_for(html, url, s) if len(feats) >= MIN_FEATURES else None
    answer = {}

    def probe():
        if "r" not in answer:
            raise _NeedRouter()
        return answer["r"]
    while True:
        try:
            with LOCK:
                res = templates.resolve(url, given, feats, host_keys(host), s, probe if router else None, sig_ms)
            res.n_features = len(feats)
            return res, feats, res.words
        except _NeedRouter:
            answer["r"] = router()
            if answer["r"] is None:
                router = None  # the router failed: decide without it


def _key_for(res, url, feats, s):
    """The Key a resolution names (made when new). Call under LOCK."""
    if res.key is not None:
        return KEYS.get(res.key.key) or get_key(res.key.key, res.key.type_source)
    host = host_of(url)
    pt = res.new_key["page_type"]
    base = f"{host}|{pt}|{res.pattern}"
    if feats_n(res) < MIN_FEATURES and base in KEYS:  # an empty or error page never makes a template of its own
        res.guard_ok, res.guard_reason = False, "too little page structure to read a template"
        return KEYS[base]
    # a request that resolved at the same time may have made this template's key since: take it, never a twin
    made = [(x, signature.similarity(feats, x.sig)) for x in host_keys(host) if x.base_key == base]
    made = [(x, sim) for x, sim in made if x.sig.n == 0 or (sim is not None and sim >= s["TEMPLATE_MIN"])]
    if made:
        k, sim = max(made, key=lambda t: (t[1] if t[1] is not None else 2.0))
        res.similarity = sim
        if res.mismatch is not None:
            res.mismatch["key"] = k.key
        return k
    name = _new_key_name(host, pt, res.pattern, s)
    if name is None:  # MAX_TEMPLATES: the closest template of that type; Laya serves
        same = [x for x in host_keys(host) if x.base_key == base]
        k = max(same, key=lambda x: signature.similarity(feats, x.sig) or 0.0)
        res.guard_ok, res.guard_reason = False, f"MAX_TEMPLATES ({s['MAX_TEMPLATES']}) reached for {base}"
        res.similarity = signature.similarity(feats, k.sig)
        return k
    k = get_key(name, res.new_key["type_source"])
    if (res.router or {}).get("type") == k.page_type:
        k.n_router_ok += 1
    if res.mismatch is not None:
        res.mismatch["key"] = k.key
    return k


def scrape(url, page_type, html=None, listing=None, served=None):
    """The API's POST /v1/scrape. page_type: one of the page types, or "auto" / None (the service decides it: template
    signature, the site's URL words, the page-type router when those cannot). html: the page as Scrape.do fetched it
    (else it is fetched here). listing: a predicate page_type -> True for types the listing engine answers (the
    server's); an auto request resolved to one returns {"listing": type, "_html": page, "metadata"} for the server to
    answer. served: a predicate page_type -> True when a model reads that type here (an auto request resolved to
    another type gets 503). -> (status, body)"""
    t0 = time.time()
    s = settings.get()
    if s.get("LAYA_RULES"):  # rules are induced after LAYA_RULES_N Laya reads instead of N_LEARN
        s = {**s, "N_LEARN": int(s.get("LAYA_RULES_N", 5))}
    given = None if page_type in (None, "", "auto") else page_type
    if given is not None and given not in laya.page_types():
        return 400, {"error": f"page_type must be one of {laya.page_types()} or auto"}
    if not s.get("TEMPLATES"):
        if given is None:
            return 400, {"error": "page_type is needed: template keys are off (TEMPLATES), so the service does not "
                                  "decide page types"}
        return _scrape(url, given, html, t0, s, None, None)
    fetched = None
    if html is None and given is not None and s.get("ENDPOINT_FIRST"):
        # a parser request answered from the site's endpoint has no page to sign: only a key with one template
        base = key_of(url, given, s.get("KEY_MODE", "pattern"))
        with LOCK:
            same = [x for x in host_keys(host_of(url)) if x.base_key == base]
            k0 = same[0] if len(same) == 1 else None
            ok = (k0 is not None and k0.spec and routing.peek(k0.ks) == "parser"
                  and ((k0.spec.get("endpoint") or {}).get("validated")))
        epres = _endpoint_first(k0, url, s) if ok else None
        if epres is not None:
            return _scrape(url, given, None, t0, s, None, None, epres)
    if html is None:
        try:
            fetched = fetcher.fetch(url)
        except fetcher.FetchError as e:
            key = key_of(url, given or "auto", s.get("KEY_MODE", "pattern"))
            rid = store.add_request(ts=t0, key=key, url=url, status="fetch_failed", error=str(e), given_type=given,
                                    total_ms=int((time.time() - t0) * 1000))
            events.emit("fetch.failed", rid=rid, key=key, error=str(e))
            return (e.status if e.status in (404, 502) else 502), {"error": str(e), "metadata": {"key": key, "page_type": given}}
        html = fetched["html"]
    try:
        resolved = _resolve(url, given, html, s)
    except templates.NeedType as e:
        return 400, {"error": str(e)}
    except templates.NoModel as e:
        # 503, as for a type this process does not load (below): the page is fine and the client's move is the same,
        # send it to a service that has a model for that type. 422 stays for pages that are none of the page types.
        return 503, {"error": str(e), "metadata": {"page_type": e.page_type, "looks_like": e.page_type,
                                                   "resolution": {"router": e.router}, "page_type_mismatch": None}}
    except templates.NotAType as e:
        return 422, {"error": str(e), "metadata": {"page_type": None, "resolution": {"router": e.router}}}
    res = resolved[0]
    if given is None and served is not None and not served(res.page_type) and not (listing and listing(res.page_type)):
        return 503, {"error": f"the page looks like {res.page_type}, and no model serves {res.page_type} here",
                     "metadata": {"page_type": res.page_type, "looks_like": res.page_type, "resolution": res.meta(None),
                                  "page_type_mismatch": None}}
    if listing is not None and res.mismatch is None and listing(res.page_type):
        return 200, {"listing": res.page_type, "_html": html,
                     "metadata": {"page_type": res.page_type, "resolution": res.meta(None), "page_type_mismatch": None}}
    return _scrape(url, res.page_type, html, t0, s, resolved, fetched)


def _scrape(url, page_type, html, t0, s, resolved, fetched, epres=None):
    res = feats = words = None
    if resolved is None:  # TEMPLATES off: the key of before (host + type + pattern)
        key = key_of(url, page_type, s.get("KEY_MODE", "pattern"))
        k = get_key(key)
    else:
        res, feats, words = resolved
        with LOCK:
            k = _key_for(res, url, feats, s)
        key = k.key
    mismatch = res.mismatch if res is not None else None
    extra = {}
    if res is not None:
        rt = res.router or {}
        extra = {"given_type": res.given, "page_type": page_type, "template": k.template, "chosen_by": res.chosen_by,
                 "type_from": res.type_from, "similarity": res.similarity, "router_type": rt.get("type"),
                 "router_score": rt.get("score"), "router_ms": rt.get("ms"),
                 "mismatch": mismatch["looks_like"] if mismatch else None, "guard_ok": int(bool(res.guard_ok)),
                 "sig_ms": round(res.ms["signature"] or 0.0, 2), "resolution": store.dumps(res.meta(key))}
    else:
        extra = {"given_type": page_type, "page_type": page_type, "template": 1, "chosen_by": "pattern",
                 "type_from": "given", "guard_ok": 1}
    rid = store.add_request(ts=t0, key=key, url=url, status="pending", **extra)
    events.emit("request", rid=rid, key=key, url=url)
    if res is not None:
        with LOCK:
            if mismatch is not None:
                k.n_mismatch += 1
            else:
                k.res_counts[res.chosen_by] += 1
                if not res.guard_ok and (k.ks.state in routing.PARSER_STATES or k.spec):
                    k.n_guarded += 1
        events.emit("key.resolved", rid=rid, key=key, chosen_by=res.chosen_by, type_from=res.type_from,
                    similarity=res.similarity, router=res.router, page_type=page_type)
        if mismatch is not None:
            events.emit("page_type.mismatch", rid=rid, key=key, given=mismatch["given"],
                        looks_like=mismatch["looks_like"], by=mismatch["by"], score=mismatch["score"])
        elif not res.guard_ok:
            events.emit("guard.blocked", rid=rid, key=key, similarity=res.similarity, threshold=res.threshold,
                        reason=res.guard_reason)
    if epres is None and not s.get("TEMPLATES") and html is None and s.get("ENDPOINT_FIRST") and k.spec \
            and routing.peek(k.ks) == "parser":
        epres = _endpoint_first(k, url, s)
    if epres is not None:
        f = {"html": None, "source": "endpoint", "ms": int((time.time() - t0) * 1000), "cost": 1, "level": "endpoint"}
    elif fetched is not None:
        f = fetched
    elif html is not None:
        f = {"html": html, "source": "request", "ms": 0, "cost": 0, "level": "request"}
    else:
        try:
            f = fetcher.fetch(url)
        except fetcher.FetchError as e:
            ms = int((time.time() - t0) * 1000)
            store.update_request(rid, status="fetch_failed", error=str(e), total_ms=ms)
            k.note = f"last fetch failed: {e}"
            events.emit("fetch.failed", rid=rid, key=key, error=str(e))
            return (e.status if e.status in (404, 502) else 502), {"error": str(e), "metadata": {"key": key, "page_type": page_type}}
    events.emit("fetch.done", rid=rid, key=key, source=f["source"], ms=f["ms"], cost=f["cost"], level=f["level"])

    forced = res is not None and (mismatch is not None or not res.guard_ok)
    with LOCK:
        if forced:
            route = "laya"  # a page outside the key's template, or of another type: never the parser
            if mismatch is None:
                k.ks.n_requests += 1
        else:
            route = routing.route(k.ks)
        spec = k.spec
        version, kk = k.ks.parser_version, k.ks.k
        if route in ("parser", "both") and not spec:
            route = "laya"  # defensive: no spec in memory
        if epres is not None and route != "parser":
            epres = None  # the route moved under us (a check is due): the page is fetched after all
        if mismatch is None:
            if route != "parser":
                k.n_laya += 1
            if route != "laya":
                k.n_parser += 1
            if route == "both":
                k.n_checks += 1
        _save(k)
    if epres is None and f["html"] is None:
        try:
            f = fetcher.fetch(url)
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
    if pres is not None and route == "parser" and spec.get("created_by") == "laya-rules":
        laya_ms = _rules_fallback(spec, pres, data, conf, meta_p, f["html"], url, page_type, rid, key)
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
        sure = res is None or _sure(res, k, s)
        if mismatch is not None:
            if mismatch["by"] == "router" and mismatch["looks_like"] == k.page_type:
                _learn(k, feats, words)  # remembered on the key it looks like (structure and URL words only, no stack)
        elif lres is not None and sure:
            _put_sample(k, rid, url, f["html"], lres, feats, words)
            if res is not None:  # the key's range widens only on pages that fit it or that the router confirmed
                _learn(k, feats, words, record=res.guard_ok or (res.router or {}).get("type") == k.page_type)
            events.emit("sample", rid=rid, key=key, stack=len(k.samples), n_learn=s["N_LEARN"], state=k.ks.state)
        elif lres is not None:
            events.emit("sample.skipped", rid=rid, key=key, reason=res.guard_reason or "type not confirmed")
        elif res is not None and (res.router or {}).get("type") == k.page_type and words is not None:
            k.url.add(words)  # a page the router confirmed, answered by the parser: its URL words still count
            store.set_key_sig(k.key, k.sig.to_json(), k.url.to_json())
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
            if ov < s["OVERLAP_LOW"] and feats:
                k.fails.append({"rid": rid, "url": url, "feats": feats, "words": words, "version": version})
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
                    if _try_split(k, s) is not None:
                        job = None  # the failing pages were another structure: a new template key learns them
                    elif len(k.samples) < s["N_LEARN"]:
                        routing.defer_repair(k.ks)  # stack emptied by a restart: Laya refills it first
                        job = None
                        k.note = f"repair waits for {s['N_LEARN']} samples ({len(k.samples)} held)"
        budget_ok = bool(s.get("LAYA_RULES")) or store.writer_spend()[0] < s["WRITER_BUDGET_USD"]
        if job == "repair" and not budget_ok:
            k.ks.events.append(("state", k.ks.state, LAYA_ONLY, "Writer budget reached"))
            k.ks.state, job = LAYA_ONLY, None
            k.ks.jobs -= 1
            k.note = "Writer budget reached: Laya keeps serving"
        if mismatch is None and lres is not None and sure and job is None and budget_ok and not k.job:
            job = routing.wants_job(k.ks, len(k.samples), s)
        elif mismatch is None and lres is not None and not budget_ok and k.ks.state == LEARNING and len(k.samples) >= s["N_LEARN"]:
            k.note = "stack full, writer budget reached: Laya keeps serving"
        if job:
            _start_job(k, job)
        _flush_events(k)
        _save(k)

    total = int((time.time() - t0) * 1000)
    LAT[route].append(total)
    store.update_request(rid, route=route, fetch_ms=f["ms"], laya_ms=laya_ms, parser_ms=parser_ms, total_ms=total,
                         status="ok", fetch_source=f["source"], credits=f["cost"], parser_version=version or None, k=kk)
    meta = {"route": route, "page_type": page_type, "key": key, "parser_version": version or None, "K": k.ks.k,
            "state": k.ks.state, "fieldConfidence": conf, "fetch": {"source": f["source"], "ms": f["ms"], "credits": f["cost"]},
            "ms": {"total": total, "laya": laya_ms, "parser": parser_ms,
                   "signature": round(res.ms["signature"], 2) if res is not None and res.ms["signature"] is not None else None,
                   "router": (res.router or {}).get("ms") if res is not None else None},
            "request_id": rid,
            "key_parts": {"host": k.host, "page_type": k.page_type, "pattern": k.pattern, "template": f"t{k.template}"},
            "resolution": res.meta(key) if res is not None else {
                "chosen_by": "pattern", "type_from": "given", "page_type_given": page_type, "similarity": None,
                "threshold": None, "runner_up": None, "candidates": 1, "url_hint": None, "router": None,
                "guard": {"ok": True, "reason": None}, "key": key, "ms": {"signature": None, "resolve": None}},
            "page_type_mismatch": mismatch}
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


def _rules_fallback(spec, pres, data, conf, meta_p, html, url, page_type, rid, key):
    """LAYA_RULES serving: a field whose rule came back empty, and every field Laya fills on this site that has no rule,
    is read by Laya on this request with only those questions asked. None when the rules answered everything (the
    page never reaches the model)."""
    need = sorted(set(pres.get("fallback") or {}) | set(spec.get("laya_fields") or []))
    if not need:
        return None
    try:
        part = laya.parse(html, url, page_type, only=need)
    except Exception as e:
        events.emit("laya.error", rid=rid, key=key, error=redact(str(e)))
        return None
    for n in need:
        v = part["data"].get(n)
        if not parser_runtime.empty(v):
            data[n] = v
            conf[n] = (part.get("confidence") or {}).get(n)
            meta_p["used"][n], meta_p["source"][n] = "laya", "laya"
            meta_p["filled_from_laya"].append(n)
    return part["ms"]


MIN_FEATURES = 12  # fewer structure features than this (an error or captcha page): not a page to learn from


def feats_n(res):
    return getattr(res, "n_features", MIN_FEATURES)


def _sure(res, k, s):
    """Does this page surely belong to key k (its stack, template and URL words learn from it)? It fit the key (its
    range and URL words), or the router confirmed the key's type on it, or it is a new key's first page, or (no router
    to ask) the caller gave the type and the structure is close enough. Anything else is answered by Laya and
    forgotten, so one misread page never widens a key's template."""
    if feats_n(res) < MIN_FEATURES:
        return False  # an empty page, an error or a captcha page: answered, never learned
    if res.guard_ok:
        return True
    rt = res.router
    if rt is not None and rt.get("type") is not None:
        return rt["type"] == k.page_type  # the router answered: it decides
    if rt is not None and (rt.get("score") or 0) >= s["ROUTER_MIN"]:
        return False  # the router is sure the page is none of the page types
    if res.given is not None:  # no router answer (none installed, off, or it failed): the caller's type stands
        return res.similarity is None or res.similarity >= s["TEMPLATE_MIN"]
    return False


def _try_split(k, s):
    """A repair is due: are the pages that failed this key's checks a structure of their own? When every failing page
    is further from the template of the parser's own pages than any of those pages is (each left out once), they
    become a new template key (its own stack, its own parser later) and this key keeps its parser, instead of a repair
    that tries to fit both. Call under LOCK. -> the new Key, or None (a repair goes ahead)."""
    if not s.get("TEMPLATES"):
        return None
    fails = [x for x in k.fails if x.get("feats") and x.get("version") == k.ks.parser_version]
    if not fails:
        return None
    fail_rids = {x["rid"] for x in fails}
    valid = set(((k.spec or {}).get("validated_requests")) or [])
    good = [smp for smp in k.samples if smp.get("feats") and smp["rid"] not in fail_rids and (not valid or smp["rid"] in valid)]
    if len(good) < 3:
        return None
    gsig = signature.TemplateSig()
    for g in good:
        gsig.add(g["feats"])
    own = []
    for g in good:
        gsig.remove(g["feats"])
        own.append(signature.similarity(g["feats"], gsig))
        gsig.add(g["feats"])
    bar = min(own) - s["TEMPLATE_SLACK"]
    far = [x for x in fails if signature.similarity(x["feats"], gsig) < bar]
    if len(far) < s["SPLIT_MIN"] or 2 * len(far) < len(fails):
        return None  # the failing pages are (mostly) this key's own structure: the parser needs a repair
    fails = far
    fsims = [signature.similarity(x["feats"], gsig) for x in fails]
    name = _new_key_name(k.host, k.page_type, k.pattern, s)
    if name is None:
        return None
    nk = get_key(name, k.type_source, split_from=k.key)
    moved = 0
    for x in fails:
        smp = next((y for y in k.samples if y["rid"] == x["rid"]), None)
        if smp is not None:
            k.samples.remove(smp)
            nk.samples.append(smp)
            nk.ks.samples_seen += 1
            store.move_sample(smp["rid"], k.key, nk.key)
            moved += 1
        k.sig.remove(x["feats"])
        if x.get("words") is not None:
            k.url.remove(x["words"])
        _learn(nk, x["feats"], x.get("words"), record=False)
    k.self_sims.clear()
    k.self_sims.extend(own)
    store.set_key_sig(k.key, k.sig.to_json(), k.url.to_json())
    k.fails.clear()
    k.ks.jobs = max(0, k.ks.jobs - 1)
    k.ks.events.append(("state", k.ks.state, ACTIVE, f"split: {len(fails)} pages of another structure -> {nk.key}"))
    k.ks.state = ACTIVE
    k.ks.bad_streak = k.ks.good_streak = 0
    k.note = (f"{len(fails)} pages that failed the checks are another structure (similarity {max(fsims):.2f} vs the "
              f"parser's pages {min(own):.2f}+): split to {nk.key}")
    nk.note = f"split from {k.key}: {len(fails)} pages ({moved} with HTML) of another structure"
    events.emit("key.split", key=k.key, new_key=nk.key, pages=len(fails), similarity=round(max(fsims), 4),
                own_min=round(min(own), 4))
    _save(nk)
    return nk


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


# ---------------------------------------------------------------- state, keys, requests

def state():
    s = settings.get()
    with LOCK:
        ks = [k.view(s) for k in KEYS.values()]
    mism = sum(k.get("n_mismatch") or 0 for k in ks)
    tot_req = sum(k["n_requests"] for k in ks) + mism
    laya_calls = sum(k["n_laya"] for k in ks) + mism
    parser_calls = sum(k["n_parser"] for k in ks)
    parser_only = sum(k["n_parser"] - k["n_checks"] for k in ks)
    jobs_cost, jobs_n = store.writer_spend()
    jr = store.q("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
    med = {r: (int(statistics.median(v)) if v else None) for r, v in LAT.items()}
    return {
        "laya": {**laya.STATUS, "models": laya.model_dirs()},
        "store_html": s["STORE_HTML"],
        "totals": {"requests": tot_req, "laya_calls": laya_calls, "parser_calls": parser_calls,
                   "laya_saved_pct": round(100 * parser_only / tot_req, 1) if tot_req else 0.0,
                   "writer_jobs": jobs_n, "writer_running": len(RUNNING_JOBS), "writer_cost_usd": round(jobs_cost, 4),
                   "writer_cost_all_time_usd": writer.ledger_total(), "jobs_by_status": {r["status"]: r["n"] for r in jr},
                   "median_ms": med, "credits": fetcher.credits_used()},
        "keys": ks,
        "settings": s, "descriptions": settings.DESCRIPTIONS,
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
    view["recent_requests"] = store.q("SELECT id, ts, url, route, total_ms, status, chosen_by, similarity, router_type,"
                                      " mismatch FROM requests WHERE key=? ORDER BY id DESC LIMIT 15", (key,))
    with LOCK:
        k = KEYS.get(key)
        sibs = [x for x in host_keys(k.host) if x is not k] if k else []
        view["siblings"] = [{"key": x.key, "page_type": x.page_type, "template": f"t{x.template}", "pattern": x.pattern,
                             "state": x.ks.state, "n_requests": x.ks.n_requests,
                             "similarity": _template_similarity(k, x)} for x in sibs]
        view["signature"]["distinctive"] = signature.distinctive(k.sig, [x.sig for x in sibs if x.pattern == k.pattern]) if k else []
    return view


def _template_similarity(a, b):
    """How alike two keys' templates are: the core of one scored against the other (both ways, the lower)."""
    if not a.sig.n or not b.sig.n:
        return None
    x = signature.similarity(a.sig.core(), b.sig)
    y = signature.similarity(b.sig.core(), a.sig)
    return min(v for v in (x, y) if v is not None) if x is not None or y is not None else None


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


def load_from_db():
    """Rebuild KEYS after a restart. Sample HTML survives only when it was stored (STORE_HTML)."""
    s = settings.get()
    for r in store.keys():
        k = Key(r["key"], r.get("type_source") or "given", r.get("split_from"))
        k.n_guarded, k.n_mismatch, k.n_router_ok = r.get("n_guarded") or 0, r.get("n_mismatch") or 0, r.get("n_router_ok") or 0
        try:
            k.res_counts.update(json.loads(r.get("res_counts") or "{}"))
            k.self_sims.extend(json.loads(r.get("self_sims") or "[]"))
            k.sig = signature.TemplateSig.from_json(json.loads(r["sig"])) if r.get("sig") else signature.TemplateSig()
            k.url = templates.UrlProfile.from_json(json.loads(r["url_profile"])) if r.get("url_profile") else templates.UrlProfile()
        except (ValueError, TypeError):
            pass  # a damaged column: the key learns its template again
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
                feats = signature.of(html)[0]
                words = templates.url_words(smp["url"])
                k.samples.append({"rid": smp["request_id"], "url": smp["url"], "gz": gzip.compress(html.encode("utf-8"), 5),
                                  "laya": json.loads(smp["data"]), "conf": json.loads(smp["confidence"] or "{}"), "locators": {},
                                  "feats": feats, "words": words})
                if not r.get("sig"):  # a key from before template signatures: its stored pages give it one
                    k.sig.add(feats)
                    k.url.add(words)
        KEYS[r["key"]] = k
        HOSTS.setdefault(k.host, set()).add(k.key)


def requests_for(key, limit=300, offset=0):
    """Every request of one key, newest first, with its route, timings and the overlap of its check (if any)."""
    rows = store.q("SELECT r.id, r.ts, r.url, r.route, r.fetch_ms, r.laya_ms, r.parser_ms, r.total_ms, r.status, r.fetch_source,"
                   " r.credits, r.parser_version, r.k, r.error, c.overlap, r.given_type, r.page_type, r.template, r.chosen_by,"
                   " r.type_from, r.similarity, r.router_type, r.router_score, r.router_ms, r.mismatch, r.guard_ok, r.sig_ms"
                   " FROM requests r LEFT JOIN comparisons c ON c.request_id = r.id"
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
    resolution = json.loads(r["resolution"]) if r.get("resolution") else None
    resp_meta = (outs.get("response") or {}).get("meta") or {}
    return {"request": r, "outputs": outs, "check": check, "parser_spec": spec, "resolution": resolution,
            "page_type_mismatch": resp_meta.get("page_type_mismatch")}
