"""Record every question the engine asks the model on a page set, with the options offered and the model's answers.
Nothing in the engine is changed: `engine.ask`, the one function every model question goes through, is wrapped.

  <the model's serving line in the environment, LAYA_MODEL_DIR=<model>, BENCH_MARKUP and BOTH_READERS as for bench/run.py>
  python decision_bench/record.py --tasks <tasks.jsonl> --out <trace.jsonl> [--limit N]

tasks: the bench format (url, site_type, raw, hidden; uid when the set has one). One output line per page:
  {"url", "uid", "markup": 0|1, "calls": [{"max_len", "state", "questions", "answers"}], "data", "source", "ms", "error"}
The trace is what a decision model sees and nothing else, so any other model can answer the same questions
(decision_bench/answer_laya.py, bake_laya.py, bake_lm.py) and be scored on them (decision_bench/score.py). Run it through listing/guard.py gpu-run.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bench"))
import common  # noqa: E402,F401  (puts ai/ on the path and loads the engine, as bench/run.py does)
import engine  # noqa: E402

MARKUP = os.environ.get("BENCH_MARKUP") == "1"


def plain(o):
    """JSON-safe copy: numpy numbers become floats, anything else unknown becomes its text."""
    if isinstance(o, dict):
        return {str(k): plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(v) for v in o]
    if isinstance(o, (str, int, bool)) or o is None:
        return o
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    calls = []
    pending = {}
    asked = engine.ask
    picked = engine.pick_many

    def recording_pick_many(page, url, asks):
        # the full value behind every option: the option text the model reads cuts a value at 60 characters
        pending["values"] = {name: [plain(c.get("value")) for c in cands] for name, (_field, cands) in asks.items()}
        return picked(page, url, asks)

    def recording_ask(state, questions, model=None, max_len=None):
        ans = asked(state, questions, model=model, max_len=max_len)
        if questions:
            rec = {"max_len": max_len or engine.MAX_LEN, "state": plain(state), "questions": plain(questions),
                   "answers": plain(ans)}
            if "values" in pending:
                rec["values"] = pending.pop("values")
            calls.append(rec)
        return ans

    engine.ask = recording_ask
    engine.pick_many = recording_pick_many
    engine.router()  # load the weights before the first page
    n = errors = 0
    t_all = time.time()
    with open(a.tasks, encoding="utf-8") as fi, open(a.out + ".part", "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            if a.limit and n >= a.limit:
                break
            t = json.loads(line)
            html = t["raw"] if MARKUP else t["hidden"]
            del calls[:]
            pending.clear()
            rec = {"url": t["url"], "uid": t.get("uid"), "markup": int(MARKUP)}
            t0 = time.time()
            try:
                r = engine.parse(html, t["url"], hide_structured=not MARKUP, verify=False)
                rec.update(data=plain(r.get("data")), source=plain(r.get("source")), site_type=r.get("site_type"))
            except Exception as e:  # never silent: the page is kept with its error
                rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
                errors += 1
            rec["ms"] = int((time.time() - t0) * 1000)
            rec["calls"] = list(calls)
            fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
            if n % 50 == 0:
                print(f"{n} pages, {errors} errors, {time.time() - t_all:.0f}s", flush=True)
    os.replace(a.out + ".part", a.out)
    print(f"RECORD-OK {n} pages, {errors} errors, {time.time() - t_all:.0f}s -> {a.out}", flush=True)


if __name__ == "__main__":
    main()
