"""Calibration of the label factory on eval1 sites (their gold is in RUN/gold; eval1 is training data now).

  FACTORY_ROOT=<OUT>/factory_calib/<name> python listing/factory_calib.py setup [--n 20]   sites with the gold page among their pages
  FACTORY_ROOT=...                         python listing/factory_calib.py score [--stage writer|final]

Writers never see RUN/gold or OUT/e_specs. The gold page is one page of the site like any other.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import factory as F  # noqa: E402
import common as C  # noqa: E402

PICK = os.path.join(C.OUT, "factory_calib", "sites.json")


def pick(n):
    """Half the sites with sponsored entries in the gold, spread over verticals; fixed once so both models get the same."""
    if os.path.exists(PICK):
        return C.jload(PICK)
    import random
    rnd = random.Random(1112)
    rows = [r for r in C.jload(os.path.join(C.RUN, "gold", "_summary.json"))["rows"] if r["usable"]]
    learn = {}
    d = os.path.join(C.OUT, "learn_pages")
    for f in os.listdir(d):
        if f.endswith(".json") and not f.startswith("_"):
            m = C.jload(os.path.join(d, f))
            if m.get("eval_pid") and os.path.exists(os.path.join(d, f[:-5] + ".html.gz")):
                learn[m["eval_pid"]] = f[:-5]
    rows = [r for r in rows if r["pid"] in learn and F.BS.training_allowed("https://" + r["domain"])]
    rnd.shuffle(rows)
    out, seen_v = [], {}
    for want_sp in (True, False):
        pool = [r for r in rows if bool(r["sponsored"]) == want_sp]
        pool.sort(key=lambda r: seen_v.get(r["vertical"], 0))
        k = 0
        while pool and k < n // 2:
            pool.sort(key=lambda r: seen_v.get(r["vertical"], 0))
            r = pool.pop(0)
            seen_v[r["vertical"]] = seen_v.get(r["vertical"], 0) + 1
            out.append({**r, "learn_pid": learn[r["pid"]]})
            k += 1
    C.jdump(out, PICK)
    return out


def setup(n):
    os.makedirs(os.path.join(F.FACT, "pages"), exist_ok=True)
    for r in pick(n):
        brand = C.brand_of("https://" + r["domain"])
        pages, urls = [], []
        for pid, sub in ((r["pid"], "pages"), (r["learn_pid"], "learn_pages")):
            src = C.page_path(pid, sub)
            for ext in (".html.gz", ".json"):
                shutil.copy(src[:-8] + ext, os.path.join(F.FACT, "pages", pid + ext))
            meta = C.jload(os.path.join(F.FACT, "pages", pid + ".json"))
            pages.append({"pid": pid, "url": meta["url"], "ok": True, "why": "calibration copy"})
            urls.append(meta["url"])
        s = {"brand": brand, "domain": r["domain"], "vertical": r["vertical"], "group": F.GROUPS.get(r["vertical"], "other"),
             "lang": r["lang"], "geo": None, "entity": r["entity"], "ads_expected": bool(r["sponsored"]), "level": "plain",
             "urls": urls, "pages": pages, "state": "ready", "calib_eval_pid": r["pid"]}
        for p in pages:
            f = F.page_facts(p["pid"])
            p["facts"] = {k: f[k] for k in ("top_n", "disclosures", "cue_cards")}
            F.pipe_out(p["pid"])
        F.save_site(s, "calibration setup")
        print(brand, r["vertical"], "sponsored in gold" if r["sponsored"] else "", flush=True)


def score(stage):
    import score as S
    rows, miss = [], []
    for s in F.all_sites():
        pid = s.get("calib_eval_pid")
        if not pid:
            continue
        if stage == "writer":
            lab = (C.jload(os.path.join(F.D_WIP, s["brand"], "labels_writer.json")) or {}).get(pid)
        else:
            lab = C.jload(os.path.join(F.D_LABELS, pid + ".json"))
        if lab is None:
            miss.append(f"{s['brand']}({s['state']})")
            continue
        gold = C.jload(os.path.join(C.RUN, "gold", pid + ".json"))
        r = S.score_page(pid, lab, D=S.Doc(pid, "pages"), gold=gold, spec_dir=os.path.join(C.RUN, "gold", "specs"))
        r["brand"], r["agree_pipe"] = s["brand"], s.get("agree", {}).get(pid)
        rows.append(r)
    if not rows:
        print("no labels yet; missing:", miss)
        return
    agg = S.aggregate(rows)
    print(f"stage {stage}: {len(rows)} gold pages scored, missing {miss}")
    print({k: agg[k] for k in ("pages", "boundary_exact", "seg_p_r_f1", "page_exact", "page_exact_typed", "type_acc",
                                "sponsored_p_r_f1", "core_field_f1")})
    for r in rows:
        if not r["exact_typed"] or r["sp_tp"] != r["sp_gold"] or r["sp_pred"] != r["sp_gold"]:
            print(f"  MISS {r['brand']:18s} {r['vertical']:14s} gold {r['n_gold']} pred {r['n_pred']} tp {r['tp']} boundary {r['boundary']}"
                  f" types {r['type_ok']}/{r['type_n']} sponsored tp/pred/gold {r['sp_tp']}/{r['sp_pred']}/{r['sp_gold']} agree_pipe {r['agree_pipe']}")
    C.jdump({"stage": stage, "summary": agg, "rows": rows}, os.path.join(F.FACT, f"calib_score_{stage}.json"))


if __name__ == "__main__":
    if sys.argv[1] == "setup":
        setup(int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 20)
    else:
        score(sys.argv[sys.argv.index("--stage") + 1] if "--stage" in sys.argv else "final")
