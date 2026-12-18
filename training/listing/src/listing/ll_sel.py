"""Laya listing: the decode's last step and the choice of its settings on dev (offline, from saved dev inferences).

  python listing/ll_sel.py r1 [r2 r2b ...] [--detail]    ->  OUT/ll/models/<name>.sel.json and a table

decode2 = ll_run.decode, then the types of Laya's cards are set again:
- the ad probability is Laya's own p(ad) / p(entry) (ll_run.decode divides by the smoothed entry probability);
- types "laya": ad when that probability reaches ta; "or": or when the rules say ad; "edit": the rules' type stands unless
  Laya is sure of the opposite (an organic card becomes an ad at ta_add or more, an ad stays unless Laya is at ta_drop or
  less): the same idea as for the list, the rules propose and Laya overrides where it is sure;
- type consistency (tcons): on one page, cards of one template that carry the same ad cues get the same type when nine in
  ten of the others agree, unless Laya is surer than tcons of the odd one out. One wrong type loses a whole page, and
  the ad rules are all-or-nothing per template while Laya's card decisions are not.
The settings are chosen in stages, each on dev (eval2, 93 pages):
  1 the list: one setting at a time, taken only when it wins a page fully right (then a first+last page, then 0.005 of
    entries F1), with the rules' types; from two starts: Laya alone, and the ship pipeline's list.
  2 types and sponsored blocks, from a small grid: among the options within 2 pages of the most pages fully right (a
    2-page difference on 93 pages is noise; coordinator's rule), the one with the best ads F1; then the most pages.
  Between the two starts: more than 2 pages apart, the one with more pages fully right; else the better ads F1 (a gap
  over 0.02); else Laya alone.
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import ll_data as LD  # noqa: E402
import ll_run as R  # noqa: E402

LIST_KEYS = ("tq", "te_in", "te_out", "te_diff", "smooth", "edge", "mix")
TYPE_OPTS = [dict(types="rules", ta=0.5, tcons=0.0)] + \
    [dict(types="laya", ta=ta, tcons=tc) for ta in (0.5, 0.7) for tc in (0.0, 0.9)] + \
    [dict(types="or", ta=0.5, tcons=tc) for tc in (0.0, 0.9)] + \
    [dict(types="edit", ta=0.5, ta_add=x, ta_drop=y, tcons=tc) for x, y in ((0.7, 0.3), (0.9, 0.1), (0.97, 0.03)) for tc in (0.0, 0.9)]
BLOCK_OPTS = [dict(blocks="rules", ts=0.5), dict(blocks="laya", ts=0.5), dict(blocks="laya", ts=0.8), dict(blocks="both", ts=0.5)]
BAND = 2


def decode2(rec, o, P):
    dec = R.decode(rec, o, P)
    tm = P.get("types")
    if tm == "rules" or dec.get("src") == "ship":
        return dec
    pool = o["pool"]
    cards = {c["lid"]: c for c in pool["cards"]}
    m, ta, tc = P.get("mix", 0.0), P.get("ta", 0.5), P.get("tcons", 0.0)
    ship_t = {s[0]: s[1] for s in rec.get("ship_main") or []}
    for b in pool.get("base") or []:
        ship_t.setdefault(b[0], b[1])
    info = []  # per main card: Laya's ad probability, its (template, ad cues) key, the decision before consistency
    for l, t, eq in dec["main"]:
        c = cards.get(l)
        if c is None:
            info.append(None)
            continue
        e, a_ = c["p"][0] + c["p"][1], c["p"][1]
        if m and c.get("n"):
            e, a_ = (1 - m) * e + m * c["n"][0], (1 - m) * a_ + m * c["n"][1]
        p = a_ / max(1e-6, e)
        rule_ad = (ship_t.get(l) or ("sponsored" if any(c["f"][7:11]) else "organic")) == "sponsored"
        if tm == "edit":
            ad = (p > P["ta_drop"]) if rule_ad else (p >= P["ta_add"])
        elif tm == "or":
            ad = p >= ta or rule_ad
        else:
            ad = p >= ta
        info.append((p, (c["sig"], tuple(int(x > 0) for x in c["f"][7:12]), int(c["f"][26] > 0)), ad))
    flip = {}
    if tc:
        groups = defaultdict(list)
        for i, x in enumerate(info):
            if x is not None:
                groups[x[1]].append(i)
        for idx in groups.values():
            if len(idx) < 3:
                continue
            votes = [info[i][2] for i in idx]
            n_ad, oth = sum(votes), len(idx) - 1
            for j, i in enumerate(idx):
                against = (oth - (n_ad - 1)) if votes[j] else n_ad  # how many of the others say the opposite
                if against / oth >= 0.9 and max(info[i][0], 1 - info[i][0]) < tc:
                    flip[i] = not votes[j]
    main = []
    for i, (l, t, eq) in enumerate(dec["main"]):
        if info[i] is None:
            main.append((l, t, eq))
        else:
            main.append((l, "sponsored" if flip.get(i, info[i][2]) else "organic", eq))
    return dict(dec, main=main)


def ev(recs, inf, P):
    return R.agg([R.score(r, decode2(r, inf[r["pid"]], P)) for r in recs if r["pid"] in inf])


def stage1(recs, inf, start):
    P = dict(start, types="rules", blocks="rules", tcons=0.0)
    best = ev(recs, inf, P)
    for _ in range(2):
        for k in LIST_KEYS:
            for v in R.SPACE[k]:
                if v == P[k]:
                    continue
                Q = dict(P, **{k: v})
                a = ev(recs, inf, Q)
                x, y = (a["exact_typed"], a["boundary"]), (best["exact_typed"], best["boundary"])
                if x > y or (x == y and a["f1"] > best["f1"] + 0.005):
                    best, P = a, Q
    return P, best


def stage2(recs, inf, P):
    res = []
    for i, T in enumerate(TYPE_OPTS):
        for j, B in enumerate(BLOCK_OPTS):
            Q = dict(P, **T, **B)
            res.append((ev(recs, inf, Q), Q, i * 10 + j))
    n = res[0][0]["pages"]
    pages = lambda a: round(a["exact_typed"] * n)  # noqa: E731
    top = max(pages(a) for a, _, _ in res)
    band = [x for x in res if pages(x[0]) >= top - BAND]
    a, Q, _ = max(band, key=lambda x: (x[0]["ads_f1"], x[0]["exact_typed"], -x[2]))
    grid = []
    for i, T in enumerate(TYPE_OPTS):  # per typing, its best sponsored-block option by ads F1: the table
        opts = [x for x in res if x[2] // 10 == i]
        b = max(opts, key=lambda x: (x[0]["ads_f1"], -x[2]))
        grid.append({"T": {k: v for k, v in T.items() if not (k == "ta" and T["types"] in ("rules", "edit"))}, "blocks": b[1]["blocks"],
                     "ts": b[1]["ts"], "pages": pages(b[0]), "type_acc": b[0]["type_acc"], "ads_p": b[0]["ads_p"], "ads_r": b[0]["ads_r"],
                     "ads_f1": b[0]["ads_f1"]})
    return Q, a, top, grid


def choose(inf, dev):
    have = [r for r in dev if r["pid"] in inf]
    n = len(have)
    res = {}
    for name, start in (("laya", R.DEFAULT), ("edit", R.SHIPLIKE)):
        P1, a1 = stage1(have, inf, start)
        P2, a2, top, grid = stage2(have, inf, P1)
        res[name] = {"P": P2, "dev": a2, "with_rules_types": a1, "most_pages_in_grid": top, "grid": grid}
    pl, pe = round(res["laya"]["dev"]["exact_typed"] * n), round(res["edit"]["dev"]["exact_typed"] * n)
    fl, fe = res["laya"]["dev"]["ads_f1"], res["edit"]["dev"]["ads_f1"]
    if abs(pl - pe) > BAND:
        chosen = "edit" if pe > pl else "laya"
    elif abs(fl - fe) > 0.02:
        chosen = "edit" if fe > fl else "laya"
    else:
        chosen = "laya"
    return dict(res, chosen=chosen, P=res[chosen]["P"], dev=res[chosen]["dev"]), have


def select(name):
    _, dev, _ = R.load_recs(["eval2"])
    out = {"name": name}
    inf = C.jload(os.path.join(LD.LL, "infer", name + "_dev.json"))
    sel, have = choose(inf, dev)
    out.update(sel)
    out["ship"] = R.agg([R.score(r, R.ship_dec(r)) for r in have])
    out["own"] = R.evalP(have, inf, R.DEFAULT)
    pf = os.path.join(LD.LL, "infer", name + "_fnet_dev.json")
    if os.path.exists(pf):
        out["fnet"], _ = choose(C.jload(pf), dev)
    C.jdump(out, os.path.join(LD.LL, "models", name + ".sel.json"))
    return out


def f(a):
    n = a["pages"]
    return (f"{round(a['exact_typed'] * n)}/{n} fully right | entries right {round(a['exact'] * n)} | first+last {a['boundary']:.3f} | "
            f"F1 {a['f1']:.3f} | type {a['type_acc']:.3f} | ads P/R/F1 {a['ads_p']:.2f}/{a['ads_r']:.2f}/{a['ads_f1']:.2f}")


def show(P, base):
    return {k: v for k, v in P.items() if base.get(k, 0.0 if k == "tcons" else None) != v and not (k in ("ta_add", "ta_drop") and P.get("types") != "edit")}


def type_pages(name, P):
    """Pages that the chosen typing wins or loses against the rules' types on the same list."""
    _, dev, _ = R.load_recs(["eval2"])
    inf = C.jload(os.path.join(LD.LL, "infer", name + "_dev.json"))
    won, lost = [], []
    for r in dev:
        if r["pid"] not in inf:
            continue
        a = R.score(r, decode2(r, inf[r["pid"]], P))
        b = R.score(r, decode2(r, inf[r["pid"]], dict(P, types="rules")))
        if a["exact_typed"] != b["exact_typed"] and a["exact_items"]:
            (won if a["exact_typed"] else lost).append(f"{r['pid'].split('_')[0]} ({a['type_n'] - a['type_ok']} vs {b['type_n'] - b['type_ok']} type errors)")
    return won, lost


if __name__ == "__main__":
    detail = "--detail" in sys.argv
    for name in [x for x in sys.argv[1:] if not x.startswith("--")]:
        if not os.path.exists(os.path.join(LD.LL, "infer", name + "_dev.json")):
            print(f"== {name}: no dev inference")
            continue
        s = select(name)
        print(f"== {name}: staged selection on dev; chosen start: {s['chosen']}")
        print("   ship pipeline            ", f(s["ship"]))
        print("   Laya, own decisions      ", f(s["own"]))
        for k, base in (("laya", R.DEFAULT), ("edit", R.SHIPLIKE)):
            x = s[k]
            print(f"   start {k}: list + rules' types", f(x["with_rules_types"]), {q: v for q, v in x["P"].items() if q in LIST_KEYS and base.get(q) != v})
            print(f"   start {k}: chosen           ", f(x["dev"]), {q: v for q, v in show(x["P"], base).items() if q not in LIST_KEYS})
            if detail:
                for g in x["grid"]:
                    print(f"        {str(g['T']):72s} blocks {g['blocks']:5s} {g['ts']} | pages {g['pages']} | type {g['type_acc']:.3f} | "
                          f"ads {g['ads_p']:.2f}/{g['ads_r']:.2f}/{g['ads_f1']:.2f}")
        if detail:
            won, lost = type_pages(name, s["P"])
            print("   chosen typing against the rules' types on its list: won", won, "| lost", lost)
        if s.get("fnet"):
            x = s["fnet"]
            print(f"   control net ({x['chosen']})        ", f(x["dev"]), show(x["P"], R.DEFAULT if x["chosen"] == "laya" else R.SHIPLIKE))
