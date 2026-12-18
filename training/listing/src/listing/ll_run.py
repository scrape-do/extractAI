"""Laya listing: rows, page inference (blocks -> pool -> cards), decode, dev scoring, training rounds.

  python listing/ll_run.py train --name r1 --sets eval1,learn,expand,eval2,weak --init <ckpt dir> [--epochs 4] [--weak-cards 300]
  python listing/ll_run.py dev --ckpt <dir>                      dev tables for a checkpoint (GPU)
  python listing/ll_run.py offline --inf <saved dev inference>   the same tables from a saved inference (no GPU)
  python listing/ll_run.py ab --a r0a --b r0b                    keep b only if dev improves
Stages on a page. The rules' views are in every input (a design decision: the scorecard's view goes INTO Laya's input): per block
the scorecard's rank, score and measurements; per card whether the rule list holds it, whether the page's own data
lists it, the ad rules' findings and a small measurements-only net's opinion. Laya makes the decisions.
  A  one "blocks" sequence: which block (and at which inner level) is the main list, plus a role for every block
  B  the card pool around Laya's blocks (ll_feat.make_pool), CPU
  C  "cards" sequences, 8 cards a window with one neighbour each side: organic entry / sponsored entry / not an entry
     for every card, and which card is the first and the last entry
  D  decode: entries, types, sponsored blocks
Phone numbers and e-mail addresses are masked in every sequence (ll_feat.mask_pii), at training and at serving alike.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import ll_data as LD  # noqa: E402

LL = LD.LL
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


# ---------- rows ----------

def _mask(row):
    """Phone numbers and e-mail addresses never reach a model: the same masking for training and serving."""
    from ll_feat import mask_pii
    row["opts"] = [mask_pii(o) for o in row["opts"]]
    row["state"] = mask_pii(row["state"])
    return row


def fold_of(brand, k=5):
    return int(hashlib.sha1(("fold:" + brand).encode("utf-8")).hexdigest(), 16) % k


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


def _windows(cards, key, rng, rest=0.34):
    """Windows kept for training: those touching the first 3 or the last 3 entries, those holding a card that is not a
    plain organic entry, and about 1 in 3 of the all-organic middle (coordinator's rule, 11 Nov)."""
    n = len(cards)
    ent = [i for i, c in enumerate(cards) if c.get(key, 2) in (0, 1, -2)]
    edge = set(ent[:3] + ent[-3:])
    keep = set()
    for s0 in range(0, n, W):
        core = range(s0, min(n, s0 + W))
        if any(i in edge for i in core) or any(cards[i].get(key, 2) in (1, 2) for i in core) or rng.random() < rest:
            keep.add(s0)
    return keep


def weak_masked(pool):
    """Weak card labels, masked (coordinator, 12 Nov): only the labelled group's cards (an entry, type unknown) and cards
    in other containers (not an entry) are supervised. A card inside the list's container that the group does not hold
    gets no label: under the gold rules an in-flow ad is an entry of the main list, and the site's data leaves it out;
    a promo tile there cannot be told from it. A card with an ad cue gets no label either. "Inside the list's
    container": it shares the cards' usual parent, or sits within two positions of the list's span.
    The first / last entry is supervised only when no unlabelled card that is not of the group lies before / after it."""
    cards = pool["cards"]
    ent = [i for i, c in enumerate(cards) if c.get("y") != 2]
    lo, hi = (ent[0], ent[-1]) if ent else (0, -1)
    out_unk = []
    for i, c in enumerate(cards):
        f = c["f"]
        cue = any(f[7:12]) or f[26] > 0
        if c.get("y") != 2:
            c["wm"] = -1 if cue else -2
        elif cue or "alt_of" in c or f[24] > 0 or lo - 2 <= i <= hi + 2:
            c["wm"] = -1
            out_unk.append(i)
        else:
            c["wm"] = 2
    pool["wm_first"] = lo if (ent and not any(i < lo for i in out_unk)) else None
    pool["wm_last"] = hi if (ent and not any(i > hi for i in out_unk)) else None


def train_rows(recs, weak, epoch, seed, weak_n=None, nets=None, per_site=6, weak_cards=0, dis_w=2.0, hide=0.0, weak_mask=False):
    """One epoch. Every eval1 / learning page, and per site a fresh sample of its expansion pages (so every site weighs
    about the same; pages with ads are twice as likely). An exact page gives its blocks sequence, card windows of its
    gold pool, and sometimes windows of the scorecard's pool when that is another block (what Laya sees after a wrong
    pick). Base pages with ads or marked hard count twice. Weak pages give the blocks sequence, and (weak_cards) card
    windows where their labelled cards equal one repeated-card group exactly.
    nets: measurements nets per brand fold (a page reads the opinion of the net that never saw its brand)."""
    rng = random.Random(1000 * seed + epoch)
    # hide: share of sequences that read without the rules' views (drawn per sequence from its own generator, so the
    # page and window sampling is the same with and without it)
    hr = random.Random(7777 + 1000 * seed + epoch)
    hg = lambda: bool(hide > 0 and hr.random() < hide)  # noqa: E731
    use, by_site = [], {}
    for rec in recs:
        if rec["set"] in ("expand", "factory"):
            by_site.setdefault(rec["brand"], []).append(rec)
        else:
            use.append((rec, True))
    for b in sorted(by_site):
        L = sorted(by_site[b], key=lambda r: -(rng.random() ** (1.0 / (2.0 if r.get("has_ad") else 1.0))))
        use += [(r, False) for r in L[:per_site]]
    rows = []
    for rec, base in use:
        if not rec.get("groups"):
            continue
        net = nets["folds"][fold_of(rec["brand"])] if nets else None
        rep = 2 if base and (rec.get("hard") or rec.get("has_ad")) else 1
        for _ in range(rep):
            rows.append(group_row(rec, hide=hg()))
            po = rec["pools"].get("oracle")
            if po and po["cards"]:
                rows += card_rows(rec, po, pick=_windows(po["cards"], "y", rng), net=net, dis_w=dis_w, hide_p=hide, hr=hr)
            ps = rec["pools"].get("sc1")
            if ps and ps["cards"] and (not po or ps["seeds"] != po["seeds"] or po.get("level")) and rng.random() < 0.5:
                starts = list(range(0, len(ps["cards"]), W))
                rows += card_rows(rec, ps, pick=set(rng.sample(starts, min(len(starts), 3))), net=net, dis_w=dis_w,
                                  hide_p=hide, hr=hr)
    wk = list(weak)
    rng.shuffle(wk)
    for rec in wk[:weak_n if weak_n is not None else len(wk)]:
        if rec.get("groups"):
            rows.append(group_row(rec, hide=hg()))
    if weak_cards:
        wc = [r for r in weak if r["pools"].get("weak")]
        rng.shuffle(wc)
        for rec in wc[:weak_cards]:
            p = rec["pools"]["weak"]
            wk_ = "wm" if weak_mask else "wy"
            if weak_mask and "wm_first" not in p:
                weak_masked(p)
            keep = sorted(_windows(p["cards"], wk_, rng, rest=0.0))
            if len(keep) > 4:
                keep = keep[:2] + keep[-2:]
            net = nets["folds"][fold_of(rec["brand"])] if nets else None
            rows += card_rows(rec, p, pick=set(keep), net=net, weak=wk_, hide_p=hide, hr=hr)
    return rows


# ---------- inference on pages ----------

def _on_demand(args):
    import ll_feat
    pid, sub, root, gold_path, seed_lists = args
    gold = C.jload(gold_path) if gold_path else None
    try:
        return ll_feat.pools_on_demand((pid, sub, root, gold, seed_lists))
    except Exception as e:  # noqa
        return pid, {"error": repr(e)[:200]}


def pool_key(seeds, level):
    return ",".join(map(str, seeds)) + "|" + (level or "")


def infer(model, tok, recs, device, tau_part=0.5, workers=8, log=None, net=None, hide=False):
    """Stages A-C for page records. -> {pid: {"q1": probs over the shown options, "p_none", "use", "pick": [block, level],
    "roles": [[4 probs] per block], "seeds", "level", "pool": the pool with c["p"] = [organic, ad, not], c["pf"],
    c["pl"], c["n"] = the measurements net's [entry, ad]}}."""
    import ll_model as M
    t0 = time.time()
    recs = [r for r in recs if r.get("groups")]
    grows = [group_row(r, labels=False, hide=hide) for r in recs]
    gp = M.predict(model, tok, grows, MAX_LEN, device)
    out, need = {}, []
    for rec, row, pr in zip(recs, grows, gp):
        use = row["meta"]["use"]
        q1 = pr[0] or [1.0] + [0.0] * len(use)
        best = max(range(len(use)), key=lambda i: q1[i])
        k, lv = rec["q1_opts"][use[best]]
        roles = pr[1:]
        gi = rec["groups"][k]["gi"]
        parts = [g["gi"] for j, g in enumerate(rec["groups"]) if j != k and j < len(roles) and roles[j] and roles[j][0] >= tau_part]
        seeds = [gi] + parts
        o = {"q1": q1[:-1], "p_none": q1[-1], "use": use, "pick": [k, lv], "roles": roles, "seeds": seeds, "level": lv}
        key = pool_key(seeds, lv)
        hit = next((p for p in rec["pools"].values() if "seeds" in p and pool_key(p["seeds"], p.get("level")) == key), None)
        if hit is not None:
            o["pool"] = hit
        else:
            need.append((rec, key, seeds, lv))
        out[rec["pid"]] = o
    if need:
        todo = []
        for rec, key, seeds, lv in need:
            cp = os.path.join(LD.POOLS, rec["set"], rec["pid"] + ".json")
            cache = C.jload(cp, {}) if os.path.exists(cp) else {}
            if key in cache:
                out[rec["pid"]]["pool"] = cache[key]
            else:
                todo.append((rec, key, seeds, lv, cp, cache))
        if todo:
            jobs = [(rec["pid"], rec["sub"], rec.get("root"), rec.get("gold_path"), [(seeds, lv)]) for rec, key, seeds, lv, _, _ in todo]
            with cf.ProcessPoolExecutor(workers) as ex:
                for (rec, key, seeds, lv, cp, cache), (pid, res) in zip(todo, ex.map(_on_demand, jobs, chunksize=2)):
                    pool = res.get(key) if isinstance(res, dict) else None
                    if pool is None:  # failed: the scorecard's pool
                        pool = rec["pools"].get("sc1") or {"cards": [], "base": [], "seeds": seeds, "common": ""}
                    else:
                        cache[key] = pool
                        C.jdump(cache, cp)
                    out[pid]["pool"] = pool
    t1 = time.time()
    crows, own = [], []
    for rec in recs:
        o = out[rec["pid"]]
        o["pool"] = json.loads(json.dumps(o["pool"]))  # a private copy: probabilities are written into it
        npr = net_probs(net, o["pool"]["cards"])
        if npr:
            for c, x in zip(o["pool"]["cards"], npr):
                c["n"] = [round(x[0] + x[1], 5), round(x[1], 5)]
        rs = card_rows(rec, o["pool"], labels=False, net=net, hide_p=1.0 if hide else 0.0)
        crows += rs
        own += [rec["pid"]] * len(rs)
    cp_ = M.predict(model, tok, crows, MAX_LEN, device)
    for pid, row, pr in zip(own, crows, cp_):
        cards = out[pid]["pool"]["cards"]
        a, b, s = row["meta"]["a"], row["meta"]["b"], row["meta"]["s"]
        nw = b - a
        for j in range(a, b):
            if s <= j < s + W and pr[j - a]:
                cards[j]["p"] = [round(x, 5) for x in pr[j - a]]
                cards[j]["pf"] = round(pr[nw][j - a], 5) if pr[nw] else 0.0
                cards[j]["pl"] = round(pr[nw + 1][j - a], 5) if pr[nw + 1] else 0.0
    for o in out.values():
        for c in o["pool"]["cards"]:
            c.setdefault("p", [0.0, 0.0, 1.0])
            c.setdefault("pf", 0.0)
            c.setdefault("pl", 0.0)
    if log:
        log(f"infer: {len(recs)} pages, blocks {t1 - t0:.0f}s (pools on demand {len(need)}), cards {time.time() - t1:.0f}s "
            f"({len(crows)} windows)")
    return out


# ---------- decode ----------

DEFAULT = {"tq": 0.0, "te_in": 0.5, "te_out": 0.5, "te_diff": 0.0, "smooth": 0.0, "edge": 0.0, "mix": 0.0, "ta": 0.5,
           "types": "laya", "blocks": "laya", "ts": 0.5}
# the ship pipeline's output, expressed in the same settings: its list stands, its types, its sponsored blocks
SHIPLIKE = {"tq": 1.01, "te_in": 0.0, "te_out": 1.01, "te_diff": 0.0, "smooth": 0.0, "edge": 0.0, "mix": 0.0, "ta": 0.5,
            "types": "rules", "blocks": "rules", "ts": 0.5}
SPACE = {"tq": [0.0, 0.5, 0.8, 0.95, 1.01], "te_in": [0.5, 0.3, 0.15, 0.05, 0.0], "te_out": [0.5, 0.7, 0.9, 0.97, 1.01],
         "te_diff": [0.0, 0.7, 0.9, 0.97], "smooth": [0.0, 0.3, 0.6], "edge": [0.0, 0.6, 0.9], "mix": [0.0, 0.3, 0.6],
         "ta": [0.5, 0.3, 0.7], "types": ["laya", "or", "rules"], "blocks": ["laya", "off", "rules", "both"], "ts": [0.5, 0.8]}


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


def score(rec, dec):
    """score.py's page row from the stored equivalences (no page parsing): boundary, exact, types, ads."""
    items = rec["gold"]["items"]
    G_ = rec["gold"]["main"]
    gpos = {gi: n for n, gi in enumerate(G_)}
    used, pairs = set(), []
    for pi, (l, t, eq) in enumerate(dec["main"]):
        for gi in sorted(i for i in (eq or []) if i in gpos):
            if gi not in used:
                used.add(gi)
                pairs.append((pi, gi))
                break
    P = dec["main"]
    boundary = bool(P and G_ and G_[0] in (P[0][2] or []) and G_[-1] in (P[-1][2] or []))
    exact = len(pairs) == len(G_) == len(P)
    tm = [items[gi][2] == P[pi][1] for pi, gi in pairs]
    gss = {i for i, it in enumerate(items) if it[2] == "sponsored"}
    ps = [(l, eq) for l, t, eq in P if t == "sponsored"] + list(dec["ads"])
    u2, sp_tp = set(), 0
    for l, eq in ps:
        for gi in sorted(i for i in (eq or []) if i in gss):
            if gi not in u2:
                u2.add(gi)
                sp_tp += 1
                break
    return {"pid": rec["pid"], "boundary": boundary, "exact_items": exact, "exact_typed": exact and all(tm), "tp": len(pairs),
            "n_pred": len(P), "n_gold": len(G_), "type_ok": sum(tm), "type_n": len(tm), "sp_tp": sp_tp, "sp_pred": len(ps),
            "sp_gold": len(gss)}


def agg(rows):
    n = max(1, len(rows))
    tp, npred, ng = sum(r["tp"] for r in rows), sum(r["n_pred"] for r in rows), sum(r["n_gold"] for r in rows)
    p, r_ = tp / max(1, npred), tp / max(1, ng)
    ap = sum(r["sp_tp"] for r in rows) / max(1, sum(r["sp_pred"] for r in rows))
    ar = sum(r["sp_tp"] for r in rows) / max(1, sum(r["sp_gold"] for r in rows))
    return {"pages": len(rows), "exact_typed": round(sum(r["exact_typed"] for r in rows) / n, 4),
            "exact": round(sum(r["exact_items"] for r in rows) / n, 4), "boundary": round(sum(r["boundary"] for r in rows) / n, 4),
            "f1": round(2 * p * r_ / max(1e-9, p + r_), 4),
            "type_acc": round(sum(r["type_ok"] for r in rows) / max(1, sum(r["type_n"] for r in rows)), 4),
            "ads_p": round(ap, 3), "ads_r": round(ar, 3), "ads_f1": round(2 * ap * ar / max(1e-9, ap + ar), 3)}


def fmt(a):
    n = a["pages"]
    return (f"fully right {a['exact_typed']:.3f} ({round(a['exact_typed'] * n)}/{n}) | first+last {a['boundary']:.3f} | F1 {a['f1']:.3f} | "
            f"type {a['type_acc']:.3f} | ads P/R {a['ads_p']:.2f}/{a['ads_r']:.2f}")


def ship_dec(rec):
    """The ship pipeline's output from the record (its main list with rule types, its sponsored blocks)."""
    return {"main": [(s[0], s[1], s[2]) for s in rec.get("ship_main") or []], "ads": [(l, eq) for l, eq in rec.get("ship_ads") or []]}


def evalP(recs, inf, P):
    return agg([score(r, decode(r, inf[r["pid"]], P)) for r in recs if r["pid"] in inf])


def better(new, old, key):
    """A setting is taken only when it wins a page fully right (on equal pages: a first+last page; then 0.005 of entries
    F1). A sponsored-block setting must add 0.02 of ads F1 without losing a page."""
    a, b = (new["exact_typed"], new["boundary"]), (old["exact_typed"], old["boundary"])
    if key in ("blocks", "ts"):
        return a >= b and new["ads_f1"] > old["ads_f1"] + 0.02
    if a != b:
        return a > b
    return new["f1"] > old["f1"] + 0.005


def search(recs, inf, start, passes=2):
    """Decode settings chosen on dev, one setting at a time, from a starting point (Laya alone, or the ship's output)."""
    P = dict(start)
    best = evalP(recs, inf, P)
    for _ in range(passes):
        for k, vals in SPACE.items():
            for v in vals:
                if v == P[k]:
                    continue
                Q = dict(P, **{k: v})
                a_ = evalP(recs, inf, Q)
                if better(a_, best, k):
                    best, P = a_, Q
    return P, best


def card_stats(recs, inf):
    """Card decisions against the labels (dev pools carry them): a finer signal than 93 pages."""
    n = ok = fp = fn = 0
    ad_tp = ad_p = ad_g = 0
    pick_ok = pick_n = 0
    for r in recs:
        o = inf.get(r["pid"])
        if not o:
            continue
        for c in o["pool"]["cards"]:
            if "y" not in c:
                continue
            e, ge = c["p"][0] + c["p"][1] >= 0.5, c["y"] != 2
            n += 1
            ok += e == ge
            fp += e and not ge
            fn += ge and not e
            if e and ge:
                isad = c["p"][1] >= c["p"][0]
                ad_p += isad
                ad_g += c["y"] == 1
                ad_tp += isad and c["y"] == 1
        if r.get("q1") is not None and o.get("pick") is not None:
            pick_n += 1
            pick_ok += list(o["pick"]) == list(r["q1_opts"][r["q1"]])
    return {"cards": n, "entry_acc": round(ok / max(1, n), 4), "extra": fp, "missing": fn,
            "ad_p": round(ad_tp / max(1, ad_p), 3), "ad_r": round(ad_tp / max(1, ad_g), 3),
            "block_pick_acc": round(pick_ok / max(1, pick_n), 3), "pick_pages": pick_n}


def dev_summary(recs, inf, log=print, tag="laya"):
    have = [r for r in recs if r["pid"] in inf]
    res = {"ship": agg([score(r, ship_dec(r)) for r in have]), "laya": evalP(have, inf, DEFAULT), "cards": card_stats(have, inf)}
    P1, a1 = search(have, inf, DEFAULT)
    P2, a2 = search(have, inf, SHIPLIKE)
    res["search_laya"] = dict(a1, P=P1)
    res["search_edit"] = dict(a2, P=P2)
    log(f"  ship pipeline (reference)        {fmt(res['ship'])}")
    log(f"  {tag}, its own decisions      {fmt(res['laya'])}")
    log(f"  {tag}, decode chosen on dev   {fmt(a1)}   {json.dumps({k: v for k, v in P1.items() if v != DEFAULT[k]})}")
    log(f"  ship list edited by {tag}     {fmt(a2)}   {json.dumps({k: v for k, v in P2.items() if v != SHIPLIKE[k]})}")
    log(f"  cards: {json.dumps(res['cards'])}")
    return res


def diagnose(recs, inf, P=None, log=print, show=0):
    """Why pages are not fully right: wrong block, entries outside the pool, a wrong card decision, a wrong type."""
    P = P or DEFAULT
    cls, card = Counter(), Counter()
    ex = []
    for r in recs:
        o = inf.get(r["pid"])
        if o is None:
            continue
        dec = decode(r, o, P)
        row = score(r, dec)
        if row["exact_typed"]:
            cls["fully right"] += 1
            continue
        gm = set(r["gold"]["main"])
        covered = {i for c in o["pool"]["cards"] for i in (c.get("g") or []) if i in gm}
        prim = next((g for g in r["groups"] if g["gi"] == o["seeds"][0]), None) if o.get("seeds") else None
        fp = sum(1 for l, t, eq in dec["main"] if not any(i in gm for i in (eq or [])))
        fn = row["n_gold"] - row["tp"]
        if row["exact_items"]:
            k = "type only"
        elif prim is not None and prim.get("role") != 0 and len(covered) < 0.5 * len(gm):
            k = "wrong block"
        elif len(covered) < len(gm) and fp == 0 and len(covered) == row["tp"]:
            k = "entries outside the pool"
        elif fp and fn:
            k = "cards: extra and missing"
        elif fp:
            k = "cards: extra only"
        elif fn:
            k = "cards: missing only" if len(covered) == len(gm) else "missing (some outside the pool)"
        else:
            k = "other"
        cls[k] += 1
        card["extra"] += fp
        card["missing"] += fn
        card["type wrong"] += row["type_n"] - row["type_ok"]
        if len(ex) < show:
            ex.append(f"{r['pid']} | {k} | gold {row['n_gold']} pred {row['n_pred']} tp {row['tp']} extra {fp} in pool {len(covered)}")
    log("  page classes: " + json.dumps(dict(cls.most_common()), ensure_ascii=False))
    log("  cards on the wrong pages: " + json.dumps(dict(card)))
    for e in ex:
        log("    " + e)
    return dict(cls)


def errors(recs, inf, P=None, log=print):
    """Which cards go wrong: against the ship list (in / out), the list's template, and the ad rules."""
    P = P or DEFAULT
    fp, fn, ty = Counter(), Counter(), Counter()
    for r in recs:
        o = inf.get(r["pid"])
        if not o:
            continue
        chosen = {l: t for l, t, _ in decode(r, o, P)["main"]}
        cards = o["pool"]["cards"]
        ship_l = {s[0] for s in r.get("ship_main") or []}
        mc = Counter(c["sig"] for c in cards if c.get("y", 2) != 2).most_common(1)
        maj = mc[0][0] if mc else None
        for c in cards:
            if "y" not in c:
                continue
            inl, ent = c["lid"] in chosen, c["y"] != 2
            tag = ("in ship list" if c["lid"] in ship_l else "not in ship list") + \
                (", list template" if c["sig"] == maj else ", other template") + (", inner part" if "alt_of" in c else "")
            if inl and not ent:
                fp[tag] += 1
            elif ent and not inl:
                fn[tag] += 1
            elif inl and ent:
                gt = "sponsored" if c["y"] == 1 else "organic"
                if chosen[c["lid"]] != gt:
                    ty[f"{gt} typed {chosen[c['lid']]}, rule cue {'yes' if any(c['f'][7:11]) else 'no'}"] += 1
    log("  extra cards: " + json.dumps(dict(fp.most_common())))
    log("  missing cards (in the pool): " + json.dumps(dict(fn.most_common())))
    log("  type errors: " + json.dumps(dict(ty.most_common())))


def edit_stats(recs, inf, P=None):
    """Laya's edits to the rule list (the ship pipeline's main list): cards added, cards dropped, types changed, each
    right or wrong against the labels; and the pages those edits won or lost."""
    P = P or DEFAULT
    st = Counter()
    for r in recs:
        o = inf.get(r["pid"])
        if not o:
            continue
        gm, items = set(r["gold"]["main"]), r["gold"]["items"]

        def keyed(lst):
            out = {}
            for l, t, eq in lst:
                g = sorted(i for i in (eq or []) if i in gm)
                out[("g", g[0]) if g else ("l", l)] = t
            return out
        dec = decode(r, o, P)
        L, S = keyed(dec["main"]), keyed([(x[0], x[1], x[2]) for x in r.get("ship_main") or []])
        changed = False
        for k, t in L.items():
            if k not in S:
                st["added, right" if k[0] == "g" else "added, wrong"] += 1
                changed = True
            elif t != S[k] and k[0] == "g":
                st["type changed, right" if t == items[k[1]][2] else "type changed, wrong"] += 1
                changed = True
        for k in S:
            if k not in L:
                st["dropped, wrong" if k[0] == "g" else "dropped, right"] += 1
                changed = True
        if changed:
            a_, b_ = score(r, dec)["exact_typed"], score(r, ship_dec(r))["exact_typed"]
            st["pages edited"] += 1
            st["pages won" if (a_ and not b_) else "pages lost" if (b_ and not a_) else "pages with the same result"] += 1
    return dict(st)


# ---------- control: card decisions from measurements only (no text) ----------

def fnet_fit(tr, seed=0, epochs=None, log=print):
    """A small net on the cards' numeric measurements (ll_feat's f vector): the same three-way card decision, the same
    training pages and pools, no text. A control (what Laya's reading adds) and an input to Laya (its opinion)."""
    import torch
    torch.manual_seed(seed)
    X, y = [], []
    for r in tr:
        for p in r["pools"].values():
            for c in p["cards"]:
                if c.get("y") in (0, 1, 2):
                    X.append(c["f"])
                    y.append(c["y"])
    if len(X) < 200:
        return None
    X, y = torch.tensor(X, dtype=torch.float32), torch.tensor(y)
    epochs = epochs or max(8, min(40, int(600000 / max(1, len(X)))))
    bs = 256 if len(X) < 60000 else 1024
    mu, sd = X.mean(0), X.std(0) + 1e-6
    net = torch.nn.Sequential(torch.nn.Linear(X.shape[1], 96), torch.nn.GELU(), torch.nn.Dropout(0.1), torch.nn.Linear(96, 96),
                              torch.nn.GELU(), torch.nn.Linear(96, 3))
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-3)
    loss = None
    for ep in range(epochs):
        net.train()
        perm = torch.randperm(len(X))
        for i in range(0, len(perm), bs):
            b = perm[i:i + bs]
            loss = torch.nn.functional.cross_entropy(net((X[b] - mu) / sd), y[b])
            opt.zero_grad()
            loss.backward()
            opt.step()
    net.eval()
    log(f"features-net: {len(X)} cards, {sum(p.numel() for p in net.parameters())} weights, last loss {loss.item():.4f}")
    return net, mu, sd


def fnet_bundle(tr, log=print):
    """Nets for stacking: one per brand fold (trained without that fold's brands; a training page reads the opinion of
    the net that never saw its brand) and one on every training page (dev and test pages read that one)."""
    al = fnet_fit(tr, seed=9, log=log)
    folds = []
    for k in range(5):
        n = fnet_fit([r for r in tr if fold_of(r["brand"]) != k], seed=k, log=lambda *x: None)
        folds.append(n or al)
    return {"folds": folds, "all": al}


def fnet_save(nets, path):
    import torch
    pack = lambda n: {"state": n[0].state_dict(), "mu": n[1], "sd": n[2]}  # noqa: E731
    torch.save({"folds": [pack(n) for n in nets["folds"]], "all": pack(nets["all"])}, path)


def fnet_load(path):
    import torch
    d = torch.load(path, map_location="cpu")

    def unpack(x):
        net = torch.nn.Sequential(torch.nn.Linear(x["mu"].shape[0], 96), torch.nn.GELU(), torch.nn.Dropout(0.1),
                                  torch.nn.Linear(96, 96), torch.nn.GELU(), torch.nn.Linear(96, 3))
        net.load_state_dict(x["state"])
        net.eval()
        return net, x["mu"], x["sd"]
    return {"folds": [unpack(x) for x in d["folds"]], "all": unpack(d["all"])}


def fnet_infer(fn, recs):
    """Same output shape as infer(): the scorecard's block and pool, card probabilities from the measurements net."""
    out = {}
    for r in recs:
        p = r["pools"].get("sc1")
        if not p:
            continue
        pool = json.loads(json.dumps(p))
        npr = net_probs(fn, pool["cards"])
        if npr:
            for c, x in zip(pool["cards"], npr):
                c["p"], c["pf"], c["pl"] = [round(v, 5) for v in x], 0.0, 0.0
                c["n"] = [round(x[0] + x[1], 5), round(x[1], 5)]
        out[r["pid"]] = {"pool": pool, "roles": [], "seeds": p.get("seeds", []), "pick": None, "q1": [], "p_none": 0.0, "level": None}
    return out


# ---------- training rounds ----------

def load_recs(sets):
    tr, dev, weak = [], [], []
    for s in sets:
        for r in LD.load_set(s):
            if r.get("test"):
                continue
            if r.get("weak"):
                if r.get("allowed") and r.get("groups"):
                    weak.append(r)
            elif r.get("dev"):
                dev.append(r)
            elif r.get("allowed"):
                r["has_ad"] = any(c.get("y") == 1 for p in r["pools"].values() for c in p["cards"])
                tr.append(r)
    devb = {r["brand"] for r in dev}
    tr = [r for r in tr if r["brand"] not in devb]
    weak = [r for r in weak if r["brand"] not in devb]
    return tr, dev, weak


def gpu_wait(label):
    """The GPU is ours (coordinator, 12 Nov): no gpu.pause, commit headroom >= 6 GB before a start, C: >= 1.5 GB, D: >= 3 GB."""
    import shutil
    import guard
    while True:
        why = []
        if os.path.exists(guard.PAUSE):
            why.append("gpu.pause")
        if guard.free_commit() < 6e9:
            why.append(f"commit {guard.free_commit() / 1e9:.1f} GB < 6")
        if os.environ.get("LISTING_FLOOR_SYSTEM") and shutil.disk_usage(os.environ["LISTING_FLOOR_SYSTEM"]).free < 1.5e9:
            why.append("C: < 1.5 GB")
        if os.environ.get("LISTING_FLOOR_DATA") and shutil.disk_usage(os.environ["LISTING_FLOOR_DATA"]).free < 3e9:
            why.append("D: < 3 GB")
        if not why:
            return
        print(f"[gpu_wait] {label}: {'; '.join(why)}", flush=True)
        time.sleep(30)


def train(a):
    global ADRULE_FRONT
    import torch
    import ll_model as M
    ovp = os.path.join(LL, "train_overrides.json")  # settings per round name (a chain that is already running reads them)
    ov = ((C.jload(ovp) if os.path.exists(ovp) else None) or {}).get(a.name) or {}
    for k_, v_ in ov.items():
        setattr(a, k_, v_)
    ADRULE_FRONT = bool(a.adrule_front)
    logf = open(os.path.join(LL, "logs", a.name + ".log"), "a", encoding="utf-8")
    lines = []

    def log(*x):
        s = " ".join(str(v) for v in x)
        print(s, flush=True)
        logf.write(time.strftime("%H:%M:%S ") + s + "\n")
        logf.flush()
        lines.append(s)
    gpu_wait(a.name)
    tr, dev, weak = load_recs(a.sets.split(","))
    if os.environ.get("LL_SMOKE"):
        wc = [w for w in weak if w["pools"].get("weak")]
        tr, dev, weak = tr[:10], dev[:8], wc[:15] + weak[:15]
    n_wc = sum(1 for w in weak if w["pools"].get("weak"))
    log(f"{a.name}: train pages {len(tr)} {dict(Counter(r['set'] for r in tr))}, sites {len({r['brand'] for r in tr})}, "
        f"pages with ads {sum(1 for r in tr if r.get('has_ad'))}; weak {len(weak)} (card labels on {n_wc}, used {a.weak_cards}); "
        f"dev {len(dev)}; start {a.init or a.base}; rule views hidden on {a.hide_views:.0%} of training sequences; "
        f"block ad-rule first {bool(a.adrule_front)}; weak card labels masked {bool(a.weak_mask)}")
    nets = fnet_bundle(tr, log=log)
    fnet_save(nets, os.path.join(LL, "models", a.name + ".fnet.pt"))
    log("control, measurements net (scorecard's block, no text):")
    fn_inf = fnet_infer(nets["all"], dev)
    fn_res = dev_summary(dev, fn_inf, log=log, tag="net")
    C.jdump(fn_inf, os.path.join(LL, "infer", a.name + "_fnet_dev.json"))
    model, tok, cfg = M.load(a.base, a.init)
    device = torch.device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    best = {"key": None, "epoch": 0, "state": None, "res": None, "inf": None}
    hist = []

    def on_epoch(ep, h):
        inf = infer(model, tok, dev, device, log=log, net=nets["all"])
        res = dev_summary(dev, inf, log=log)
        key = (max(res["search_laya"]["exact_typed"], res["search_edit"]["exact_typed"]), res["laya"]["exact_typed"],
               res["laya"]["boundary"], res["cards"]["entry_acc"])
        hist.append(dict(h, dev=res))
        C.jdump(hist, os.path.join(LL, "curves", a.name + ".json"))
        if best["key"] is None or key > best["key"]:
            best.update(key=key, epoch=ep + 1, res=res, inf=inf,
                        state={k: v.detach().to("cpu", torch.bfloat16).clone() for k, v in model.state_dict().items()})
        import guard
        if os.path.exists(guard.PAUSE):
            return False
    M.train(model, tok, lambda ep: train_rows(tr, weak, ep, a.seed, weak_n=a.weak_n, nets=nets, per_site=a.per_site,
                                              weak_cards=a.weak_cards, dis_w=a.dis_w, hide=a.hide_views,
                                              weak_mask=bool(a.weak_mask)),
            MAX_LEN, device, epochs=a.epochs, enc_lr=a.lr, head_lr=4 * a.lr, budget=a.budget, accum=a.accum, seed=a.seed,
            on_epoch=on_epoch, log=log, grad_ckpt=bool(a.grad_ckpt))
    model.load_state_dict({k: v.float() for k, v in best["state"].items()})
    out = M.save(model, tok, cfg, "ll-" + a.name, MAX_LEN)
    C.jdump(best["inf"], os.path.join(LL, "infer", a.name + "_dev.json"))
    log(f"saved {out}, best epoch {best['epoch']} of {len(hist)}")
    log("best epoch, default decode:")
    diagnose(dev, best["inf"], DEFAULT, log=log)
    errors(dev, best["inf"], DEFAULT, log=log)
    extra = {}
    try:  # two more dev rows (inference only)
        pe_ = best["res"]["search_edit"]["P"]
        extra["edits_own"] = edit_stats(dev, best["inf"], DEFAULT)
        extra["edits_edit_decode"] = edit_stats(dev, best["inf"], pe_)
        log("Laya's edits to the rule list, its own decisions: " + json.dumps(extra["edits_own"]))
        log("Laya's edits to the rule list, edit decode chosen on dev: " + json.dumps(extra["edits_edit_decode"]))
        inf_h = infer(model, tok, dev, device, log=log, net=nets["all"], hide=True)
        C.jdump(inf_h, os.path.join(LL, "infer", a.name + "_dev_hidden.json"))
        have_h = [r for r in dev if r["pid"] in inf_h]
        extra["hidden"] = {"laya": evalP(have_h, inf_h, DEFAULT), "cards": card_stats(have_h, inf_h)}
        log(f"  laya, rule views hidden, own decisions  {fmt(extra['hidden']['laya'])}")
        log(f"  cards with the views hidden: {json.dumps(extra['hidden']['cards'])}")
    except Exception as e:  # noqa
        log("extra dev rows failed: " + repr(e)[:300])
    info = {"name": a.name, "extra": extra, "ckpt": out, "sha16": M.sha16(out), "best_epoch": best["epoch"], "dev": best["res"], "fnet_dev": fn_res,
            "hist": hist, "train_pages": len(tr), "weak_pages": len(weak), "weak_card_pages": n_wc, "dev_pages": len(dev),
            "args": vars(a), "train_pids": [r["pid"] for r in tr], "train_brands": len({r["brand"] for r in tr})}
    C.jdump(info, os.path.join(LL, "models", a.name + ".json"))
    with open(os.path.join(LL, "models", a.name + ".txt"), "w", encoding="utf-8") as f:
        keep = [s for s in lines if not s.startswith("  epoch ") and not s.startswith("infer:")]
        f.write("\n".join(keep) + "\n")


def dev_cmd(a):
    global ADRULE_FRONT
    import torch
    import ll_model as M
    _, dev, _ = load_recs(a.sets.split(","))
    name = a.name or os.path.basename(a.ckpt.rstrip("/\\"))[3:]
    cdp = os.path.join(LL, "models", name + ".json")
    ADRULE_FRONT = bool((((C.jload(cdp) if os.path.exists(cdp) else None) or {}).get("args") or {}).get("adrule_front"))
    model, tok, cfg = M.load(ckpt=a.ckpt)
    device = torch.device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    model.to(device).eval()
    fp = a.fnet or os.path.join(LL, "models", name + ".fnet.pt")
    nets = fnet_load(fp) if os.path.exists(fp) else None
    inf = infer(model, tok, dev, device, log=print, net=nets["all"] if nets else None)
    C.jdump(inf, os.path.join(LL, "infer", name + "_dev.json"))
    dev_summary(dev, inf)
    diagnose(dev, inf, DEFAULT, show=a.show)
    errors(dev, inf, DEFAULT)
    print("Laya's edits to the rule list, its own decisions:", json.dumps(edit_stats(dev, inf, DEFAULT)))
    if a.hide:
        inf_h = infer(model, tok, dev, device, log=print, net=nets["all"] if nets else None, hide=True)
        C.jdump(inf_h, os.path.join(LL, "infer", name + "_dev_hidden.json"))
        print("  laya, rule views hidden, own decisions ", fmt(evalP([r for r in dev if r["pid"] in inf_h], inf_h, DEFAULT)))


def offline(a):
    """The dev tables, the two decode ideas and the error breakdown from a saved dev inference (no GPU)."""
    _, dev, _ = load_recs(a.sets.split(","))
    inf = C.jload(a.inf)
    have = [r for r in dev if r["pid"] in inf]
    print(f"{os.path.basename(a.inf)}: {len(have)} dev pages")
    dev_summary(dev, inf)
    print("  SHIPLIKE settings reproduce the ship pipeline:", fmt(evalP(have, inf, SHIPLIKE)))
    print("decode ideas, on Laya's own decisions:")
    for name, P in (("a card of another template needs 0.7", dict(DEFAULT, te_diff=0.7)),
                    ("a card of another template needs 0.9", dict(DEFAULT, te_diff=0.9)),
                    ("a card of another template needs 0.97", dict(DEFAULT, te_diff=0.97)),
                    ("first/last choice vetoes outside its span (0.6)", dict(DEFAULT, edge=0.6)),
                    ("first/last choice vetoes outside its span (0.9)", dict(DEFAULT, edge=0.9)),
                    ("both (0.9, 0.6)", dict(DEFAULT, te_diff=0.9, edge=0.6)),
                    ("a card not in the rules' list needs 0.9", dict(DEFAULT, te_out=0.9)),
                    ("the rules' list stands, Laya only removes (0.5)", dict(DEFAULT, te_out=1.01)),
                    ("the rules' list stands, Laya types only", dict(DEFAULT, te_in=0.0, te_out=1.01))):
        print(f"  {name:50s} {fmt(evalP(have, inf, P))}")
    print("error breakdown, default decode:")
    diagnose(dev, inf, DEFAULT, show=a.show)
    errors(dev, inf, DEFAULT)


def ab(a):
    """Keep b (the added training signal) only if dev improves: no fewer pages fully right (own decisions and best
    decode), and a gain in pages fully right, first+last pages or card accuracy."""
    A, B = (C.jload(os.path.join(LL, "models", n + ".json")) for n in (a.a, a.b))

    def m(x):
        d = x["dev"]
        return {"exact": d["laya"]["exact_typed"], "boundary": d["laya"]["boundary"], "f1": d["laya"]["f1"],
                "cards": d["cards"]["entry_acc"], "best": max(d["search_laya"]["exact_typed"], d["search_edit"]["exact_typed"])}
    ma, mb = m(A), m(B)
    keep = mb["exact"] >= ma["exact"] and mb["best"] >= ma["best"] and (
        mb["exact"] > ma["exact"] or mb["best"] > ma["best"] or mb["boundary"] > ma["boundary"] or mb["cards"] > ma["cards"] + 0.001)
    out = {"a": a.a, "b": a.b, "ma": ma, "mb": mb, "keep_b": bool(keep), "winner": a.b if keep else a.a}
    C.jdump(out, os.path.join(LL, f"ab_{a.a}_{a.b}.json"))
    print("A/B", json.dumps(out))


def pick(a):
    """Two arms on dev (coordinator's rule, 12 Nov): pages fully right decide (the better of the two dev-chosen decodes,
    which is what would be registered); a difference of 2 pages or less is a tie; then the better ad numbers (card-level
    F1, a gap over 0.02); then a, the simpler arm."""
    A, B = (C.jload(os.path.join(LL, "models", n + ".json")) for n in (a.a, a.b))

    def m(x):
        d = x["dev"]
        n, c = d["laya"]["pages"], d["cards"]
        best = max(d["search_laya"]["exact_typed"], d["search_edit"]["exact_typed"])
        return {"pages_best": round(best * n), "pages_own": round(d["laya"]["exact_typed"] * n), "card_acc": c["entry_acc"],
                "ad_p": c["ad_p"], "ad_r": c["ad_r"], "ad_f1": round(2 * c["ad_p"] * c["ad_r"] / max(1e-9, c["ad_p"] + c["ad_r"]), 3)}
    ma, mb = m(A), m(B)
    if abs(ma["pages_best"] - mb["pages_best"]) > 2:
        win, why = (a.a if ma["pages_best"] > mb["pages_best"] else a.b), "pages fully right"
    elif abs(ma["ad_f1"] - mb["ad_f1"]) > 0.02:
        win, why = (a.a if ma["ad_f1"] > mb["ad_f1"] else a.b), "tie on pages (2 or fewer apart); better ad numbers"
    else:
        win, why = a.a, "tie on pages and on ads; the simpler arm"
    out = {"a": a.a, "b": a.b, "ma": ma, "mb": mb, "winner": win, "why": why}
    C.jdump(out, os.path.join(LL, f"pick_{a.a}_{a.b}.json"))
    print("PICK", json.dumps(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--name")
    ap.add_argument("--sets", default="eval1,learn,expand,eval2,weak")
    ap.add_argument("--base", default="laya")
    ap.add_argument("--init")
    ap.add_argument("--ckpt")
    ap.add_argument("--inf")
    ap.add_argument("--fnet")
    ap.add_argument("--a")
    ap.add_argument("--b")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--lr", type=float, default=2.5e-5)
    ap.add_argument("--budget", type=int, default=6200)
    ap.add_argument("--accum", type=int, default=4)
    ap.add_argument("--weak-n", type=int, default=600)
    ap.add_argument("--weak-cards", type=int, default=0)
    ap.add_argument("--per-site", type=int, default=6)
    ap.add_argument("--dis-w", type=float, default=2.0)
    ap.add_argument("--vram-frac", type=float, default=0.62)
    ap.add_argument("--grad-ckpt", type=int, default=1)
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--hide-views", type=float, default=0.0)
    ap.add_argument("--adrule-front", type=int, default=0)
    ap.add_argument("--hide", action="store_true")
    ap.add_argument("--weak-mask", type=int, default=0)
    a = ap.parse_args()
    for d in ("logs", "curves", "models", "infer"):
        os.makedirs(os.path.join(LL, d), exist_ok=True)
    {"train": train, "dev": dev_cmd, "offline": offline, "ab": ab, "pick": pick}[a.cmd](a)
