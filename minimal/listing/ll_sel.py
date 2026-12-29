"""Laya listing: the decode's last step (types, type consistency). The settings come from the model folder's decode.json.
Copied by tools/listing_sync.py from scrape-ai/listing/ll_sel.py: only the definitions the serving path needs, each
character for character and in source order (1 kept; left out: LIST_KEYS, TYPE_OPTS, BLOCK_OPTS, BAND, ev, stage1, stage2, choose, select, f, show, type_pages).
"""
from collections import defaultdict

import ll_run as R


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
