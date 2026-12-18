"""Review-card finder (17 Dec 2026, phase 7, lists lane): switch LISTING_REVIEWS_FINDER=<Laya checkpoint folder>, off by
default (with it unset nothing here is imported and the reviews output is unchanged).

A trained Laya decision model (mmBERT-base + decision head) reads every block of the page (25-2,500 characters; of a
chain of elements with the same text only the outermost) and says whether it is one customer review, several reviews
together, or something else. The outermost blocks it calls "one review" are read by the served card reader; with
LISTING_REVIEWS_FINDER_MODE=union (the default) they are added to the block finder's reviews they do not repeat,
with =finder they replace them. Trained only on blocks labelled from pages' own shown review markup, the markup
removed from what the model reads (training/2026-12-lists-r1/tools/p7_cardfinder.py builds the same blocks).
"""
import os
import re

SKIP = {"script", "style", "noscript", "template", "svg", "path", "head", "meta", "link", "iframe", "select", "option", "button", "input"}
Q = {"block": {"type": "choice", "instructions": "What is this block of the page?",
               "criteria": {"c0": "one customer review: one visitor's own words about the product, place or service, maybe with a name, a rating or a date",
                            "c1": "several customer reviews together",
                            "c2": "something else: a description, specifications, a question or the shop's answer, a rating summary, navigation, an article"}}}
MAXC = 260
_AGENT = {}


def ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def desc(e):
    parts = []
    x = e
    for _ in range(3):
        if x is None or not isinstance(x.tag, str):
            break
        c = " ".join((x.get("class") or "").split()[:4])
        i = x.get("id") or ""
        parts.append(x.tag + (("." + c.replace(" ", ".")) if c else "") + (("#" + i[:30]) if i else ""))
        x = x.getparent()
    par = e.getparent()
    sib = sum(1 for k in par if isinstance(k.tag, str) and k.tag == e.tag) if par is not None else 1
    return " < ".join(parts) + f" | children {sum(1 for k in e if isinstance(k.tag, str))} | same-tag siblings {sib}"


def candidates(doc):
    out = []
    for e in doc.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP:
            continue
        t = ws(e.text_content())
        if not 25 <= len(t) <= 2500:
            continue
        par = e.getparent()
        if par is not None and isinstance(par.tag, str) and ws(par.text_content()) == t:
            continue
        out.append((e, t))
        if len(out) >= 4000:
            break
    if len(out) > MAXC:
        pri = sorted(range(len(out)), key=lambda i: (not (40 <= len(out[i][1]) <= 1500), i))[:MAXC]
        out = [out[i] for i in sorted(pri)]
    return out


def state(url, e, t):
    return {"url": url, "title": "", "h1": "", "description": desc(e), "text": t[:700]}


def _agent():
    ck = os.environ.get("LISTING_REVIEWS_FINDER")
    if ck not in _AGENT:
        import laya
        _AGENT[ck] = laya.load(ck)
    return _AGENT[ck]


def outermost(picked):
    ids = {id(e) for e in picked}
    keep = []
    for e in picked:
        x, inside = e.getparent(), False
        while x is not None:
            if id(x) in ids:
                inside = True
                break
            x = x.getparent()
        if not inside:
            keep.append(e)
    return keep


def expand(keep):
    """each kept block grows to its highest ancestor that holds no other kept block and at most 400 more characters
    (the card around a review's text: its stars, name and date); LISTING_REVIEWS_FINDER_EXPAND=1 (the picked setting)"""
    out = []
    ids = {id(e) for e in keep}
    for e in keep:
        base_len = len(ws(e.text_content()))
        best, x = e, e.getparent()
        while x is not None and isinstance(x.tag, str) and x.tag not in ("body", "html"):
            if any(id(d) in ids for d in x.iter() if d is not e and isinstance(d.tag, str)):
                break
            if len(ws(x.text_content())) > base_len + 400:
                break
            best, x = x, x.getparent()
        out.append(best)
    return out


def find_cards(doc, url, thr=None):
    thr = float(os.environ.get("LISTING_REVIEWS_FINDER_THR", "0.5")) if thr is None else thr
    ag = _agent()
    picked = []
    for e, t in candidates(doc):
        res = ag.predict(state(url, e, t), Q, max_len=512)
        v = (res.get("answers", res) or {}).get("block") or {}
        if float((v.get("probabilities") or {}).get("c0", 0.0)) >= thr:
            picked.append(e)
    keep = outermost(picked)
    return expand(keep) if os.environ.get("LISTING_REVIEWS_FINDER_EXPAND") == "1" else keep
