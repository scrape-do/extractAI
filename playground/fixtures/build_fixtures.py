"""Build the mock-mode fixtures from real stored data (run once; the output files are what --mock plays).

  python playground/fixtures/build_fixtures.py

Sources (read only):
  - field values, confidences, sources and timings: autoparser/data/autoparser.db (outputs, requests): Laya's answers on
    real pages of three real sites (cecotec.es and lucardi.nl products, junehomes.com rentals)
  - the options per field: the picked value from that stored answer plus the other candidates found in the stored page
    (autoparser/data/cache/<sha1(url)>.html.gz); option scores = the stored confidence for the pick, the rest of the
    probability spread over the alternatives (the live mode gives the model's own option scores)
  - router scores: the served page-type router's answers (17:08 model, probabilities over its 12 classes) on H1 pages of
    the same class (the router round's outputs under SCRAPE_AI_RUN, training data that is not in the repo:
    training/2026-12-router/results/q/out/m2-mass4-nocue-s1)
  - parser specs, check reports and writer attempts: the parsers and jobs of those three sites (autoparser.db), the
    attempt numbers (tokens, cost) from real writer.validated events (autoparser/data/events.jsonl); the
    writer.start events name the default writer (provider local, qwen3.5-27b), which the fixture illustrates
  - screenshots: the outlined screenshots of the two product sites' build jobs (autoparser/data/shots/)
Story (the shape of real autoparser runs): 42 requests, round-robin over the three sites, N_LEARN 6, K_START 3, ladder
[2, 3, 5, 10], one good check moves K up a rung; a parser is written per site, K climbs on cecotec.es; lucardi.nl's v1
fails a check (the price block moved after a template change), a repair writes v2, K restarts at the bottom rung.
Agent names, phone numbers and e-mails are dropped from every real-estate page.
"""
import gzip
import hashlib
import html as htmlmod
import json
import os
import re
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DB = os.path.join(ROOT, "autoparser", "data", "autoparser.db")
CACHE = os.path.join(ROOT, "autoparser", "data", "cache")
SHOTS = os.path.join(ROOT, "autoparser", "data", "shots")
EVENTS = os.path.join(ROOT, "autoparser", "data", "events.jsonl")
RT = os.path.join(os.environ.get("SCRAPE_AI_RUN") or "SCRAPE_AI_RUN-not-set", "training", "2026-12-router")
ROUTER_ANS = os.path.join(RT, "results", "q", "out", "m2-mass4-nocue-s1", "answers.jsonl")
ROUTER_KEY = os.path.join(RT, "rows", "h1_key.jsonl")
OUT_RUN = os.path.join(HERE, "run_demo.jsonl")
OUT_PARSE = os.path.join(HERE, "parse_samples.json")
OUT_SHOTS = os.path.join(HERE, "shots")

N_LEARN, K_START, K_LADDER, K_AFTER_REPAIR, GOOD_UP = 6, 3, [2, 3, 5, 10], 2, 1
SITES = [  # key, host, page type, requests, story
    ("cecotec.es|ecommerce_product|/*", "cecotec.es", "ecommerce_product", 17, "climb"),
    ("lucardi.nl|ecommerce_product|/*", "lucardi.nl", "ecommerce_product", 15, "repair"),
    ("junehomes.com|real_estate_listing|/*", "junehomes.com", "real_estate_listing", 10, "steady"),
]
PRIVATE = re.compile(r"agent|phone|email|broker|contact|realtor", re.I)
RUN_ID = "demo-0001"


def conn():
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def page_html(url):
    p = os.path.join(CACHE, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".html.gz")
    if not os.path.exists(p):
        return None
    with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def clean(v, cap=420):
    if isinstance(v, str):
        v = v.replace("\ufffd", "'").strip()
        if len(v) > cap:
            v = v[:cap].rstrip() + "..."
    elif isinstance(v, list):
        v = [clean(x, 120) for x in v[:12]]
    return v


def text_of(fragment):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


PRICE_RX = re.compile(r"(?:€|\$|£)\s?\d{1,4}(?:[.,]\d{3})*(?:[.,]\d{2})?|\d{1,4}(?:[.,]\d{3})*(?:[.,]\d{2})\s?(?:€|EUR|USD)")


def mine(html, field, kind_hint):
    """Other values the page offers for one field (real strings from the stored page)."""
    if not html:
        return []
    out = []
    low = field.lower()
    if low in ("title",):
        for rx in (r"<title[^>]*>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>", r'property="og:title"\s+content="([^"]+)"',
                   r"<h2[^>]*>(.*?)</h2>"):
            for m in re.finditer(rx, html, re.I | re.S):
                t = text_of(m.group(1))
                if 3 < len(t) < 160:
                    out.append(t)
                if len(out) > 6:
                    break
    elif low in ("price", "original_price"):
        body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.I | re.S)
        for m in PRICE_RX.finditer(text_of(body)):
            out.append(m.group(0).strip())
            if len(out) > 12:
                break
    elif low == "brand":
        for rx in (r'property="og:site_name"\s+content="([^"]+)"', r'"brand"\s*:\s*\{[^}]*"name"\s*:\s*"([^"]+)"',
                   r'"brand"\s*:\s*"([^"]+)"'):
            out += [text_of(m.group(1)) for m in re.finditer(rx, html, re.I)][:3]
    elif low == "sku":
        out += [m.group(1) for m in re.finditer(r'"(?:sku|mpn|gtin13|productID)"\s*:\s*"([^"]{3,40})"', html)][:4]
    elif low == "description":
        out += [text_of(m.group(1))[:200] for m in re.finditer(r'name="description"\s+content="([^"]+)"', html, re.I)][:2]
    elif low == "image":
        out += [m.group(1) for m in re.finditer(r'<img[^>]+src="(https?://[^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"', html, re.I)][:4]
    elif low in ("bedrooms", "bathrooms"):
        word = "bed" if low == "bedrooms" else "bath"
        out += [m.group(1) for m in re.finditer(r"(\d+(?:\.\d)?)\s*" + word, text_of(html), re.I)][:4]
    elif low == "area":
        out += [m.group(0) for m in re.finditer(r"\d[\d,.]*\s*(?:sq\.?\s?ft|ft²|m²|sqft)", text_of(html), re.I)][:4]
    elif low == "address":
        out += [text_of(m.group(1)) for m in re.finditer(r'"streetAddress"\s*:\s*"([^"]+)"', html)][:2]
    elif low in ("rating", "review_count"):
        k = "ratingValue" if low == "rating" else "reviewCount"
        out += [m.group(1) for m in re.finditer(r'"' + k + r'"\s*:\s*"?([\d.]+)', html)][:3]
    elif low == "breadcrumbs":
        names = [text_of(m.group(1)) for m in re.finditer(r'"name"\s*:\s*"([^"]{2,40})"', html)][:6]
        if names:
            out.append(names)
    return out


def options_for(name, value, conf, html):
    """[{value, score}]: the pick first (its stored confidence), then up to three other real values from the page."""
    if isinstance(value, bool) or (value is None and name in ("in_stock",)):
        p = conf if conf is not None else 0.5
        pv = bool(value) if value is not None else True
        return [{"value": pv, "score": round(0.5 + p / 2, 4)}, {"value": not pv, "score": round(0.5 - p / 2, 4)}]
    seen, alts = {json.dumps(value, ensure_ascii=False, default=str)}, []
    for v in mine(html, name, None):
        v = clean(v, 200)
        j = json.dumps(v, ensure_ascii=False, default=str)
        if v in (None, "", []) or j in seen:
            continue
        seen.add(j)
        alts.append(v)
        if len(alts) >= 3:
            break
    if value is None:
        top = [{"value": None, "score": 0.62}]
        rest = 0.38
    else:
        c = conf if isinstance(conf, (int, float)) else 0.9
        c = min(c, 0.962) if alts else c  # a value read from markup has confidence 1.0; the options still share a little
        top = [{"value": clean(value), "score": round(c, 4)}]
        rest = max(0.0, 1 - c)
    shares = [0.6, 0.28, 0.12][:len(alts)]
    tot = sum(shares) or 1
    return top + [{"value": v, "score": round(rest * s / tot, 4)} for v, s in zip(alts, shares)]


def router_vectors():
    key = {}
    with open(ROUTER_KEY, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            key[r["id"]] = r["expected"]["page_type"]
    by = {}
    with open(ROUTER_ANS, encoding="utf-8") as f:
        for line in f:
            a = json.loads(line)
            exp = key.get(a["id"])
            ans = a["answers"]["page_type"]
            if exp and ans.get("choice") == exp and ans.get("probabilities"):
                by.setdefault(exp, []).append({k: round(v, 4) for k, v in ans["probabilities"].items()})
    return by


def real_attempts():
    """Real writer attempt numbers (writer.validated events): tokens, cost, agreement."""
    out = []
    with open(EVENTS, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"writer.validated"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("cost_usd") and e.get("tokens_in"):
                out.append({x: e.get(x) for x in ("agreement", "coverage", "checked", "mean_overlap", "failures", "ok",
                                                  "cost_usd", "tokens_in", "tokens_out")})
            if len(out) > 60:
                break
    return out


def site_rows(c, key, n):
    rows = c.execute("SELECT r.id, r.url, r.fetch_ms, r.laya_ms, o.data, o.confidence FROM requests r JOIN outputs o ON "
                     "o.request_id = r.id AND o.source = 'laya' WHERE r.key = ? AND r.laya_ms IS NOT NULL ORDER BY r.id",
                     (key,)).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["url"] in seen:
            continue
        html = page_html(r["url"])
        if html is None:
            continue
        seen.add(r["url"])
        out.append((r, html))
        if len(out) >= n:
            break
    return out


def spec_of(c, key):
    p = c.execute("SELECT spec FROM parsers WHERE key = ? ORDER BY version DESC", (key,)).fetchone()
    return json.loads(p["spec"])


def source_labels(spec):
    out = {}
    for n, r in spec["fields"].items():
        labs = []
        for s in (r.get("sources") or [])[:3]:
            t = s.get("type") or "dom"
            if t == "jsonld":
                labs.append(f"jsonld: {s.get('path')}")
            elif t == "meta":
                labs.append(f"meta: {s.get('name')}")
            else:
                xp = (s.get("xpath") or s.get("css") or [""])[0]
                labs.append(f"{t}: {xp}"[:140])
        out[n] = labs
    return out


def main():
    c = conn()
    vec = router_vectors()
    attempts = real_attempts()
    if os.path.isdir(OUT_SHOTS):
        shutil.rmtree(OUT_SHOTS)
    os.makedirs(OUT_SHOTS, exist_ok=True)
    data = {}
    for key, host, pt, n, story in SITES:
        rows = site_rows(c, key, n)
        if len(rows) < n:
            sys.exit(f"{host}: only {len(rows)} cached pages")
        spec = spec_of(c, key)
        job = c.execute("SELECT id, checks, backend FROM jobs WHERE key = ? AND status = 'ok' ORDER BY id DESC",
                        (key,)).fetchone()
        reqs = []
        for i, (r, html) in enumerate(rows):
            d = json.loads(r["data"])
            cf = json.loads(r["confidence"] or "{}")
            fields = []
            for name, v in d.items():
                if PRIVATE.search(name):
                    continue
                conf = cf.get(name)
                fields.append({"name": name, "value": clean(v), "confidence": conf,
                               "source": "laya" if v is not None else None,
                               "options": options_for(name, v, conf, html)})
            pool = vec.get(pt) or [{}]
            scores = pool[(i * 7 + len(host)) % len(pool)]
            reqs.append({"url": r["url"], "fetch_ms": r["fetch_ms"], "laya_ms": r["laya_ms"], "bytes": len(html),
                         "fields": fields, "router": scores})
        shots = []
        jd = os.path.join(SHOTS, f"{host}_{pt}", f"job{job['id']}")
        if pt == "ecommerce_product" and os.path.isdir(jd):
            for letter in "ABC":
                src = os.path.join(jd, f"{letter}-a1-t1.png")
                if os.path.exists(src):
                    dst = os.path.join(OUT_SHOTS, f"{host.replace('.', '_')}_{letter}.png")
                    shutil.copyfile(src, dst)
                    shots.append({"letter": letter, "file": os.path.basename(dst),
                                  "page_url": next((p["url"] for p in (spec.get("visual") or {}).get("pages") or []
                                                    if p.get("letter") == letter), None)})
        checks = json.loads(job["checks"]) if job["checks"] else {}
        backend = json.loads(job["backend"]) if job["backend"] else {}
        data[key] = {"host": host, "page_type": pt, "story": story, "requests": reqs, "spec_fields": list(spec["fields"]),
                     "sources": source_labels(spec), "checks": checks, "backend": backend, "shots": shots}
    events = story_events(data, attempts)
    with open(OUT_RUN, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    samples = []
    for key, s in data.items():
        for r in s["requests"][:4]:
            samples.append(parse_body(s, r, key))
    with open(OUT_PARSE, "w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False, indent=1)
    print(f"{len(events)} events, {sum(len(s['requests']) for s in data.values())} requests -> {OUT_RUN}")
    print(f"{len(samples)} parse samples -> {OUT_PARSE}; shots: {sorted(os.listdir(OUT_SHOTS))}")


def parse_body(site, r, key, route="laya", rid=None):
    pt = site["page_type"]
    pick = max(r["router"], key=r["router"].get) if r["router"] else pt
    return {"request_id": rid or f"p-{hashlib.sha1(r['url'].encode()).hexdigest()[:8]}", "url": r["url"], "key": key,
            "page_type": pt, "router": {"used": True, "pick": pick, "confidence": r["router"].get(pick),
                                        "scores": r["router"]},
            "model": {"id": pt, "name": MODEL_NAMES.get(pt, pt)},
            "fields": r["fields"], "route": route,
            "timings_ms": {"fetch": r["fetch_ms"], "router": 31, "laya": r["laya_ms"], "parser": None,
                           "total": (r["fetch_ms"] or 0) + 31 + (r["laya_ms"] or 0)}}


MODEL_NAMES = {"ecommerce_product": "Product", "real_estate_listing": "Real-estate listing"}


def story_events(data, attempts):
    """The run, request by request, as the playground's event stream (t = seconds from the start)."""
    ev = []
    t = [0.0]
    rid = [0]

    def emit(type_, key, data_, request_id=None, dt=0.0):
        t[0] = round(t[0] + dt, 3)
        ev.append({"t": t[0], "type": type_, "run_id": RUN_ID, "request_id": request_id, "key": key, "data": data_})

    st = {k: {"n": 0, "stack": 0, "state": "LEARNING", "version": 0, "k": K_START, "since": 0, "streak": 0,
              "job_at": None, "job_reason": None, "laya": 0, "parser": 0, "ladder_i": 0, "repaired": False}
          for k in data}
    order = []
    for i in range(max(len(s["requests"]) for s in data.values())):
        for k, s in data.items():
            if i < len(s["requests"]):
                order.append((k, s["requests"][i]))
    att = iter(attempts * 3)
    emit("run.start", None, {"urls": [r["url"] for _, r in order], "sites": [s["host"] for s in data.values()],
                             "requests": len(order), "page_type": "auto",
                             "config": {"n_learn": N_LEARN, "k_start": K_START, "k_ladder": K_LADDER,
                                        "k_after_repair": K_AFTER_REPAIR, "good_streak_up": GOOD_UP}})
    for gi, (k, r) in enumerate(order):
        s, x = data[k], st[k]
        x["n"] += 1
        rid[0] += 1
        q = f"r{rid[0]:03d}"
        # a writer job that started earlier finishes now (jobs run beside the requests)
        if x["job_at"] is not None and gi >= x["job_at"]:
            finish_job(emit, k, s, x, att)
        emit("request.start", k, {"url": r["url"], "host": s["host"], "n": x["n"], "page_type": "auto"}, q, dt=0.35)
        emit("fetch.done", k, {"source": "replay", "ms": r["fetch_ms"], "bytes": r["bytes"], "level": "plain"}, q,
             dt=min(1.6, (r["fetch_ms"] or 1200) / 4000))
        pick = max(r["router"], key=r["router"].get)
        emit("router.scores", k, {"used": True, "pick": pick, "page_type": s["page_type"],
                                  "confidence": r["router"][pick], "scores": r["router"], "ms": 31}, q, dt=0.05)
        if x["state"] in ("ACTIVE", "DEGRADED") and x["version"]:
            x["since"] += 1
            route = "both" if x["since"] >= x["k"] else "parser"
        else:
            route = "laya"
        data_fields = {f["name"]: f["value"] for f in r["fields"]}
        conf = {f["name"]: f["confidence"] for f in r["fields"]}
        if route in ("laya", "both"):
            emit("model.options", k, {"model": s["page_type"], "name": MODEL_NAMES[s["page_type"]],
                                      "fields": [{"name": f["name"], "options": f["options"]} for f in r["fields"]]},
                 q, dt=0.08)
            emit("model.pick", k, {"model": s["page_type"], "ms": r["laya_ms"],
                                   "fields": [{"name": f["name"], "value": f["value"], "confidence": f["confidence"],
                                               "source": f["source"]} for f in r["fields"]]},
                 q, dt=(r["laya_ms"] or 240) / 1000)
            x["laya"] += 1
        if route in ("parser", "both"):
            x["parser"] += 1
        res_fields = data_fields
        if route == "parser":
            src = {n: "parser" for n in data_fields}
            ms = {"parser": 14 + (gi % 9), "laya": None}
        else:
            src = {n: ("laya" if v is not None else None) for n, v in data_fields.items()}
            ms = {"parser": 14 + (gi % 9) if route == "both" else None, "laya": r["laya_ms"]}
        if route == "both":
            check_event(emit, k, s, x, r, q, att)
        emit("result", k, {"route": route, "version": x["version"] or None, "data": res_fields, "confidence": conf,
                           "source": src, "ms": {"fetch": r["fetch_ms"], **ms}, "state": x["state"], "k": x["k"]}, q,
             dt=0.03 if route == "parser" else 0.05)
        if route in ("laya", "both") and x["state"] in ("LEARNING", "BUILDING", "REPAIRING", "ACTIVE", "DEGRADED"):
            x["stack"] = min(40, x["stack"] + 1)
            emit("stack.update", k, {"n": x["stack"], "n_learn": N_LEARN, "state": x["state"]}, q, dt=0.02)
        if x["state"] == "LEARNING" and x["stack"] >= N_LEARN and x["job_at"] is None:
            start_job(emit, k, s, x, "create", gi)
    for k, x in st.items():  # jobs still running at the end finish (the run's last seconds)
        if x["job_at"] is not None:
            finish_job(emit, k, data[k], x, att)
    laya_n = sum(x["laya"] for x in st.values())
    parser_n = sum(x["parser"] for x in st.values())
    only_parser = len(order) - laya_n
    emit("run.done", None, {"requests": len(order), "laya": laya_n, "parser": parser_n,
                            "saved_pct": round(100 * only_parser / len(order), 1)}, None, dt=0.5)
    return ev


def start_job(emit, k, s, x, reason, gi, bad=None):
    x["job_reason"] = reason
    x["state"] = "BUILDING" if reason == "create" else "REPAIRING"
    x["job_at"] = gi + 5  # about five requests later (the writer works while Laya keeps serving)
    emit("writer.start", k, {"reason": reason, "samples": x["stack"], "provider": "local",
                             "model": "qwen3.5-27b", "skill": "parser-writer", "version": x["version"],
                             "state": x["state"], **({"failing_fields": bad} if bad else {})}, None, dt=0.05)


def finish_job(emit, k, s, x, att):
    reason = x["job_reason"]
    fields = s["spec_fields"]
    ck = s["checks"]
    attempts = 2 if (reason == "create" and s["story"] == "repair") else 1
    cost = 0.0
    for a in range(1, attempts + 1):
        real = next(att)
        ok = a == attempts
        agreement = ck.get("agreement", 0.95) if ok else round(min(0.84, real["agreement"] or 0.8), 4)
        cost += real["cost_usd"]
        emit("writer.attempt", k, {"attempt": a, "reason": reason, "fields": fields, "agreement": agreement,
                                   "coverage": ck.get("coverage"), "checked": ck.get("n"), "ok": ok,
                                   "tokens_in": real["tokens_in"], "tokens_out": real["tokens_out"],
                                   "cost_usd": real["cost_usd"],
                                   **({} if ok else {"why": ["agreement 0.84 under 0.85 on 8 samples: price read from "
                                                             "the struck-through block on 2 pages"]})}, None, dt=3.2)
        if not ok:
            continue
        emit("check.result", k, {"check": "samples", "ok": True, "n": ck.get("n"), "agreement": ck.get("agreement"),
                                 "required": ck.get("required"), "conflicts": ck.get("conflicts", 0),
                                 "by_ref": ck.get("by_ref")}, None, dt=0.6)
        vis = ck.get("visual") or {}
        for sh in s["shots"]:
            emit("shot.ready", k, {"url": f"/pg/shots/demo/{sh['file']}", "page_url": sh["page_url"],
                                   "letter": sh["letter"], "outlined": fields, "attempt": a}, None, dt=0.9)
        emit("check.result", k, {"check": "screenshots", "ok": bool(vis.get("share", 1.0) >= 1.0),
                                 "pages": vis.get("pages"), "judged": vis.get("judged"), "ok_fields": vis.get("ok"),
                                 "wrong": vis.get("wrong"), "missing": vis.get("missing"),
                                 "share": vis.get("share")}, None, dt=1.1)
        be = s["backend"] or {}
        emit("check.result", k, {"check": "backend", "ok": None, "platform": be.get("platform"),
                                 "recipe": be.get("recipe"), "note": be.get("note") or "no endpoint recipe",
                                 "requests": be.get("requests", 0)}, None, dt=0.4)
    x["version"] += 1
    x["state"] = "ACTIVE"
    x["since"] = 0
    x["streak"] = 0
    old_k = x["k"]
    x["k"] = K_START if reason == "create" else K_AFTER_REPAIR
    x["ladder_i"] = K_LADDER.index(x["k"])
    x["job_at"] = None
    emit("writer.done", k, {"ok": True, "reason": reason, "version": x["version"], "attempts": attempts,
                            "agreement": ck.get("agreement"), "cost_usd": round(cost, 4),
                            "secs": round(9.5 + 3.2 * attempts, 1), "fields": fields,
                            "validated_on": ck.get("n")}, None, dt=0.5)
    emit("parser.active", k, {"version": x["version"], "k": x["k"], "fields": fields, "sources": s["sources"],
                              "validated_on": ck.get("n"), "reason": reason,
                              "rollback_version": x["version"] - 1 or None}, None, dt=0.1)
    if old_k != x["k"]:
        emit("k.change", k, {"frm": old_k, "to": x["k"], "why": "repaired parser starts at the bottom rung"}, None,
             dt=0.05)


def check_event(emit, k, s, x, r, q, att):
    """A K-th request: Laya re-reads the page beside the parser; overlap decides K up, down or a repair."""
    x["since"] = 0
    per = {}
    bad = []
    repair = s["story"] == "repair" and not x["repaired"] and x["version"] == 1
    for f in r["fields"]:
        if f["name"] not in s["spec_fields"] or f["value"] is None or (f["confidence"] or 0) < 0.8:
            continue
        ok = True
        pv = f["value"]
        if repair and f["name"] in ("price", "original_price", "currency", "in_stock", "image"):
            ok = False
            pv = next((o["value"] for o in f["options"][1:] if o["value"] != f["value"]), None)
            bad.append(f["name"])
        per[f["name"]] = {"parser": pv, "laya": f["value"], "ok": ok}
    judged = len(per) or 1
    ov = round(sum(1 for v in per.values() if v["ok"]) / judged, 3)
    emit("laya.check", k, {"overlap": ov, "k": x["k"], "version": x["version"], "bad": bad, "per_field": per,
                           "state": x["state"]}, q, dt=0.05)
    if repair:
        x["repaired"] = True
        old = x["k"]
        x["k"] = K_LADDER[0]
        x["state"] = "DEGRADED"
        if old != x["k"]:
            emit("k.change", k, {"frm": old, "to": x["k"], "why": f"overlap {ov:.2f}"}, q, dt=0.02)
        emit("repair.start", k, {"overlap": ov, "version": x["version"], "bad": bad}, q, dt=0.05)
        start_job(emit, k, s, x, "repair", 0, bad=bad)
        x["job_at"] = -1  # the repair finishes before the site's next request
        return
    x["streak"] += 1
    if x["streak"] >= GOOD_UP and x["ladder_i"] < len(K_LADDER) - 1:
        x["ladder_i"] += 1
        old = x["k"]
        x["k"] = K_LADDER[x["ladder_i"]]
        x["streak"] = 0
        emit("k.change", k, {"frm": old, "to": x["k"], "why": f"good check (overlap {ov:.2f}): K moves up a rung"}, q,
             dt=0.02)


if __name__ == "__main__":
    main()
