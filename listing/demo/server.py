"""Listing model demo: pick a cached page or paste a live URL and see the lists the model finds on it.

  .venv\\Scripts\\python.exe -I listing\\demo\\server.py [--port 8079]   ->  http://127.0.0.1:8079/

- Pages: the 93 fresh eval pages (gold from the blind gold writers) and the learning pages (one per phase-1 eval site,
  with a per-site parser spec written by an AI model: a reference only, never training data). Live URLs are fetched through
  Scrape.do (token read with autoparser/core/secrets_env.py, never printed or logged; credits go to the ledger, set "demo").
- Engines: P2-D2-R (ship candidate, default) and D+Alearn (phase-1 winner), loaded exactly as run.py loads them.
  The later sponsored rules (ads.V3) stay off.
- The preview is the stored HTML with scripts, frames, event handlers and link targets removed, a <base href> set to the
  page URL, and a CSP header that blocks scripts; the page draws the overlays from outside (sandboxed iframe).
Writes only: its PID and log under <LISTING_OUT>\\demo\\, and ledger lines for live fetches.
"""
import argparse
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.pop("LISTING_ADS_V3", None)  # the ship candidate runs with the 09:20 sponsored rules
os.environ.pop("LISTING_EVAL", None)

import common as C  # noqa: E402
import ads  # noqa: E402
import score as S  # noqa: E402
import norm  # noqa: E402
import groups as G  # noqa: E402
import rank  # noqa: E402
import run as R  # noqa: E402
import approach_d  # noqa: E402
from spec import run_spec  # noqa: E402
from core.secrets_env import redact  # noqa: E402  (common puts autoparser/ on sys.path)

assert not ads.V3, "the demo must run with ads.V3 off"
from lxml import html as lhtml  # noqa: E402

GOLD2 = os.path.join(C.RUN, "gold2", "materialised")
GOLD2_SPECS = os.path.join(C.RUN, "gold2", "specs")
E_SPECS = os.path.join(C.OUT, "e_specs")
DEMO_OUT = os.path.join(C.OUT, "demo")
ENGINES, RANKERS = {}, {}
INDEX, LIVE, HOST_SPEC = {}, {}, {}
LOCK = threading.Lock()


# ---------- setup ----------

class _Args:
    fallback = None
    ckpt = None
    device = "cpu"
    k = 10


def load_engines():
    ENGINES["P2-D2-R"] = R.load_approach("P2-D2-R", _Args())
    a = _Args()
    a.fallback = "A-learn"
    ENGINES["D+Alearn"] = R.load_approach("D", a)  # = run.py D --fallback A-learn --name D+Alearn
    RANKERS["P2-D2-R"] = rank.load(os.path.join(C.OUT, "models", "ranker2.json"))
    RANKERS["D+Alearn"] = rank.load(os.path.join(C.OUT, "models", "ranker.json"))


def _meta(pid, sub):
    p = os.path.join(os.path.dirname(C.page_path(pid, sub)), pid + ".json")
    return C.jload(p) if os.path.exists(p) else {}


def _host(url):
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def build_index():
    summ = C.jload(os.path.join(C.OUT, "eval2_summary.json"))
    for r in summ["rows"]:
        if not r.get("usable"):
            continue
        pid = r["pid"]
        g = C.jload(os.path.join(GOLD2, pid + ".json"))
        m = S.main_list(g)
        INDEX["eval2/" + pid] = {"key": "eval2/" + pid, "set": "eval2", "pid": pid, "url": g["url"],
                                 "vertical": g.get("vertical"), "lang": g.get("lang"),
                                 "ads": sum(1 for L in g["lists"] for it in L["items"] if it["type"] == "sponsored"),
                                 "n": len(m["items"]) if m else 0}
    d = os.path.join(C.OUT, "learn_pages")
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        pid = f[:-5]
        if not os.path.exists(C.page_path(pid, "learn_pages")):
            continue
        meta = C.jload(os.path.join(d, f))
        sp = os.path.join(E_SPECS, pid + ".json")
        spec = C.jload(sp) if os.path.exists(sp) else None
        if spec and not spec.get("unusable"):
            HOST_SPEC[_host(meta["url"])] = sp
        ref = C.jload(os.path.join(C.OUT, "materialised", pid + ".json")) or {}
        m = S.main_list(ref)
        INDEX["learn/" + pid] = {"key": "learn/" + pid, "set": "learn", "pid": pid, "url": meta["url"],
                                 "vertical": meta.get("vertical"), "lang": meta.get("lang"),
                                 "ads": sum(1 for L in ref.get("lists", []) for it in L["items"] if it["type"] == "sponsored"),
                                 "n": len(m["items"]) if m else 0}


# ---------- one page ----------

def load_page(key):
    if key.startswith("live/"):
        rec = LIVE.get(key)
        if rec is None:
            raise KeyError("unknown live page (the server keeps the last 20 fetches in memory)")
        return rec["raw"], {"url": rec["url"], "vertical": "live", "lang": ""}, None
    info = INDEX.get(key)
    if info is None:
        raise KeyError("unknown page")
    sub = "eval2_pages" if info["set"] == "eval2" else "learn_pages"
    raw, meta = C.load_page(info["pid"], sub)
    gold = C.jload(os.path.join(GOLD2, info["pid"] + ".json")) if info["set"] == "eval2" else None
    return raw, meta, gold


def make_D(raw):
    D = S.Doc.__new__(S.Doc)
    D.doc = C.parse_doc(raw)
    D.lm = C.by_lid(D.doc)
    D._sig = {}
    return D


def view_lists(out, url):
    lists = []
    for L in out.get("lists", []):
        items = []
        for j, it in enumerate(L.get("items", []), 1):
            f = {k: str(v)[:300] for k, v in (it.get("fields") or {}).items() if v not in (None, "")}
            cur, derived = f.get("currency"), False
            if not cur and f.get("price"):
                cur, derived = norm.normalize("currency", f["price"], url), True
            items.append({"lid": it.get("lid"), "pos": it.get("position") or j, "type": it.get("type") or "organic",
                          "fields": f, "currency": cur, "currency_derived": derived})
        c = L.get("container") or {}
        lists.append({"role": L.get("role"), "lid": c.get("lid"), "xpath": c.get("xpath"), "block_cue": L.get("block_cue"),
                      "items": items})
    return lists


def _title(it):
    f = it.get("fields") or {}
    return str(f.get("title") or f.get("url") or "")[:140]


def diff(pred, ref, D):
    pm, gm = S.main_list(pred), S.main_list(ref)
    P = [it["lid"] for it in pm["items"]] if pm else []
    Gl = [it["lid"] for it in gm["items"]] if gm else []
    pairs = S.match(D, P, Gl)
    mp, mg = {p for p, _ in pairs}, {g for _, g in pairs}
    out = {"n_pred": len(P), "n_ref": len(Gl), "matched": len(pairs),
           "missing": [{"lid": Gl[g], "pos": g + 1, "type": gm["items"][g].get("type", "organic"), "title": _title(gm["items"][g])}
                       for g in range(len(Gl)) if g not in mg],
           "extra": [{"lid": P[p], "pos": p + 1, "type": pm["items"][p].get("type", "organic"), "title": _title(pm["items"][p])}
                     for p in range(len(P)) if p not in mp],
           "wrong_type": [{"lid": P[p], "pos": p + 1, "pred": pm["items"][p].get("type", "organic"),
                           "ref": gm["items"][g].get("type", "organic"), "title": _title(pm["items"][p])}
                          for p, g in pairs if pm["items"][p].get("type", "organic") != gm["items"][g].get("type", "organic")]}
    rs = [(it["lid"], _title(it)) for L in ref.get("lists", []) for it in L["items"] if it.get("type") == "sponsored"]
    ps = [(it["lid"], _title(it)) for L in pred.get("lists", []) for it in L.get("items", []) if it.get("type") == "sponsored"]
    sp = S.match(D, [x[0] for x in ps], [x[0] for x in rs])
    sp_p, sp_r = {p for p, _ in sp}, {g for _, g in sp}
    out["ads"] = {"ref": len(rs), "pred": len(ps), "matched": len(sp),
                  "missed": [{"lid": rs[g][0], "title": rs[g][1]} for g in range(len(rs)) if g not in sp_r],
                  "false": [{"lid": ps[p][0], "title": ps[p][1]} for p in range(len(ps)) if p not in sp_p]}
    return out


def score_line(row):
    f = row.get("fields", {})
    core = [f[k] for k in S.CORE if k in f]
    tp, fp, fn = sum(v[0] for v in core), sum(v[1] for v in core), sum(v[2] for v in core)
    p, r = (tp / (tp + fp) if tp + fp else 0), (tp / (tp + fn) if tp + fn else 0)
    return {"boundary": bool(row["boundary"]), "tp": row["tp"], "n_pred": row["n_pred"], "n_ref": row["n_gold"],
            "item_p": round(row["tp"] / row["n_pred"], 3) if row["n_pred"] else None,
            "item_r": round(row["tp"] / row["n_gold"], 3) if row["n_gold"] else None,
            "exact": bool(row["exact_items"]), "exact_typed": bool(row["exact_typed"]),
            "type_acc": round(row["type_ok"] / row["type_n"], 3) if row["type_n"] else None,
            "sp_tp": row["sp_tp"], "sp_pred": row["sp_pred"], "sp_ref": row["sp_gold"],
            "core_f1": round(2 * p * r / (p + r), 3) if p + r else None}


def ref_from_parser(out, url, meta):
    m = {"url": url, "vertical": meta.get("vertical") or "", "lang": meta.get("lang") or "", "entity": out.get("entity"),
         "lists": out.get("lists", [])}
    for L in m["lists"]:
        for it in L["items"]:
            it.setdefault("type", "organic")
            it["fields_norm"] = {k: norm.normalize(k, v, url) for k, v in (it.get("fields") or {}).items()}
    return m


def spec_fields(spec):
    for L in spec.get("lists", []):
        if L.get("role") == "main":
            f = set(L.get("fields", {}))
            if "price" in f:
                f.add("currency")
            return {x for x in f if x in norm.KIND}
    return set()


def path_info(engine, raw, url, out):
    doc = C.parse_doc(raw)
    gs = G.candidate_groups(doc, url)
    info = {"groups": len(gs)}
    if out.get("d_used"):
        if engine == "P2-D2-R":  # p2 ranks the groups before asking D (approach_d.best_list compares against them)
            for g in gs:
                g.score = RANKERS[engine](g.feats)
            gs.sort(key=lambda g: -g.score)
        b = approach_d.best_list(raw, url, doc, gs)
        if b is not None:
            _, L, al = b
            info.update(path="embedded data", source=L["source"], aligned=len(al), records=len(L["records"]),
                        confidence=round(len(al) / max(1, len(L["records"])), 2),
                        conf_note="share of the page's data records matched to cards on the page")
        else:
            info.update(path="embedded data", confidence=None, conf_note="")
        return info
    if not gs:
        info.update(path="none", confidence=None, conf_note="no repeated groups on the page")
        return info
    s = [RANKERS[engine](g.feats) for g in gs]
    mx = max(s)
    e = [math.exp(x - mx) for x in s]
    info.update(path="ranker", confidence=round(max(e) / sum(e), 2),
                conf_note=f"ranker softmax share of the top repeated group among {len(gs)} candidates")
    return info


def stored_same(info, engine, out):
    if not info or info["set"] != "eval2":
        return None
    p = os.path.join(C.OUT, "preds_eval2", engine, info["pid"] + ".json")
    if not os.path.exists(p):
        return None
    st = C.jload(p)
    sig = lambda o: [(L.get("role"), [(it.get("lid"), it.get("type")) for it in L.get("items", [])]) for L in o.get("lists", [])]
    return sig(st) == sig(out)


def run_page(key, engine):
    raw, meta, gold = load_page(key)
    url = meta["url"]
    entity = meta.get("entity", "generic")  # as run.py: the seed's entity hint, else generic
    with LOCK:
        t0 = time.perf_counter()
        doc = C.parse_doc(raw)
        out = ENGINES[engine](raw, url, entity, doc)
        ms = round((time.perf_counter() - t0) * 1000)
        info = path_info(engine, raw, url, out)
    D = make_D(raw)
    res = {"key": key, "url": url, "vertical": meta.get("vertical"), "lang": meta.get("lang"), "engine": engine,
           "entity": entity, "ms": ms, "path": info, "lists": view_lists(out, url), "gold": None, "persite": None,
           "stored_same": stored_same(INDEX.get(key), engine, out)}
    if gold is not None:
        row = S.score_page(INDEX[key]["pid"], out, D=D, gold=gold, spec_dir=GOLD2_SPECS)
        res["gold"] = {"scores": score_line(row), "diff": diff(out, gold, D)}
    info_ = INDEX.get(key)
    sp = os.path.join(E_SPECS, info_["pid"] + ".json") if info_ and info_["set"] == "learn" else HOST_SPEC.get(_host(url))
    if sp and os.path.exists(sp):
        spec = C.jload(sp)
        if not spec.get("unusable"):
            t0 = time.perf_counter()
            pout = run_spec(C.parse_doc(raw), spec, url)
            pms = round((time.perf_counter() - t0) * 1000)
            ps = {"spec": os.path.basename(sp), "ms": pms, "lists": view_lists(pout, url)}
            if gold is not None:  # both against the gold
                row = S.score_page(INDEX[key]["pid"], pout, D=D, gold=gold, spec_dir=GOLD2_SPECS)
                ps.update(ref="gold", scores=score_line(row), diff=diff(pout, gold, D))
            else:  # the parser is the reference: the model against it
                ref = ref_from_parser(pout, url, meta)
                row = S.score_page(key, out, D=D, gold=ref, fields=spec_fields(spec))
                ps.update(ref="parser", scores=score_line(row), diff=diff(out, ref, D))
            res["persite"] = ps
    return res


# ---------- preview ----------

DROP = "//script|//noscript|//object|//embed|//applet|//base|//meta[@http-equiv]|//link[@rel='modulepreload']" \
       "|//link[@rel='preload' and @as='script']|//template"
LAZY = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-srcset-src")
PREVIEW_CSP = ("script-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; worker-src 'none'; "
               "form-action 'none'; connect-src 'none'")


def preview_html(raw, url):
    doc = C.parse_doc(raw)  # same lids as the engines see
    for el in doc.xpath(DROP):
        el.drop_tree()
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag.lower() == "link":  # stylesheets a script would have switched on (preload as=style, media=print + onload)
            if "preload" in (el.get("rel") or "").lower() and (el.get("as") or "").lower() == "style":
                el.set("rel", "stylesheet")
            if (el.get("media") or "").lower() == "print" and "media" in (el.get("onload") or ""):
                el.set("media", "all")
        for k in list(el.attrib):
            v = el.attrib[k]
            if k.lower().startswith("on") or "javascript:" in v[:30].lower().replace(" ", ""):
                del el.attrib[k]
        tag = el.tag.lower()
        if tag in ("a", "area"):
            if "href" in el.attrib:
                el.set("data-href", el.attrib.pop("href"))
            el.attrib.pop("target", None)
        elif tag == "form":
            el.attrib.pop("action", None)
        elif tag in ("iframe", "frame"):
            el.set("src", "about:blank")
            el.attrib.pop("srcdoc", None)
        elif tag in ("img", "source"):
            src = el.get("src") or ""
            if tag == "img" and (not src or src.startswith("data:")):
                for k in LAZY:
                    if el.get(k) and not el.get(k).startswith("data:"):
                        el.set("src", el.get(k))
                        break
            if not el.get("srcset") and el.get("data-srcset"):
                el.set("srcset", el.get("data-srcset"))
    head = doc.find("head")
    if head is None:
        head = lhtml.Element("head")
        doc.insert(0, head)
    style = lhtml.Element("style")
    style.text = "html,body{opacity:1!important;visibility:visible!important}"
    base = lhtml.Element("base")
    base.set("href", url)
    meta = lhtml.Element("meta")
    meta.set("charset", "utf-8")
    for i, e in enumerate((meta, base, style)):
        head.insert(i, e)
    return "<!DOCTYPE html>\n" + lhtml.tostring(doc, encoding="unicode", method="html")


# ---------- live fetch ----------

def live_fetch(url, render):
    import fetch
    if not re.match(r"^https?://[^\s/]+", url or ""):
        return {"error": "enter a full http(s) URL"}
    params = {"render": "true"} if render else {}
    status, body, cost, err, secs = fetch.call(url, params)
    C.ledger_add("scrapedo", url, cost, level="render" if render else "plain", status=status, err=err, secs=round(secs, 1),
                 set="demo")
    if status != 200 or not body:
        return {"error": redact(f"fetch failed: status {status} {err or ''}".strip()), "status": status, "cost": cost}
    key = f"live/{int(time.time() * 1000)}"
    LIVE[key] = {"raw": body, "url": url, "status": status, "cost": cost, "render": render, "secs": round(secs, 1)}
    while len(LIVE) > 20:
        LIVE.pop(next(iter(LIVE)))
    return {"key": key, "url": url, "status": status, "cost": cost, "secs": round(secs, 1), "render": render,
            "bytes": len(body)}


# ---------- http ----------

class H(BaseHTTPRequestHandler):
    server_version = "listing-demo"

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def log_message(self, fmt, *args):
        sys.stderr.write(redact("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args)))

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/pages":
                return self._json({"pages": list(INDEX.values()), "engines": list(ENGINES), "persite_hosts": sorted(HOST_SPEC)})
            if u.path == "/api/run":
                eng = q.get("engine", "P2-D2-R")
                if eng not in ENGINES:
                    return self._json({"error": "unknown engine"}, 400)
                return self._json(run_page(q.get("key", ""), eng))
            if u.path == "/preview":
                raw, meta, _ = load_page(q.get("key", ""))
                return self._send(200, preview_html(raw, meta["url"]), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": PREVIEW_CSP})
            return self._json({"error": "not found"}, 404)
        except KeyError as e:
            return self._json({"error": str(e)}, 404)
        except Exception:  # noqa
            sys.stderr.write(redact(traceback.format_exc()))
            return self._json({"error": redact(traceback.format_exc().strip().splitlines()[-1])}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 100000)) or b"{}")
            if u.path == "/api/fetch":
                return self._json(live_fetch(str(body.get("url", "")).strip(), bool(body.get("render"))))
            return self._json({"error": "not found"}, 404)
        except Exception:  # noqa
            sys.stderr.write(redact(traceback.format_exc()))
            return self._json({"error": redact(traceback.format_exc().strip().splitlines()[-1])}, 500)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8079)
    ap.add_argument("--log", default=os.path.join(DEMO_OUT, "server.log"))
    a = ap.parse_args()
    os.makedirs(DEMO_OUT, exist_ok=True)
    if a.log != "-":
        sys.stdout = sys.stderr = open(a.log, "a", encoding="utf-8", buffering=1)
    with open(os.path.join(DEMO_OUT, "server.pid"), "w") as f:
        f.write(str(os.getpid()))
    t0 = time.time()
    load_engines()
    build_index()
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()}: {len(INDEX)} pages, engines {list(ENGINES)}, "
          f"per-site specs for {len(HOST_SPEC)} hosts, ads.V3={ads.V3}, ready in {time.time() - t0:.1f}s, "
          f"http://127.0.0.1:{a.port}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
