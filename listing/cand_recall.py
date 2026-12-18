"""Candidate recall: does a candidate group match the gold main list? (IoU of items with wrapper equivalence)
  python listing/cand_recall.py  ->  OUT/scores/cand_recall.json; prints recall@1/3/10/all at IoU >= 0.8 and 0.5
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import groups as G  # noqa: E402
import score as S  # noqa: E402


def main():
    rows = []
    for pid in S.usable_pages():
        g = C.jload(os.path.join(C.GOLD, pid + ".json"))
        gm = S.main_list(g)
        gold = [it["lid"] for it in gm["items"]]
        raw, meta = C.load_page(pid)
        D = S.Doc(pid)
        gs = G.candidate_groups(D.doc, meta["url"])
        ious = []
        for grp in gs:
            pl = [C.lid(i) for i in grp.items]
            tp = len(S.match(D, pl, gold))
            ious.append(tp / (len(pl) + len(gold) - tp))
        rows.append({"pid": pid, "ious": [round(x, 3) for x in ious[:60]], "n_groups": len(gs)})
    out = {}
    for thr in (0.8, 0.5):
        for k in (1, 3, 10, 60):
            out[f"r@{k}_iou{thr}"] = round(sum(1 for r in rows if any(x >= thr for x in r["ious"][:k])) / len(rows), 3)
    C.jdump({"summary": out, "rows": rows}, os.path.join(C.OUT, "scores", "cand_recall.json"))
    print(out)


if __name__ == "__main__":
    main()
