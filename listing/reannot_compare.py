"""Gold anchoring check: a blind re-annotation of 20 stratified eval pages (no candidate proposals shown) against the gold,
and the approaches scored against both annotations on those pages.

  python listing/reannot_compare.py A-learn D+Alearn A  ->  OUT/scores/reannot.json
Agreement = the re-annotation scored as a prediction against the gold (boundary, item P/R/F1, page exact, types,
sponsored). Eval only: neither annotation is ever training data.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import score as S  # noqa: E402
import norm  # noqa: E402

RE = os.path.join(C.OUT, "reannot")


def as_gold(pid):
    """The re-annotation in the gold file format (fields normalised like the gold)."""
    m = C.jload(os.path.join(RE, "materialised", pid + ".json"))
    url = m["url"]
    for L in m["lists"]:
        for it in L["items"]:
            it["fields_norm"] = {k: norm.normalize(k, v, url) for k, v in it["fields"].items()}
            if "currency" not in it["fields"] and it["fields"].get("price"):
                cur = norm.normalize("currency", it["fields"]["price"], url)
                if cur and len(cur) == 3 and cur.isalpha() and cur.isupper():
                    it["fields_norm"]["currency"] = cur
    return m


def main():
    approaches = sys.argv[1:]
    sample = C.jload(os.path.join(RE, "sample.json"))
    pids = [s["pid"] for s in sample if os.path.exists(os.path.join(RE, "materialised", s["pid"] + ".json"))]
    agree, vs_gold, vs_re = [], {a: [] for a in approaches}, {a: [] for a in approaches}
    for pid in pids:
        D = S.Doc(pid)
        re_gold = as_gold(pid)
        agree.append(S.score_page(pid, re_gold, D))  # re-annotation as a prediction, scored on the gold
        for a in approaches:
            pred = C.jload(os.path.join(C.PREDS, a, pid + ".json"), {})
            vs_gold[a].append(S.score_page(pid, pred, D))
            vs_re[a].append(S.score_page(pid, pred, D, gold=re_gold, spec_dir=os.path.join(RE, "specs")))
    keep = ("pages", "boundary_exact", "seg_p_r_f1", "page_exact", "page_exact_typed", "type_acc", "sponsored_p_r_f1", "core_field_f1")
    out = {"pages": pids, "agreement": {k: v for k, v in S.aggregate(agree).items() if k in keep},
           "per_page": [{k: r[k] for k in ("pid", "n_gold", "n_pred", "tp", "boundary", "exact_items", "exact_typed")} for r in agree],
           "approaches": {a: {"vs_gold": {k: v for k, v in S.aggregate(vs_gold[a]).items() if k in keep},
                              "vs_reannotation": {k: v for k, v in S.aggregate(vs_re[a]).items() if k in keep}}
                          for a in approaches}}
    C.jdump(out, os.path.join(C.OUT, "scores", "reannot.json"))
    print("agreement (re-annotation scored against gold):", out["agreement"])
    for r in out["per_page"]:
        if not r["exact_typed"]:
            print("  differs:", r)
    for a in approaches:
        print(a, "vs gold", {k: out["approaches"][a]["vs_gold"][k] for k in ("boundary_exact", "seg_p_r_f1", "page_exact_typed")},
              "| vs re-annotation", {k: out["approaches"][a]["vs_reannotation"][k] for k in ("boundary_exact", "seg_p_r_f1", "page_exact_typed")})


if __name__ == "__main__":
    main()
