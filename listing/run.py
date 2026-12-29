"""Run one approach on every usable eval page -> RUN/preds/<name>/<pid>.json (contract output + ms).

  python listing/run.py A0|A|D|C|B ... [--device cpu|cuda] [--pages pid,pid] [--name NAME] [--ckpt path]

The page's entity hint (product/listing/job/article/serp) comes from its seed (like a client naming the page type).
ms = wall time from raw HTML to output, model calls included.
"""
import argparse
import re
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def approach_A0(raw, url, entity, doc):
    """Today's engine: candidates.items() (repeated class signature or JSON-LD ItemList), as elements."""
    from lxml import html as lhtml
    from candidates import Page, _items, stable_classes, PRICE_RE  # noqa
    import candidates as K
    import embedded as E
    import lfields as F
    from dom import lca
    page = Page(lhtml.tostring(doc, encoding="unicode"), url)
    recs, src = _items(page, 100)
    lm = C.by_lid(page.doc)
    # recover the elements: re-run the DOM branch's choice (the same code path returns only records)
    els = []
    if src and src.startswith("repeat:"):
        sigx = src[len("repeat:"):]
        groups = {}
        for el in page.doc.xpath("//body//*[@class]"):
            cls = stable_classes(el)
            if cls:
                groups.setdefault(el.tag + "." + ".".join(cls), []).append(el)
        els = groups.get(sigx, [])
        for _ in range(3):
            parents = [e.getparent() for e in els]
            if any(p is None for p in parents) or len({id(p) for p in parents}) != len(els):
                break
            if sum(1 for p in parents if p.xpath(".//img")) <= sum(1 for e in els if e.xpath(".//img")):
                break
            els = parents
    elif src and src.startswith("ld:"):
        al, _ = E.align(doc, [{"url": C.canon_url(r.get("url"), url), "title": r.get("name")} for r in recs], url)
        els = [C.by_lid(doc)[C.lid(e)] for e, _ in al]
    if not els:
        return {"entity": entity, "lists": [], "pagination": {}}
    lids = [C.lid(e) for e in els]
    dm = C.by_lid(doc)
    items = [dm[l] for l in lids if l in dm]
    vals, _ = F.item_fields(items, entity, url, vote=False)
    return {"entity": entity, "pagination": {}, "lists": [{"role": "main", "container": None, "items": [
        {"lid": C.lid(it), "position": i, "type": "organic", "fields": {k: v for k, v in r.items()
                                                                          if k in ("name", "url", "price", "currency", "image", "rating", "review_count")}}
        for i, (it, r) in enumerate(zip(items, recs if len(recs) == len(items) else vals), 1)]}]}


def approach_A(raw, url, entity, doc, ranker=None):
    import groups as G
    import assemble
    gs = G.candidate_groups(doc, url)
    if not gs:
        return {"entity": entity, "lists": [], "pagination": {}}
    if ranker is not None:
        for g in gs:
            g.score = ranker(g.feats)
        gs.sort(key=lambda g: -g.score)
    return assemble.build(gs[0], gs, entity, url, conf=None)


def load_approach(name, a):
    if name == "A0":
        return approach_A0
    if name == "A":
        return approach_A
    if name == "A-learn":
        import rank
        r = rank.load(a.ckpt or os.path.join(C.OUT, "models", "ranker.json"))
        return lambda raw, url, entity, doc: approach_A(raw, url, entity, doc, ranker=r)
    if name == "A-learn-tr":
        import rank
        r = rank.load(os.path.join(C.OUT, "models", "ranker_train.json"))
        return lambda raw, url, entity, doc: approach_A(raw, url, entity, doc, ranker=r)
    if re.match(r"P2-D\d-", name):  # the rule pipeline on the scale-up labels: ranker<n> (+ validity2 V, + type model T)
        import p2
        rn = f"ranker{name[4]}.json"
        return p2.make(validity="V" in name.split("-")[-1], ranker=os.path.join(C.OUT, "models", rn), d_lists=True,
                       validity_path=os.path.join(C.OUT, "models", "validity2.json"), type_model="T" in name.split("-")[-1])
    if name in ("P2-rules-D", "P2-rules-all"):  # the same rules with the all-pages ranker; -D: D picks the list
        import p2
        return p2.make(validity=False, ranker=os.path.join(C.OUT, "models", "ranker.json"), d_lists=name == "P2-rules-D")
    if name.startswith("P2"):
        import p2
        return p2.make(validity=name in ("P2", "P2-noD"), data_fill=name != "P2-noD")
    if name.startswith("D"):
        import approach_d
        fb = load_approach(a.fallback, a) if a.fallback else approach_A
        return lambda raw, url, entity, doc: approach_d.run(raw, url, entity, doc, fallback=fb)
    if name.startswith("C"):
        import approach_c
        return approach_c.make(a)
    if name.startswith("B"):
        import approach_b
        return approach_b.make(a)
    if name.startswith("E1"):
        import approach_e
        return approach_e.make(a)
    raise SystemExit("unknown approach " + name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("approach")
    ap.add_argument("--name")
    ap.add_argument("--pages")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--ckpt")
    ap.add_argument("--fallback")
    ap.add_argument("--k", type=int, default=10)
    a = ap.parse_args()
    import score
    pages = a.pages.split(",") if a.pages else score.usable_pages()
    fn = load_approach(a.approach, a)
    name = a.name or a.approach
    od = os.path.join(C.PREDS, name)
    os.makedirs(od, exist_ok=True)
    tot = 0
    for pid in pages:
        raw, meta = C.load_page(pid, C.EVAL_SUB)
        url, entity = meta["url"], meta.get("entity", "generic")
        t0 = time.perf_counter()
        doc = C.parse_doc(raw)
        try:
            out = fn(raw, url, entity, doc)
            err = None
        except Exception as e:  # noqa
            import traceback
            out, err = {"entity": entity, "lists": [], "pagination": {}}, traceback.format_exc()[-600:]
        ms = round((time.perf_counter() - t0) * 1000)
        out.update({"page_id": pid, "url": url, "approach": name, "ms": ms, "device": a.device})
        if err:
            out["error"] = err
            print("ERROR", pid, err.strip().splitlines()[-1], flush=True)
        C.jdump(out, os.path.join(od, pid + ".json"))
        tot += ms
    print(f"{name}: {len(pages)} pages, mean {tot / max(1, len(pages)):.0f} ms", flush=True)


if __name__ == "__main__":
    main()
