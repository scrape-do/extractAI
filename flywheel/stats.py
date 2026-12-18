"""Per-shop results and cost: fields in the spec, verifier findings, agreement with today's labels, writer $ by step,
credits, minutes. Writes data/per_shop.json and prints a table.
  python flywheel/stats.py
"""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
import compare as C  # noqa: E402


def main():
    rows, shops = C.load()
    led = [json.loads(l) for l in open(fwlib.WRITER_LEDGER, encoding="utf-8")]
    cost = collections.defaultdict(lambda: collections.Counter())
    secs = collections.Counter()
    for r in led:
        cost[r["shop"]][r["step"]] += r["cost_usd"]
        secs[r["shop"]] += r["secs"]
    pages = [json.loads(l) for l in open(os.path.join(fwlib.OUT, "pages.jsonl"), encoding="utf-8")]
    cred = collections.Counter()
    for l in open(fwlib.CREDIT_LEDGER, encoding="utf-8"):
        r = json.loads(l)
        cred[fwlib.host_of(r["url"])] += r["credits"]
    fetched = collections.Counter(p["host"] for p in pages)
    by = collections.defaultdict(list)
    for r in rows:
        by[r["host"]].append(r)
    out = {}
    print(f"{'shop':30} {'flds':>4} {'v-err':>5} {'fixed':>5} {'agree':>6} {'cur/par lab':>11} {'$build':>7} {'$ref':>6} {'api s':>6} {'fetch':>5} {'cred':>4}")
    for h, d in sorted(shops.items()):
        rs = by[h]
        v = fwlib.jload(os.path.join(fwlib.OUT, "shops", h, "verify_1.json"), {})
        verr = sum(1 for it in v.get("items", []) if it["verdict"] in ("wrong", "missing"))
        fx = d["history"].get("fix_verify", {})
        st = collections.Counter(C.status(f, r["cur"], r["par"]) for r in rs for f in C.FIELDS)
        both = st["agree"] + st["conflict"]
        agree = st["agree"] / both if both else 0
        curl = st["agree"] + st["conflict"] + st["cur_only"]
        parl = st["agree"] + st["conflict"] + st["par_only"]
        build = sum(v_ for k, v_ in cost[h].items() if k != "referee")
        ref = cost[h]["referee"]
        out[h] = {"fields": len(d["spec"]["fields"]), "verify_errors": verr, "fixed": fx.get("fixed"), "agree_rate": round(agree, 3),
                  "cur_labels": curl, "par_labels": parl, "usd_build": round(build, 3), "usd_referee": round(ref, 3),
                  "api_secs": round(secs[h]), "pages_fetched": fetched[h], "credits": cred[h], "history": d["history"]}
        print(f"{h:30} {len(d['spec']['fields']):>4} {verr:>5} {str(fx.get('fixed', '-')):>5} {agree:>6.0%} {curl:>5}/{parl:<5} "
              f"{build:>7.3f} {ref:>6.3f} {secs[h]:>6.0f} {fetched[h]:>5} {cred[h]:>4}")
    tot_b = sum(o["usd_build"] for o in out.values())
    tot_r = sum(o["usd_referee"] for o in out.values())
    print(f"shops {len(out)}  build ${tot_b:.2f} (avg {tot_b / max(1, len(out)):.3f}/shop)  referee ${tot_r:.2f}  "
          f"all writer ${fwlib.writer_spent():.2f}  credits {fwlib.credits_used()}")
    fwlib.jdump(out, os.path.join(fwlib.OUT, "per_shop.json"))


if __name__ == "__main__":
    main()
