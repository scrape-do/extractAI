"""Approach C: Laya-style choice. Candidates are approach A's repeated groups; Laya chooses the main list among the top K,
then chooses one slot per field on the list's shared card template (decided once per list, applied to every card, checked
across cards). Types use the shared multilingual ad cues (as A and D), so C differs from A in list choice and fields.

Questions (also the training-row format, see make_rows):
  main:   choice over "c0..cK-1" group descriptions + "none"
  fields: choice per field over slot descriptions (kind, sample values from 3 cards) + "none"
"""
import os
import re

from common import text_of, ws, lid
from dom import xpath_of
import groups as G
import assemble
import lfields as F
import norm

K = int(os.environ.get("C_K", "10"))
MAIN_Q = ("Which of these repeated blocks is the page's main list of results: the entries a visitor searched or browsed "
          "for (products, listings, jobs, articles, search results)? Not menus, filters, footers or recommendation strips.")
FIELD_Q = {
    "title": "Which slot holds each entry's title or name?",
    "url": "Which link goes to each entry's own detail page?",
    "image": "Which image is each entry's main picture?",
    "price": "Which slot holds each entry's current price (not the old or struck price)?",
    "original_price": "Which slot holds each entry's old, struck-through or list price?",
    "rating": "Which slot holds each entry's star rating?",
    "review_count": "Which slot holds each entry's number of reviews or ratings?",
    "company": "Which slot holds each job's company or employer name?",
    "location": "Which slot holds each entry's location or address?",
    "salary": "Which slot holds each job's salary or pay?",
    "date": "Which slot holds each entry's date or how long ago it was posted?",
    "author": "Which slot holds each article's author?",
    "snippet": "Which slot holds each entry's short description or snippet?",
    "display_url": "Which slot holds each search result's displayed web address?",
}
FIELDS_BY_ENTITY = {"product": ["title", "url", "image", "price", "original_price", "rating", "review_count"],
                    "listing": ["title", "url", "image", "price", "location"],
                    "job": ["title", "url", "company", "location", "salary", "date"],
                    "article": ["title", "url", "image", "date", "author", "snippet"],
                    "serp": ["title", "url", "snippet", "display_url"],
                    "generic": ["title", "url", "image", "snippet"]}


def page_state(doc, url, entity):
    t = doc.xpath("//title")
    h1 = doc.xpath("//h1")
    return {"url": url[:200], "title": ws(t[0].text_content())[:150] if t else "",
            "h1": text_of(h1[0], 120)[:120] if h1 else "", "page_type": f"{entity} list page"}


def describe(g):
    t = [text_of(i, 160) for i in g.items]
    words = sorted(G._words(g.container))[:8]
    head = G._heading_before(g.container)[:60]
    return (f"{len(g.items)} entries | first: {t[0][:70]!r} | second: {t[1][:50] if len(t) > 1 else ''!r} | "
            f"last: {t[-1][:50]!r} | heading: {head!r} | marks: {' '.join(words)[:60]}")


def main_question(gs):
    return {"type": "choice", "instructions": MAIN_Q,
            "criteria": {**{f"c{i}": describe(g) for i, g in enumerate(gs)}, "none": "none of these is a results list"}}


def _slot_ok(field, key, samples, base):
    kind = key.split("|", 1)[0]
    if field == "url":
        return kind == "@href"
    if field == "image":
        return kind == "img"
    if kind != "text":
        return False
    if field in ("price", "original_price"):
        return sum(1 for s in samples if norm.normalize("price", s, base) is not None and re.search(r"\d", s)) >= max(1, len(samples) - 1)
    if field == "rating":
        return any(re.fullmatch(r"\(?\d(?:[.,]\d)?\)?", s) or norm.normalize("rating", s) is not None for s in samples)
    if field == "review_count":
        return any(re.search(r"\d", s) for s in samples) and all(len(s) < 40 for s in samples)
    if field == "title":
        return all(len(s) >= 3 for s in samples)
    return True


def field_questions(items, entity, base, max_opts=8):
    opts = F.slot_options(items, base)
    qs, maps = {}, {}
    for f in FIELDS_BY_ENTITY.get(entity, FIELDS_BY_ENTITY["generic"]):
        cands = [(k, cov, s) for k, cov, s in opts if _slot_ok(f, k, s, base)]
        cands.sort(key=lambda x: (-x[1], -sum(len(v) for v in x[2]) if f in ("title", "snippet") else 0))
        cands = cands[:max_opts]
        if not cands:
            continue
        maps[f] = [k for k, _, _ in cands]
        qs[f] = {"type": "choice", "instructions": FIELD_Q.get(f, f"Which slot holds each entry's {f}?"),
                 "criteria": {**{f"c{i}": f"{k.split('|')[0]} {k.split('|')[1].split('/')[-1][:40]}: " + " / ".join(v[:60] for v in s)
                                 for i, (k, cov, s) in enumerate(cands)}, "none": "not shown"}}
    return qs, maps


class LayaC:
    def __init__(self, ckpt, device="cpu"):
        import laya
        self.agent = laya.load(ckpt, device=device)

    def ask(self, state, questions):
        r = self.agent.predict(state, questions)
        return r.get("answers", r)


def make(a):
    from common import RUN_ROOT
    ckpt = a.ckpt or os.path.join(RUN_ROOT, "laya-ml-r5b")
    model = LayaC(ckpt, a.device)
    use_fields = os.environ.get("C_FIELDS", "1") != "0"

    def run(raw, url, entity, doc):
        gs = G.candidate_groups(doc, url)
        if not gs:
            return {"entity": entity, "lists": [], "pagination": {}}
        top = gs[:K]
        state = page_state(doc, url, entity)
        ans = model.ask(state, {"main": main_question(top)})
        ch = ans.get("main", {}).get("choice")
        conf = ans.get("main", {}).get("confidence")
        if not ch or not ch.startswith("c"):
            probs = {k: v for k, v in (ans.get("main", {}).get("probabilities") or {}).items() if k.startswith("c")}
            ch = max(probs, key=probs.get) if probs else "c0"
        main = top[int(ch[1:])]
        out = assemble.build(main, gs, entity, url, conf=conf)
        if use_fields and out["lists"]:
            from common import by_lid
            lm = by_lid(doc)
            L = out["lists"][0]
            items = [lm[it["lid"]] for it in L["items"]]
            qs, maps = field_questions(items, entity, url)
            if qs:
                fa = model.ask(state, qs)
                for f, keys in maps.items():
                    c = fa.get(f, {}).get("choice")
                    if not c:
                        continue
                    if c == "none":
                        for it in L["items"]:
                            it["fields"].pop(f, None)
                        continue
                    kind, rp = keys[int(c[1:])].split("|", 1)
                    for it, el in zip(L["items"], items):
                        e = F._by_path(el, rp) if rp else el
                        v = F.read(kind, e, url) if e is not None else None
                        if v:
                            it["fields"][f] = v
                        else:
                            it["fields"].pop(f, None)
        return out
    return run


# ---------- training rows from weak labels ----------

def make_rows(doc, url, entity, label, same_fn):
    """Rows in Laya's fine-tune format for one labelled training page. same_fn(lidA, lidB) = same item."""
    rows = []
    gs = G.candidate_groups(doc, url)
    top = gs[:K]
    gold = [it["lid"] for it in label["items"]]
    gset = set(gold)
    best, best_iou = None, 0.0
    for i, g in enumerate(top):
        gl = [lid(x) for x in g.items]
        hit = sum(1 for l in gl if l in gset or any(same_fn(l, x) for x in gold[:200]))
        iou = hit / (len(gl) + len(gold) - hit) if gl else 0
        if iou > best_iou:
            best, best_iou = i, iou
    state = page_state(doc, url, entity)
    exp = f"c{best}" if best is not None and best_iou >= 0.6 else "none"
    rows.append({"state": state, "questions": {"main": main_question(top)}, "expected": {"main": exp}, "_kind": "main"})
    # field slots on the labelled items
    from common import by_lid
    lm = by_lid(doc)
    items = [lm[l] for l in gold if l in lm]
    if len(items) >= 3:
        qs, maps = field_questions(items, entity, url)
        exp = {}
        for f, keys in maps.items():
            want = [it["fields"].get(f) for it in label["items"] if it["fields"].get(f) is not None]
            if len(want) < 3:
                continue
            votes = {}
            for it, el in zip(label["items"], items):
                fl = it["fields"].get(f)
                if fl is None or fl not in lm:
                    continue
                rp = F.rel_path(lm[fl], el)
                for i, k in enumerate(keys):
                    if k.split("|", 1)[1] == rp:
                        votes[i] = votes.get(i, 0) + 1
            if votes:
                i, n = max(votes.items(), key=lambda x: x[1])
                if n >= 0.5 * len(want):
                    exp[f] = f"c{i}"
        if exp:
            rows.append({"state": state, "questions": {f: qs[f] for f in exp}, "expected": exp, "_kind": "fields"})
    return rows, best_iou
