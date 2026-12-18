"""eval4 / per-site-reference writer tool (test-set side, 11-12 Nov 2026): raw-DOM inspection, plain and outlined
screenshot tiles, spec -> materialised output. It has no candidate-group proposals on purpose: gold is written from
the raw DOM and the tiles only.

  python listing/eval4_tool.py <set> tiles <pid> [--tiles 8]         plain screenshot tiles of the stored page
  python listing/eval4_tool.py <set> body <pid> [--depth 4] [--kids 12]
  python listing/eval4_tool.py <set> outline <pid> <lid> [--depth 5] [--kids 8]
  python listing/eval4_tool.py <set> find <pid> "<text>"             elements whose own text / alt / aria-label / title has it
  python listing/eval4_tool.py <set> xpath <pid> "<xpath>" [--n 12]  count and the first matches (lid, text)
  python listing/eval4_tool.py <set> html <pid> <lid> [--max 2500]   raw HTML of one element
  python listing/eval4_tool.py <set> links <pid> ["<substring>"]     distinct link URLs of the page (for finding list URLs)
  python listing/eval4_tool.py <set> apply <pid> [--no-shot] [--tiles 8]   spec -> materialised file + outlined tiles
  python listing/eval4_tool.py <set> status
  python listing/eval4_tool.py cand accept <pid> --k N --ads none|inflow|block|both|unsure [--label "..."] [--hard a,b]
                               [--cms custom|shopify|woocommerce|wordpress|other|unknown] [--entries N] [--note "..."]
                               sourcing: record an accepted candidate page in OUT/seeds/eval4_src_<N>.jsonl

Sets:  cand   sourcing: pages RUN/eval4_cand (no specs)
       eval4  gold writing: pages RUN/eval4_cand, specs OUT/gold4/specs, output OUT/gold4/materialised
       eref3 / eref4  per-site parser writers: pages RUN/e_ref_pages/<eval3|eval4> (learning pages only),
                      specs OUT/e_ref/<eval3|eval4>/specs, output next to them in materialised
Screenshots: RUN/shots4/<set>/ (D:). A browser starts only when guard allows it and free commit is 6 GB or more;
at most 4 browsers on the PC (render.browser_slot, shared with the other teams).
"""
import argparse
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for _s in (sys.stdout, sys.stderr):      # python -I ignores PYTHONIOENCODING: force UTF-8 output here
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
sys.path.insert(0, HERE)
os.environ["LISTING_BROWSER_SLOTS"] = "4"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

RUN = os.environ.get("LISTING_RUN", os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run"),
                                                 "listing"))
OUT = os.environ.get("LISTING_OUT", os.path.join(tempfile.gettempdir(), "scrape-ai-listing"))
SETS = {
    "cand": ("eval4_cand", None),
    "eval4": ("eval4_cand", os.path.join(OUT, "gold4", "specs")),
    "eval3": ("eval3_pages", None),            # link discovery for the reference's learning pages only
    "eref3": (os.path.join("e_ref_pages", "eval3"), os.path.join(OUT, "e_ref", "eval3", "specs")),
    "eref4": (os.path.join("e_ref_pages", "eval4"), os.path.join(OUT, "e_ref", "eval4", "specs")),
}
MIN_COMMIT_BROWSER = 6_000_000 * 1024      # wmic OS get FreeVirtualMemory >= 6,000,000 KB
MIN_C, MIN_D = 2.5 * 1024 ** 3, 3.0 * 1024 ** 3


def wait_browser_ok(label=""):
    """guard.wait_ok() + the overnight limits: 6 GB free commit before a browser, C: >= 2.5 GB, D: >= 3 GB."""
    import shutil
    import guard
    t0 = time.time()
    while True:
        why, c, d = guard.status()
        # the 10 Nov "output folder over 1 GB" line is replaced tonight by the explicit C:/D: floors below
        why = [w for w in why if "over 1 GB" not in w]
        if c < MIN_COMMIT_BROWSER:
            why.append(f"commit free {c / 1e9:.1f} GB < 6.1")
        if os.environ.get("LISTING_FLOOR_SYSTEM") and shutil.disk_usage(os.environ["LISTING_FLOOR_SYSTEM"]).free < MIN_C:
            why.append("C: under 2.5 GB free")
        if os.environ.get("LISTING_FLOOR_DATA") and shutil.disk_usage(os.environ["LISTING_FLOOR_DATA"]).free < MIN_D:
            why.append("D: under 3 GB free")
        if not why:
            return True
        print(f"[guard] {label} waiting: {'; '.join(why)}", flush=True)
        if time.time() - t0 > 900:
            raise SystemExit("guard: still blocked after 15 min: " + "; ".join(why))
        time.sleep(20)


def shots(pid, sub, out, name, tiles):
    wait_browser_ok("render " + pid)
    import render
    return render.render(pid, out, name, tiles, sub=sub)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("set", choices=list(SETS))
    ap.add_argument("cmd")
    ap.add_argument("pid", nargs="?")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--depth", type=int, default=5)
    ap.add_argument("--kids", type=int, default=8)
    ap.add_argument("--tiles", type=int, default=8)
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--max", type=int, default=2500)
    ap.add_argument("--no-shot", action="store_true")
    ap.add_argument("--spec", help="apply: spec file name (without .json) when it differs from the page id")
    ap.add_argument("--k")
    ap.add_argument("--ads")
    ap.add_argument("--label")
    ap.add_argument("--hard")
    ap.add_argument("--cms")
    ap.add_argument("--entries")
    ap.add_argument("--note")
    a = ap.parse_args()
    sub, specs = SETS[a.set]
    os.environ["LISTING_SHOTS"] = os.path.join(RUN, "shots4", a.set)
    import common as C
    import gold_tool as G
    from dom import outline, xpath_of
    G.SUB = sub
    if specs:
        G.SPECS = specs
        G.OUTDIR = os.path.join(os.path.dirname(specs), "materialised")
        os.makedirs(specs, exist_ok=True)
        os.makedirs(G.OUTDIR, exist_ok=True)
    if a.cmd == "propose":
        raise SystemExit("not available: gold and parser specs are written from the raw DOM and the tiles only")
    if a.cmd == "tiles":
        for p in shots(a.pid, sub, None, "page", a.tiles):
            print("shot", p)
    elif a.cmd == "body":
        raw, meta, doc = G.load(a.pid)
        t = doc.xpath("//title")
        print(f"page {a.pid}\nurl {meta.get('url')}\nvertical {meta.get('vertical')} lang {meta.get('lang')} level {meta.get('level')}"
              f" geo {meta.get('geo')}\ntitle {C.ws(t[0].text_content())[:120] if t else ''}")
        b = doc.xpath("//body")
        if b:
            print("\n".join(outline(b[0], a.depth if a.depth != 5 else 4, a.kids if a.kids != 8 else 12, 60)))
    elif a.cmd == "outline":
        G.cmd_outline(a.pid, a.arg, a.depth, a.kids)
    elif a.cmd == "find":
        G.cmd_find(a.pid, a.arg)
    elif a.cmd == "xpath":
        raw, meta, doc = G.load(a.pid)
        res = doc.xpath(a.arg)
        if not isinstance(res, list):
            print(res)
        else:
            print(len(res), "matches")
            show = res[:a.n] + (res[-2:] if len(res) > a.n + 2 else [])
            for i, r in enumerate(show):
                if i == a.n and len(res) > a.n + 2:
                    print("   ... last two:")
                if hasattr(r, "tag"):
                    print(f"[{C.lid(r)}] {r.tag}.{(r.get('class') or '')[:50]}  {C.text_of(r, 140)[:120]!r}")
                else:
                    print(repr(str(r))[:140])
    elif a.cmd == "html":
        from lxml import html as lhtml
        raw, meta, doc = G.load(a.pid)
        el = C.by_lid(doc).get(int(a.arg))
        if el is None:
            print("no such lid")
        else:
            print(xpath_of(el))
            print(lhtml.tostring(el, encoding="unicode")[:a.max])
    elif a.cmd == "links":
        raw, meta, doc = G.load(a.pid)
        seen, n = set(), 0
        for el in doc.xpath("//body//a[@href]"):
            u = C.canon_url(el.get("href"), meta.get("url"))
            if not u or u in seen or (a.arg and a.arg.lower() not in u.lower()):
                continue
            seen.add(u)
            n += 1
            if n <= 150:
                print(u, "|", C.text_of(el, 50))
        print(n, "distinct links")
    elif a.cmd == "apply":
        if not specs:
            raise SystemExit("this set has no specs")
        spec = C.jload(os.path.join(specs, (a.spec or a.pid) + ".json"))
        if spec is None:
            raise SystemExit("no spec file " + os.path.join(specs, (a.spec or a.pid) + ".json"))
        gold = G.materialise(a.pid, spec)
        C.jdump(gold, os.path.join(G.OUTDIR, a.pid + ".json"))
        for L in gold["lists"]:
            its = L["items"]
            types, cov = {}, {}
            for it in its:
                types[it["type"]] = types.get(it["type"], 0) + 1
                for k, v in it["fields_norm"].items():
                    if v is not None:
                        cov[k] = cov.get(k, 0) + 1
            print(f"== list role={L['role']} items={len(its)} types={types} container={L['container']}")
            print("   field coverage:", {k: f"{v}/{len(its)}" for k, v in cov.items()})
            for it in its[:3] + (its[-2:] if len(its) > 4 else []):
                print(f"   #{it['position']} [{it['lid']}] {it['type']}: " +
                      "; ".join(f"{k}={str(v)[:50]!r}" for k, v in it["fields_norm"].items()))
            sp = [it for it in its if it["type"] != "organic"]
            if sp and L["role"] == "main":
                print("   non-organic positions:", [(it["position"], it["type"]) for it in sp][:40])
        if not gold["lists"]:
            print("no lists (unusable)" if gold.get("unusable") else "no lists: the spec selected nothing")
        if not a.no_shot and not gold.get("unusable"):
            for p in shots(a.pid, sub, gold, "gold" if a.set == "eval4" else "spec", a.tiles):
                print("shot", p)
    elif a.cmd == "accept":
        import json
        raw, meta, doc = G.load(a.pid)
        rec = {"page_id": a.pid, "url": meta.get("url"), "vertical": meta.get("vertical"), "lang": meta.get("lang"),
               "geo": meta.get("geo"), "level": meta.get("level"), "wait": meta.get("wait"), "ads": a.ads, "ad_label": a.label,
               "hard": [h for h in (a.hard or "").split(",") if h], "cms": a.cms, "entries": a.entries, "note": a.note,
               "src": a.k, "ts": time.strftime("%H:%M")}
        fp = os.path.join(OUT, "seeds", f"eval4_src_{a.k}.jsonl")
        with open(fp, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + chr(10))
        n = sum(1 for _ in open(fp, encoding="utf-8"))
        print(f"accepted {a.pid} ({meta.get('vertical')}, {meta.get('lang')}, ads={a.ads}); {n} records in {fp}")
    elif a.cmd == "status":
        d = None
        for root in (C.OUT, C.RUN):
            if os.path.isdir(os.path.join(root, sub)):
                d = os.path.join(root, sub)
        pages = sorted(f[:-8] for f in os.listdir(d) if f.endswith(".html.gz")) if d else []
        sp = {f[:-5] for f in os.listdir(specs)} if specs and os.path.isdir(specs) else set()
        print(len(pages), "pages,", len(sp), "specs")
    else:
        raise SystemExit("unknown command " + a.cmd)


if __name__ == "__main__":
    main()
