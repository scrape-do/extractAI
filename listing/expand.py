"""Second-pass seeds from fetched training pages (no labels involved):

  python listing/expand.py feeds  --sub train2_pages  ->  OUT/seeds/train2_feeds.jsonl (RSS/Atom feeds of news home pages,
                                                           raw fetch; the home page's meta gets side_pid/side_kind)
  python listing/expand.py pages  --sub train2_pages  ->  OUT/seeds/train2_more.jsonl (pages 2-6 of job, real-estate,
                                                           classifieds and marketplace lists, from the page's own next link)
"""
import argparse
import json
import os
import re
import sys
from urllib.parse import urljoin

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

NEXT_TXT = re.compile(r"^(next|next page|›|»|>|weiter|nächste|suivant|siguiente|sonraki|następna|successivo|volgende|nästa|"
                      r"próxima|seguinte|další|tovább|επόμενη|следующая|下一页|次へ|다음)$", re.I)
PAGE_PARAM = re.compile(r"([?&/](?:page|p|pg|pag|pageno|pagina|seite|sayfa|strona|_pgn|cp|currentpage|pn)[=/-]?)(\d{1,3})(?=$|[&/#.])", re.I)


def pages_dir(sub):
    for root in (C.RUN, C.OUT):
        d = os.path.join(root, sub)
        if os.path.isdir(d):
            yield root, d


def feeds(a):
    out = []
    for root, d in pages_dir(a.sub):
        for f in os.listdir(d):
            if not f.endswith(".json") or f.startswith("_"):
                continue
            m = C.jload(os.path.join(d, f))
            if not m.get("discover_feed") or m.get("side_pid"):
                continue
            raw, _ = C.load_page(f[:-5], a.sub)
            doc = C.parse_doc(raw)
            hrefs = doc.xpath("//link[@rel='alternate'][contains(@type,'rss') or contains(@type,'atom')]/@href")
            if not hrefs:
                continue
            feed = urljoin(m["url"], hrefs[0])
            spid = C.page_id(feed)
            m["side_pid"], m["side_kind"] = spid, "feed"
            C.jdump(m, os.path.join(d, f))
            out.append({"url": feed, "raw": True, "side_kind": "feed", "set": "train2", "max_level": "plain", "entity": "article",
                        "page_id": spid})
    with open(os.path.join(C.OUT, "seeds", "train2_feeds.jsonl"), "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")
    print(len(out), "feeds")


def more_pages(a):
    out = []
    for root, d in pages_dir(a.sub):
        for f in os.listdir(d):
            if not f.endswith(".json") or f.startswith("_"):
                continue
            m = C.jload(os.path.join(d, f))
            if m.get("raw") or m.get("vertical") not in ("jobs", "real_estate", "classifieds", "marketplace") or m.get("page_no"):
                continue
            raw, _ = C.load_page(f[:-5], a.sub)
            doc = C.parse_doc(raw)
            nxt = doc.xpath("//a[@rel='next']/@href | //link[@rel='next']/@href")
            if not nxt:
                for el in doc.xpath("//a[@href]"):
                    t = C.ws(el.text_content() or el.get("aria-label") or "")
                    if NEXT_TXT.match(t) or re.search(r"next|weiter|suivant|siguiente|sonraki", el.get("aria-label") or "", re.I):
                        nxt = [el.get("href")]
                        break
            if not nxt:
                continue
            u2 = urljoin(m["url"], nxt[0])
            mm = PAGE_PARAM.search(u2)
            urls = [u2]
            if mm and mm.group(2) == "2":
                urls = [u2[:mm.start(2)] + str(n) + u2[mm.end(2):] for n in range(2, int(os.environ.get("MAXPAGE", "6")) + 1)]
            for n, u in enumerate(urls, 2):
                out.append({**{k: m[k] for k in ("vertical", "entity", "lang") if k in m}, "url": u, "set": "train2",
                            "max_level": m.get("level") or "render", "page_no": n})
    with open(os.path.join(C.OUT, "seeds", "train2_more.jsonl"), "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    from collections import Counter
    print(len(out), "more pages", Counter(r["vertical"] for r in out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--sub", default="train2_pages")
    a = ap.parse_args()
    feeds(a) if a.cmd == "feeds" else more_pages(a)
