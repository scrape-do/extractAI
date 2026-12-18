"""Market reference (eval only, never training): Zyte API list extraction on the eval URLs.

  python listing/zyte_ref.py fetch   ->  OUT/zyte/<pid>.json (raw response), ledger rows (kind zyte, $ estimate)
  python listing/zyte_ref.py preds   ->  OUT/preds/E2-zyte/<pid>.json (contract output, items mapped to gold lids)

Zyte fetches the live page itself (hours after our copy), so its items are mapped to gold items by URL, then by title;
unmatched items keep a negative lid (they count as extra). Types: Zyte returns none, so every item is organic.
Data types: productList (product, listing), articleList (article), jobPostingNavigation (job), serp (Google only).
Every call is logged (competitor-test/providers.py).
"""
import base64
import os
import sys
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import norm  # noqa: E402

OUT = os.path.join(C.OUT, "zyte")
EST = 2.08 / 1000
KIND = {"product": "productList", "listing": "productList", "article": "articleList", "job": "jobPostingNavigation",
        "serp": "serp"}


def fetch():
    import score
    tok = C.secret("ZYTE_TOKEN")
    auth = "Basic " + base64.b64encode((tok + ":").encode()).decode()
    os.makedirs(OUT, exist_ok=True)
    for pid in score.usable_pages():
        fp = os.path.join(OUT, pid + ".json")
        if os.path.exists(fp):
            continue
        g = C.jload(os.path.join(C.GOLD, pid + ".json"))
        kind = KIND.get(g["entity"])
        if kind == "serp" and "google." not in g["url"]:
            C.jdump({"skipped": "Zyte serp supports Google only"}, fp)
            continue
        if C.ledger_totals()["usd"] + EST > C.USD_CAP:
            print("usd cap")
            break
        t0 = time.time()
        try:
            r = httpx.post("https://api.zyte.com/v1/extract", json={"url": g["url"], kind: True}, headers={"Authorization": auth},
                           timeout=200)
            status, body = r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text[:500]})
        except Exception as e:  # noqa
            status, body = None, {"error": type(e).__name__}
        secs = time.time() - t0
        C.ledger_add("zyte", g["url"], EST if status == 200 else 0.0, dtype=kind, status=status, secs=round(secs, 1))
        C.jdump({"status": status, "kind": kind, "secs": round(secs, 1), "body": body}, fp)
        print(pid, status, kind, f"{secs:.1f}s", flush=True)


def items_of(body, kind):
    b = body.get(kind) or {}
    if kind == "serp":
        return [{"title": x.get("name"), "url": x.get("url"), "snippet": x.get("description")} for x in b.get("organicResults", [])]
    if kind == "productList":
        out = []
        for p in b.get("products", []):
            out.append({"title": p.get("name"), "url": p.get("url"), "price": p.get("price"), "currency": p.get("currency"),
                        "image": (p.get("mainImage") or {}).get("url"),
                        "rating": (p.get("aggregateRating") or {}).get("ratingValue"),
                        "review_count": (p.get("aggregateRating") or {}).get("reviewCount"),
                        "original_price": p.get("regularPrice")})
        return out
    if kind == "articleList":
        return [{"title": a.get("headline"), "url": a.get("url"), "image": (a.get("mainImage") or {}).get("url"),
                 "date": a.get("datePublished"), "snippet": a.get("articleBodyHtml") and None} for a in b.get("articles", [])]
    if kind == "jobPostingNavigation":
        return [{"title": a.get("name"), "url": a.get("url")} for a in b.get("items", [])]
    return []


def preds():
    import score
    od = os.path.join(C.PREDS, "E2-zyte")
    os.makedirs(od, exist_ok=True)
    for pid in score.usable_pages():
        z = C.jload(os.path.join(OUT, pid + ".json"), {})
        g = C.jload(os.path.join(C.GOLD, pid + ".json"))
        gm = score.main_list(g)
        gitems = gm["items"] if gm else []
        out = {"entity": g["entity"], "lists": [], "pagination": {}, "ms": None}
        if z.get("status") == 200:
            out["ms"] = round(z["secs"] * 1000)
            zi = items_of(z["body"], z["kind"])
            by_url = {}
            for it in gitems:
                u = it["fields_norm"].get("url")
                if u:
                    by_url.setdefault(u, it["lid"])
                    by_url.setdefault(u.split("?")[0], it["lid"])
            by_title = {C.norm_text(str(it["fields"].get("title", ""))): it["lid"] for it in gitems if it["fields"].get("title")}
            used, items = set(), []
            for i, x in enumerate(zi):
                u = norm.normalize("url", x.get("url"), g["url"]) if x.get("url") else None
                l = by_url.get(u) or (by_url.get(u.split("?")[0]) if u else None) or by_title.get(C.norm_text(str(x.get("title") or "")))
                if l is None or l in used:
                    l = -1 - i
                used.add(l)
                items.append({"lid": l, "type": "organic", "fields": {k: v for k, v in x.items() if v not in (None, "")}})
            # Zyte's order is its own; scoring needs page order for boundary: sort matched by gold order, extras last
            order = {it["lid"]: n for n, it in enumerate(gitems)}
            items.sort(key=lambda it: order.get(it["lid"], 10_000))
            for n, it in enumerate(items, 1):
                it["position"] = n
            out["lists"].append({"role": "main", "container": None, "items": items})
        else:
            out["zyte_status"] = z.get("status") or z.get("skipped")
        C.jdump(out, os.path.join(od, pid + ".json"))


if __name__ == "__main__":
    {"fetch": fetch, "preds": preds}[sys.argv[1]]()
