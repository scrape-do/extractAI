"""Print one URL's values side by side: ours vs every provider (latest result per provider). Usage: python show.py <uid> [fields]"""
import json
import os
import sys

import ctlib
import schemas


def latest(provider):
    p = os.path.join(ctlib.DATA, "results", provider + ".jsonl")
    out = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("label") == "probe" or r.get("skipped"):
                    continue
                out[r["uid"]] = r
    return out


def main():
    uid = sys.argv[1]
    t = {x["uid"]: x for x in ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))}
    it = t[uid]
    fields = sys.argv[2].split(",") if len(sys.argv) > 2 else schemas.SCORED[it["page_type"]] + ["area_unit"] * (it["page_type"] != "ecommerce_product")
    provs = sorted(n[:-6] for n in os.listdir(os.path.join(ctlib.DATA, "results")) if n.endswith(".jsonl"))
    provs = ["ours"] + [p for p in provs if p != "ours"]
    print(uid, it["url"])
    rows = {p: latest(p).get(uid) for p in provs}
    rows["laya(b)"] = {"data": (it["laya"] or {}).get("data") or {}, "ok": True, "ms": it["laya"].get("laya_ms")}
    for f in fields:
        print(f"-- {f}")
        for p, r in rows.items():
            if not r:
                continue
            v = (r.get("data") or {}).get(f)
            s = json.dumps(v, ensure_ascii=False)
            print(f"   {p:<14} {s[:110]}")
    print("-- status")
    for p, r in rows.items():
        if r:
            print(f"   {p:<14} ok={r.get('ok')} http={r.get('http')} ms={r.get('ms')} cfg={r.get('config')} err={str(r.get('error'))[:120]}")


if __name__ == "__main__":
    main()
