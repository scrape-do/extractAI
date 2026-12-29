"""Where the misses come from when both readers are on: every value a run returned, scored against the screenshot
answer key (bench/score_gold.py's rules) and split by the reader that supplied it (the run's `pred.source`):
  structured = the page's own data won; laya = the model's pick; agree = both gave the same value; none = nothing came back.
  python bench/score_sources.py --gold gold.jsonl --tasks tasks_raw.jsonl live=run_a.jsonl cand=run_b.jsonl [--show brand] [--out report.json]
With two or more runs the first is the baseline: the values that flip between it and each other run are counted per
field (gained = wrong or empty -> right, lost = right -> wrong or empty) and listed with --show.
"""
import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from score_gold import FIELDS_BY_TYPE, gold_value, match  # noqa: E402


def src_class(s):
    s = (s or "").split(":")[0]
    if s.startswith("structured") or s in ("markup", "jsonld", "microdata", "meta"):
        return "structured"
    if s.startswith("agree"):
        return "agree"
    if s.startswith("laya"):
        return "laya"
    return s or "none"


def load_run(path):
    out = {}
    for l in open(path, encoding="utf-8"):
        if l.strip():
            r = json.loads(l)
            p = r.get("pred") or {}
            out[r["url"]] = (p.get("fields") or {}, p.get("source") or {})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--type", default="ecommerce_product")
    ap.add_argument("--show", default="", help="field (or 'all'): print each miss / flip with its source")
    ap.add_argument("--out", default="")
    ap.add_argument("runs", nargs="+", help="label=path.jsonl (bench/run.py output); the first is the baseline")
    a = ap.parse_args()
    fields = FIELDS_BY_TYPE[a.type]
    gold = {}
    for l in open(a.gold, encoding="utf-8"):
        if l.strip():
            r = json.loads(l)
            if (r.get("gold") or {}).get("page_ok"):
                gold[r["url"]] = r["gold"]
    in_tasks = {json.loads(l)["url"] for l in open(a.tasks, encoding="utf-8") if l.strip()}
    urls = [u for u in gold if u in in_tasks]
    runs = [(s.split("=", 1)[0], load_run(s.split("=", 1)[1])) for s in a.runs]
    report = {"pages": len(urls), "runs": {}, "flips": {}}
    verdicts = {}
    print(f"{len(urls)} pages with a screenshot answer key (page_ok)\n")
    for name, run in runs:
        st = collections.defaultdict(collections.Counter)      # (field, source class) -> right/wrong/empty
        v = {}
        for u in urls:
            vals, srcs = run.get(u, ({}, {}))
            for f in fields:
                want = gold_value(gold[u], f)
                if want is None:
                    if vals.get(f) not in (None, "", []):
                        st[(f, "not shown")]["filled"] += 1
                    continue
                got = vals.get(f)
                m = match(f, got, want, gold[u])
                res = "right" if m else "empty" if m is None else "wrong"
                sc = "none" if res == "empty" else src_class(srcs.get(f))
                st[(f, sc)][res] += 1
                v[(u, f)] = (res, sc, got, want)
        verdicts[name] = v
        tot = collections.Counter()
        by_src = collections.defaultdict(collections.Counter)
        print(f"## {name}")
        print("| field | shown | right | wrong | empty | wrong by structured | wrong by laya | wrong by agree | right by structured / laya / agree |")
        print("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        rep = {}
        for f in fields:
            c = collections.Counter()
            for (ff, sc), cnt in st.items():
                if ff == f and sc != "not shown":
                    c.update(cnt)
                    for k, n in cnt.items():
                        by_src[sc][k] += n
            n = sum(c.values())
            if not n:
                continue
            tot.update(c)
            w = {sc: st[(f, sc)]["wrong"] for sc in ("structured", "laya", "agree")}
            r = {sc: st[(f, sc)]["right"] for sc in ("structured", "laya", "agree")}
            rep[f] = {"shown": n, **dict(c), "wrong_by": w, "right_by": r}
            print(f"| {f} | {n} | {100 * c['right'] / n:.1f} | {c['wrong']} | {c['empty']} | {w['structured']} | {w['laya']} | {w['agree']} | "
                  f"{r['structured']} / {r['laya']} / {r['agree']} |")
        n = sum(tot.values()) or 1
        print(f"| **all** | {n} | **{100 * tot['right'] / n:.2f}** | {tot['wrong']} | {tot['empty']} | {by_src['structured']['wrong']} | "
              f"{by_src['laya']['wrong']} | {by_src['agree']['wrong']} | {by_src['structured']['right']} / {by_src['laya']['right']} / {by_src['agree']['right']} |\n")
        report["runs"][name] = {"fields": rep, "all": {"shown": n, **dict(tot)}, "by_source": {k: dict(c) for k, c in by_src.items()}}
        if a.show and len(runs) == 1:
            for (u, f), (res, sc, got, want) in v.items():
                if res != "right" and a.show in (f, "all"):
                    print(f"  {f} [{res}, {sc}]: got {json.dumps(got, ensure_ascii=False)[:70]} | key {json.dumps(want, ensure_ascii=False)[:70]} | {u[:90]}")
            print()
    base_name, base = runs[0][0], verdicts[runs[0][0]]
    for name, _ in runs[1:]:
        v = verdicts[name]
        fl = collections.defaultdict(collections.Counter)
        rows = []
        for k, (res, sc, got, want) in v.items():
            b = base[k]
            if (b[0] == "right") != (res == "right"):
                kind = "gained" if res == "right" else "lost"
                fl[k[1]][kind] += 1
                rows.append((k[1], kind, b, (res, sc, got, want), k[0]))
        print(f"## {name} against {base_name}: values that flip")
        print("| field | gained | lost | net |")
        print("|---|---:|---:|---:|")
        g = l = 0
        for f in fields:
            if fl[f]:
                print(f"| {f} | {fl[f]['gained']} | {fl[f]['lost']} | {fl[f]['gained'] - fl[f]['lost']:+d} |")
                g += fl[f]["gained"]
                l += fl[f]["lost"]
        print(f"| **all** | {g} | {l} | **{g - l:+d}** |\n")
        report["flips"][name] = {f: dict(c) for f, c in fl.items()}
        if a.show:
            for f, kind, b, c, u in sorted(rows):
                if a.show in (f, "all"):
                    print(f"  {f} {kind}: {base_name} [{b[0]}, {b[1]}] {json.dumps(b[2], ensure_ascii=False)[:50]} -> {name} [{c[0]}, {c[1]}] "
                          f"{json.dumps(c[2], ensure_ascii=False)[:50]} | key {json.dumps(c[3], ensure_ascii=False)[:50]} | {u[:80]}")
            print()
    if a.out:
        json.dump(report, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
