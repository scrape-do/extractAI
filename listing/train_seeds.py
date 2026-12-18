"""Training seeds (domains disjoint from the eval set by brand).

  python listing/train_seeds.py side  --hosts <train_hosts.json> --n-shop 160 --n-woo 120 --n-wp 160
      -> RUN/seeds/train_side.jsonl: data endpoints (Shopify products.json, Woo Store API, WordPress feed), raw fetch
  python listing/train_seeds.py pages
      -> RUN/seeds/train_pages.jsonl: the list page for every endpoint that answered, linked by side_pid/side_kind,
         plus the task-corpus listing URLs (RUN/seeds/train_tasks.jsonl)
"""
import argparse
import json
import os
import random
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

SUB = "train_pages"


def side(a):
    h = json.load(open(a.hosts, encoding="utf-8"))
    rnd = random.Random(11)
    out = []
    for kind, n, mk in (("shopify", a.n_shop, lambda u: f"https://{urlparse(u).hostname}/products.json?limit=250"),
                        ("woo", a.n_woo, lambda u: f"https://{urlparse(u).hostname}/wp-json/wc/store/v1/products?per_page=100"),
                        ("feed", a.n_wp, lambda u: f"https://{urlparse(u).hostname}/feed/")):
        key = {"shopify": "shop", "woo": "woo", "feed": "wp"}[kind]
        hosts = h[key][:]
        rnd.shuffle(hosts)
        for host, u in hosts[:n]:
            out.append({"url": mk(u), "raw": True, "side_kind": kind, "set": "train", "max_level": "plain",
                        "entity": "article" if kind == "feed" else "product"})
    with open(os.path.join(C.OUT, "seeds", "train_side.jsonl"), "w", encoding="utf-8") as f:
        for o in out:
            f.write(json.dumps(o) + "\n")
    print(len(out), "side endpoints")


def pages(a):
    out = []
    d = os.path.join(C.OUT, SUB)
    for f in os.listdir(d):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        m = C.jload(os.path.join(d, f))
        if not m.get("raw"):
            continue
        body, _ = C.load_page(f[:-5], SUB)
        if m["side_kind"] == "shopify" and '"products"' not in body[:200]:
            continue
        if m["side_kind"] == "woo" and not body.lstrip().startswith("["):
            continue
        if m["side_kind"] == "feed" and "<item" not in body and "<entry" not in body:
            continue
        host = urlparse(m["url"]).hostname
        page = {"shopify": f"https://{host}/collections/all", "woo": f"https://{host}/shop/", "feed": f"https://{host}/"}[m["side_kind"]]
        out.append({"url": page, "side_pid": m["page_id"], "side_kind": m["side_kind"], "set": "train",
                    "entity": m["entity"], "max_level": "render"})
    for r in C.read_jsonl(os.path.join(C.OUT, "seeds", "train_tasks.jsonl")):
        ent = {"ecommerce_listing": "product", "news_index": "article", "job_search": "job", "real_estate_search": "listing",
               "vehicle_listing": "listing"}[r["site_type"]]
        out.append({"url": r["url"], "set": "train", "entity": ent, "max_level": "render"})
    with open(os.path.join(C.OUT, "seeds", "train_pages.jsonl"), "w", encoding="utf-8") as f:
        for o in out:
            f.write(json.dumps(o) + "\n")
    print(len(out), "pages")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--hosts")
    ap.add_argument("--n-shop", type=int, default=160)
    ap.add_argument("--n-woo", type=int, default=120)
    ap.add_argument("--n-wp", type=int, default=160)
    a = ap.parse_args()
    side(a) if a.cmd == "side" else pages(a)
