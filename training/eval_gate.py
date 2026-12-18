"""Step 4: compare a candidate model with the live one on the sealed, regression and new-quarter sets, then decide.

  python training/eval_gate.py --page-type ecommerce_product --live-name prod-v5 --cand-name prod-v5      # -> NO CHANGE
  python training/eval_gate.py --page-type ecommerce_product --live-name prod-v5 --cand-model <round>/ckpt/x-s2 \
      --cand-name x --round <round>                                                     # runs bench/run.py on a GPU

Predictions per set and side come from (first match): --cand-preds/--live-preds set=path; the "predictions" table in
gates.json for that model name; or a bench/run.py run of --cand-model/--live-model (skipped with --dry-run, which prints
the command instead). Scoring is bench/score_gold.py's: the screenshot answer key where a set has one, else the set's own
labels; per field on pages that show it, right / wrong / empty. Deltas carry a paired bootstrap interval over pages.

Decision (rules per page type in gates.json):
  NO CHANGE        every scored set has identical predictions (exit 10)
  PROMOTE          targets gain >= target_min_gain_pts with the interval above 0, no frozen set drops more than
                   frozen_max_drop_pts, no field (n >= field_min_n) drops more than field_max_drop_pts, latency p50
                   within latency_p50_max_ratio, every frozen set scored. Promote means: to shadow, not to live (exit 0)
  DO NOT PROMOTE   anything else, with the reasons (exit 11)
"""
import argparse
import json
import os
import random
import re
import statistics
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

URL_RX = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')


def urls_and_truth(path, need_truth):
    out = {}
    for line in open(path, encoding="utf-8"):
        if not need_truth:
            m = URL_RX.match(line)
            if m:
                out[json.loads('"' + m.group(1) + '"')] = None
                continue
        t = json.loads(line)
        out[t["url"]] = t.get("truth") if need_truth else None
    return out


def load_preds(path):
    return {r["url"]: r.get("pred") or {} for r in lib.read_jsonl(path)}


def score(fields, urls, want_of, preds, match, gold_value):
    """-> per page [(right, shown)], per field {f: [right, shown]}, ms list."""
    pages, per_field, ms = {}, {f: [0, 0] for f in fields}, []
    for u in urls:
        p = (preds.get(u) or {}).get("fields") or {}
        if preds.get(u, {}).get("ms") is not None:
            ms.append(preds[u]["ms"])
        right = shown = 0
        for f in fields:
            want = want_of(u, f)
            if want is None:
                continue
            shown += 1
            per_field[f][1] += 1
            if match(f, p.get(f), want, {}):
                right += 1
                per_field[f][0] += 1
        pages[u] = (right, shown)
    return pages, per_field, ms


def paired_delta(cp, lp, b, seed=0):
    urls = [u for u in cp if cp[u][1]]
    n = sum(cp[u][1] for u in urls) or 1
    d = 100.0 * (sum(cp[u][0] for u in urls) - sum(lp[u][0] for u in urls)) / n
    rnd = random.Random(seed)
    sims = []
    for _ in range(b):
        s = [urls[rnd.randrange(len(urls))] for _ in urls] if urls else []
        nn = sum(cp[u][1] for u in s) or 1
        sims.append(100.0 * (sum(cp[u][0] for u in s) - sum(lp[u][0] for u in s)) / nn)
    sims.sort()
    lo = sims[int(0.05 * len(sims))] if sims else 0.0
    hi = sims[int(0.95 * len(sims)) - 1] if sims else 0.0
    return d, lo, hi


def same_preds(fields, urls, a, b):
    for u in urls:
        fa, fb = (a.get(u) or {}).get("fields") or {}, (b.get(u) or {}).get("fields") or {}
        for f in fields:
            if json.dumps(fa.get(f), sort_keys=True, default=str) != json.dumps(fb.get(f), sort_keys=True, default=str):
                return False
    return True


def run_model(model_dir, name, s, page_type, env, dry, extra_env):
    out = os.path.join(lib.BENCH, "results", f"laya-laya-gate-{name}-{s['name']}.jsonl")
    e = {**env, **extra_env, "LAYA_MODEL_DIR": model_dir, "FORCE_TYPE": page_type, "BENCH_MARKUP": str(s["markup"]),
         "BOTH_READERS": str(s["markup"])}
    cmd = [sys.executable, "-X", "utf8", os.path.join(lib.BENCH, "run.py"), "--backend", "laya", "--tasks", s["_tasks"],
           "--tag", f"gate-{name}-{s['name']}"]
    print("  $ " + " ".join(f"{k}={v}" for k, v in e.items()) + " " + " ".join(cmd))
    if dry:
        return None
    r = subprocess.run(cmd, env={**os.environ, **e}, cwd=lib.REPO)
    return out if r.returncode == 0 and os.path.exists(out) else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--page-type", required=True, choices=lib.PAGE_TYPES)
    ap.add_argument("--gates", default=lib.GATES)
    ap.add_argument("--round", default="", help="round folder (its tasks/test.jsonl is the quarter_holdout set)")
    ap.add_argument("--live-name", required=True, help="the live model's id (looked up in gates.json predictions)")
    ap.add_argument("--cand-name", required=True)
    ap.add_argument("--live-model", default="", help="model folder, to run bench/run.py when no predictions exist")
    ap.add_argument("--cand-model", default="")
    ap.add_argument("--live-preds", nargs="*", default=[], help="set=path.jsonl (bench/run.py output)")
    ap.add_argument("--cand-preds", nargs="*", default=[])
    ap.add_argument("--cand-env", nargs="*", default=[], help="K=V for the candidate's runs (e.g. OPTION_FLAGS=1)")
    ap.add_argument("--sets", default="", help="only these sets (comma list)")
    ap.add_argument("--out", default="", help="report json (default <round>/gate_<cand>.json when --round)")
    ap.add_argument("--dry-run", action="store_true", help="run no model; score only the predictions that exist")
    a = ap.parse_args()
    lib.add_paths()
    import score_gold
    cfg = json.load(open(a.gates, encoding="utf-8"))[a.page_type]
    rules = cfg["rules"]
    fields = score_gold.FIELDS_BY_TYPE[a.page_type]
    only = set(filter(None, a.sets.split(",")))
    explicit = {"live": dict(x.split("=", 1) for x in a.live_preds), "cand": dict(x.split("=", 1) for x in a.cand_preds)}
    known = cfg.get("predictions", {})
    cand_env = dict(x.split("=", 1) for x in a.cand_env)

    results, reasons, notes = [], [], []
    if cfg.get("missing"):
        notes.append(cfg["missing"])
    print(f"== gate {a.page_type}: candidate {a.cand_name} vs live {a.live_name}")
    for s in cfg["sets"]:
        if only and s["name"] not in only:
            continue
        if "${ROUND}" in s["tasks"] and not a.round:
            notes.append(f"{s['name']}: no --round, set not scored")
            continue
        s = {**s, "_tasks": lib.expand(s["tasks"], ROUND=a.round), "_gold": lib.expand(s["gold"]) if s.get("gold") else None}
        if not os.path.exists(s["_tasks"]):
            notes.append(f"{s['name']}: tasks file missing ({s['_tasks']})")
            if s["role"] == "frozen":
                reasons.append(f"frozen set {s['name']} not scored (file missing)")
            continue
        paths = {}
        for side, name, model, extra in (("live", a.live_name, a.live_model, {}), ("cand", a.cand_name, a.cand_model, cand_env)):
            p = explicit[side].get(s["name"]) or lib.expand((known.get(name) or {}).get(s["name"]))
            if p and not os.path.exists(p):
                p = None
            if not p and model:
                p = run_model(model, name, s, a.page_type, cfg["env"], a.dry_run, extra)
            paths[side] = p
        if not (paths["live"] and paths["cand"]):
            msg = f"{s['name']}: predictions missing for {', '.join(k for k, v in paths.items() if not v)}"
            notes.append(msg)
            if s["role"] == "frozen":
                reasons.append(f"frozen set {s['name']} not scored")
            continue
        if s["_gold"]:
            gold = {r["url"]: r["gold"] for r in lib.read_jsonl(s["_gold"]) if (r.get("gold") or {}).get("page_ok")}
            in_tasks = urls_and_truth(s["_tasks"], need_truth=False)
            urls = [u for u in gold if u in in_tasks]
            want_of = lambda u, f, g=gold: score_gold.gold_value(g[u], f)  # noqa: E731
        else:
            truth = urls_and_truth(s["_tasks"], need_truth=True)
            urls = list(truth)
            want_of = lambda u, f, t=truth: (t[u] or {}).get(f)  # noqa: E731
        lp_, cp_ = load_preds(paths["live"]), load_preds(paths["cand"])
        lpages, lfield, lms = score(fields, urls, want_of, lp_, score_gold.match, score_gold.gold_value)
        cpages, cfield, cms = score(fields, urls, want_of, cp_, score_gold.match, score_gold.gold_value)
        n = sum(v[1] for v in cpages.values())
        live_pct = 100.0 * sum(v[0] for v in lpages.values()) / (n or 1)
        cand_pct = 100.0 * sum(v[0] for v in cpages.values()) / (n or 1)
        d, lo, hi = paired_delta(cpages, lpages, rules.get("bootstrap", 1000))
        identical = same_preds(fields, urls, cp_, lp_)
        fdel = {f: round(100.0 * (cfield[f][0] - lfield[f][0]) / cfield[f][1], 1) for f in fields if cfield[f][1] >= rules["field_min_n"]}
        lat = (statistics.median(cms) / statistics.median(lms)) if cms and lms and statistics.median(lms) else None
        verdict = "same" if identical else "ok"
        if not identical:
            if s["role"] == "frozen" and d < -rules["frozen_max_drop_pts"]:
                verdict = "FAIL"; reasons.append(f"{s['name']}: {d:+.1f} pts (max drop {rules['frozen_max_drop_pts']})")
            if s["role"] == "target" and (d < rules["target_min_gain_pts"] or lo <= rules["target_ci_low_gt_pts"]):
                verdict = "FAIL"; reasons.append(f"{s['name']}: {d:+.1f} pts, interval [{lo:+.1f}, {hi:+.1f}] "
                                                  f"(needs >= +{rules['target_min_gain_pts']} and low end > {rules['target_ci_low_gt_pts']})")
            for f, v in fdel.items():
                if v < -rules["field_max_drop_pts"]:
                    verdict = "FAIL"; reasons.append(f"{s['name']}.{f}: {v:+.1f} pts (max field drop {rules['field_max_drop_pts']})")
            if lat and lat > rules["latency_p50_max_ratio"]:
                verdict = "FAIL"; reasons.append(f"{s['name']}: latency p50 x{lat:.2f}")
        results.append({"set": s["name"], "role": s["role"], "pages": len(urls), "values": n, "live_pct": round(live_pct, 2),
                        "cand_pct": round(cand_pct, 2), "delta_pts": round(d, 2), "ci90": [round(lo, 2), round(hi, 2)],
                        "identical": identical, "field_delta_pts": fdel, "latency_ratio": round(lat, 3) if lat else None,
                        "verdict": verdict, "live_preds": paths["live"], "cand_preds": paths["cand"],
                        "key": "screenshot answer key" if s["_gold"] else "set labels"})

    print("| set | role | pages | values | live | candidate | delta | 90% interval | verdict |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in results:
        print(f"| {r['set']} | {r['role']} | {r['pages']} | {r['values']} | {r['live_pct']:.1f}% | {r['cand_pct']:.1f}% | "
              f"{r['delta_pts']:+.1f} | [{r['ci90'][0]:+.1f}, {r['ci90'][1]:+.1f}] | {r['verdict']} |")
    for r in results:
        worst = sorted(r["field_delta_pts"].items(), key=lambda x: x[1])[:3]
        if not r["identical"] and worst:
            print(f"  {r['set']} weakest fields: " + ", ".join(f"{f} {v:+.1f}" for f, v in worst))
    if not any(r["role"] == "target" for r in results):
        reasons.append("no target set scored")
    if results and all(r["identical"] for r in results):
        decision, code = "NO CHANGE (identical predictions on every scored set)", 10
    elif reasons:
        decision, code = "DO NOT PROMOTE", 11
    else:
        decision, code = "PROMOTE (to shadow; live only after the shadow and canary checks)", 0
    for n_ in notes:
        print(f"  note: {n_}")
    for r_ in ([] if code == 10 else reasons):
        print(f"  reason: {r_}")
    print(f"DECISION: {decision}")
    report = {"page_type": a.page_type, "live": a.live_name, "candidate": a.cand_name, "decision": decision.split(" (")[0],
              "reasons": reasons, "notes": notes, "rules": rules, "sets": results}
    out = a.out or (os.path.join(a.round, f"gate_{a.cand_name}.json") if a.round else "")
    if out:
        lib.write_json(out, report)
        print(f"report -> {out}")
    sys.exit(code)


if __name__ == "__main__":
    main()
