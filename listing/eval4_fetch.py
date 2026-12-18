"""eval4 fetch helper (test-set side, 11-12 Nov 2026): one URL through Scrape.do into a page folder, with a country and
render waits. Wraps fetch.fetch_one (ledger, escalation, content check). Nothing here prints a secret.

  python listing/eval4_fetch.py --url URL --vertical shop --lang de [--geo de] [--level render] [--wait 3000] [--full]
                                [--sub eval4_cand] [--set eval4] [--refetch]
  python listing/eval4_fetch.py --batch FILE [--workers 6] [--sub eval4_cand]
      FILE lines: vertical url lang [geo|-] [level|-] [wait_ms|-] [eval_pid|-]   (one page per line, in parallel)
      eval_pid (reference learning pages only): the eval page this page belongs to, kept in the page meta

Pages for eval4_cand are refused unless brand_split.eval4_allowed(url) is True (the test-brand rule).

--level     force one level (plain | render | super | super+render); without it: plain, then escalation as fetch.py
--wait MS   extra wait after load on render levels (ads that load late); --full also loads CSS/images in the render
--refetch   drop the stored copy first (to try another level / country)
Pages go to <run folder>/listing/<sub>/ (LISTING_SAVE_ROOT), gzipped, with a .json meta.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _s in (sys.stdout, sys.stderr):      # python -I ignores PYTHONIOENCODING: force UTF-8 output here
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
sys.path.insert(0, HERE)
os.environ.setdefault("LISTING_SAVE_ROOT", os.environ.get("LISTING_RUN", os.path.join(
    os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run"), "listing")))
import common as C  # noqa: E402
import fetch as F  # noqa: E402


def _tolerant_totals():
    """The ledger is appended by several teams at once and a line can be torn: skip lines that do not parse."""
    import json
    credits, usd, n = 0, 0.0, 0
    if os.path.exists(C.LEDGER):
        for line in open(C.LEDGER, encoding="utf-8", errors="replace"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            n += 1
            if r.get("kind") == "scrapedo":
                credits += int(r.get("cost") or 0)
            else:
                usd += float(r.get("cost") or 0)
    return {"credits": credits, "usd": round(usd, 4), "calls": n}


C.ledger_totals = _tolerant_totals


def facts(pid, sub):
    raw, meta = C.load_page(pid, sub)
    doc = C.parse_doc(raw)
    t = doc.xpath("//title")
    body = doc.xpath("//body")
    text = C.text_of(body[0]) if body else ""
    return (f"title {C.ws(t[0].text_content())[:100]!r} | html {len(raw) // 1024} KB | text {len(text)} chars | "
            f"links {len(doc.xpath('//body//a[@href]'))} | imgs {len(doc.xpath('//body//img'))} | level {meta.get('level')}")


def fetch(url, vertical=None, lang=None, geo=None, level=None, wait=None, full=False, sub="eval4_cand", set_name="eval4",
          refetch=False, max_level="super+render", extra_meta=None):
    pid = C.page_id(url)
    if sub == "eval4_cand":
        import brand_split
        if not brand_split.eval4_allowed(url):
            return pid, "refused: brand not eval4_allowed (brand %s, bucket %d)" % (C.brand_of(url), brand_split.bucket(url)), 0
    if refetch:
        for root in (C.OUT, C.RUN, C.SAVE_ROOT):
            for ext in (".html.gz", ".json"):
                p = os.path.join(root, sub, pid + ext)
                if os.path.exists(p):
                    os.remove(p)
    extra = {}
    if wait:
        extra["customWait"] = str(int(wait))
    if full:
        extra["blockResources"] = "false"
    base = [("plain", {}), ("render", {"render": "true"}), ("super", {"super": "true"}),
            ("super+render", {"super": "true", "render": "true"})]
    F.LEVELS = [(n, {**p, **(extra if "render" in p else {})}) for n, p in base]
    rec = {"url": url, "vertical": vertical, "lang": lang, "set": set_name}
    if geo:
        rec["geo"] = geo.lower()
    if wait:
        rec["wait"] = int(wait)
    if full:
        rec["full"] = True
    rec.update(extra_meta or {})
    return F.fetch_one(rec, sub, max_level, level)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--batch")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--vertical")
    ap.add_argument("--lang")
    ap.add_argument("--geo")
    ap.add_argument("--level", choices=["plain", "render", "super", "super+render"])
    ap.add_argument("--max-level", default="super+render")
    ap.add_argument("--wait", type=int)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--sub", default="eval4_cand")
    ap.add_argument("--set", default="eval4")
    ap.add_argument("--refetch", action="store_true")
    a = ap.parse_args()
    if a.batch:
        import concurrent.futures as cf
        jobs = []
        for line in open(a.batch, encoding="utf-8"):
            w = line.split()
            if len(w) < 3 or line.lstrip().startswith("#"):
                continue
            w += ["-"] * (7 - len(w))
            v, u, lang, geo, level, wait, epid = w[:7]
            jobs.append(dict(url=u, vertical=v, lang=lang, geo=None if geo == "-" else geo, level=None if level == "-" else level,
                             wait=None if wait == "-" else int(wait), full=a.full, sub=a.sub, set_name=a.set, refetch=a.refetch,
                             max_level=a.max_level, extra_meta=None if epid == "-" else {"eval_pid": epid}))

        def one(j):
            try:
                pid, status, cost = fetch(**j)
                f = facts(pid, a.sub) if status.startswith("ok") or status == "cached" else ""
            except Exception as e:  # noqa
                pid, status, cost, f = C.page_id(j["url"]), "error " + type(e).__name__, 0, ""
            return "\n    ".join([f"{pid}  credits {cost}  {status}", j["url"], f])
        with cf.ThreadPoolExecutor(a.workers) as ex:
            for r in ex.map(one, jobs):
                print(r, flush=True)
        return
    if not a.url:
        raise SystemExit("--url or --batch")
    pid, status, cost = fetch(a.url, a.vertical, a.lang, a.geo, a.level, a.wait, a.full, a.sub, a.set, a.refetch, a.max_level)
    print(f"{pid}  credits {cost}  {status}")
    if status.startswith("ok") or status == "cached":
        print(facts(pid, a.sub))


if __name__ == "__main__":
    main()
