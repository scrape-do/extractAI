"""Checks of a parser spec on every sample held, and the acceptance rule of a new parser.

Per (page, field) the parser's value is judged against the best reference there is:
  1 screenshot verdict by the writer: ok / wrong (with the value shown) / missing (core/visual.py)
  2 the site's backend endpoint value (core/backend.py; REFEREE_FIELDS, only where the parser has a value)
  3 the page's own JSON-LD / microdata value (REFEREE_FIELDS, only where the parser's value came from the DOM)
  4 Laya's value when confident (>= LAYA_CONFIDENT)
A weak reference (3 or 4) that the strong ones (1, 2) prove wrong on a field of this site (2+ times, 30%+) is not used
for that field ("laya_unreliable", "page_data_unreliable": ex-VAT JSON-LD prices, cheapest-variant og:price, Laya's
related-item SKUs). monitor_skip() lists the fields live checks should not compare with Laya.
Besides agreement: required fields filled on every page that shows them (JSON-LD/meta/itemprop, a screenshot
"missing", or Laya >= REQUIRED_LAYA_CONF), no two sources of a field disagreeing on a page, and the screenshot
verdicts confirmed. accepted() is the rule; reasons() says what failed.
"""
import html as htmllib
import json
import re

from . import backend, overlap, parser_runtime
from .laya import fields_for
from candidates import Page, structured, to_number  # noqa: E402  (sys.path set by core.laya)

def empty(v):
    return v is None or v == "" or v == [] or v == {}


def required_fields(page_type):
    """The fields that must not be empty when the page shows them (fields.py required=True; products also the old
    price when a struck-through price is shown)."""
    out = [f["name"] for f in fields_for(page_type) if f.get("required")]
    if page_type == "ecommerce_product" and "original_price" not in out:
        out.append("original_price")
    return out


def _num(v):
    if isinstance(v, dict):
        v = v.get("value")
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(to_number(str(v))) if re.search(r"\d", str(v)) else None
    except (TypeError, ValueError):
        return None


def _img(u):
    u = str(u).split("?")[0].split("#")[0].lower().rstrip("/")
    u = u.rsplit("/", 1)[-1]
    return re.sub(r"[_-](?:\d+x\d*|\d*x\d+|pico|icon|thumb|small|compact|medium|large|grande|original|master)(?=\.)", "", u)


def _alnum(s):
    return re.sub(r"[\W_]+", "", str(s).lower())


def agree(kind, a, b):
    """Field-aware equality used by the referees and the source cross-check."""
    if empty(a) or empty(b):
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    a, b = (htmllib.unescape(x).strip() if isinstance(x, str) else x for x in (a, b))
    if kind in parser_runtime.NUMERIC or isinstance(a, dict) or isinstance(b, dict):
        na, nb = _num(a), _num(b)
        if na is None or nb is None:
            return False
        return abs(na - nb) <= max(0.011, abs(nb) * 0.01)
    if kind == "image":
        return bool(_img(a)) and _img(a) == _img(b)
    if kind == "currency":
        return str(a).upper() == str(b).upper()
    if kind == "code":
        return _alnum(a) == _alnum(b) and bool(_alnum(a))
    if kind in parser_runtime.LIST_KINDS:
        la = [str(x).strip().lower() for x in (a if isinstance(a, list) else [a])]
        lb = [str(x).strip().lower() for x in (b if isinstance(b, list) else [b])]
        short, long_ = (la, lb) if len(la) <= len(lb) else (lb, la)
        return bool(short) and long_[-len(short):] == short  # a trail with or without "Home"
    if kind == "text":
        ka, kb = _alnum(a)[:60], _alnum(b)[:60]
        if len(ka) >= 30 and ka == kb:
            return True
    return overlap.same(a, b)


def agree_laya(kind, a, b):
    try:
        return overlap.same(a, b) or agree(kind, a, b)
    except Exception:
        return agree(kind, a, b)


def page_evidence(page, page_type):
    """The page's own structured values per field (JSON-LD, microdata, product meta tags), spec-independent."""
    out = {}
    for f in fields_for(page_type):
        try:
            v, loc = structured(page, f)
        except Exception:
            v, loc = None, None
        if empty(v) or not loc:
            continue
        if loc.startswith("meta:") and f["kind"] in ("org", "title"):
            continue  # og:site_name is the shop, not the brand; og:title carries the shop name
        if f["kind"] == "org" and not (loc.endswith((":brand.name", ":brand", ":manufacturer.name")) or loc == "itemprop:brand"):
            continue  # offers.seller / publisher / provider name the shop or the platform, not the brand
        out[f["name"]] = {"value": v, "loc": loc}
    return out


def _vkey(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False, default=str)


def validate(spec, samples, page_type, s, endpoint=None, verdicts=None, excluded=None, visual_pages=None, cache=None):
    """Run the spec on every sample and judge it. samples: [{url, html, laya, conf}]; endpoint {url: {field: v}};
    verdicts {(url, field): {verdict, value, shown_value}}; excluded {url: why}; visual_pages: urls judged on
    screenshots; cache: dict reused across calls (page evidence per url).
    -> report dict (see keys below); report["outputs"] holds the parser output per sample."""
    endpoint, verdicts, excluded = endpoint or {}, verdicts or {}, excluded or {}
    cache = cache if cache is not None else {}
    fl = fields_for(page_type)
    kinds = {f["name"]: f["kind"] for f in fl}
    covered = overlap.covered_fields(spec)
    req = required_fields(page_type)
    ref_fields = set(backend.REFEREE_FIELDS.get(page_type, ()))
    conf_min, req_conf = s["LAYA_CONFIDENT"], s.get("REQUIRED_LAYA_CONF", 0.8)
    outputs, recs, req_rows, conflicts = [], [], [], []
    multi = 0
    laya_conf_all = laya_conf_cov = 0
    ovs = []
    for smp in samples:
        url = smp["url"]
        if url in excluded:
            continue
        page = Page(smp["html"], url)
        try:
            res = parser_runtime.run(spec, smp["html"], url, page=page, all_sources=True)
        except parser_runtime.SpecError:
            raise
        out = res["data"]
        if url not in cache:
            cache[url] = page_evidence(page, page_type)
        ev = cache[url]
        laya, conf = smp.get("laya") or {}, smp.get("conf") or {}
        ep = endpoint.get(url) or {}
        outputs.append({"url": url, "data": out, "used": res["used"], "source": res["source"], "ms": res["ms"]})
        for n, b in laya.items():
            if not empty(b) and (conf.get(n) or 0) >= conf_min:
                laya_conf_all += 1
                laya_conf_cov += n in covered
        if laya:
            ovs.append(overlap.overlap(out, laya, conf, fields=sorted(covered), min_conf=s["OVERLAP_MIN_CONF"],
                                       laya_empty=s["OVERLAP_LAYA_EMPTY"])[0])
        # 1 every reference there is per covered field (the best one judges; see _judge)
        for f in sorted(covered):
            a, kind = out.get(f), kinds.get(f, "text")
            r = {"url": url, "field": f, "parser": a, "source": res["source"].get(f), "used": res["used"].get(f), "refs": {}}
            v = verdicts.get((url, f))
            if v and _vkey(v.get("value")) == _vkey(a) and v.get("verdict") in ("ok", "wrong", "missing"):
                truth = a if v["verdict"] == "ok" else v.get("shown_value")
                r["refs"]["screenshot"] = (v.get("shown_value"), v["verdict"] == "ok", truth)
            if f in ref_fields and not empty(ep.get(f)) and not empty(a):
                r["refs"]["endpoint"] = (ep[f], agree(kind, a, ep[f]), ep[f])
            if f in ref_fields and f in ev and not empty(a) and r["source"] not in ("jsonld", "itemprop"):
                r["refs"]["page data"] = (ev[f]["value"], agree(kind, a, ev[f]["value"]), None)
            lv = laya.get(f) if not empty(laya.get(f)) and (conf.get(f) or 0) >= conf_min else None
            if lv is not None:
                r["refs"]["laya"] = (lv, agree_laya(kind, a, lv), None)
            # the strong reference's value, to grade the weaker ones (Laya, page data) on this site
            strong = r["refs"].get("screenshot") or r["refs"].get("endpoint")
            if strong is not None:
                truth = strong[2] if "screenshot" in r["refs"] else (a if strong[1] else strong[0])
                for weak, val in (("laya", lv), ("page data", ev.get(f, {}).get("value") if f in ev else None)):
                    if val is not None and not empty(truth):
                        r.setdefault("weak_vs_strong", {})[weak] = agree_laya(kind, val, truth) if weak == "laya" else agree(kind, val, truth)
            lmon = laya.get(f) if not empty(laya.get(f)) and (conf.get(f) or 0) >= s["OVERLAP_MIN_CONF"] else None
            if lmon is not None:
                r["laya_live"] = agree_laya(kind, a, lmon)  # what a live check would say
            recs.append(r)
        # 2 required fields
        for f in req:
            a = out.get(f)
            v = verdicts.get((url, f))
            evd = None
            if v and v.get("verdict") == "missing":
                evd = ("screenshot", v.get("shown_value"))
            elif f in ev:
                evd = ("page data " + ev[f]["loc"], ev[f]["value"])
            elif not empty(laya.get(f)) and (conf.get(f) or 0) >= req_conf:
                evd = ("laya", laya.get(f))
            if v and v.get("verdict") == "ok" and empty(a) and empty(v.get("value")):
                evd = None  # the screenshot shows the page has no such value
            if evd:
                req_rows.append({"url": url, "field": f, "filled": not empty(a), "evidence": evd[0], "value": evd[1],
                                 "parser": a})
        # 3 sources of one field must agree
        for f, rows in (res.get("per_source") or {}).items():
            vals = [x for x in rows if not empty(x["value"])]
            if len(vals) < 2:
                continue
            multi += 1
            for x in vals[1:]:
                if not agree(kinds.get(f, "text"), vals[0]["value"], x["value"]):
                    conflicts.append({"url": url, "field": f, "a": vals[0], "b": x})
                    break
    # a weak reference (Laya, the page's JSON-LD) proven wrong by screenshots / the endpoint on a field of this site
    # is not used for that field: Laya's ex-VAT or cheapest-variant prices, related-item SKUs ...
    weak_bad = {"laya": [], "page data": []}
    for f in sorted(covered):
        for weak in weak_bad:
            g = [r["weak_vs_strong"][weak] for r in recs if r["field"] == f and weak in r.get("weak_vs_strong", {})]
            bad = sum(1 for x in g if not x)
            if bad >= 2 and bad >= 0.3 * len(g):
                weak_bad[weak].append(f)
    unreliable = weak_bad["laya"]
    junk = _laya_junk(samples, verdicts, req_conf)
    req_rows = [r for r in req_rows if not (r["evidence"] == "laya" and (r["field"] in junk or r["field"] in unreliable))]
    req_rows = [r for r in req_rows if not (r["evidence"].startswith("page data") and r["field"] in weak_bad["page data"])]
    for r in recs:
        _judge(r, weak_bad)
    judged = [r for r in recs if r["ref"]]
    agreed = sum(1 for r in judged if r["ok"])
    failures = [{"kind": "disagree", **{k: r[k] for k in ("url", "field", "parser", "expected", "ref", "used")}}
                for r in judged if not r["ok"]]
    req_stats = {}
    for r in req_rows:
        st = req_stats.setdefault(r["field"], [0, 0])
        st[1] += 1
        st[0] += r["filled"]
        if not r["filled"]:
            failures.append({"kind": "required_missing", "url": r["url"], "field": r["field"],
                             "evidence": r["evidence"], "value": r["value"]})
    for c in conflicts:
        failures.append({"kind": "conflict", "url": c["url"], "field": c["field"],
                         "sources": {c["a"]["source"]: c["a"]["value"], c["b"]["source"]: c["b"]["value"]}})
    ep_recs = [r for r in recs if r["ref"] == "endpoint"]
    vis = _visual_summary(outputs, verdicts, visual_pages or [], req, kinds)
    rates = {}
    for r in judged:
        st = rates.setdefault(r["field"], [0, 0])
        st[1] += 1
        st[0] += r["ok"]
    n = len(outputs)
    live = {}
    for r in recs:
        if "laya_live" in r:
            x = live.setdefault(r["field"], [0, 0])
            x[1] += 1
            x[0] += r["laya_live"]
    rep = {"n": n, "n_excluded": len(samples) - n, "agreement": agreed / len(judged) if judged else 0.0,
           "judged": len(judged), "by_ref": _by_ref(judged),
           "coverage": laya_conf_cov / laya_conf_all if laya_conf_all else 1.0,
           "required": req_stats, "conflicts": len(conflicts), "multi_source_values": multi,
           "endpoint": {"pages": len([u for u in endpoint if u not in excluded]), "judged": len(ep_recs),
                        "agree": sum(1 for r in ep_recs if r["ok"])},
           "visual": vis, "laya_unreliable": unreliable, "laya_junk": sorted(junk),
           "page_data_unreliable": weak_bad["page data"], "laya_live": live,
           "mean_overlap": sum(ovs) / len(ovs) if ovs else 1.0, "field_rates": rates,
           "failures": failures, "outputs": outputs}
    rep["why"] = reasons(rep, s, samples_total=len(samples))
    rep["accepted"] = not rep["why"]
    return rep


def _judge(r, weak_bad):
    """The best usable reference judges the value: screenshot > endpoint > page data > Laya."""
    for ref in ("screenshot", "endpoint", "page data", "laya"):
        x = r["refs"].get(ref)
        if x is None or (ref == "laya" and r["field"] in weak_bad["laya"]) or (ref == "page data" and r["field"] in weak_bad["page data"]):
            continue
        r.update(ref=ref, expected=x[0], ok=bool(x[1]))
        return
    r.update(ref=None, expected=None, ok=None)


def monitor_skip(rep, min_judged=3, min_agree=0.7):
    """Fields a live check should not compare with Laya: proven wrong by the build's strong references, or (for a
    parser that passed every check) Laya disagreeing with it on most pages, so that checks would only raise false
    alarms. Those fields stay watched by the cross-check of their own sources."""
    out = set(rep.get("laya_unreliable") or [])
    for f, (a, t) in (rep.get("laya_live") or {}).items():
        if t >= min_judged and a / t < min_agree:
            out.add(f)
    return sorted(out)


def _by_ref(judged):
    out = {}
    for r in judged:
        x = out.setdefault(r["ref"], [0, 0])
        x[1] += 1
        x[0] += r["ok"]
    return out


def _laya_junk(samples, verdicts, req_conf):
    """Fields where Laya was confident on a screenshot page that, per the verdict, shows no such value (every time)."""
    seen = {}
    by_url = {x["url"]: x for x in samples}
    for (url, f), v in verdicts.items():
        smp = by_url.get(url)
        if not smp:
            continue
        lv, c = (smp.get("laya") or {}).get(f), (smp.get("conf") or {}).get(f) or 0
        if empty(lv) or c < req_conf:
            continue
        no_value = v.get("verdict") == "ok" and empty(v.get("value"))
        x = seen.setdefault(f, [0, 0])
        x[0] += no_value
        x[1] += 1
    return {f for f, (j, t) in seen.items() if t and j == t}


def _visual_summary(outputs, verdicts, visual_pages, req, kinds):
    """Verdict counts for the current values on the screenshot pages; stale = a value with no verdict yet."""
    out = {"pages": len(visual_pages), "ok": 0, "wrong": 0, "missing": 0, "missing_optional": 0, "not_shown": 0,
           "stale": 0, "judged": 0, "share": None}
    by_url = {o["url"]: o for o in outputs}
    blocking = set(req)
    for u in visual_pages:
        o = by_url.get(u)
        if not o:
            continue
        for f in kinds:
            a = o["data"].get(f)
            v = verdicts.get((u, f))
            if v is None:
                if not empty(a) or f in blocking:
                    out["stale"] += 1
                continue
            if _vkey(v.get("value")) != _vkey(a):
                out["stale"] += 1
                continue
            vd = v.get("verdict")
            if vd == "missing" and f not in blocking:
                out["missing_optional"] += 1
            elif vd in out:
                out[vd] += 1
    out["judged"] = out["ok"] + out["wrong"] + out["missing"]
    out["share"] = out["ok"] / out["judged"] if out["judged"] else None
    return out


def reasons(rep, s, samples_total=None):
    """Why a report is not accepted ([] = accepted)."""
    why = []
    if rep["judged"] == 0:
        why.append("nothing could be judged")
    elif rep["agreement"] < s["AGREEMENT_ACCEPT"]:
        why.append(f"agreement {rep['agreement']:.0%} < {s['AGREEMENT_ACCEPT']:.0%}")
    if s.get("AGREEMENT_SCOPE", "covered") == "covered" and rep["coverage"] < s["COVERAGE_MIN"]:
        why.append(f"coverage {rep['coverage']:.0%} < {s['COVERAGE_MIN']:.0%}")
    for f, (a, t) in sorted(rep["required"].items()):
        if t and a / t < s.get("REQUIRED_FILL_MIN", 1.0):
            why.append(f"{f} empty on {t - a} of {t} pages that show it")
    if rep["multi_source_values"] and rep["conflicts"] / rep["multi_source_values"] > s.get("SOURCE_CONFLICT_MAX", 0.0):
        why.append(f"sources disagree on {rep['conflicts']} values")
    tot = samples_total or (rep["n"] + rep["n_excluded"])
    if tot and rep["n_excluded"] / tot > s.get("EXCLUDE_MAX", 0.3):
        why.append(f"{rep['n_excluded']} of {tot} samples set aside")
    v = rep["visual"]
    if v["pages"]:
        if v["stale"]:
            why.append(f"{v['stale']} values not yet judged on screenshots")
        if v["judged"] and v["share"] < s.get("VISUAL_MIN_OK", 1.0):
            why.append(f"screenshots: {v['wrong']} wrong, {v['missing']} missing of {v['judged']} judged")
    return why


def summary(rep):
    """A small, storable view of a report (no outputs, failures capped)."""
    keep = ("n", "n_excluded", "agreement", "judged", "by_ref", "coverage", "required", "conflicts",
            "multi_source_values", "endpoint", "visual", "laya_unreliable", "laya_junk", "page_data_unreliable",
            "laya_live", "mean_overlap", "why", "accepted")
    out = {k: rep.get(k) for k in keep}
    out["agreement"] = round(out["agreement"] or 0, 4)
    out["coverage"] = round(out["coverage"] or 0, 4)
    out["mean_overlap"] = round(out["mean_overlap"] or 0, 4)
    out["failures"] = rep["failures"][:30]
    out["n_failures"] = len(rep["failures"])
    return out
