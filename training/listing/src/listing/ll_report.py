"""Laya listing: a compact report of training rounds from their model cards (OUT/ll/models/<name>.json and .txt).

  python listing/ll_report.py r0a r0b r1
Per round: the training set, one line per epoch, the dev rows of the best epoch (ship pipeline, Laya's own decisions,
the decode chosen on dev, the ship list edited by Laya, the measurements-net control, Laya with the rule views hidden),
Laya's edits to the rule list (right / wrong), and the error breakdown.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import ll_data as LD  # noqa: E402


def f(a):
    n = a["pages"]
    return (f"{round(a['exact_typed'] * n)}/{n} fully right | first+last {a['boundary']:.3f} | F1 {a['f1']:.3f} | type {a['type_acc']:.3f} | "
            f"ads P/R {a['ads_p']:.2f}/{a['ads_r']:.2f}")


def diff(P, base):
    return {k: v for k, v in P.items() if base.get(k) != v}


def main():
    import ll_run as R
    for name in sys.argv[1:]:
        p = os.path.join(LD.LL, "models", name + ".json")
        if not os.path.exists(p):
            print(f"== {name}: no model card")
            continue
        c = C.jload(p)
        a = c.get("args") or {}
        print(f"== {name}: {c['train_pages']} exact pages from {c['train_brands']} sites; weak pages {c['weak_pages']} (card labels on "
              f"{a.get('weak_cards')} a epoch, masked {a.get('weak_mask')}); rule views hidden {a.get('hide_views')}; per site {a.get('per_site')}; seed {a.get('seed')}; "
              f"start {os.path.basename(str(a.get('init')))}; best epoch {c['best_epoch']} of {len(c['hist'])}")
        for h in c["hist"]:
            d = h["dev"]
            n = d["laya"]["pages"]
            print(f"   epoch {h['epoch']}: loss {h['loss']} ({h['minutes']} min) | own {round(d['laya']['exact_typed'] * n)} | decode on dev "
                  f"{round(d['search_laya']['exact_typed'] * n)} | ship list edited {round(d['search_edit']['exact_typed'] * n)} | cards "
                  f"{d['cards']['entry_acc']} extra {d['cards']['extra']} missing {d['cards']['missing']} ad P/R "
                  f"{d['cards']['ad_p']}/{d['cards']['ad_r']} | block pick {d['cards']['block_pick_acc']}")
        d = c["dev"]
        print("   ship pipeline            ", f(d["ship"]))
        print("   Laya, own decisions      ", f(d["laya"]))
        print("   Laya, decode on dev      ", f(d["search_laya"]), diff(d["search_laya"]["P"], R.DEFAULT))
        print("   ship list edited by Laya ", f(d["search_edit"]), diff(d["search_edit"]["P"], R.SHIPLIKE))
        fd = c.get("fnet_dev") or {}
        if fd:
            print("   control net, own         ", f(fd["laya"]))
            print("   control net, decode on dev", f(fd["search_laya"]), diff(fd["search_laya"]["P"], R.DEFAULT))
            print("   ship list edited by net  ", f(fd["search_edit"]), diff(fd["search_edit"]["P"], R.SHIPLIKE))
        ex = c.get("extra") or {}
        if ex.get("hidden"):
            hc = ex["hidden"]["cards"]
            print("   Laya, rule views hidden  ", f(ex["hidden"]["laya"]), f"| cards {hc['entry_acc']} ad P/R {hc['ad_p']}/{hc['ad_r']} pick {hc['block_pick_acc']}")
        if ex.get("edits_own") is not None:
            print("   edits to the rule list, own decisions:", ex["edits_own"])
        if ex.get("edits_edit_decode") is not None:
            print("   edits to the rule list, edit decode:  ", ex["edits_edit_decode"])
        tp = os.path.join(LD.LL, "models", name + ".txt")
        if os.path.exists(tp):
            for line in open(tp, encoding="utf-8"):
                if line.startswith(("  page classes:", "  extra cards:", "  missing cards", "  type errors:", "extra dev rows failed")):
                    print("  " + line.rstrip()[:330])


if __name__ == "__main__":
    main()
