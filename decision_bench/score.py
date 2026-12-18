"""Score a decision model on recorded questions (decision_bench/record.py), question by question, against an answer key.

  python decision_bench/score.py --trace fresh2-m1.jsonl,fresh3-m1.jsonl --gold gold_fresh2.jsonl,gold_fresh3.jsonl
  python decision_bench/score.py --trace ctb-m1.jsonl --ctb [--ctb-decisions decisions_v10.json] [--drop-sites empik]
  ... --preds name=answers.jsonl [name2=...]   other models' answers to the same questions (decision_bench/export.py ids);
                                               without --preds the answers stored in the trace are scored (the model that
                                               asked the questions)
  ... --json out.json    every number as data          --by-set    one block per trace file as well

What is counted, per field, on pages whose key is usable:
  key has a value    pages where the key holds a value for the field
    asked            ... of which the engine asked the model a question
    offered          ... of which one of the options IS the key's value (the ceiling for any model that picks options)
    right            ... of which the model picked such an option
    said none / picked another
  key empty          pages where the key says the page does not show the field: "none" is right, a pick is an invented value
  decisions right    of all questions asked: picked a right option when one was offered, "none" otherwise
The last line is the comparison number between models: they all get the same questions and the same options.
"""
import argparse
import collections
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "bench"))

PICK_FIELDS = ["title", "price", "original_price", "brand", "sku", "rating", "review_count"]
BOOL_FIELDS = ["in_stock"]


def cand_value(v):
    """The value an option stands for: a price option is {"value": 11.99, "currency": "EUR"}."""
    if isinstance(v, dict) and "value" in v:
        return v["value"]
    return v


class ScreenshotKey:
    """bench/gold_label.py keys: one line per page, usable when gold.page_ok.

    A screenshot cannot say that a page has no title, price or brand (the page's own data may still hold one), so an
    answer on such a page is not counted; for the other fields "the page does not show it" is a judgement."""
    empty_judged = {"original_price", "sku", "rating", "review_count"}
    page_data_unjudged = True

    def __init__(self, paths):
        from score_gold import gold_value, match
        self._value, self._match = gold_value, match
        self.gold = {}
        for p in paths:
            for line in open(p, encoding="utf-8"):
                r = json.loads(line)
                if (r.get("gold") or {}).get("page_ok"):
                    self.gold[r["url"]] = r["gold"]

    def page(self, rec):
        return self.gold.get(rec["url"])

    def want(self, g, f):
        """-> (state, matcher): state 'value' | 'empty' | 'skip'."""
        w = self._value(g, f)
        if f in BOOL_FIELDS:
            return ("skip", None) if w is None else ("value", lambda v: bool(v) == bool(w))
        if w is None:
            return "empty", None
        return "value", (lambda v: bool(self._match(f, v, w, g)))


class CompetitorKey:
    """The settled truth of part B of the 28 Oct competitor run (competitor-test/analyze_bc.py), by uid."""
    empty_judged = set(PICK_FIELDS)
    page_data_unjudged = False   # this truth was settled from every source, the pages' own data included

    def __init__(self, decisions=None, drop_sites=()):
        sys.path.insert(0, os.path.join(REPO, "competitor-test"))
        import analyze_bc as A
        import normalize as N
        self.A, self.N = A, N
        self.table = A.build("b")
        self.tr = A.truths("b", self.table)
        if decisions:
            for k, v in json.load(open(decisions, encoding="utf-8")).items():
                self.tr[k] = (A.ABSENT if v == A.ABSENT else v, "judge-v10", None)
        self.drop = set(drop_sites)

    def page(self, rec):
        t = self.table.get(rec.get("uid"))
        if not t or t["item"]["site"] in self.drop:
            return None
        return rec["uid"]

    def want(self, uid, f):
        A, N = self.A, self.N
        tv = self.tr.get(A.key(uid, f), (None,))[0]
        if tv is None:
            return "skip", None
        if tv == A.ABSENT:
            return "empty", None

        def m(v):
            try:
                nv = N.normalize(f, v)
            except Exception:
                return False
            return nv is not None and A.right(f, tv, nv)
        return ("value+none" if A.ABSENT in tv else "value"), m

    def empty_value(self, f, v):
        """Does this truth's own scorer read the value as "no value"? (a review count or rating of 0, a placeholder)"""
        try:
            return self.N.normalize(f, v) is None
        except Exception:
            return False


def answers_of(rec, preds, tag, pi):
    """[(call index, call, answers)] for one page: the trace's own answers, or another model's by id."""
    out = []
    for ci, c in enumerate(rec.get("calls") or []):
        if preds is None:
            out.append((ci, c, c.get("answers") or {}))
        else:
            out.append((ci, c, preds.get(f"{tag}:{pi}:{ci}") or {}))
    return out


def score_page(rec, key, g, calls):
    """-> {field: outcome} for one page."""
    res = {}
    asked = {}
    for ci, c, ans in calls:
        for q in c["questions"]:
            asked[q] = (c, ans.get(q) or {})
    for f in PICK_FIELDS:
        state, m = key.want(g, f)
        if state == "skip":
            continue
        if f not in asked:
            if state.startswith("value"):
                res[f] = "no question, key has a value"
            continue
        c, a = asked[f]
        vals = (c.get("values") or {}).get(f) or []
        pick = a.get("choice")
        # an option whose value the key's scorer reads as empty (the competitor truth: a review count of 0) is "none"
        if pick not in (None, "none") and hasattr(key, "empty_value") and pick[1:].isdigit() and int(pick[1:]) < len(vals) \
                and key.empty_value(f, cand_value(vals[int(pick[1:])])):
            pick = "none"
        if state == "empty":
            if f in key.empty_judged:
                picked_text = str((c["questions"][f].get("criteria") or {}).get(pick, ""))
                if key.page_data_unjudged and pick not in (None, "none") and "[page data" in picked_text:
                    continue   # a value from the page's own data on a page that does not print it: a screenshot cannot judge it
                res[f] = "empty: none" if pick == "none" else "empty: invented" if pick else "empty: no answer"
            continue
        ok = {f"c{i}" for i, v in enumerate(vals) if m(cand_value(v))}
        if ok:
            # the same question without "none": is the best real option a right one (ranking apart from the none decision)
            real = {k: v for k, v in (a.get("probabilities") or {}).items() if k != "none"}
            res["_rank:" + f] = bool(real) and max(real, key=real.get) in ok
            if pick in ok:
                res[f] = "offered: right"
            elif pick == "none":
                res[f] = "offered: none" + (" (also right)" if state == "value+none" else "")
            else:
                res[f] = "offered: other" if pick else "offered: no answer"
        else:
            res[f] = "not offered: none" if pick == "none" else "not offered: picked" if pick else "not offered: no answer"
    for f in BOOL_FIELDS:
        state, m = key.want(g, f)
        if state != "value":
            continue
        if f not in asked:
            res[f] = "no question, key has a value"
            continue
        p = asked[f][1].get("noul")
        res[f] = "bool: no answer" if p is None else "bool: right" if m(p >= 0.5) else "bool: wrong"
    return res


RIGHT = {"empty: none", "offered: right", "offered: none (also right)", "not offered: none", "bool: right"}
ASKED = lambda o: not o.startswith("no question")  # noqa: E731


def table(per_page):
    """per_page: [{field: outcome}] -> {field: counters} plus the totals."""
    st = collections.defaultdict(collections.Counter)
    rank = collections.Counter()
    for res in per_page:
        for f, o in res.items():
            if f.startswith("_rank:"):
                rank[f[6:]] += bool(o)
            else:
                st[f][o] += 1
    out = {}
    for f in PICK_FIELDS + BOOL_FIELDS:
        c = st.get(f)
        if not c:
            continue
        has = sum(n for o, n in c.items() if o.startswith(("offered", "not offered", "no question, key has", "bool")))
        asked_v = sum(n for o, n in c.items() if o.startswith(("offered", "not offered", "bool")))
        offered = sum(n for o, n in c.items() if o.startswith("offered"))
        right_v = c["offered: right"] + c["bool: right"]
        empty = sum(n for o, n in c.items() if o.startswith("empty"))
        asked = sum(n for o, n in c.items() if ASKED(o))
        good = sum(n for o, n in c.items() if o in RIGHT)
        out[f] = {"key_has_value": has, "asked": asked_v, "offered": offered if f in PICK_FIELDS else None, "right": right_v, "best_real_right": rank[f],
                  "said_none": c["offered: none"] + c["offered: none (also right)"], "picked_other": c["offered: other"],
                  "not_offered_none": c["not offered: none"], "not_offered_picked": c["not offered: picked"],
                  "key_empty": empty, "empty_none": c["empty: none"], "empty_invented": c["empty: invented"],
                  "questions": asked, "decisions_right": good, "raw": dict(c)}
    tot_q = sum(v["questions"] for v in out.values())
    tot_r = sum(v["decisions_right"] for v in out.values())
    out["_all"] = {"questions": tot_q, "decisions_right": tot_r, "pct": round(100 * tot_r / tot_q, 2) if tot_q else None,
                   "pages": len(per_page)}
    return out


def pct(a, b):
    return "    -" if not b else f"{100 * a / b:5.1f}"


def show(name, tb):
    print(f"\n== {name}: {tb['_all']['pages']} pages, {tb['_all']['questions']} questions, decisions right {tb['_all']['pct']}%")
    print(f"{'field':<15}{'has value':>10}{'asked%':>8}{'offered%':>9}{'right|off%':>11}{'best|off%':>10}{'none|off':>9}{'other|off':>10}"
          f"{'key empty':>10}{'none%':>7}{'decisions':>10}{'right%':>8}")
    for f in PICK_FIELDS + BOOL_FIELDS:
        v = tb.get(f)
        if not v:
            continue
        off = v["offered"] if v["offered"] is not None else v["asked"]
        print(f"{f:<15}{v['key_has_value']:>10}{pct(v['asked'], v['key_has_value']):>8}"
              f"{(pct(v['offered'], v['key_has_value']) if v['offered'] is not None else '    -'):>9}{pct(v['right'], off):>11}"
              f"{(pct(v['best_real_right'], off) if v['offered'] is not None else '    -'):>10}"
              f"{v['said_none']:>9}{v['picked_other']:>10}{v['key_empty']:>10}{pct(v['empty_none'], v['key_empty']):>7}"
              f"{v['questions']:>10}{pct(v['decisions_right'], v['questions']):>8}")


def paired(a_pages, b_pages, groups, n=2000, seed=7):
    """Difference in decisions right (b minus a, points) with a 90% interval, resampling whole shops."""
    by = collections.defaultdict(list)
    for i, g in enumerate(groups):
        by[g].append(i)
    keys = sorted(by)

    def rate(idx, pages):
        q = r = 0
        for i in idx:
            for f, o in pages[i].items():
                if not f.startswith("_rank:") and ASKED(o):
                    q += 1
                    r += o in RIGHT
        return 100 * r / q if q else 0.0
    all_idx = list(range(len(groups)))
    d0 = rate(all_idx, b_pages) - rate(all_idx, a_pages)
    rnd = random.Random(seed)
    ds = []
    for _ in range(n):
        idx = [i for k in (rnd.choice(keys) for _ in keys) for i in by[k]]
        ds.append(rate(idx, b_pages) - rate(idx, a_pages))
    ds.sort()
    return round(d0, 2), round(ds[int(0.05 * n)], 2), round(ds[int(0.95 * n)], 2)


def host_of(url):
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "").removeprefix("www.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", required=True, help="comma list of trace files")
    ap.add_argument("--gold", default="", help="comma list of screenshot keys (any order; pages are found by URL)")
    ap.add_argument("--ctb", action="store_true", help="the trace is part B of the competitor run: its settled truth is the key")
    ap.add_argument("--ctb-decisions", default="")
    ap.add_argument("--drop-sites", default="")
    ap.add_argument("--preds", nargs="*", default=[], help="name=answers.jsonl")
    ap.add_argument("--json", default="")
    ap.add_argument("--by-set", action="store_true")
    a = ap.parse_args()
    key = CompetitorKey(a.ctb_decisions or None, [s for s in a.drop_sites.split(",") if s]) if a.ctb else ScreenshotKey(a.gold.split(","))
    traces = []
    for p in a.trace.split(","):
        tag = os.path.basename(p).replace(".jsonl", "")
        traces.append((tag, [json.loads(l) for l in open(p, encoding="utf-8")]))
    models = [("recorded", None)]
    for item in a.preds:
        name, path = item.split("=", 1)
        models.append((name, {json.loads(l)["id"]: json.loads(l)["answers"] for l in open(path, encoding="utf-8")}))
    out = {}
    pages_of = {}
    groups = []
    for name, preds in models:
        per, by_set = [], {}
        for tag, recs in traces:
            cur = []
            for pi, rec in enumerate(recs):
                g = key.page(rec)
                if g is None or rec.get("error"):
                    continue
                cur.append(score_page(rec, key, g, answers_of(rec, preds, tag, pi)))
                if name == models[0][0]:
                    groups.append(host_of(rec["url"]))
            by_set[tag] = cur
            per += cur
        pages_of[name] = per
        tb = table(per)
        out[name] = {"all": tb, "by_set": {t: table(c) for t, c in by_set.items()}}
        show(name, tb)
        if a.by_set:
            for t, c in by_set.items():
                show(f"{name} / {t}", table(c))
    base = models[0][0]
    for name, _ in models[1:]:
        d, lo, hi = paired(pages_of[base], pages_of[name], groups)
        out[name]["vs_" + base] = {"delta_pts": d, "ci90": [lo, hi]}
        print(f"\n{name} against {base}: {d:+.2f} points of decisions right, 90% interval [{lo:+.2f}, {hi:+.2f}] (shops resampled)")
    if a.json:
        json.dump(out, open(a.json, "w", encoding="utf-8"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
