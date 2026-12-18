"""Labels from detail pages (coordinator, 11 Nov 2026): for list pages whose own HTML carries no list data, fetch the
detail pages the cards link to. When the sampled cards of one repeated-card group (first two, last two, two in the
middle) all lead to detail pages of one entity type (JobPosting, Product/Offer, a residence, a vehicle, an article,
a business ...), that group is the list: the detail data and the repeated-card structure are the two sources, and the
first and last cards resolving marks the boundary. Field values for the sampled cards come from the detail data.

  python listing/detail_labels.py plan   ->  OUT/detail/plan.jsonl (pages, top groups, probe URLs)
  python listing/detail_labels.py probe  ->  OUT/detail/probes.jsonl (type + name/price/image per URL; no HTML kept)
  python listing/detail_labels.py label  ->  OUT/labels2/<pid>.json (source "detail:<Type>")
Never from an AI model, the gold or agent parsers. Personal fields (agent or recruiter names, phone numbers) are not kept.
"""
import concurrent.futures as cf
import hashlib
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

D = os.path.join(C.OUT, "detail")
TYPES = {"JobPosting": "job", "Product": "product", "ProductGroup": "product", "IndividualProduct": "product", "Offer": "product",
         "RealEstateListing": "listing", "Residence": "listing", "House": "listing", "Apartment": "listing",
         "SingleFamilyResidence": "listing", "Accommodation": "listing", "Car": "listing", "Vehicle": "listing",
         "Motorcycle": "listing", "NewsArticle": "article", "Article": "article", "BlogPosting": "article",
         "LocalBusiness": "listing", "Event": "listing", "Hotel": "listing", "Course": "listing"}
VERTICALS = ("jobs", "classifieds", "real_estate", "shop_category", "marketplace")
MAX_PAGES = int(os.environ.get("DETAIL_PAGES", "700"))
_lock = threading.Lock()


def plan():
    import groups as G
    import rank
    import lfields as F
    rk = rank.load(os.path.join(C.OUT, "models", "ranker2.json"))
    lab = {f[:-5] for f in os.listdir(os.path.join(C.OUT, "labels2")) if f.endswith(".json")}
    out = []
    for root in (C.OUT, C.RUN):
        d = os.path.join(root, "train2_pages")
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".json") or f.startswith("_") or f[:-5] in lab:
                continue
            m = C.jload(os.path.join(d, f))
            if m.get("raw") or m.get("vertical") not in VERTICALS:
                continue
            raw, _ = C.load_page(f[:-5], "train2_pages")
            doc = C.parse_doc(raw)
            gs = G.candidate_groups(doc, m["url"])
            for g in gs:
                g.score = rk(g.feats)
            gs.sort(key=lambda g: -g.score)
            groups = []
            for g in [g for g in gs if len(g.items) >= 4][:2]:
                vals, _ = F.item_fields(g.items, m.get("entity", "product"), m["url"])
                links = [v.get("url") for v in vals]
                n = len(links)
                idx = sorted({0, 1, n - 2, n - 1, n // 3, (2 * n) // 3})
                probes = [(i, links[i]) for i in idx if 0 <= i < n and links[i] and links[i].startswith("http")]
                if len(probes) >= 4:
                    groups.append({"lids": [C.lid(i) for i in g.items], "probes": probes})
            if groups:
                out.append({"pid": f[:-5], "url": m["url"], "vertical": m.get("vertical"), "entity": m.get("entity"),
                            "groups": groups})
            if len(out) >= MAX_PAGES:
                break
    os.makedirs(D, exist_ok=True)
    with open(os.path.join(D, "plan.jsonl"), "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")
    print(len(out), "pages planned,", sum(len(p) for r in out for g in r["groups"] for p in [g["probes"]]), "probes")


def _probe(url):
    import fetch
    import embedded as E
    status, body, cost, err, secs = fetch.call(url, {})
    with _lock:
        C.ledger_add("scrapedo", url, cost, level="plain", status=status, err=err, secs=round(secs, 1), set="detail")
    rec = {"url": url, "status": status, "types": [], "name": None, "price": None, "image": None}
    if status != 200 or not body:
        return rec
    nodes = E._ld_nodes(body)
    for n in nodes:
        t = E._ld_type(n)
        if t in TYPES:
            rec["types"].append(t)
            if rec["name"] is None:
                r = E.record_of(n, url)
                rec["name"], rec["price"], rec["image"] = r.get("title"), r.get("price"), r.get("image")
    if not rec["types"]:
        for t in re.findall(r'itemtype=["\']https?://schema\.org/(\w+)', body[:400000]):
            if t in TYPES:
                rec["types"].append(t)
    return rec


def probe():
    urls = set()
    for r in C.read_jsonl(os.path.join(D, "plan.jsonl")):
        for g in r["groups"]:
            for _, u in g["probes"]:
                urls.add(u)
    done = {r["url"] for r in C.read_jsonl(os.path.join(D, "probes.jsonl"))}
    todo = [u for u in urls if u not in done]
    print(len(todo), "probes to fetch", flush=True)
    with cf.ThreadPoolExecutor(25) as ex, open(os.path.join(D, "probes.jsonl"), "a", encoding="utf-8") as fh:
        for i, rec in enumerate(ex.map(_probe, todo)):
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if i % 500 == 0:
                fh.flush()
                print(i, time.strftime("%H:%M:%S"), flush=True)


def label():
    import ads
    pr = {r["url"]: r for r in C.read_jsonl(os.path.join(D, "probes.jsonl"))}
    st = {"pages": 0, "labelled": 0, "items": 0}
    by_v = {}
    for r in C.read_jsonl(os.path.join(D, "plan.jsonl")):
        st["pages"] += 1
        best = None
        for g in r["groups"]:
            got = [pr.get(u) for _, u in g["probes"]]
            if any(x is None for x in got):
                continue
            kinds = [TYPES[x["types"][0]] if x["types"] else None for x in got]
            k = max(set(kinds), key=kinds.count)
            if k is None:
                continue
            share = kinds.count(k) / len(kinds)
            ends_ok = kinds[0] == k and kinds[-1] == k  # first and last probed cards resolve: the boundary holds
            if share >= 0.8 and ends_ok and (best is None or share > best[0]):
                best = (share, g, k, got)
        if best is None:
            continue
        share, g, k, got = best
        raw, meta = C.load_page(r["pid"], "train2_pages")
        doc = C.parse_doc(raw)
        lm = C.by_lid(doc)
        probe_by_idx = {i: x for (i, _), x in zip(g["probes"], got)}
        items = []
        for i, l in enumerate(g["lids"]):
            el = lm.get(l)
            cu = ads.card_cues(el, r["url"]) if el is not None else {}
            visible, markup = bool(cu.get("text") or cu.get("svg")), bool(cu.get("attr") or cu.get("url"))
            t = "sponsored" if (visible and markup) else "organic" if not (visible or markup) else "unknown"
            x = probe_by_idx.get(i)
            vals = {"title": x["name"], "url": x["url"], "price": x["price"], "image": x["image"]} if x else {}
            items.append({"lid": l, "type": t, "type_src": "detail-page group", "matched": bool(x), "fields": {}, "values": vals})
        lab = {"pid": r["pid"], "url": r["url"], "entity": r.get("entity") or k, "source": f"detail:{k}", "sub": "train2_pages",
               "vertical": r.get("vertical"), "agreement_iou": share, "n_sponsored": sum(1 for it in items if it["type"] == "sponsored"),
               "n_unknown": sum(1 for it in items if it["type"] == "unknown"), "items": items}
        C.jdump(lab, os.path.join(C.OUT, "labels2", r["pid"] + ".json"))
        st["labelled"] += 1
        st["items"] += len(items)
        by_v[r.get("vertical")] = by_v.get(r.get("vertical"), 0) + 1
    st["by_vertical"] = by_v
    C.jdump(st, os.path.join(D, "label_stats.json"))
    print(st)


if __name__ == "__main__":
    {"plan": plan, "probe": probe, "label": label}[sys.argv[1]]()
