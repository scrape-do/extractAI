"""One-off: the smoke run logged ZenRows' X-Request-Cost as credits (it is USD) and read Apify charges before they
landed. Recompute both from the raw files / Apify run records, fix the result lines, append ledger adjustments."""
import json
import os

import httpx

import ctlib

RES = os.path.join(ctlib.DATA, "results")
RAW = os.path.join(ctlib.DATA, "raw")


def zenrows_usd(uid):
    tot = 0.0
    for suf in ("", ".a2"):
        p = os.path.join(RAW, "zenrows", uid + suf + ".json")
        if os.path.exists(p):
            tot += float(json.load(open(p, encoding="utf-8")).get("cost_header") or 0)
    return tot


def apify_usd(uid):
    d = json.load(open(os.path.join(RAW, "apify", uid + ".json"), encoding="utf-8"))
    ok = d["status"] == "SUCCEEDED" and d["items"] and d["items"][0].get("data")
    return 0.025 + 0.001 if ok else 0.001


def fix(provider, fn):
    path = os.path.join(RES, provider + ".jsonl")
    lines = [json.loads(x) for x in open(path, encoding="utf-8") if x.strip()]
    delta = 0.0
    for r in lines:
        if r.get("label") == "smoke" and not r.get("_reconciled"):
            new = fn(r["uid"])
            delta += new - (r.get("usd") or 0)
            r["usd"], r["_reconciled"] = new, True
            if provider == "zenrows":
                r["credits"] = round(new / 0.00027996, 2)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in lines:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if abs(delta) > 1e-9:
        ctlib.log_call(provider, {"uid": "_smoke_adjust", "usd": round(delta, 6), "credits": 0, "adjust": True})
    print(provider, "adjusted by", round(delta, 5))


if __name__ == "__main__":
    fix("zenrows", zenrows_usd)
    fix("apify", apify_usd)
    h = {"Authorization": "Bearer " + ctlib.env("APIFY_TOKEN")}
    r = httpx.get("https://api.apify.com/v2/users/me/limits", headers=h, timeout=30)
    print("apify monthlyUsageUsd now", r.json()["data"]["current"]["monthlyUsageUsd"])
    for p, v in sorted(ctlib.spend().items()):
        print(f"  {p:<14} ${v['usd']:.4f}")
