"""The rule pipeline before and after its assembly rules, on development pages only (the 90 eval pages are seen for sponsored work; they are scored
separately and marked "seen, optimistic").

  python listing/p2_dev.py  ->  OUT/scores/p2_dev.json and a table
Sets:
  dev    71 weak-labelled training pages of the domain-disjoint dev split (gold = the markup/side-data labels: items
         only, no types, no fields)
  learn  89 learning pages (another query or category of each eval site) with the agent-written parser output as the
         reference (items, types, fields); a dev reference only, never training data
Approaches: A-learn (the ranker trained on all labels), A-learn-tr (ranker on the train split), D+Alearn
, P2-rules (new assembly and ad cues, no validity model), P2 (with it), P2-noD (no data fill).
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import score as S  # noqa: E402
import norm  # noqa: E402


def dev_sets():
    from c_train import is_dev
    d = os.path.join(C.OUT, "labels")
    dev = []
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        lab = C.jload(os.path.join(d, f))
        if is_dev(lab["url"]):
            dev.append(lab)
    learn = []
    md = os.path.join(C.OUT, "materialised")
    for f in sorted(os.listdir(md)):
        if f.endswith(".json"):
            m = C.jload(os.path.join(md, f))
            if m.get("unusable") or not any(L["role"] == "main" and L["items"] for L in m["lists"]):
                continue
            learn.append(m)
    return dev, learn


def gold_from_label(lab):
    return {"url": lab["url"], "vertical": "dev", "lang": "", "entity": lab.get("entity", "product"),
            "lists": [{"role": "main", "items": [{"lid": it["lid"], "type": "organic", "fields": {}, "fields_norm": {}}
                                                 for it in lab["items"]]}]}


def gold_from_ref(m):
    for L in m["lists"]:
        for it in L["items"]:
            it["fields_norm"] = {k: norm.normalize(k, v, m["url"]) for k, v in it["fields"].items()}
            if "currency" not in it["fields"] and it["fields"].get("price"):
                cur = norm.normalize("currency", it["fields"]["price"], m["url"])
                if cur and len(cur) == 3 and cur.isalpha() and cur.isupper():
                    it["fields_norm"]["currency"] = cur
    m.setdefault("vertical", "learn")
    m.setdefault("lang", "")
    return m


def approaches():
    import run as R
    import rank
    import p2

    class A:
        fallback = None
        ckpt = None
    out = {}
    r_all = rank.load(os.path.join(C.OUT, "models", "ranker.json"))
    r_tr = rank.load(os.path.join(C.OUT, "models", "ranker_train.json"))
    out["A-learn"] = lambda raw, url, ent, doc: R.approach_A(raw, url, ent, doc, ranker=r_all)
    out["A-learn-tr"] = lambda raw, url, ent, doc: R.approach_A(raw, url, ent, doc, ranker=r_tr)
    import approach_d
    out["D+Alearn"] = lambda raw, url, ent, doc: approach_d.run(raw, url, ent, doc,
                                                                fallback=lambda r, u, e, d: R.approach_A(r, u, e, d, ranker=r_all))
    out["P2-rules"] = p2.make(validity=False)
    out["P2"] = p2.make(validity=True)
    out["P2-noD"] = p2.make(validity=True, data_fill=False)
    r_all_path = os.path.join(C.OUT, "models", "ranker.json")
    out["P2-rules-all"] = p2.make(validity=False, ranker=r_all_path)
    out["P2-rules-D"] = p2.make(validity=False, ranker=r_all_path, d_lists=True)
    out["P2-D2-R"] = p2.make(validity=False, ranker=os.path.join(C.OUT, "models", "ranker2.json"), d_lists=True)
    for n in (3, 4):
        if os.path.exists(os.path.join(C.OUT, "models", f"ranker{n}.json")):
            out[f"P2-D{n}-R"] = p2.make(validity=False, ranker=os.path.join(C.OUT, "models", f"ranker{n}.json"), d_lists=True)
    return out


def main():
    dev, learn = dev_sets()
    apps = approaches()
    if len(sys.argv) > 1:  # a subset of approaches; earlier rows of p2_dev.json are kept
        apps = {k: v for k, v in apps.items() if k in sys.argv[1:]}
    rows = {(s, a): [] for s in ("dev", "learn") for a in apps}
    for set_name, pages in (("dev", dev), ("learn", learn)):
        for p in pages:
            pid = p["pid"] if set_name == "dev" else p["page_id"]
            sub = "train_pages" if set_name == "dev" else "learn_pages"
            raw, meta = C.load_page(pid, sub)
            D = S.Doc(pid, sub)
            gold = gold_from_label(p) if set_name == "dev" else gold_from_ref(p)
            for a, fn in apps.items():
                doc = C.parse_doc(raw)
                t0 = time.perf_counter()
                try:
                    pred = fn(raw, meta["url"], meta.get("entity", "product"), doc)
                except Exception as e:  # noqa
                    pred = {"lists": [], "error": repr(e)[:200]}
                pred["ms"] = round((time.perf_counter() - t0) * 1000)
                kw = {"fields": set()} if set_name == "dev" else {"spec_dir": os.path.join(C.OUT, "e_specs")}
                rows[(set_name, a)].append(S.score_page(pid, pred, D, gold=gold, sub=sub, **kw))
    prev = C.jload(os.path.join(C.OUT, "scores", "p2_dev.json"), {"summary": {}, "rows": {}})
    out = dict(prev["summary"])
    print(f"{'set':6s} {'approach':11s} pages bound  segP  segR  segF1 exact exactT typeAcc spP   spR   coreF1 p50ms")
    for (s, a), rs in rows.items():
        g = S.aggregate(rs)
        out[f"{s}/{a}"] = g
        print(f"{s:6s} {a:11s} {g['pages']:5d} {g['boundary_exact']:.3f} {g['seg_p_r_f1'][0]:.3f} {g['seg_p_r_f1'][1]:.3f} "
              f"{g['seg_p_r_f1'][2]:.3f} {g['page_exact']:.3f} {g['page_exact_typed']:.3f} {g['type_acc']:.3f}  "
              f"{g['sponsored_p_r_f1'][0]:.3f} {g['sponsored_p_r_f1'][1]:.3f} {g['core_field_f1']:.3f}  {g['ms_p50']}")
    allrows = dict(prev["rows"])
    allrows.update({f"{s}/{a}": r for (s, a), r in rows.items()})
    C.jdump({"summary": out, "rows": allrows}, os.path.join(C.OUT, "scores", "p2_dev.json"))


if __name__ == "__main__":
    main()
