"""Did the ad-label ownership rule cost sponsored recall anywhere? Per page, before vs after, on learning pages
(p2_dev rows) and on the seen eval (score rows).

  python listing/owner_check.py  ->  OUT/scores/owner_check.json
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

S = os.path.join(C.OUT, "scores")


def diff(before, after):
    b = {r["pid"]: r for r in before}
    out = {"tp_lost": [], "tp_gained": [], "fp_removed": 0, "fp_added": 0}
    for r in after:
        x = b.get(r["pid"])
        if x is None:
            continue
        if r["sp_tp"] < x["sp_tp"]:
            out["tp_lost"].append((r["pid"], x["sp_tp"], r["sp_tp"], r["sp_gold"]))
        if r["sp_tp"] > x["sp_tp"]:
            out["tp_gained"].append((r["pid"], x["sp_tp"], r["sp_tp"], r["sp_gold"]))
        fb, fa = x["sp_pred"] - x["sp_tp"], r["sp_pred"] - r["sp_tp"]
        out["fp_removed"] += max(0, fb - fa)
        out["fp_added"] += max(0, fa - fb)
    return out


def main():
    res = {}
    before = C.jload(os.path.join(S, "p2_dev_before_owner.json"))["rows"]
    after = C.jload(os.path.join(S, "p2_dev.json"))["rows"]
    for a in ("P2-rules", "P2-rules-all", "P2-rules-D"):
        res["learn/" + a] = diff(before["learn/" + a], after["learn/" + a])
        res["eval/" + a] = diff(C.jload(os.path.join(S, a + "_before_owner.json"))["rows"], C.jload(os.path.join(S, a + ".json"))["rows"])
    C.jdump(res, os.path.join(S, "owner_check.json"))
    for k, v in res.items():
        print(k, "tp lost", v["tp_lost"], "| tp gained", len(v["tp_gained"]), "| FP removed", v["fp_removed"], "added", v["fp_added"])


if __name__ == "__main__":
    main()
