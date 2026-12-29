"""Training labels vs the eval set: label quality per vertical, and the mix mismatch (vertical, source, platform).

  python listing/mix.py  ->  OUT/scores/mix.json
Label quality: the markup labeller (train_labels.label_page) run on the eval pages, scored against the gold per vertical
(OUT/preds/WL from label_quality.py). Mix: training labels by source and entity, mapped to the eval verticals; shop
platform and front-end framework (ai/segments.py) of labelled training pages vs eval pages.
"""
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import score as S  # noqa: E402
from segments import segment  # noqa: E402  (ai/segments.py)


def train_vertical(lab):
    src = lab["source"]
    if src.startswith("side:shopify") or src.startswith("side:woo"):
        return "shop_category"
    if src.startswith("side:feed"):
        return "news_index"
    return {"product": "shop (category/search/marketplace)", "article": "news_index", "job": "jobs",
            "listing": "real_estate/classifieds"}.get(lab.get("entity"), "other")


def main():
    summ = C.jload(os.path.join(C.GOLD, "_summary.json"))
    vert = {r["pid"]: r["vertical"] for r in summ["rows"] if r["usable"]}
    covered = set(C.jload(os.path.join(C.OUT, "scores", "wl_covered.json"), []))
    by_v = defaultdict(list)
    for pid in S.usable_pages():
        if pid in covered:
            by_v[vert[pid]].append(S.score_page(pid, C.jload(os.path.join(C.PREDS, "WL", pid + ".json"))))
    quality = {}
    for v in sorted(vert.values()):
        rows = by_v.get(v, [])
        n_eval = sum(1 for x in vert.values() if x == v)
        if rows:
            a = S.aggregate(rows)
            quality[v] = {"eval_pages": n_eval, "labelled": len(rows), "boundary": a["boundary_exact"], "item_f1": a["seg_p_r_f1"][2],
                          "page_exact": a["page_exact"]}
        else:
            quality[v] = {"eval_pages": n_eval, "labelled": 0}
    labs = [C.jload(os.path.join(C.OUT, "labels", f)) for f in os.listdir(os.path.join(C.OUT, "labels"))
            if f.endswith(".json") and not f.startswith("_")]
    train_mix = Counter(train_vertical(l) for l in labs)
    src_mix = Counter(l["source"].split(":")[0] + ":" + l["source"].split(":")[1].split(".")[0][:16] for l in labs)
    eval_mix = Counter(vert.values())
    plat_t, plat_e, fw_t, fw_e = Counter(), Counter(), Counter(), Counter()
    for l in labs:
        raw, _ = C.load_page(l["pid"], "train_pages")
        sg = segment(raw, l["url"])
        plat_t[sg["platform"]] += 1
        fw_t[sg["framework"]] += 1
    for pid in vert:
        raw, meta = C.load_page(pid)
        sg = segment(raw, meta["url"])
        plat_e[sg["platform"]] += 1
        fw_e[sg["framework"]] += 1
    out = {"label_quality_by_vertical": quality, "train_labels_by_vertical": dict(train_mix), "eval_pages_by_vertical": dict(eval_mix),
           "train_labels_by_source": dict(src_mix.most_common()), "platform": {"train": dict(plat_t), "eval": dict(plat_e)},
           "framework": {"train": dict(fw_t), "eval": dict(fw_e)}, "train_pages": len(labs), "eval_pages": len(vert)}
    C.jdump(out, os.path.join(C.OUT, "scores", "mix.json"))
    for k in ("label_quality_by_vertical", "train_labels_by_vertical", "eval_pages_by_vertical", "platform", "framework"):
        print(k, out[k])


if __name__ == "__main__":
    main()
