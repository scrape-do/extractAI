"""Labels at scale with a two-source agreement rule (11 Nov 2026). Never from an AI model, the gold or the agent parsers.

  python listing/labels2.py --subs train_pages,train2_pages [--workers 6]  ->  OUT/labels2/<pid>.json, _stats.json

Per page:
  1. data source: side data (Shopify products.json, Woo Store API, RSS/Atom feed) or embedded lists (JSON-LD,
     microdata, inline JSON), aligned to DOM cards (train_labels.label_page)
  2. structure source: the page's repeated-card groups (groups.py); the page is kept only when one group matches the
     data-aligned cards (IoU >= 0.8, wrapper-equivalent cards): the two sources agree on the list and its cards
  3. types: a card is "sponsored" when two signals agree (a data flag and a visible disclosure, or a visible disclosure
     and paid-only ad markup / an ad-click URL), "organic" when there is no signal at all, else "unknown" (left out of
     type training)
Labels carry element ids and the record's title/url/price/image only: no agent names, no phone numbers.
"""
import argparse
import concurrent.futures as cf
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

LAB = os.path.join(C.OUT, "labels2")


def _same(lm, a, b):
    if a == b:
        return True
    ea, eb = lm.get(a), lm.get(b)
    if ea is None or eb is None:
        return False
    if not (any(x is eb for x in ea.iterancestors()) or any(x is ea for x in eb.iterancestors())):
        return False
    return C.norm_text(C.text_of(ea)) == C.norm_text(C.text_of(eb))


def label(pid, sub):
    import train_labels as T
    import groups as G
    import ads
    lab = T.label_page(pid, sub)
    if not lab:
        return None, "no data list"
    raw, meta = C.load_page(pid, sub)
    doc = C.parse_doc(raw)
    lm = C.by_lid(doc)
    gold = [it["lid"] for it in lab["items"]]
    gs = G.candidate_groups(doc, lab["url"])
    best = 0.0
    for g in gs[:40]:
        gl = [C.lid(i) for i in g.items]
        gset = set(gl)
        hit = sum(1 for x in gold if x in gset or any(_same(lm, x, y) for y in gl[:300]))
        best = max(best, hit / (len(gl) + len(gold) - hit))
    if best < 0.8:
        return None, f"no agreement ({best:.2f})"
    # types
    import embedded as E
    flags = {}
    for L in E.extract_lists(raw, lab["url"], doc):
        al, _ = E.align(doc, L["records"], lab["url"])
        for e, r in al:
            if r.get("sponsored") is not None:
                flags[C.lid(e)] = r["sponsored"]
    n_sp = n_org = n_unk = 0
    for it in lab["items"]:
        el = lm.get(it["lid"])
        cu = ads.card_cues(el, lab["url"]) if el is not None else {}
        visible = bool(cu.get("text") or cu.get("svg"))
        markup = bool(cu.get("attr") or cu.get("url"))
        flag = next((v for k, v in flags.items() if k == it["lid"] or _same(lm, k, it["lid"])), None)
        if (flag is True and (visible or markup)) or (flag is None and visible and markup):
            t, src = "sponsored", "flag+visible" if flag else "visible+markup"
        elif not visible and not markup and flag is not True:
            t, src = "organic", "no signal"
        else:
            t, src = "unknown", f"flag={flag} visible={visible} markup={markup}"
        it["type"], it["type_src"] = t, src
        n_sp += t == "sponsored"
        n_org += t == "organic"
        n_unk += t == "unknown"
    lab.update({"sub": sub, "agreement_iou": round(best, 3), "vertical": meta.get("vertical"), "lang": meta.get("lang"),
                "n_sponsored": n_sp, "n_unknown": n_unk})
    return lab, "ok"


def work(args):
    pid, sub = args
    try:
        lab, why = label(pid, sub)
    except Exception as e:  # noqa
        return pid, None, f"error {type(e).__name__}"
    if lab:
        C.jdump(lab, os.path.join(LAB, pid + ".json"))
    return pid, lab, why


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subs", default="train_pages,train2_pages")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    os.makedirs(LAB, exist_ok=True)
    done_fp = os.path.join(LAB, "_processed.txt")
    done = set(open(done_fp, encoding="utf-8").read().split()) if os.path.exists(done_fp) else set()
    jobs = []
    for sub in a.subs.split(","):
        for root in (C.OUT, C.RUN):
            d = os.path.join(root, sub)
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                if f.endswith(".json") and not f.startswith("_"):
                    m = C.jload(os.path.join(d, f))
                    if not m.get("raw") and not os.path.exists(os.path.join(LAB, f)) and f[:-5] not in done:
                        jobs.append((f[:-5], sub))
    st = Counter()
    with cf.ProcessPoolExecutor(a.workers) as ex:
        for pid, lab, why in ex.map(work, jobs, chunksize=4):
            with open(done_fp, "a", encoding="utf-8") as fh:
                fh.write(pid + chr(10))
            st[why.split(" (")[0]] += 1
            if lab:
                st["v:" + str(lab.get("vertical"))] += 1
                st["items"] += len(lab["items"])
                st["sponsored"] += lab["n_sponsored"]
    C.jdump(dict(st), os.path.join(LAB, "_stats_last_run.json"))
    print(dict(st))


if __name__ == "__main__":
    main()
