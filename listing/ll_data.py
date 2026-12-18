"""Laya listing: labelled page sources, the train/dev split, and the cached page records (ll_feat.build).

  python listing/ll_data.py build [--sets eval1,learn,eval2,expand,weak] [--workers 8]   ->  OUT/ll/pages_v2/<set>/<pid>.json
  python listing/ll_data.py pool     pool recall on the exact-label sets
  python listing/ll_data.py count --sets expand     finished pages and sites of a factory-format folder
Sets and what they are used for (labels from AI-written parsers are used for training since 11 Nov 2026):
  eval1    phase-1 eval gold (RUN/gold), 90 pages: TRAIN (exact)
  learn    learning pages with the per-site parser output as labels (OUT/materialised): TRAIN (exact)
  expand   spec expansion (OUT/factory_expand): new pages of the eval1 sites where the site's two specs agree exactly on
           entries and types: TRAIN only (coordinator, 12 Nov)
  factory  the label factory's pages (OUT/factory), when it has any: TRAIN, brands with sha1(brand) % 10 == 9: DEV
  eval2    fresh-eval gold (RUN/gold2): DEV
  weak     the 1,464 two-source pages (OUT/labels2): TRAIN for the main-list question; pages whose labelled cards equal
           one repeated-card group exactly also give entry / not-an-entry card labels (no ad labels)
  eval3    sealed test pages: records without any label (never reads OUT/gold3)
Every training page must pass brand_split.training_allowed(url).
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

LL = os.path.join(C.OUT, "ll")
VER = "v2"  # record format: a change in ll_feat's lines or features gets a new folder, never a mix
PAGES = os.path.join(LL, "pages_" + VER)
POOLS = os.path.join(LL, "pools_" + VER)
FACTORY = os.path.join(C.OUT, "factory")
EXPAND = os.path.join(C.OUT, "factory_expand")


def brand_dev(url):
    return int(hashlib.sha1(C.brand_of(url).encode("utf-8")).hexdigest(), 16) % 10 == 9


def _usable(g):
    return g and not g.get("unusable") and any(L.get("role") == "main" and L.get("items") for L in g.get("lists", []))


def factory_like(folder, setname):
    """Finished pages of a factory-format folder (manifest.jsonl, labels/, pages/). A site's line appears in the
    manifest only when its files are complete."""
    out = []
    man = os.path.join(folder, "manifest.jsonl")
    d = os.path.join(folder, "labels")
    if not os.path.exists(man) or not os.path.isdir(d):
        return out
    root = os.path.join(folder, "pages") if os.path.isdir(os.path.join(folder, "pages")) else folder
    seen = set()
    for line in open(man, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue  # a line being written
        for pid in r.get("pages") or []:
            if pid in seen or not os.path.exists(os.path.join(d, pid + ".json")) or \
                    not os.path.exists(os.path.join(root, pid + ".html.gz")):
                continue
            seen.add(pid)
            out.append({"set": setname, "pid": pid, "sub": setname, "root": root, "gold": os.path.join(d, pid + ".json"),
                        "site": {k: r.get(k) for k in ("brand", "domain", "vertical", "lang", "has_ads", "hard")}})
    return out


def sources(sets):
    out = []
    if "eval1" in sets:
        d = os.path.join(C.RUN, "gold")
        for f in sorted(os.listdir(d)):
            if f.endswith(".json") and not f.startswith("_"):
                out.append({"set": "eval1", "pid": f[:-5], "sub": "pages", "gold": os.path.join(d, f)})
    if "learn" in sets:
        d = os.path.join(C.OUT, "materialised")
        for f in sorted(os.listdir(d)):
            if f.endswith(".json"):
                out.append({"set": "learn", "pid": f[:-5], "sub": "learn_pages", "gold": os.path.join(d, f)})
    if "eval2" in sets:
        d = os.path.join(C.RUN, "gold2", "materialised")
        for f in sorted(os.listdir(d)):
            if f.endswith(".json"):
                out.append({"set": "eval2", "pid": f[:-5], "sub": "eval2_pages", "gold": os.path.join(d, f)})
    if "factory" in sets:
        out += factory_like(FACTORY, "factory")
    if "expand" in sets:
        out += factory_like(EXPAND, "expand")
    if "eval3" in sets:  # sealed test pages: no labels are read here
        for r in C.jload(os.path.join(C.OUT, "eval3_summary.json"))["rows"]:
            if r.get("usable"):
                out.append({"set": "eval3", "pid": r["pid"], "sub": "eval3_pages", "gold": None, "test": True})
    if "weak" in sets:
        d = os.path.join(C.OUT, "labels2")
        for f in sorted(os.listdir(d)):
            if f.endswith(".json") and not f.startswith("_"):
                out.append({"set": "weak", "pid": f[:-5], "sub": None, "gold": os.path.join(d, f), "weak": True})
    return out


def _save(rec, out):
    C.jdump(rec, out + ".tmp")
    for i in range(40):  # a scanner can hold the fresh file for a moment (WinError 32 lost 5 records on 12 Nov)
        try:
            os.replace(out + ".tmp", out)
            return
        except PermissionError:
            __import__("time").sleep(0.2 * (1 + i % 5))
    os.replace(out + ".tmp", out)


def _build(src):
    import brand_split
    import ll_feat
    try:
        out = os.path.join(PAGES, src["set"], src["pid"] + ".json")
        if src.get("test"):
            if os.path.exists(out) and not src.get("force"):
                return src["pid"], "cached"
            rec = ll_feat.build(src["pid"], src["sub"], gold=None, want_pools=("sc1",))
            rec.update(set=src["set"], brand=C.brand_of(rec["url"]), allowed=False, dev=False, test=True, gold_path=None)
            _save(rec, out)
            return src["pid"], "ok"
        if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(src["gold"]) and not src.get("force"):
            return src["pid"], "cached"
        g = C.jload(src["gold"])
        if src.get("weak"):
            url = g["url"]
            gold = {"url": url, "lists": [{"role": "main", "items": [{"lid": it["lid"], "type": "organic"} for it in g["items"]]}]}
            rec = ll_feat.build(g["pid"], g.get("sub") or "train2_pages", gold=gold, weak=True)
        else:
            if not _usable(g):
                return src["pid"], "unusable"
            rec = ll_feat.build(src["pid"], src["sub"], gold=g, root=src.get("root"))
        url = rec["url"]
        rec.update(set=src["set"], brand=C.brand_of(url), allowed=bool(brand_split.training_allowed(url)),
                   dev=bool(src["set"] == "eval2" or (src["set"] == "factory" and brand_dev(url))),
                   vertical=g.get("vertical"), lang=g.get("lang"))
        if src["set"] in ("factory", "expand"):
            m = src.get("site") or {}
            pv = g.get("provenance") or {}
            rec.update(hard=bool(m.get("hard") or pv.get("agrees_with_pipeline") is False), has_ads=bool(m.get("has_ads")),
                       prov={k: pv.get(k) for k in ("source", "agrees_with_pipeline") if k in pv})
        if src.get("root"):
            rec["root"] = src["root"]
        rec["gold_path"] = None if src.get("weak") else src["gold"]
        _save(rec, out)
        return src["pid"], "ok"
    except Exception:  # noqa
        import traceback
        return src["pid"], "error " + traceback.format_exc()[-400:]


def build(a):
    from collections import Counter
    srcs = sources(a.sets.split(","))
    for s in srcs:
        s["force"] = a.force
    st = Counter()
    n_err = 0
    with cf.ProcessPoolExecutor(a.workers) as ex:
        for pid, r in ex.map(_build, srcs, chunksize=2):
            st[r.split(" ")[0]] += 1
            if r.startswith("error"):
                n_err += 1
                if n_err <= 5:
                    print(pid, r, flush=True)
    print(a.sets, dict(st), flush=True)
    if st.get("error", 0) > max(3, 0.05 * len(srcs)):
        sys.exit(1)


def load_set(name):
    d = os.path.join(PAGES, name)
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".json"):
            try:
                out.append(C.jload(os.path.join(d, f)))
            except ValueError:  # being written by a build that is still running
                pass
    return out


def count(a):
    for name in a.sets.split(","):
        srcs = sources([name])
        sites = {(s.get("site") or {}).get("brand") or s["pid"].rsplit("_", 1)[0] for s in srcs}
        print(len(srcs), "pages", len(sites), "sites", name)


def pool(a):
    for name in a.sets.split(","):
        recs = load_set(name)
        if name == "weak":
            wc = [r for r in recs if r["pools"].get("weak")]
            n_c = sum(len(r["pools"]["weak"]["cards"]) for r in wc)
            from collections import Counter
            y = Counter(c["wy"] for r in wc for c in r["pools"]["weak"]["cards"])
            print(f"weak    : pages {len(recs)}, with exact-agreement card labels {len(wc)} ({len({r['brand'] for r in wc})} sites), "
                  f"cards {n_c}: entry {y.get(-2, 0)}, not an entry {y.get(2, 0)}, unknown {y.get(-1, 0)}; "
                  f"first/last usable {sum(1 for r in wc if r['pools']['weak'].get('w_first') is not None)}/"
                  f"{sum(1 for r in wc if r['pools']['weak'].get('w_last') is not None)}")
            continue
        recs = [r for r in recs if r.get("gold")]
        if not recs:
            continue
        for pn in ("oracle", "sc1"):
            have = [r for r in recs if pn in r["pools"]]
            full = [r for r in have if r["pools"][pn]["missing_main"] == 0]
            n_cards = sum(len(r["pools"][pn]["cards"]) for r in have)
            print(f"{name:8s} {pn:6s}: pages {len(recs)}, with pool {len(have)}, every gold entry in the pool {len(full)} "
                  f"({len(full) / max(1, len(recs)):.3f}); cards/page {n_cards / max(1, len(have)):.0f}")
        d_used = sum(1 for r in recs if r.get("d_used"))
        print(f"{name:8s} pages with a confirmed data list {d_used}; sites {len({r['brand'] for r in recs})}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--sets", default="eval1,learn,eval2")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    {"build": build, "pool": pool, "count": count}[a.cmd](a)
