"""Final tables for the report and the paper.
Laya rounds (all benchmarked on the same RTX 4090): the confidence threshold is chosen on the dev split (lowest one
with >= 95% precision on the headline key), then both test sets report precision and coverage at that threshold, plus
plain field accuracy on both keys, site-type accuracy and latency. The model with the highest dev coverage at 95%
precision is marked as the pick. LLM baselines: plain accuracy on both keys (they carry no confidences).
  python bench/final_table.py --laya-dir bench/results_4090 --llm-dir bench/results_llm
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coverage import points  # noqa: E402

TASKS = {"dev": "/workspace/tasks_crux_dev_v4.jsonl", "wdc": "/workspace/tasks_1500_v4.jsonl",
         "crux": "/workspace/tasks_crux_test_v4.jsonl"}
ROUNDS = ["r2", "r3e1", "r4", "r4b", "r5a", "r5b"]


def load(path):
    return {t["url"]: t for t in (json.loads(l) for l in open(path, encoding="utf-8"))}


def at(pts, th):
    ret = [ok for c, ok in pts if c is not None and c >= th]
    return (len(ret) / len(pts) if pts else 0.0), (sum(ret) / len(ret) if ret else 0.0)


def pick(pts, target=0.95):
    best = None
    for i in range(100):
        cov, prec = at(pts, i / 100)
        if cov > 0 and prec >= target and (best is None or cov > best[1]):
            best = (i / 100, cov)
    return best


def acc(pts):
    return sum(ok for _, ok in pts) / len(pts) if pts else 0.0


def summary(path):
    s = path[:-1] if path.endswith(".jsonl") else path
    return json.load(open(s)) if os.path.exists(s) else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--laya-dir", default="bench/results_4090")
    ap.add_argument("--llm-dir", default="bench/results_llm")
    a = ap.parse_args()
    tasks = {k: load(v) for k, v in TASKS.items()}
    pct = lambda x: f"{100 * x:.1f}%"

    print("## Laya rounds (RTX 4090, one page at a time; headline key unless marked strict)\n")
    print("| round | dev: fields at 95% (threshold) | WDC: precision / returned | real traffic: precision / returned "
          "| WDC fields (strict) | real-traffic fields (strict) | site type WDC / real | p50 / p95 ms |")
    print("|---|---|---|---|---|---|---|---|")
    best = None
    for r in ROUNDS:
        f = {k: os.path.join(a.laya_dir, f"laya-laya-g4090-{r}-{s}.jsonl") for k, s in (("dev", "dev-v4"), ("wdc", "v4"), ("crux", "crux-v4"))}
        if not all(os.path.exists(p) for p in f.values()):
            continue
        dev, _ = points(tasks["dev"], f["dev"], title_alts=True)
        choice = pick(dev)
        row = [r, f"{pct(choice[1])} ({choice[0]:.2f})" if choice else "not reached"]
        for k in ("wdc", "crux"):
            pts, _ = points(tasks[k], f[k], title_alts=True)
            if choice:
                cov, prec = at(pts, choice[0])
                row.append(f"{pct(prec)} / {pct(cov)}")
            else:
                row.append("-")
        for k in ("wdc", "crux"):
            head, _ = points(tasks[k], f[k], title_alts=True)
            strict, _ = points(tasks[k], f[k], title_alts=False)
            row.append(f"{pct(acc(head))} ({pct(acc(strict))})")
        sw, sc = summary(f["wdc"]), summary(f["crux"])
        row.append(f"{pct(sw.get('site_type_acc', 0))} / {pct(sc.get('site_type_acc', 0))}")
        row.append(f"{sw.get('latency_ms_p50', '-')} / {sw.get('latency_ms_p95', '-')}")
        print("| " + " | ".join(row) + " |")
        # pick: dev coverage at 95% precision; ties (r4b and r5b both covered 1,899 of 2,978 dev fields) go to the higher
        # dev field accuracy, so the test sets never take part in the choice
        key = (round(choice[1], 4), acc(dev)) if choice else None
        if choice and (best is None or key > best[3]):
            best = (r, choice[1], choice[0], key)
    if best:
        print(f"\npick (highest dev coverage at 95% precision, ties by dev field accuracy): **{best[0]}**, "
              f"{pct(best[1])} of dev fields at threshold {best[2]:.2f}")

    print("\n## LLM baselines (plain field accuracy; they carry no confidences)\n")
    print("| model | WDC: site type / fields (strict) | real traffic: site type / fields (strict) | p50 ms (1 at a time) |")
    print("|---|---|---|---|")
    seen = set()
    for path in sorted(glob.glob(os.path.join(a.llm_dir, "llm-*.jsonl"))):
        name = os.path.basename(path)[:-6]
        if "latency" in name:
            continue
        model = name.removeprefix("llm-").removesuffix("-crux-v4").removesuffix("-v4").removesuffix("-v2")
        if model in seen:
            continue
        seen.add(model)
        cells = []
        for k, sufs in (("wdc", ("-v4", "-v2", "")), ("crux", ("-crux-v4",))):
            cand = [os.path.join(a.llm_dir, f"llm-{model}{s}.jsonl") for s in sufs]
            p = next((c for c in cand if os.path.exists(c) and sum(1 for _ in open(c, encoding="utf-8")) >= 1000), None)
            if not p:
                cells.append("-")
                continue
            head, _ = points(tasks[k], p, title_alts=True)
            strict, _ = points(tasks[k], p, title_alts=False)
            n = st = 0
            for l in open(p, encoding="utf-8"):
                rr = json.loads(l)
                t = tasks[k].get(rr["url"])
                if t:
                    n += 1
                    st += (rr.get("pred") or {}).get("site_type") == t["site_type"]
            cells.append(f"{pct(st / max(n, 1))} / {pct(acc(head))} ({pct(acc(strict))})")
        lat = next((summary(c).get("latency_ms_p50") for c in glob.glob(os.path.join(a.llm_dir, f"llm-{model}-latency*.jsonl"))), "-")
        print(f"| {model} | {cells[0]} | {cells[1]} | {lat} |")


if __name__ == "__main__":
    main()
