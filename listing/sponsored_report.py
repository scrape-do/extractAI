"""Paid vs organic: what evidence each gold sponsored entry carries, and where each approach wins and loses.

  python listing/sponsored_report.py A-learn D+Alearn B E1  ->  OUT/scores/sponsored.json and a table
Evidence on the gold sponsored card (multilingual cue detector in dom.ad_evidence):
  label     an ad disclosure word as its own short text inside the card (Sponsored, Anzeige, Reklam, [PR], 広告 ...)
  ad_url    an ad-click URL inside the card
  ad_attr   ad markup in class/id/data attributes only
  none      no cue inside the card (label drawn as SVG/CSS/image, or only on the block heading)
Per approach: recall by evidence class; false positives split into "gold organic card flagged" and "not a gold card".
"""
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import score as S  # noqa: E402
from dom import ad_evidence  # noqa: E402
import assemble  # noqa: E402


def ev_class(el):
    e = ad_evidence(el)
    if e["label"]:
        return "label"
    if e["ad_url"]:
        return "ad_url"
    if e["ad_attr"] and assemble.STRONG_ATTR.search(e["ad_attr"]):
        return "ad_attr"
    return "none"


def fp_kind(D, l, gold_all, gold_org):
    """Why a predicted sponsored item is not a gold sponsored entry."""
    e = D.lm.get(l)
    if e is None:
        return "other"
    if any(D.same(l, o) for o in gold_org[:500]):
        return "gold_organic"
    txt = C.text_of(e, 200)
    links = e.xpath(".//a[@href]") + ([e] if e.tag == "a" and e.get("href") else [])
    if len(txt) < 3 and not links:
        return "empty_slot"
    gl = set(gold_all)
    if sum(1 for d in e.iterdescendants() if isinstance(d.tag, str) and C.lid(d) in gl) >= 2:
        return "container"
    if any(C.lid(x) in gl for x in e.iterancestors()):
        return "inside_gold_card"
    return "other_non_entry"


def main():
    approaches = sys.argv[1:]
    gold_cls = Counter()
    rec = {a: defaultdict(lambda: [0, 0]) for a in approaches}
    fp = {a: Counter() for a in approaches}
    per_page = {a: {} for a in approaches}
    org_cues = Counter()
    for pid in S.usable_pages():
        g = C.jload(os.path.join(C.GOLD, pid + ".json"))
        D = S.Doc(pid)
        gs = [(it["lid"], L["role"]) for L in g["lists"] for it in L["items"] if it["type"] == "sponsored"]
        go = [it["lid"] for L in g["lists"] for it in L["items"] if it["type"] != "sponsored"]
        gall = [it["lid"] for L in g["lists"] for it in L["items"]]
        cls = {l: ev_class(D.lm[l]) if l in D.lm else "none" for l, _ in gs}
        for l, _ in gs:
            gold_cls[cls[l]] += 1
        for l in go:  # how often an organic card carries a cue (false-positive risk of the rules)
            if l in D.lm:
                c = ev_class(D.lm[l])
                if c != "none":
                    org_cues[c] += 1
        for a in approaches:
            p = C.jload(os.path.join(C.PREDS, a, pid + ".json"), {})
            ps = [it["lid"] for L in p.get("lists", []) for it in L.get("items", []) if it.get("type") == "sponsored"]
            hit = S.match(D, ps, [l for l, _ in gs])
            got = {gs[gi][0] for _, gi in hit}
            for l, _ in gs:
                rec[a][cls[l]][1] += 1
                rec[a][cls[l]][0] += int(l in got)
            matched_p = {pi for pi, _ in hit}
            kinds = Counter(fp_kind(D, l, gall, go) for pi, l in enumerate(ps) if pi not in matched_p)
            fp[a].update(kinds)
            if gs or ps:
                per_page[a][pid] = {"gold": len(gs), "pred": len(ps), "tp": len(hit), "fp": dict(kinds)}

    def pr(rows):
        tp, pred, gold = sum(r["tp"] for r in rows), sum(r["pred"] for r in rows), sum(r["gold"] for r in rows)
        return [round(tp / pred, 4) if pred else None, round(tp / gold, 4) if gold else None, tp, pred, gold]

    out = {"gold_sponsored_by_evidence": dict(gold_cls), "organic_cards_with_a_cue": dict(org_cues),
           "recall_by_evidence": {a: {k: f"{v[0]}/{v[1]}" for k, v in r.items()} for a, r in rec.items()},
           "false_positives": {a: dict(c) for a, c in fp.items()},
           "p_r": {a: {"all": pr(list(per_page[a].values())),
                       "without_ceneo": pr([v for k, v in per_page[a].items() if not k.startswith("ceneo.pl")])}
                   for a in approaches},
           "per_page": per_page}
    C.jdump(out, os.path.join(C.OUT, "scores" if C.EVAL == "eval1" else "scores_" + C.EVAL, "sponsored.json"))
    print("gold sponsored by evidence:", dict(gold_cls), "| organic cards with a cue:", dict(org_cues))
    for a in approaches:
        print(f"{a:10s} P/R/tp/pred/gold all {out['p_r'][a]['all']} without ceneo {out['p_r'][a]['without_ceneo']}")
        print(f"{'':10s} recall by evidence {out['recall_by_evidence'][a]}  FP kinds {out['false_positives'][a]}")


if __name__ == "__main__":
    main()
