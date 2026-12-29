"""Laya listing: the sequences a page is read with (blocks, then card windows) and the decode of Laya's answers.
Phone numbers and e-mail addresses are masked in every sequence (_mask -> ll_feat.mask_pii), as in training.
The page loop (research: ll_run.infer, batched over many stored pages) is lserve.py here, one page at a time.
Copied by tools/listing_sync.py from scrape-ai/listing/ll_run.py: only the definitions the serving path needs, each
character for character and in source order (27 kept; left out: LL, fold_of, _windows, weak_masked, train_rows, _on_demand, infer, SPACE, score, agg, fmt, ship_dec, evalP, better, search, card_stats, dev_summary, diagnose, errors, edit_stats, fnet_fit, fnet_bundle, fnet_save, fnet_load, fnet_infer, load_recs, gpu_wait, train, dev_cmd, offline, ab, pick).
"""
import re
from collections import Counter


MAX_LEN = 1536
GCAP, VCAP, CCAP, W = 96, 56, 112, 8
G_INS = ("Which block is the main list of results on this page: the entries a visitor searched or browsed for (products, "
         "listings, jobs, articles, search results)? Then say what every block is.")
C_INS = ("For every card: an organic entry of the page's main results list, a sponsored (ad) entry of that list, or not an "
         "entry of it? Then which card is the list's first entry and which is its last.")
ROLE_TXT = ["main results", "ads", "related items", "other"]
NONE_TXT = "none of these blocks is the main list"
MAXV = 3
ADRULE_FRONT = False  # R1 on: a block's ad-rule finding is written right after the scorecard's rank (the 96-token cut ate it)
UNK = "?"             # what a hidden rule view reads as
HEAD_RE = re.compile(r"(^|\| )([A-Z](?:\([^)|]*\))?) (?:in|out)(?: [Dd])? (len [^|]*?)(?= \||$)")
AD_TAIL = re.compile(r" \| ad-rule: (.*)$")
SC_HEAD = re.compile(r"^\[scorecard #\d+/\d+ [\d.]+ \|")


def hide_line(line):
    """A card line without the rules' views: in/out of the rule list, the page-data flag and the ad rules' findings read
    as unknown (the findings' absence is a view too, so the unknown mark is always written)."""
    m = HEAD_RE.search(line)
    if not m:
        return line
    rest = re.sub(r"^ \| ad-rules [^|]*", "", line[m.end():], count=1)
    return f"{line[:m.start()]}{m.group(1)}{m.group(2)} {UNK} {m.group(3)} | ad-rules {UNK}{rest}"


def view_digest(d, hide=False):
    """A block digest as a sequence reads it. hide: the scorecard's rank and score, its ad-cue share, the page-data
    share and the block's ad-rule finding read as unknown. ADRULE_FRONT: the ad-rule finding moves to the front."""
    m = AD_TAIL.search(d)
    cue = m.group(1) if m else None
    if m and (hide or ADRULE_FRONT):
        d = d[:m.start()]
    if hide:
        d = SC_HEAD.sub("[scorecard " + UNK + " |", d, count=1)
        d = re.sub(r" adcue \d+%", " adcue " + UNK, d, count=1)
        d = re.sub(r" data \d+%", "", d, count=1)
        cue = UNK
    if (hide or ADRULE_FRONT) and cue:
        d = d.replace(" |", f" | ad-rule: {cue} |", 1)
    return d


def _mask(row):
    """Phone numbers and e-mail addresses never reach a model: the same masking for training and serving."""
    from ll_feat import mask_pii
    row["opts"] = [mask_pii(o) for o in row["opts"]]
    row["state"] = mask_pii(row["state"])
    return row


def net_probs(net, cards):
    """The measurements-only net's card probabilities [organic, ad, not] (None when no net is given)."""
    if net is None or not cards:
        return None
    import torch
    n, mu, sd = net
    with torch.no_grad():
        return torch.softmax(n((torch.tensor([c["f"] for c in cards], dtype=torch.float32) - mu) / sd), -1).tolist()


def q1_used(rec):
    """Main-list options shown: every block, and at most MAXV inner-level variants (the labelled one always)."""
    use, nv = [], 0
    for oi, (k, lv) in enumerate(rec["q1_opts"]):
        if lv is None:
            use.append(oi)
        elif nv < MAXV or rec.get("q1") == oi:
            use.append(oi)
            nv += 1
    return use


def group_row(rec, labels=True, hide=False):
    opts, caps, q1_set, role_sets, role_y = [], [], [], [], []
    use = q1_used(rec)
    weak = rec.get("weak")
    for oi in use:
        k, lv = rec["q1_opts"][oi]
        gr = rec["groups"][k]
        q1_set.append(len(opts))
        if lv is None:
            opts.append(view_digest(gr["digest"], hide))
            caps.append(GCAP)
            rs = []
            for t in ROLE_TXT:
                rs.append(len(opts))
                opts.append(t)
                caps.append(3)
            role_sets.append(rs)
            role_y.append(gr.get("role", -1) if (labels and not weak) else -1)
        else:
            v = next(x for x in gr["variants"] if x["key"] == lv)
            opts.append(v["digest"])
            caps.append(VCAP)
    q1_set.append(len(opts))
    opts.append(NONE_TXT)
    caps.append(12)
    y1 = -1
    if labels and "q1_iou" in rec:
        if rec.get("q1") is not None:
            y1 = use.index(rec["q1"])
        elif rec["q1_iou"] < 0.2 and not weak:
            y1 = len(use)  # none of these
    return _mask({"ins": G_INS, "opts": opts, "caps": caps,
                  "state": rec["state"] + " | " + ("page data: " + UNK if hide else rec.get("dsum", "")),
                  "sets": [q1_set] + role_sets, "y": [y1] + role_y, "meta": {"pid": rec["pid"], "kind": "g", "use": use}})


def card_rows(rec, pool, labels=True, pick=None, net=None, weak=False, dis_w=1.0, hide_p=0.0, hr=None):
    """One sequence per window of W cards (plus a neighbour each side). weak: entry (type unknown) / not / unknown
    labels of a weak page. dis_w: weight of a card whose right answer differs from the rules' view."""
    cards = pool["cards"]
    n = len(cards)
    if not n:
        return []
    npr = net_probs(net, cards)
    prim = next((g for g in rec["groups"] if g["gi"] == pool["seeds"][0]), None) if pool.get("seeds") else None

    def mk_tail(h):
        t = " | " + pool.get("common", "") + " | " + ("page data: " + UNK if h else rec.get("dsum", "")) + " | list block: " + \
            (view_digest(prim["digest"], h)[:230] if prim else "?")
        if pool.get("level"):
            t += f" | entries at the inner part {pool['level'][-50:]!r}"
        return t + " | " + rec["state"]
    tails = {}
    if weak:
        wk_ = "wm" if weak == "wm" else "wy"  # "wm": the masked weak labels (weak_masked)
        ys = [c.get(wk_, -1) for c in cards]
        f, l = (pool.get("wm_first"), pool.get("wm_last")) if wk_ == "wm" else (pool.get("w_first"), pool.get("w_last"))
        fl_ok = (f is not None, l is not None)
    elif labels and "y" in cards[0]:
        ys = [c["y"] for c in cards]
        ent = [i for i, y_ in enumerate(ys) if y_ != 2]
        f, l = (ent[0], ent[-1]) if ent else (None, None)
        fl_ok = (True, True)
    else:
        ys, f, l, fl_ok = None, None, None, (False, False)
    rows = []
    for s in range(0, n, W):
        if pick is not None and s not in pick:
            continue
        a, b = max(0, s - 1), min(n, s + W + 1)
        opts, caps, sets, y, sw, fs, ls = [], [], [], [], [], [], []
        h = hide_p >= 1.0 or bool(hide_p > 0 and hr is not None and hr.random() < hide_p)  # this window reads without the rules' views
        if h not in tails:
            tails[h] = mk_tail(h)
        for j in range(a, b):
            c = cards[j]
            o0 = len(opts)
            nt = (f"net {UNK} | " if h else f"net e{npr[j][0] + npr[j][1]:.2f} a{npr[j][1]:.2f} | ") if npr else ""
            opts += [f"{j + 1}. {nt}{hide_line(c['line']) if h else c['line']}", "ad", "not an entry", "first", "last"]
            caps += [CCAP, 3, 4, 3, 3]
            sets.append([o0, o0 + 1, o0 + 2])
            yj = ys[j] if ys is not None else -1
            y.append(yj)
            w_ = 1.0
            if dis_w != 1.0 and yj in (0, 1, 2):
                prior_in = bool(c.get("b")) or c.get("d", 0) >= 1.0
                if (yj != 2) != prior_in or (yj != 2 and (yj == 1) != bool(any(c["f"][7:11]))):
                    w_ = dis_w
            sw.append(w_)
            fs.append(o0 + 3)
            ls.append(o0 + 4)
        nf = len(opts)
        opts += ["the first entry is not among these cards", "the last entry is not among these cards"]
        caps += [10, 10]
        sets.append(fs + [nf])
        sets.append(ls + [nf + 1])
        if ys is not None:
            y.append((f - a if (f is not None and a <= f < b) else len(fs)) if fl_ok[0] else -1)
            y.append((l - a if (l is not None and a <= l < b) else len(ls)) if fl_ok[1] else -1)
        else:
            y += [-1, -1]
        sw += [1.0, 1.0]
        rows.append(_mask({"ins": C_INS, "opts": opts, "caps": caps, "state": f"cards {a + 1}-{b} of {n}" + tails[h], "sets": sets,
                           "y": y, "sw": sw, "meta": {"pid": rec["pid"], "kind": "c", "a": a, "b": b, "s": s}}))
    return rows


def pool_key(seeds, level):
    return ",".join(map(str, seeds)) + "|" + (level or "")


DEFAULT = {"tq": 0.0, "te_in": 0.5, "te_out": 0.5, "te_diff": 0.0, "smooth": 0.0, "edge": 0.0, "mix": 0.0, "ta": 0.5,
           "types": "laya", "blocks": "laya", "ts": 0.5}
# the ship pipeline's output, expressed in the same settings: its list stands, its types, its sponsored blocks
SHIPLIKE = {"tq": 1.01, "te_in": 0.0, "te_out": 1.01, "te_diff": 0.0, "smooth": 0.0, "edge": 0.0, "mix": 0.0, "ta": 0.5,
            "types": "rules", "blocks": "rules", "ts": 0.5}


def _ads(rec, o, P, mset):
    out, seen = [], set()
    if P.get("blocks") in ("laya", "both"):
        roles = o.get("roles") or []
        for j, g in enumerate(rec["groups"]):
            r = roles[j] if j < len(roles) else None
            if r and r[1] >= P["ts"] and g["gi"] not in (o.get("seeds") or []):
                eqs = g.get("g") or [None] * len(g["lids"])
                for l, eq in zip(g["lids"], eqs):
                    if l not in mset and l not in seen:
                        seen.add(l)
                        out.append((l, eq))
    if P.get("blocks") in ("rules", "both"):
        for l, eq in rec.get("ship_ads") or []:
            if l not in mset and l not in seen:
                seen.add(l)
                out.append((l, eq))
    return out


def decode(rec, o, P=None):
    """-> {"main": [(lid, type, gold equivalents or None)], "ads": [(lid, eq)], "src"}: the main list and sponsored blocks.
    tq       when Laya's block is another one than the ship pipeline's list and its choice is less sure than tq, the ship
             list stands (0 = Laya's block always, 1.01 = the ship's block always)
    te_in / te_out   entry thresholds for cards in / not in the rules' list (0.5 / 0.5 = Laya alone decides; 0 / 1.01 =
             the rules' list stands)
    te_diff  a card whose template is not the list's usual one needs at least this much
    smooth   share of the template's mean decision mixed into each card
    edge     the first/last-entry choices veto cards outside their span when surer than this
    mix      share of the measurements net's probabilities mixed into Laya's
    types    laya (ad probability against ta) / or (also sponsored when the rules say so) / rules
    blocks   sponsored blocks from Laya's block roles (ts), from the rules, both, or off"""
    P = P or DEFAULT
    pool = o["pool"]
    cards = pool["cards"]
    ship = rec.get("ship_main") or []
    ship_t = {s[0]: s[1] for s in ship}
    for b in pool.get("base") or []:
        ship_t.setdefault(b[0], b[1])
    pl = {c["lid"] for c in cards}
    cover = (sum(1 for s in ship if s[0] in pl) / len(ship)) if ship else 1.0
    q1 = o.get("q1") or []
    qmax = max(q1) if q1 else 1.0
    if ship and cover < 0.5 and qmax < P["tq"]:
        main = [(s[0], s[1], s[2]) for s in ship]
        return {"main": main, "ads": _ads(rec, o, P, {x[0] for x in main}), "src": "ship"}
    base_l = {b[0] for b in pool.get("base") or []}
    ship_l = {s[0] for s in ship} if (ship and cover >= 0.5) else None
    m = P.get("mix", 0.0)
    pe, pa, pri = [], [], []
    for c in cards:
        e, a_ = c["p"][0] + c["p"][1], c["p"][1]
        if m and c.get("n"):
            e, a_ = (1 - m) * e + m * c["n"][0], (1 - m) * a_ + m * c["n"][1]
        pe.append(e)
        pa.append(a_)
        if ship_l is not None:
            pri.append(c["lid"] in ship_l)
        else:
            b = c.get("b")
            pri.append(bool(b if b is not None else c["lid"] in base_l) or c.get("d", 0) >= 1.0)
    if P.get("smooth") and cards:
        by = {}
        for c, x in zip(cards, pe):
            by.setdefault(c["sig"], []).append(x)
        mean = {k: sum(v) / len(v) for k, v in by.items()}
        pe = [(1 - P["smooth"]) * x + P["smooth"] * mean[c["sig"]] if len(by[c["sig"]]) >= 4 else x for c, x in zip(cards, pe)]
    maj = None
    if P.get("te_diff"):
        cnt = Counter(c["sig"] for c, x in zip(cards, pri) if x) or Counter(c["sig"] for c, x in zip(cards, pe) if x >= 0.5)
        maj = cnt.most_common(1)[0][0] if cnt else None
    sel = []
    for i, c in enumerate(cards):
        t = P["te_in"] if pri[i] else P["te_out"]
        if maj is not None and c["sig"] != maj:
            t = max(t, P["te_diff"])
        if pe[i] >= t:
            sel.append(i)
    lid_i = {c["lid"]: i for i, c in enumerate(cards)}
    drop, ss = set(), set(sel)
    for i in sel:  # a card and its inner part: one of them
        ao = cards[i].get("alt_of")
        if ao is not None and ao in lid_i and lid_i[ao] in ss:
            drop.add(lid_i[ao] if pe[i] >= pe[lid_i[ao]] else i)
    sel = [i for i in sel if i not in drop]
    if P.get("edge") and sel:
        fi = max(range(len(cards)), key=lambda i: cards[i].get("pf", 0.0))
        li = max(range(len(cards)), key=lambda i: cards[i].get("pl", 0.0))
        if cards[fi].get("pf", 0.0) >= P["edge"] and fi <= sel[-1]:
            sel = [i for i in sel if i >= fi]
        if sel and cards[li].get("pl", 0.0) >= P["edge"] and li >= sel[0]:
            sel = [i for i in sel if i <= li]
    ta, tm = P["ta"], P.get("types", "laya")
    main = []
    for i in sel:
        c = cards[i]
        rule = ship_t.get(c["lid"]) or ("sponsored" if any(c["f"][7:11]) else "organic")
        lay = "sponsored" if pa[i] / max(1e-6, pe[i]) >= ta else "organic"
        t = rule if tm == "rules" else ("sponsored" if "sponsored" in (lay, rule) else "organic") if tm == "or" else lay
        main.append((c["lid"], t, c.get("g")))
    if ship_l is not None and P["te_in"] <= 0.3:  # ship cards Laya never saw stay (it has no opinion on them)
        extra = [(s[0], s[1], s[2]) for s in ship if s[0] not in pl]
        if extra:
            main = sorted(main + extra, key=lambda x: x[0])
    src = "laya"
    if not main and ship:
        main, src = [(s[0], s[1], s[2]) for s in ship], "ship"
    return {"main": main, "ads": _ads(rec, o, P, {x[0] for x in main}), "src": src}
