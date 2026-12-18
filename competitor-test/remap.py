"""Re-derive `data` for providers with free-form output (ZenRows, Apify, ScrapingAnt) from the saved raw responses,
after a mapping fix. No provider is called. Rewrites the latest result line per uid in data/results/<provider>.jsonl."""
import json
import os

import ctlib
import providers

RES = os.path.join(ctlib.DATA, "results")
RAW = os.path.join(ctlib.DATA, "raw")


def parsed_of(provider, uid):
    for suf in (".a2", ""):  # the last attempt is the one that produced the data
        p = os.path.join(RAW, provider, uid + suf + ".json")
        if os.path.exists(p):
            d = json.load(open(p, encoding="utf-8"))
            if provider == "zenrows":
                b = d.get("body") or {}
                if b.get("parsed"):
                    return b["parsed"]
            elif provider == "apify":
                items = d.get("items") or []
                src = items[0] if items else {}
                if isinstance(src, dict) and isinstance(src.get("data"), list) and src["data"]:
                    return src["data"][0]
                if isinstance(src, dict) and isinstance(src.get("data"), dict):
                    return src["data"]
                return src or None
            elif provider == "scrapingant":
                b = d.get("body")
                return b if isinstance(b, dict) else None
    return None


def main():
    items = {x["uid"]: x for x in ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))}
    for p in ("zenrows", "apify", "scrapingant"):
        path = os.path.join(RES, p + ".jsonl")
        if not os.path.exists(path):
            continue
        lines = [json.loads(x) for x in open(path, encoding="utf-8") if x.strip()]
        n = 0
        for r in lines:
            if not r.get("ok"):
                continue
            src = parsed_of(p, r["uid"])
            if src is None:
                continue
            new = providers.generic_map(src, items[r["uid"]]["page_type"])
            if new != r.get("data"):
                r["data"] = new
                n += 1
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for r in lines:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(p, "remapped", n)


if __name__ == "__main__":
    main()
