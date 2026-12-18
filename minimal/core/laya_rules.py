"""Laya writes a site's rules (LAYA_RULES, off by default; lane L, 18 Dec 2026).

After LAYA_RULES_N Laya reads of a key, the key's parser spec is induced from Laya's own answers on those pages, in
process and with no writer call, and the key's next pages are answered by the rules (core/parser_runtime.py, the
runtime every stored parser uses). Nothing is hand-written and nothing comes from training data: each rule is a path
to where Laya itself found the value on this site's live pages.

Per field of the page type, from the key's first N samples (each sample holds Laya's data, confidences, locators and
the page's HTML):
  - Laya read the value from the page's markup (locator ld:<Type>:<path>, meta:<name>, itemprop:<prop>): that path
    is the candidate (a jsonld / meta / itemprop source);
  - Laya's model picked an element (an XPath locator from candidates.locator_for): the element is found again with the
    same locator on the same page (the first node whose text gives Laya's value with the engine's own cleaner), and
    CSS candidates are written for it: its id, its stable classes, itemprop and data-* attributes, short paths from a
    stable ancestor;
  - every candidate runs on the N pages; the one that reproduces Laya's value on the most pages is kept, and only if it
    holds on at least N-1 of them (whole numbers must be equal, prices within 0.1%); otherwise the field stays with
    Laya.
The spec is then checked by checks.validate() (no screenshots; required fields are not demanded from the rules,
because a field without a rule is answered by Laya, see service._rules_fallback).
Serving (core/service.py): a key whose spec was written here is served by the rules; a field whose rule comes back
empty, and every field Laya fills on this site that has no rule, is read by Laya on that request with only those
questions asked (core/laya.parse(..., only=...)); every K-th request still runs Laya in full for the overlap check,
and a failed check repairs the rules by inducing them again from the latest samples.
"""
import json
import re

from . import laya  # noqa: F401  (puts minimal/engine on sys.path)
from . import checks, parser_runtime
from candidates import Page, clean_ws, stable_classes  # noqa: E402

MARKUP = ("ld:", "meta:", "itemprop:")
EXACT = {"year", "beds", "baths", "count", "mileage", "replies", "servings"}
SAFE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
DIGITS3 = re.compile(r"\d{3,}")
RANK = {"jsonld": 0, "meta": 1, "itemprop": 2, "dom": 3}
NAMING_ATTRS = ("itemprop", "data-testid", "data-test", "data-qa", "data-cy", "property", "name")


def empty(v):
    return parser_runtime.empty(v)


def _num(v):
    if isinstance(v, dict) and "value" in v:
        v = v["value"]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def agrees(kind, a, b):
    """Rule value vs Laya value: core/overlap.same, exact for whole-number kinds (same() allows 1%: years 2015 and
    2026 would pass), prices and other numbers within 0.1% or 0.011."""
    from . import overlap
    if empty(a) and empty(b):
        return True
    if empty(a) or empty(b):
        return False
    if a == b:  # same() calls two identical odd URLs ("https:////host/...") different
        return True
    x, y = _num(a), _num(b)
    if x is not None and y is not None:
        return round(x) == round(y) if kind in EXACT else abs(x - y) <= max(0.011, abs(y) * 0.001)
    return overlap.same(a, b)


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def markup_source(locator):
    if locator.startswith("ld:"):
        _, t, path = locator.split(":", 2)
        return {"type": "jsonld", "ld_type": t, "path": path}
    if locator.startswith("meta:"):
        return {"type": "meta", "name": locator[5:]}
    if locator.startswith("itemprop:"):
        return {"type": "itemprop", "name": locator[9:]}
    return None


def element_of(page, locator, kind, value):
    """The element behind a model pick: the engine's locator (up to 3 levels, so it can match several nodes) run on the
    same page; the first node whose text gives Laya's value with the engine's option cleaner, else the first node (a
    labelled reader's option points at the block that holds the label and the value)."""
    from cand_modes import _value
    try:
        nodes = [el for el in page.doc.xpath(locator) if isinstance(getattr(el, "tag", None), str)]
    except Exception:
        return None
    for el in nodes:
        v = _value(kind, clean_ws(el.text_content()))
        if v is not None and agrees(kind, v.get("value") if isinstance(v, dict) and "currency" in v else v,
                                    value.get("value") if isinstance(value, dict) and "currency" in value else value):
            return el
    return nodes[0] if nodes else None


def _simple(el):
    tag, out = el.tag, []
    i = el.get("id")
    if i and not DIGITS3.search(i):
        out.append(f"#{i}" if SAFE.match(i) else f"[id={_q(i)}]")
    st = [c for c in stable_classes(el) if SAFE.match(c)]
    if len(st) >= 2:
        out.append(f"{tag}.{st[0]}.{st[1]}")
    for c in st:
        out += [f"{tag}.{c}", f".{c}"]
    for k in NAMING_ATTRS:
        v = el.get(k)
        if v and len(v) <= 60 and not DIGITS3.search(v):
            out.append(f"{tag}[{k}={_q(v)}]")
    for k, v in el.attrib.items():
        if k.startswith("data-") and k not in NAMING_ATTRS and SAFE.match(k) and 0 < len(v) <= 40 and not DIGITS3.search(v):
            out.append(f"{tag}[{k}={_q(v)}]")
    return out


def _anchor(el):
    i = el.get("id")
    if i and not DIGITS3.search(i):
        return f"#{i}" if SAFE.match(i) else f"[id={_q(i)}]"
    st = [c for c in stable_classes(el) if SAFE.match(c)]
    if st:
        return f"{el.tag}.{st[0]}"
    for k in NAMING_ATTRS[:4]:
        v = el.get(k)
        if v and len(v) <= 60 and not DIGITS3.search(v):
            return f"{el.tag}[{k}={_q(v)}]"
    return None


def css_sources(el, kind):
    """CSS candidates for one element (most specific first), as format-2 dom sources."""
    attr = "src" if el.tag in ("img", "source") and kind == "image" else "content" if el.tag == "meta" else None
    own = _simple(el)
    sels = list(own)
    chain, cur = [el], el.getparent()
    while cur is not None and isinstance(cur.tag, str) and cur.tag not in ("html", "body") and len(chain) < 5:
        chain.append(cur)
        cur = cur.getparent()
    for depth in range(1, len(chain)):
        anc = _anchor(chain[depth])
        if not anc:
            continue
        sels += [f"{anc} {s}" for s in own[:4]] + [f"{anc} {el.tag}"]
        steps = []
        for d in range(depth - 1, -1, -1):
            node, par = chain[d], chain[d + 1]
            same = [x for x in par if isinstance(x.tag, str) and x.tag == node.tag]
            steps.append(f"{node.tag}:nth-of-type({same.index(node) + 1})" if len(same) > 1 else node.tag)
        sels.append(f"{anc} > " + " > ".join(steps))
        if depth >= 3:
            break
    out, seen = [], set()
    for s in sels:
        if s not in seen:
            seen.add(s)
            out.append({"type": "dom", "css": [s], "attr": attr})
    return out[:40]


def _value(page, src, kind, url):
    try:
        v, _ = parser_runtime.eval_source(page, src, kind, url)
    except Exception:
        return None
    if kind == "currency" and isinstance(v, dict):
        return v.get("currency")
    if isinstance(v, dict) and "value" in v and ("currency" in v or kind == "area"):
        return v["value"]
    return v


def _laya(kind, v):
    return v.get("value") if kind == "area" and isinstance(v, dict) else v


def induce(samples, page_type, n):
    """-> (spec {"fields": ...}, per-field report, laya_fields). laya_fields: fields Laya filled on these pages that got
    no rule (the service asks Laya for them)."""
    train = [(smp, Page(smp["html"], smp["url"])) for smp in samples[:n]]
    fields, report, laya_fields = {}, {}, []
    for f in laya.fields_for(page_type):
        name, kind = f["name"], f["kind"]
        if kind in ("items", "breadcrumbs"):
            continue
        lv = [_laya(kind, (smp.get("laya") or {}).get(name)) for smp, _ in train]
        if all(empty(v) for v in lv):
            continue
        pool, seen = [], set()
        extra = []
        if kind == "currency" and "price" in fields:  # the currency printed with the price, or the markup's own
            psrc = fields["price"]["sources"][0]
            extra.append(psrc)
            if psrc["type"] == "jsonld":
                extra.append({**psrc, "path": psrc["path"].rsplit(".", 1)[0] + ".priceCurrency" if "." in psrc["path"] else "priceCurrency"})
        if kind == "bool":  # a yes/no answer has no element: the availability the page's markup states, if any
            extra += [{"type": "jsonld", "ld_type": t, "path": "offers.availability"} for t in ("Product", "ProductGroup", "Car", "Vehicle")]
            extra += [{"type": "meta", "name": "product:availability"}, {"type": "meta", "name": "og:availability"},
                      {"type": "itemprop", "name": "availability"}]
        for (smp, page), v in zip(train, lv):
            loc = (smp.get("locators") or {}).get(name)
            if empty(v) or not loc:
                cands = []
            elif str(loc).startswith(MARKUP):
                cands = [markup_source(str(loc))]
            else:
                el = element_of(page, str(loc), kind, (smp.get("laya") or {}).get(name))
                cands = css_sources(el, kind) if el is not None else []
            for c in cands + extra:
                k = json.dumps(c, sort_keys=True)
                if c and k not in seen:
                    seen.add(k)
                    pool.append(c)
        best = None
        for c in pool:
            got = [_value(page, c, kind, smp["url"]) for smp, page in train]
            ok = [agrees(kind, g, v) for g, v in zip(got, lv)]
            hits = sum(1 for o, v in zip(ok, lv) if o and not empty(v))
            score = (sum(ok), hits, -RANK.get(c["type"], 9), -len(json.dumps(c)))
            if best is None or score > best[0]:
                best = (score, c)
        if best and best[0][0] >= n - 1 and best[0][1] >= 1:
            fields[name] = {"kind": kind, "fallback": "laya", "sources": [best[1]]}
            report[name] = {"agree": f"{best[0][0]}/{n}", "source": best[1]}
        else:
            laya_fields.append(name)
            report[name] = {"agree": f"{best[0][0]}/{n}" if best else None, "source": None, "candidates": len(pool)}
    return {"fields": fields}, report, laya_fields


def run_job(key, page_type, samples, s, old_spec=None, failing=None, on_event=None, samples_fn=None, tag=None, **_):
    """The writer job's contract (core/writer.run_job), filled in process: no API call, no cost."""
    n = int(s.get("LAYA_RULES_N", 5))
    spec, report, laya_fields = induce(samples, page_type, n)
    rep = None
    if spec["fields"]:
        held = samples_fn() if samples_fn else samples
        rep = checks.validate(spec, held, page_type, {**s, "VISUAL_CHECK": False, "REQUIRED_FILL_MIN": 0.0})
    ok = bool(rep and rep["accepted"])
    spec["laya_fields"] = laya_fields  # answered by Laya on every request (only these questions asked)
    summ = checks.summary(rep) if rep else {"n": 0, "why": [f"no field had a rule that held on {n - 1} of {n} pages"],
                                            "agreement": 0.0, "coverage": 0.0}
    return {"ok": ok, "spec": spec, "agreement": rep["agreement"] if rep else 0.0,
            "coverage": rep["coverage"] if rep else 0.0, "mean_overlap": rep["mean_overlap"] if rep else 0.0,
            "attempts": 1, "attempt_log": [{"induced": report}], "report": summ,
            "outputs": [], "failures": (rep or {}).get("failures", [])[:20], "field_rates": (rep or {}).get("field_rates", {}),
            "model": "laya-rules", "calls": 0, "secs": 0.0, "visual": None, "backend": None,
            "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0, "cost_usd": 0.0}
