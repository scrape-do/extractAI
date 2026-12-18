"""The comparison table of a base-model bake-off: every arm's answers scored on the same recorded questions.

  python decision_bench/report.py --round <run>/training/2026-12-bakeoff --against laya-ml [--out table.md]

<run> is the run folder: SCRAPE_AI_RUN from the environment or the repo's .env, else <repo>/data/run (training/lib.py).
The screenshot keys (<run>/training/2026-11-product-v10) and the --ctb-decisions default are read from it.

Reads <round>/traces/*.jsonl (the questions and the final model's own answers), <round>/results/*/out/<arm>/answers.jsonl
and report.json (what decision_bench/pod_bake.py collect brought back), the screenshot keys of the design sets and the
settled truth of the competitor run. Prints, per arm: decisions right on the design sets and on the competitor shops,
the paired difference to --against with a 90% interval (shops resampled), the fields that matter most, and the cost
figures the arm measured on its own machine. Writes the same as JSON next to --out.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score as S  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "training"))
import lib  # noqa: E402  the run folder: SCRAPE_AI_RUN (environment, then .env), else <repo>/data/run

RUN = lib.run_root()
V10 = os.path.join(RUN, "training", "2026-11-product-v10").replace("\\", "/")
DESIGN = ["fresh2", "fresh3", "fresh4", "fresh6"]
FIELDS = ["title", "price", "original_price", "brand", "sku", "rating", "review_count", "in_stock"]


def load_traces(folder, names):
    out = []
    for n in names:
        p = os.path.join(folder, n + ".jsonl")
        out.append((n, [json.loads(l) for l in open(p, encoding="utf-8")]))
    return out


def pages_for(traces, key, preds):
    per, groups = [], []
    for tag, recs in traces:
        for pi, rec in enumerate(recs):
            g = key.page(rec)
            if g is None or rec.get("error"):
                continue
            per.append(S.score_page(rec, key, g, S.answers_of(rec, preds, tag, pi)))
            groups.append(S.host_of(rec["url"]))
    return per, groups


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--round", required=True)
    ap.add_argument("--against", default="laya-ml")
    ap.add_argument("--out", default="")
    ap.add_argument("--drop-sites", default="empik")
    ap.add_argument("--ctb-decisions", default=os.path.join(RUN, "competitor-test", "v10", "decisions_v10.json"))
    ap.add_argument("--extra", default="", help="comma list of other rounds whose results/*/out/<arm> join the table (they answered the same questions)")
    ap.add_argument("--only", default="", help="comma list of arm names to keep (the final model and --against always stay)")
    a = ap.parse_args()
    tr = os.path.join(a.round, "traces")
    design = load_traces(tr, [f"{s}-m{m}" for m in (1, 0) for s in DESIGN])
    ctb = load_traces(tr, ["ctb-m1", "ctb-m0"])
    ctb_served = [t for t in ctb if t[0] == "ctb-m1"]   # the mode customers get: the model plus the page's own data
    k_design = S.ScreenshotKey([f"{V10}/{s}/gold_{s}.jsonl" for s in DESIGN])
    k_ctb = S.CompetitorKey(a.ctb_decisions, [s for s in a.drop_sites.split(",") if s])
    arms = {"final model (all rows, 3 passes)": (None, {})}
    found = []
    for rnd in [a.round] + [x for x in a.extra.split(",") if x]:
        found += sorted(glob.glob(os.path.join(rnd, "results", "*", "out", "*", "answers.jsonl")))
    only = {x for x in a.only.split(",") if x}
    for ans in found:
        name = os.path.basename(os.path.dirname(ans))
        if only and name not in only and name != a.against:
            continue
        rep = os.path.join(os.path.dirname(ans), "report.json")
        if not os.path.exists(rep):   # an arm that did not finish wrote no report: its answers are not a result
            continue
        preds = {}
        for l in open(ans, encoding="utf-8"):
            r = json.loads(l)
            preds[r["id"]] = r["answers"]
        arms[name] = (preds, json.load(open(rep, encoding="utf-8")))
    if a.against not in arms:
        print(f"note: no arm named {a.against} yet; differences are against the final model")
        a.against = "final model (all rows, 3 passes)"
    res = {}
    for name, (preds, rep) in arms.items():
        d_pages, d_groups = pages_for(design, k_design, preds)
        c_pages, c_groups = pages_for(ctb, k_ctb, preds)
        s_pages, s_groups = pages_for(ctb_served, k_ctb, preds)
        res[name] = {"design": S.table(d_pages), "ctb": S.table(c_pages), "ctb_served": S.table(s_pages), "report": rep,
                     "_d": (d_pages, d_groups), "_c": (c_pages, c_groups), "_s": (s_pages, s_groups)}
    base = res[a.against]
    lines = []
    head = ("| Arm | Design sets, decisions right | vs " + a.against + " [90%] | Competitor shops, as served | vs " + a.against + " [90%] | Competitor shops, both modes | ms per call (own machine) | Train min | Params |")
    lines += [head, "|---|---:|---|---:|---|---:|---:|---:|---:|"]
    order = sorted(res, key=lambda n: -(res[n]["design"]["_all"]["pct"] or 0))
    for name in order:
        r = res[name]
        if name == a.against:
            dd = dc = "reference"
        else:
            d, lo, hi = S.paired(base["_d"][0], r["_d"][0], r["_d"][1])
            dd = f"{d:+.2f} [{lo:+.2f}, {hi:+.2f}]"
            d, lo, hi = S.paired(base["_s"][0], r["_s"][0], r["_s"][1])
            dc = f"{d:+.2f} [{lo:+.2f}, {hi:+.2f}]"
            r["vs"] = {"design": dd, "ctb_served": dc}
        rep = r["report"]
        lines.append(f"| {name} | {r['design']['_all']['pct']} | {dd} | {r['ctb_served']['_all']['pct']} | {dc} | {r['ctb']['_all']['pct']} | "
                     f"{rep.get('eval_ms_per_row', '')} | {round(rep['train_seconds'] / 60) if rep.get('train_seconds') else ''} | "
                     f"{str(rep.get('parameters_m', '')) + 'M' if rep.get('parameters_m') else ''} |")
    lines.append("")
    for label, kind in (("Design sets", "design"), ("Competitor shops, as served", "ctb_served")):
        lines.append(f"{label}: right pick when the value is offered (best real option right, apart from the none decision), and 'none' kept when the key is empty")
        lines.append("| Arm | " + " | ".join(FIELDS) + " | none kept: old price / code / rating / reviews |")
        lines.append("|---|" + "---:|" * (len(FIELDS) + 1))
        for name in order:
            t = res[name][kind]
            cells = []
            for f in FIELDS:
                v = t.get(f)
                if not v:
                    cells.append("")
                    continue
                off = v["offered"] if v["offered"] is not None else v["asked"]
                c = f"{100 * v['right'] / off:.1f}" if off else "-"
                if v["offered"] is not None and off:
                    c += f" ({100 * v['best_real_right'] / off:.1f})"
                cells.append(c)
            nk = " / ".join((f"{100 * t[f]['empty_none'] / t[f]['key_empty']:.0f}" if t.get(f) and t[f]["key_empty"] else "-")
                            for f in ("original_price", "sku", "rating", "review_count"))
            lines.append(f"| {name} | " + " | ".join(cells) + f" | {nk} |")
        lines.append("")
    text = "\n".join(lines)
    print(text)
    if a.out:
        open(a.out, "w", encoding="utf-8", newline="\n").write(text + "\n")
        json.dump({n: {k: v for k, v in r.items() if not k.startswith("_")} for n, r in res.items()},
                  open(a.out.replace(".md", ".json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
