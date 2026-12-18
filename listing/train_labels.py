"""Weak labels for training, from the page itself or the site's own data only (never from an AI model or the eval gold).

  python listing/train_labels.py [--sub train_pages]  ->  RUN/labels/<pid>.json, RUN/labels/_stats.json

Sources per page, best first:
  side data fetched next to the page: Shopify /products.json, WooCommerce Store API, RSS/Atom feed (meta "side": pid)
  embedded data in the page: JSON-LD ItemList / typed nodes, microdata, inline JSON (embedded.py)
Records are aligned to DOM cards (embedded.align), kept inside the dominant container, completed with unmatched cards of
the same signature there (ads, entries beyond the feed), and each card's field nodes are found by value
(title text, link URL, price number, image file). Pages that fail the quality bar get no label file.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import embedded as E  # noqa: E402
import norm  # noqa: E402
from dom import sig, children, img_src  # noqa: E402
import assemble  # noqa: E402
import lfields as F  # noqa: E402

LAB = os.path.join(C.OUT, "labels")


def side_records(body, kind, base):
    recs = []
    if kind == "shopify":
        try:
            data = json.loads(body)
        except Exception:
            return []
        for p in data.get("products", [])[:250]:
            v = (p.get("variants") or [{}])[0]
            imgs = p.get("images") or []
            recs.append({"title": p.get("title"), "url": None, "path_suffix": "/products/" + p.get("handle", "~"),
                         "price": v.get("price"), "currency": None, "image": imgs[0].get("src") if imgs else None,
                         "rating": None, "review_count": None, "id": str(p.get("id")), "sponsored": None})
    elif kind == "woo":
        try:
            data = json.loads(body)
        except Exception:
            return []
        for p in data if isinstance(data, list) else []:
            pr = p.get("prices") or {}
            try:
                price = int(pr.get("price")) / 10 ** int(pr.get("currency_minor_unit", 2))
            except Exception:
                price = None
            imgs = p.get("images") or []
            recs.append({"title": re.sub(r"<[^>]+>", "", p.get("name") or ""), "url": C.canon_url(p.get("permalink"), base),
                         "price": price, "currency": pr.get("currency_code"), "image": imgs[0].get("src") if imgs else None,
                         "rating": None, "review_count": None, "id": str(p.get("id")), "sponsored": None})
    elif kind == "feed":
        from lxml import etree
        try:
            root = etree.fromstring(body.encode("utf-8", "ignore"), etree.XMLParser(recover=True))
        except Exception:
            return []
        if root is None:
            return []
        for it in root.iter("{*}item", "{*}entry"):
            t = it.find("{*}title")
            l = it.find("{*}link")
            href = (l.get("href") or l.text) if l is not None else None
            recs.append({"title": C.ws(t.text if t is not None else ""), "url": C.canon_url(href, base), "price": None,
                         "currency": None, "image": None, "rating": None, "review_count": None, "id": None, "sponsored": None})
    return [r for r in recs if r.get("title") or r.get("url") or r.get("path_suffix")]


def suffix_align(doc, recs, url):
    """Shopify handles: anchors are links whose path ends with /products/<handle>."""
    idx = {}
    for a in doc.xpath("//body//a[@href]"):
        h = (a.get("href") or "").split("?")[0].split("#")[0].rstrip("/")
        m = re.search(r"/products/[^/]+$", h)
        if m:
            idx.setdefault(m.group(0), []).append(a)
    out = []
    for r in recs:
        an = idx.get(r["path_suffix"].rstrip("/"))
        if an:
            r = dict(r)
            r["url"] = C.canon_url(an[0].get("href"), url)
            out.append(r)
    return out


def dominant(al):
    """Keep the aligned cards inside the container that holds most of them."""
    if not al:
        return al, None
    for k in (1, 2, 3):
        anc = []
        for e, _ in al:
            a = e
            for _ in range(k):
                a = a.getparent() if a is not None and a.getparent() is not None else a
            anc.append(a)
        c = Counter(id(a) for a in anc)
        top, n = c.most_common(1)[0]
        if n >= 0.7 * len(al) or k == 3:
            cont = next(a for a in anc if id(a) == top)
            return [x for x, a in zip(al, anc) if id(a) == top], cont
    return al, None


def field_nodes(item, rec, url):
    """Element lids in the card that carry the record's values."""
    out = {}
    t = C.norm_text(rec.get("title") or "")
    if t:
        best = None
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in C.SKIP_TAGS:
                continue
            et = C.norm_text(C.text_of(e))
            if et and (et == t or (len(et) > 8 and (et in t or t in et) and min(len(et), len(t)) / max(len(et), len(t)) >= 0.8)):
                best = e  # deepest match wins (iteration goes down)
        if best is not None:
            out["title"] = C.lid(best)
    if rec.get("url"):
        for a in ([item] if item.tag == "a" else []) + item.xpath(".//a[@href]"):
            if C.canon_url(a.get("href"), url) == rec["url"]:
                out["url"] = C.lid(a)
                break
    pv = norm.normalize("price", rec.get("price"), url) if rec.get("price") not in (None, "") else None
    if pv is not None:
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in C.SKIP_TAGS or len(e) > 3:
                continue
            tx = C.text_of(e)
            if 0 < len(tx) <= 40 and norm.same("price", norm.normalize("price", tx, url), pv):
                out["price"] = C.lid(e)
                break
    if rec.get("image"):
        fn = re.sub(r"_(?:\d+x\d*|small|medium|large|grande|compact)(?=\.)", "", rec["image"].split("?")[0].rsplit("/", 1)[-1].lower())
        for i in item.iter("img"):
            src = (img_src(i, url) or "") + " " + " ".join(i.get(a) or "" for a in ("srcset", "data-srcset", "data-src"))
            if fn and len(fn) > 6 and fn.rsplit(".", 1)[0] in src.lower():
                out["image"] = C.lid(i)
                break
    return out


def label_page(pid, sub):
    raw, meta = C.load_page(pid, sub)
    url = meta["url"]
    doc = C.parse_doc(raw)
    cands = []
    if meta.get("side_pid") and os.path.exists(C.page_path(meta["side_pid"], sub)):
        body, smeta = C.load_page(meta["side_pid"], sub)
        recs = side_records(body, meta.get("side_kind"), url)
        if meta.get("side_kind") == "shopify":
            recs = suffix_align(doc, recs, url)
        if len(recs) >= 3:
            cands.append({"source": "side:" + meta.get("side_kind"), "records": recs, "side": True})
    for L in E.extract_lists(raw, url, doc):
        cands.append({**L, "side": False})
    best = None
    for L in cands:
        al, st = E.align(doc, L["records"], url)
        al, cont = dominant(al)
        if len(al) < 4 or cont is None:
            continue
        sigs = Counter(sig(e) for e, _ in al)
        share = sigs.most_common(1)[0][1] / len(al)
        cover = len(al) / max(1, len(L["records"]))
        if share < 0.75 or (not L["side"] and cover < 0.5):
            continue
        if any(a.tag in ("nav", "header", "footer") for a in cont.iterancestors()) or cont.tag in ("nav", "header", "footer"):
            continue
        key = (L["side"], len(al) * share)
        if best is None or key > best[0]:
            best = (key, L, al, cont, share, cover)
    if best is None:
        return None
    _, L, al, cont, share, cover = best
    rec_of = {id(e): r for e, r in al}
    dsig = Counter(sig(e) for e, _ in al).most_common(1)[0][0]
    items = [e for e, _ in al]
    ids = {id(e) for e in items}
    parents = {id(e.getparent()): e.getparent() for e in items if e.getparent() is not None}
    for p in parents.values():
        for k in children(p):
            if id(k) not in ids and sig(k) == dsig and len(C.text_of(k, 200)) >= 10:
                items.append(k)
                ids.add(id(k))
    items.sort(key=C.lid)
    # completion cards get their field nodes from the template slots of the matched cards
    out_items = []
    for it in items:
        r = rec_of.get(id(it))
        typ = "sponsored" if (r and r.get("sponsored") is True) else assemble.item_type(it, url)[0]
        fn = field_nodes(it, r, url) if r else {}
        out_items.append({"lid": C.lid(it), "type": typ, "matched": r is not None, "fields": fn,
                          "values": {k: r.get(k) for k in ("title", "url", "price", "image")} if r else {}})
    paths = {}
    lm = C.by_lid(doc)
    for oi, it in zip(out_items, items):
        for f, l in oi["fields"].items():
            e = lm.get(l)
            if e is not None:
                paths.setdefault(f, Counter())[F.rel_path(e, it)] += 1
    for oi, it in zip(out_items, items):
        if oi["matched"]:
            continue
        for f, c in paths.items():
            rp, n = c.most_common(1)[0]
            if n >= 3:
                e = F._by_path(it, rp)
                if e is not None:
                    oi["fields"][f] = C.lid(e)
    return {"pid": pid, "url": url, "entity": meta.get("entity", "product"), "source": L["source"], "container": C.lid(cont),
            "share": round(share, 3), "cover": round(cover, 3), "n_matched": len(al), "items": out_items}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub", default="train_pages")
    a = ap.parse_args()
    os.makedirs(LAB, exist_ok=True)
    d = os.path.join(C.OUT, a.sub)
    stats = Counter()
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        pid = f[:-5]
        meta = C.jload(os.path.join(d, f))
        if meta.get("raw"):
            continue
        try:
            lab = label_page(pid, a.sub)
        except Exception as e:  # noqa
            stats["error"] += 1
            print("error", pid, type(e).__name__, str(e)[:100])
            continue
        stats["pages"] += 1
        if lab:
            stats["labelled"] += 1
            stats["src:" + lab["source"].split(":")[0] + ":" + lab["source"].split(":")[1][:20]] += 1
            C.jdump(lab, os.path.join(LAB, pid + ".json"))
    C.jdump(dict(stats), os.path.join(LAB, "_stats.json"))
    print(dict(stats))


if __name__ == "__main__":
    main()
