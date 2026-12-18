"""Score approaches against the sealed eval gold.

  python listing/score.py A D C B E1 ...   ->  RUN/scores/<approach>.json (+ per-page rows) and a table on stdout

Pages: every usable gold page (RUN/gold/_summary.json). A page with no prediction file counts as an empty prediction.
Item identity: the predicted element is the gold element, or an ancestor/descendant wrapper with the same text and the
same number of links and images (an outer <li> around the gold <div> card is the same item).
Metrics:
  boundary_exact   main list first and last item right
  seg P/R/F1       main-list items (micro over pages)
  page_exact       every main item right, nothing extra (items only); page_exact_typed adds every type right
  type_acc         type right on matched main items; sponsored P/R over every list's items
  field F1         per field on matched main items, fields the gold annotates on that page; micro over core fields
  latency          p50/p95 of the per-page ms the run recorded
"""
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import norm  # noqa: E402

CORE = ["title", "url", "image", "price", "currency", "rating", "review_count", "badge"]


class Doc:
    def __init__(self, pid, sub=None):
        sub = sub or C.EVAL_SUB
        raw, meta = C.load_page(pid, sub)
        self.doc = C.parse_doc(raw)
        self.lm = C.by_lid(self.doc)
        self._sig = {}

    def sig(self, l):
        if l not in self._sig:
            e = self.lm.get(l)
            if e is None:
                self._sig[l] = None
            else:
                self._sig[l] = (C.norm_text(C.text_of(e)), len(e.xpath(".//a[@href]")) + (e.tag == "a"),
                                len(e.xpath(".//img")) + (e.tag == "img"))
        return self._sig[l]

    def same(self, a, b):
        if a == b:
            return True
        ea, eb = self.lm.get(a), self.lm.get(b)
        if ea is None or eb is None:
            return False
        if not (any(x is eb for x in ea.iterancestors()) or any(x is ea for x in eb.iterancestors())):
            return False
        return self.sig(a) == self.sig(b)


def match(D, pred, gold):
    """Greedy in-order one-to-one matching of lids. -> list of (pi, gi)."""
    pairs, used = [], set()
    gi0 = 0
    for pi, p in enumerate(pred):
        for gi in range(len(gold)):
            if gi in used:
                continue
            if D.same(p, gold[gi]):
                pairs.append((pi, gi))
                used.add(gi)
                break
    return pairs


def main_list(out):
    mains = [L for L in (out or {}).get("lists", []) if L.get("role") == "main"]
    if not mains:
        return None
    return max(mains, key=lambda L: (L.get("confidence") or 0, len(L.get("items", []))))


def gold_fields(gold_pid, spec_dir=None):
    spec = C.jload(os.path.join(spec_dir or C.GOLD_SPECS, gold_pid + ".json")) or {}
    for L in spec.get("lists", []):
        if L.get("role") == "main":
            f = set(L.get("fields", {}))
            if "price" in f:
                f.add("currency")
            return {x for x in f if x in norm.KIND}
    return set()


def score_page(pid, pred, D=None, gold=None, spec_dir=None, fields=None, sub=None):
    """gold/spec_dir: score against another annotation (the blind re-annotation, dev labels, learning-page references)
    instead of the eval gold; fields: the set of fields to score when no spec names them."""
    g = gold or C.jload(os.path.join(C.GOLD, pid + ".json"))
    D = D or Doc(pid, sub)
    url = g["url"]
    gm = main_list(g)
    G = [it["lid"] for it in gm["items"]] if gm else []
    pm = main_list(pred)
    P = [it["lid"] for it in pm["items"]] if pm else []
    pairs = match(D, P, G)
    r = {"pid": pid, "vertical": g["vertical"], "lang": g["lang"], "entity": g["entity"], "n_gold": len(G), "n_pred": len(P),
         "tp": len(pairs)}
    r["boundary"] = bool(P and G and D.same(P[0], G[0]) and D.same(P[-1], G[-1]))
    r["exact_items"] = len(pairs) == len(G) == len(P)
    tmatch = [gm["items"][gi]["type"] == pm["items"][pi].get("type", "organic") for pi, gi in pairs]
    r["type_ok"], r["type_n"] = sum(tmatch), len(tmatch)
    r["exact_typed"] = r["exact_items"] and all(tmatch)
    # sponsored over every list
    gs = [it["lid"] for L in g["lists"] for it in L["items"] if it["type"] == "sponsored"]
    ps = [it["lid"] for L in (pred or {}).get("lists", []) for it in L.get("items", []) if it.get("type") == "sponsored"]
    sp = match(D, ps, gs)
    r["sp_tp"], r["sp_pred"], r["sp_gold"] = len(sp), len(ps), len(gs)
    # fields on matched main items
    fields = set(fields) if fields is not None else gold_fields(pid, spec_dir)
    fs = defaultdict(lambda: [0, 0, 0])  # tp, fp, fn
    for pi, gi in pairs:
        gf = dict(gm["items"][gi].get("fields_norm", {}))
        graw = gm["items"][gi].get("fields", {}) or {}
        if "currency" not in graw and graw.get("price") is not None:  # derive it like the prediction: with the page URL
            gf["currency"] = norm.normalize("currency", graw["price"], url)
        pf_raw = pm["items"][pi].get("fields", {}) or {}
        pf = {k: norm.normalize(k, v, url) for k, v in pf_raw.items()}
        if "currency" not in pf and pf_raw.get("price") is not None:
            pf["currency"] = norm.normalize("currency", pf_raw["price"], url)
        for f in fields:
            gv, pv = gf.get(f), pf.get(f)
            if gv is None and pv is None:
                continue
            if gv is not None and pv is not None and norm.same(f, pv, gv):
                fs[f][0] += 1
            else:
                if pv is not None:
                    fs[f][1] += 1
                if gv is not None:
                    fs[f][2] += 1
    r["fields"] = {k: v for k, v in fs.items()}
    r["ms"] = (pred or {}).get("ms")
    return r


def prf(tp, npred, ngold):
    p = tp / npred if npred else (1.0 if not ngold else 0.0)
    rc = tp / ngold if ngold else (1.0 if not npred else 0.0)
    f = 2 * p * rc / (p + rc) if p + rc else 0.0
    return round(p, 4), round(rc, 4), round(f, 4)


def aggregate(rows):
    n = len(rows)
    tp, npred, ngold = sum(r["tp"] for r in rows), sum(r["n_pred"] for r in rows), sum(r["n_gold"] for r in rows)
    sp = prf(sum(r["sp_tp"] for r in rows), sum(r["sp_pred"] for r in rows), sum(r["sp_gold"] for r in rows))
    fsum = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        for k, v in r["fields"].items():
            for i in range(3):
                fsum[k][i] += v[i]
    ff = {k: prf(v[0], v[0] + v[1], v[0] + v[2])[2] for k, v in fsum.items()}
    core = [fsum[k] for k in CORE if k in fsum]
    ctp, cfp, cfn = sum(v[0] for v in core), sum(v[1] for v in core), sum(v[2] for v in core)
    allv = list(fsum.values())
    atp, afp, afn = sum(v[0] for v in allv), sum(v[1] for v in allv), sum(v[2] for v in allv)
    ms = [r["ms"] for r in rows if r.get("ms") is not None]
    return {"pages": n, "boundary_exact": round(sum(r["boundary"] for r in rows) / n, 4),
            "seg_p_r_f1": prf(tp, npred, ngold), "page_exact": round(sum(r["exact_items"] for r in rows) / n, 4),
            "page_exact_typed": round(sum(r["exact_typed"] for r in rows) / n, 4),
            "type_acc": round(sum(r["type_ok"] for r in rows) / max(1, sum(r["type_n"] for r in rows)), 4),
            "sponsored_p_r_f1": sp, "field_f1": ff, "core_field_f1": prf(ctp, ctp + cfp, ctp + cfn)[2],
            "all_field_f1": prf(atp, atp + afp, atp + afn)[2],
            "ms_p50": round(statistics.median(ms)) if ms else None,
            "ms_p95": round(sorted(ms)[int(0.95 * (len(ms) - 1))]) if ms else None}


def usable_pages():
    summ = C.jload(C.SUMMARY)
    return [r["pid"] for r in summ["rows"] if r["usable"]]


def finish(approach, rows):
    agg = aggregate(rows)
    by_v = defaultdict(list)
    for r in rows:
        by_v[r["vertical"]].append(r)
    agg["by_vertical"] = {v: {k: x for k, x in aggregate(rs).items() if k in ("pages", "boundary_exact", "seg_p_r_f1", "page_exact_typed", "core_field_f1")}
                          for v, rs in sorted(by_v.items())}
    C.jdump({"approach": approach, "summary": agg, "rows": rows},
            os.path.join(C.OUT, "scores" if C.EVAL == "eval1" else "scores_" + C.EVAL, approach + ".json"))
    return agg


def main():
    pages = usable_pages()
    approaches = sys.argv[1:]
    rows = {a: [] for a in approaches}
    for pid in pages:  # one parse per page, every approach scored on it
        D = Doc(pid)
        for a in approaches:
            pred = C.jload(os.path.join(C.PREDS, a, pid + ".json"), {})
            rows[a].append(score_page(pid, pred, D))
    print(f"{'approach':14s} pages bound  segP   segR   segF1  exact  exactT typeAcc spP   spR   coreF1 allF1  p50ms")
    for a in approaches:
        s = finish(a, rows[a])
        print(f"{a:14s} {s['pages']:5d} {s['boundary_exact']:.3f} {s['seg_p_r_f1'][0]:.3f}  {s['seg_p_r_f1'][1]:.3f}  "
              f"{s['seg_p_r_f1'][2]:.3f}  {s['page_exact']:.3f}  {s['page_exact_typed']:.3f}  {s['type_acc']:.3f}  "
              f"{s['sponsored_p_r_f1'][0]:.3f} {s['sponsored_p_r_f1'][1]:.3f} {s['core_field_f1']:.3f}  {s['all_field_f1']:.3f}  {s['ms_p50']}")


if __name__ == "__main__":
    main()
