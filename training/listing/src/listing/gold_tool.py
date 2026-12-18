"""Eval gold tool: helps write a list spec for one page, materialises it, renders it outlined for the check.

  python listing/gold_tool.py propose <pid>            page facts, top candidate groups, embedded lists, screenshot tiles
  python listing/gold_tool.py outline <pid> <lid> [--depth 5] [--kids 8]
  python listing/gold_tool.py find <pid> "<text>"      elements whose own text / alt / aria-label contains the text
  python listing/gold_tool.py xpath <pid> "<xpath>"    count and the first matches (lid, text)
  python listing/gold_tool.py apply <pid> [--no-shot]  RUN/gold/specs/<pid>.json -> RUN/gold/<pid>.json + outlined tiles
  python listing/gold_tool.py status                   which pages have a spec / a gold file

Gold = contract output of the spec (lists with role, items in page order with lid, type, fields), plus page meta.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
from dom import outline, xpath_of, ad_evidence  # noqa: E402
import norm  # noqa: E402

SPECS = os.path.join(C.GOLD, "specs")
SUB = "pages"          # --sub learn_pages: approach E's parser writers work on learning pages only
OUTDIR = C.GOLD        # where apply writes the materialised file


def load(pid):
    raw, meta = C.load_page(pid, SUB)
    return raw, meta, C.parse_doc(raw)


def cmd_propose(pid, shots=True):
    import groups as G
    import embedded as E
    raw, meta, doc = load(pid)
    title = doc.xpath("//title")
    print(f"page {pid}\nurl {meta.get('url')}\nvertical {meta.get('vertical')} lang {meta.get('lang')} entity {meta.get('entity')}"
          f" level {meta.get('level')}\ntitle {C.ws(title[0].text_content())[:120] if title else ''}")
    gs = G.candidate_groups(doc, meta["url"])
    print("\n== candidate groups (heuristic order)")
    for g in gs[:14]:
        s = g.summary()
        ev = sum(1 for i in g.items if (lambda e: e["label"] or e["ad_url"])(ad_evidence(i)))
        print(f"- items {s['n']:3d} container [{s['container']}] {xpath_of(g.container)[:90]}\n    item sig {s['sig'][:70]}  "
              f"kind {s['kind']} ads {ev} score {s['score']}\n    first: {s['first'][0][:80]!r}\n    last:  {s['last'][:80]!r}\n"
              f"    item lids: {g.lids()[:6]}{' ...' if len(g.items) > 6 else ''}")
    print("\n== embedded lists")
    for L in E.extract_lists(raw, meta["url"], doc)[:8]:
        al, st = E.align(doc, L["records"], meta["url"])
        print(f"- {L['source'][:90]}: {len(L['records'])} records, aligned {st['matched']}"
              f"  e.g. {[r['title'][:40] for r in L['records'][:2] if r['title']]}")
    if shots:
        import render
        for p in render.render(pid, None, "page", 4, sub=SUB):
            print("shot", p)


def cmd_outline(pid, l, depth, kids):
    raw, meta, doc = load(pid)
    el = C.by_lid(doc).get(int(l))
    if el is None:
        print("no such lid")
        return
    print(xpath_of(el))
    print("\n".join(outline(el, depth, kids, 70)))


def cmd_find(pid, text):
    raw, meta, doc = load(pid)
    t = text.casefold()
    n = 0
    for el in doc.xpath("//body//*"):
        if not isinstance(el.tag, str) or el.tag in C.SKIP_TAGS:
            continue
        hit = [v for v in (el.text, el.get("alt"), el.get("aria-label"), el.get("title")) if v and t in v.casefold()]
        if hit:
            print(f"[{C.lid(el)}] {el.tag}.{(el.get('class') or '')[:60]}  {xpath_of(el)[:110]}  {C.ws(hit[0])[:80]!r}")
            n += 1
            if n >= 25:
                break


def cmd_xpath(pid, xp):
    raw, meta, doc = load(pid)
    res = doc.xpath(xp)
    if not isinstance(res, list):
        print(res)
        return
    print(len(res), "matches")
    for r in res[:12]:
        if hasattr(r, "tag"):
            print(f"[{C.lid(r)}] {r.tag}.{(r.get('class') or '')[:50]}  {C.text_of(r, 120)[:100]!r}")
        else:
            print(repr(str(r))[:120])


def materialise(pid, spec=None):
    from spec import run_spec
    raw, meta, doc = load(pid)
    spec = spec or C.jload(os.path.join(SPECS, pid + ".json"))
    out = run_spec(doc, spec, meta["url"])
    for L in out["lists"]:
        for it in L["items"]:
            it["fields_norm"] = {k: norm.normalize(k, v, meta["url"]) for k, v in it["fields"].items()}
            # currency comes with the price text when no own source
            if "currency" not in it["fields"] and it["fields"].get("price"):
                cur = norm.normalize("currency", it["fields"]["price"])
                if cur and len(cur) == 3 and cur.isalpha() and cur.isupper():
                    it["fields_norm"]["currency"] = cur
    gold = {"page_id": pid, "url": meta["url"], "vertical": meta.get("vertical"), "lang": meta.get("lang"),
            "entity": spec.get("entity", meta.get("entity")), **out, "notes": spec.get("notes", ""),
            "checked": spec.get("checked", {}), "unusable": bool(spec.get("unusable"))}
    return gold


def cmd_apply(pid, shot=True):
    gold = materialise(pid)
    C.jdump(gold, os.path.join(OUTDIR, pid + ".json"))
    for L in gold["lists"]:
        its = L["items"]
        types = {}
        for it in its:
            types[it["type"]] = types.get(it["type"], 0) + 1
        cov = {}
        for it in its:
            for k, v in it["fields_norm"].items():
                if v is not None:
                    cov[k] = cov.get(k, 0) + 1
        print(f"== list role={L['role']} items={len(its)} types={types} container={L['container']}")
        print("   field coverage:", {k: f"{v}/{len(its)}" for k, v in cov.items()})
        for it in its[:3] + (its[-1:] if len(its) > 3 else []):
            print(f"   #{it['position']} [{it['lid']}] {it['type']}: " +
                  "; ".join(f"{k}={str(v)[:50]!r}" for k, v in it["fields_norm"].items()))
    if shot:
        import render
        for p in render.render(pid, gold, "gold" if SUB == "pages" else "spec", 4, sub=SUB):
            print("shot", p)


def cmd_status():
    pages = sorted(f[:-8] for f in os.listdir(C.PAGES) if f.endswith(".html.gz"))
    specs = {f[:-5] for f in os.listdir(SPECS)} if os.path.isdir(SPECS) else set()
    golds = {f[:-5] for f in os.listdir(C.GOLD) if f.endswith(".json")}
    for p in pages:
        print(f"{p:50s} spec={'y' if p in specs else '-'} gold={'y' if p in golds else '-'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("pid", nargs="?")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--depth", type=int, default=5)
    ap.add_argument("--kids", type=int, default=8)
    ap.add_argument("--no-shot", action="store_true")
    ap.add_argument("--sub", default="pages")
    ap.add_argument("--specs", help="spec folder (default: the eval gold specs)")
    a = ap.parse_args()
    global SPECS, SUB, OUTDIR
    SUB = a.sub
    if a.specs:
        SPECS = a.specs
        OUTDIR = os.path.join(os.path.dirname(a.specs.rstrip("/\\")), "materialised")
        os.makedirs(OUTDIR, exist_ok=True)
    if a.cmd == "propose":
        cmd_propose(a.pid, not a.no_shot)
    elif a.cmd == "outline":
        cmd_outline(a.pid, a.arg, a.depth, a.kids)
    elif a.cmd == "find":
        cmd_find(a.pid, a.arg)
    elif a.cmd == "xpath":
        cmd_xpath(a.pid, a.arg)
    elif a.cmd == "apply":
        cmd_apply(a.pid, not a.no_shot)
    elif a.cmd == "status":
        cmd_status()


if __name__ == "__main__":
    main()
