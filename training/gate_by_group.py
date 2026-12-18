"""A gate comparison split by kind of site: the gate's own scoring (training/eval_gate.py's score and paired_delta) on
the pages of one set, grouped by the page's domain ending (.com against country endings) or by any grouping given.
Written 26 Nov 2026 after the product-v10 gate: the frozen sets are half .com, the round's test and held-out sets 9%.
  python training/gate_by_group.py --tasks <tasks.jsonl> [--gold <gold.jsonl>] --live <preds.jsonl> --cand <preds.jsonl>
"""
import argparse
import collections
import os
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import eval_gate as eg  # noqa: E402

GENERIC = {"com", "net", "org", "shop", "store", "io", "co", "info", "biz", "online"}


def group_of(url):
    tld = (urlparse(url).hostname or "").rsplit(".", 1)[-1].lower()
    return ".com" if tld == "com" else "other generic" if tld in GENERIC else "country ending"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--gold", default="")
    ap.add_argument("--live", required=True)
    ap.add_argument("--cand", required=True)
    ap.add_argument("--page-type", default="ecommerce_product")
    ap.add_argument("--fields", default="title,brand,price,sku")
    a = ap.parse_args()
    lib.add_paths()
    import score_gold
    fields = score_gold.FIELDS_BY_TYPE[a.page_type]
    if a.gold:
        gold = {r["url"]: r["gold"] for r in lib.read_jsonl(a.gold) if (r.get("gold") or {}).get("page_ok")}
        in_tasks = eg.urls_and_truth(a.tasks, need_truth=False)
        urls = [u for u in gold if u in in_tasks]
        want_of = lambda u, f: score_gold.gold_value(gold[u], f)  # noqa: E731
    else:
        truth = eg.urls_and_truth(a.tasks, need_truth=True)
        urls = list(truth)
        want_of = lambda u, f: (truth[u] or {}).get(f)  # noqa: E731
    lp, cp = eg.load_preds(a.live), eg.load_preds(a.cand)
    groups = collections.defaultdict(list)
    for u in urls:
        groups[group_of(u)].append(u)
    show = [f for f in a.fields.split(",") if f in fields]
    print("| sites | pages | values | live | candidate | change | 90% interval | " + " | ".join(show) + " |")
    print("|---|---:|---:|---:|---:|---:|---|" + "---:|" * len(show))
    for g in [".com", "other generic", "country ending", "all"]:
        us = urls if g == "all" else groups.get(g, [])
        if not us:
            continue
        lpages, lfield, _ = eg.score(fields, us, want_of, lp, score_gold.match, score_gold.gold_value)
        cpages, cfield, _ = eg.score(fields, us, want_of, cp, score_gold.match, score_gold.gold_value)
        n = sum(v[1] for v in cpages.values()) or 1
        d = eg.paired_delta(cpages, lpages, 1000)
        delta, lo, hi = (d if isinstance(d, (list, tuple)) and len(d) == 3 else (d[0], d[1][0], d[1][1]))
        fd = []
        for f in show:
            m = cfield[f][1]
            fd.append(f"{100 * (cfield[f][0] - lfield[f][0]) / m:+.1f} ({m})" if m else "")
        print(f"| {g} | {len(us)} | {n} | {100 * sum(v[0] for v in lpages.values()) / n:.1f} | "
              f"{100 * sum(v[0] for v in cpages.values()) / n:.1f} | {delta:+.1f} | [{lo:+.1f}, {hi:+.1f}] | " + " | ".join(fd) + " |")


if __name__ == "__main__":
    main()
