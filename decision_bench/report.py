"""The comparison table of a round: the answers of every trained candidate, scored on the same recorded questions.

  python decision_bench/report.py --round <folder> --gold gold_a.jsonl,gold_b.jsonl [--against <name>] [--sets a-m1,b-m1] [--out table.md]

Reads <round>/traces/*.jsonl (decision_bench/record.py: the questions and the recorded model's own answers) and
<round>/results/*/out/<name>/answers.jsonl with its report.json (what decision_bench/pod_bake.py collect brought back).
The keys are the ones bench/score_gold.py takes. Prints, per candidate: decisions right, the paired difference to
--against with a 90% interval (whole sites resampled), the time per call and the training time, then a table per field.
Writes the same as JSON next to --out.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score as S  # noqa: E402

RECORDED = "recorded model"
FIELDS = ["title", "price", "original_price", "brand", "sku", "rating", "review_count", "in_stock"]


def lines_of(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(ln) for ln in fh]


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


def field_cell(v):
    """Right when the value was offered, and in brackets how often the best real option was the right one."""
    if not v:
        return ""
    off = v["offered"] if v["offered"] is not None else v["asked"]
    cell = f"{100 * v['right'] / off:.1f}" if off else "-"
    if v["offered"]:
        cell += f" ({100 * v['best_real_right'] / off:.1f})"
    return cell


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--round", required=True)
    ap.add_argument("--gold", required=True, help="comma list of answer keys (pages are found by URL)")
    ap.add_argument("--against", default=RECORDED, help="the candidate the others are compared with")
    ap.add_argument("--sets", default="", help="comma list of trace names to read (default: all of the round)")
    ap.add_argument("--only", default="", help="comma list of candidates to keep")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    names = [x for x in a.sets.split(",") if x] or sorted(os.path.basename(p)[:-6] for p in glob.glob(os.path.join(a.round, "traces", "*.jsonl")))
    traces = [(n, lines_of(os.path.join(a.round, "traces", n + ".jsonl"))) for n in names]
    key = S.ScreenshotKey(a.gold.split(","))
    arms = {RECORDED: (None, {})}
    only = {x for x in a.only.split(",") if x}
    for ans in sorted(glob.glob(os.path.join(a.round, "results", "*", "out", "*", "answers.jsonl"))):
        name = os.path.basename(os.path.dirname(ans))
        rep = os.path.join(os.path.dirname(ans), "report.json")
        if (only and name not in only and name != a.against) or not os.path.exists(rep):   # no report: the run did not finish
            continue
        with open(rep, encoding="utf-8") as fh:
            arms[name] = ({r["id"]: r["answers"] for r in lines_of(ans)}, json.load(fh))
    if a.against not in arms:
        sys.exit(f"no finished candidate named {a.against}; there are: {', '.join(arms)}")
    pages = {name: pages_for(traces, key, preds) for name, (preds, _) in arms.items()}
    res = {name: {"all": S.table(p), "report": arms[name][1]} for name, (p, _) in pages.items()}
    order = sorted(res, key=lambda n: -(res[n]["all"]["_all"]["pct"] or 0))
    out = [f"{len(pages[a.against][0])} pages, {res[a.against]['all']['_all']['questions']} questions, sets: {', '.join(names)}", "",
           f"| Candidate | Decisions right | Against {a.against} [90%] | ms per call | Training minutes |", "|---|---:|---|---:|---:|"]
    for name in order:
        r, rep = res[name], arms[name][1]
        if name == a.against:
            diff = "reference"
        else:
            d, lo, hi = S.paired(pages[a.against][0], pages[name][0], pages[name][1])
            r["vs"] = {"delta_pts": d, "ci90": [lo, hi]}
            diff = f"{d:+.2f} [{lo:+.2f}, {hi:+.2f}]"
        minutes = round(rep["train_seconds"] / 60) if rep.get("train_seconds") else ""
        out.append(f"| {name} | {r['all']['_all']['pct']} | {diff} | {rep.get('eval_ms_per_row', '')} | {minutes} |")
    out += ["", "Per field: right when the value was offered (the best real option was right), and how often an empty field stayed empty",
            "| Candidate | " + " | ".join(FIELDS) + " | stayed empty: old price / code / rating / reviews |", "|---|" + "---:|" * (len(FIELDS) + 1)]
    for name in order:
        t = res[name]["all"]
        empty = " / ".join(f"{100 * t[f]['empty_none'] / t[f]['key_empty']:.0f}" if t.get(f) and t[f]["key_empty"] else "-"
                           for f in ("original_price", "sku", "rating", "review_count"))
        out.append(f"| {name} | " + " | ".join(field_cell(t.get(f)) for f in FIELDS) + f" | {empty} |")
    text = "\n".join(out)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
        with open(os.path.splitext(a.out)[0] + ".json", "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
