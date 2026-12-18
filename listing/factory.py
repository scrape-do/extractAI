"""Label factory (overnight 11-12 Nov 2026): AI-written list specs per site -> checked labels for training.

Process, state and file map: listing/FACTORY.md. Role briefs: listing/factory_briefs/*.md.
Root: FACTORY_ROOT (default OUT/factory); calibration runs use OUT/factory_calib/<name>.

  seeds     ingest <file.jsonl>            scout seed lines -> sites/<brand>.json (state seeded)
            probe <file.jsonl|url> [...]   fetch (brand gate first) and print list / ad facts per URL
            links <pid> [pattern]          links of a stored page (to find search / category / page-2 URLs)
  fetch     fetchd [--workers 8] [--once]  fetch seeded sites, pre-screen, run the pipeline -> state ready
  writer    next --role writer --worker W  claim a site
            propose|outline|find|xpath     gold_tool helpers on factory pages
            apply <brand> [--shots pid,..] run the wip spec on every page, code checks, outlined tiles
            unusable <brand> <pid> "why"   rule 1
            submit <brand> --tiles pid,pid --model M   checks, pipeline comparison -> done | adjudicate
            giveup <brand> "why"
  judge     next --role judge --worker W   claim a site with disputed pages (blind A/B pack)
            verdict <brand> <file.json>    record the blind verdict -> done | fix (same agent fixes, then submit --fix)
            unresolved <brand> <pid> "why"
  lead      status | reclaim [--minutes 45] | stats
"""
import os
import sys
import tempfile

os.environ.setdefault("LISTING_BROWSER_SLOTS", "4")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_OUT = os.environ.get("LISTING_OUT", os.path.join(tempfile.gettempdir(), "scrape-ai-listing"))
FACT = os.environ.get("FACTORY_ROOT", os.path.join(_OUT, "factory"))
os.environ["LISTING_SHOTS"] = os.path.join(FACT, "shots")

import argparse  # noqa: E402
import hashlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import statistics  # noqa: E402
import time  # noqa: E402
from collections import Counter  # noqa: E402

import common as C  # noqa: E402
import brand_split as BS  # noqa: E402
import norm  # noqa: E402

SUB = os.path.relpath(os.path.join(FACT, "pages"), C.OUT)
D_SITES, D_WIP, D_SPECS, D_LABELS = (os.path.join(FACT, x) for x in ("sites", "wip", "specs", "labels"))
D_PIPE, D_ADJ, D_KEYS, D_CLAIMS, D_SHOTS = (os.path.join(FACT, x) for x in ("pipe", "adj", "_keys", "claims", "shots"))
MANIFEST, STATS = os.path.join(FACT, "manifest.jsonl"), os.path.join(FACT, "stats.json")
GROUPS = {"shop_search": "shops", "shop_category": "shops", "shop": "shops", "marketplace": "marketplaces",
          "classifieds": "classifieds", "real_estate": "real_estate", "vehicles": "vehicles", "jobs": "jobs",
          "news_index": "news", "directory": "directories", "travel": "travel", "serp": "search",
          "site_search": "search", "other": "other"}
ENTITIES = ("product", "listing", "job", "article", "serp", "generic")
FIELDS_OK = set(norm.KIND)
# 12 Nov 2026 (coordinator): OUT is a junction to D: now, so every factory write lands on D:; C: keeps a 1.5 GB floor
MIN_C, MIN_D, MIN_COMMIT, MIN_BROWSER = 1.5e9, 3.0e9, 4 * 1024 ** 3, 6_000_000 * 1024


# ---------------------------------------------------------------- small helpers

def jwrite(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def wait_resources(browser=False, label=""):
    """Memory through guard (commit headroom), disk floors (C: 1.5 GB, D: 3 GB free)."""
    import guard
    while True:
        why = []
        c = guard.free_commit()
        if c < (MIN_BROWSER if browser else MIN_COMMIT):
            why.append(f"commit free {c / 1e9:.1f} GB")
        if os.environ.get("LISTING_FLOOR_SYSTEM") and shutil.disk_usage(os.environ["LISTING_FLOOR_SYSTEM"]).free < MIN_C:
            why.append("C: under 1.5 GB free")
        if os.environ.get("LISTING_FLOOR_DATA") and shutil.disk_usage(os.environ["LISTING_FLOOR_DATA"]).free < MIN_D:
            why.append("D: under 3 GB free")
        if not why:
            return
        print(f"[factory guard] {label} waiting: {'; '.join(why)}", flush=True)
        time.sleep(30)


class flock:
    """Cross-process lock: a file created with O_EXCL (stale after `stale` seconds)."""
    def __init__(self, name, stale=120):
        self.p, self.stale = os.path.join(FACT, name + ".lock"), stale

    def __enter__(self):
        os.makedirs(FACT, exist_ok=True)
        while True:
            try:
                if os.path.exists(self.p) and time.time() - os.path.getmtime(self.p) > self.stale:
                    os.remove(self.p)
                fd = os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except OSError:
                time.sleep(0.2)

    def __exit__(self, *exc):
        try:
            os.remove(self.p)
        except OSError:
            pass
        return False


def site_path(brand):
    return os.path.join(D_SITES, brand + ".json")


def load_site(brand):
    s = C.jload(site_path(brand))
    if s is None:
        sys.exit(f"no such site: {brand}")
    return s


def save_site(s, event=None):
    if event:
        s.setdefault("history", []).append(f"{now()} {event}")
    jwrite(s, site_path(s["brand"]))


def all_sites():
    if not os.path.isdir(D_SITES):
        return []
    return [C.jload(os.path.join(D_SITES, f)) for f in sorted(os.listdir(D_SITES)) if f.endswith(".json")]


def usable_pages(s):
    return [p for p in s.get("pages", []) if p.get("ok") and p.get("usable", True)]


def page_vertical(s, url):
    v = s["vertical"]
    if v == "shop":
        return "shop_search" if re.search(r"[?&/](q|query|search|s|k|keyword|text|searchTerm|suche|recherche|buscar)[=/]", url, re.I) \
            else "shop_category"
    return v


# ---------------------------------------------------------------- seeds and fetching

def gate(url):
    """The only door to the network: a brand the split refuses is never fetched."""
    if not BS.training_allowed(url):
        raise PermissionError(f"refused by brand_split.training_allowed: {C.brand_of(url)}")


RENDER_X = {"blockResources": "false", "customWait": "2500"}


def _fetch_mod():
    import fetch as F
    F.LEVELS[:] = [("plain", {}), ("render", {"render": "true", **RENDER_X}), ("super", {"super": "true"}),
                   ("super+render", {"super": "true", "render": "true", **RENDER_X})]
    return F


def fetch_url(rec):
    """rec: url, geo, level (first level to try), plus meta. -> (pid, status text, credits)."""
    gate(rec["url"])
    F = _fetch_mod()
    first = rec.get("level") or "plain"
    plan = {"plain": ["plain", "render", "super+render"], "render": ["render", "super+render"],
            "super": ["super", "super+render"], "super+render": ["super+render"]}[first]
    tot, status, pid = 0, "", C.page_id(rec["url"])
    for lv in plan:
        pid, status, cost = F.fetch_one(dict(rec), SUB, "super+render", force_level=lv)
        tot += cost
        if status.startswith(("ok", "cached")):
            break
    return pid, status, tot


def page_facts(pid):
    """List and ad facts of a stored page (for scouts and the pre-screen)."""
    import groups as G
    import ads
    raw, meta = C.load_page(pid, SUB)
    doc = C.parse_doc(raw)
    gs = G.candidate_groups(doc, meta["url"])
    top = gs[0].summary() if gs else None
    labels = Counter()
    for e in doc.xpath("//body//*"):
        if not isinstance(e.tag, str) or e.tag in C.SKIP_TAGS:
            continue
        t = C.ws(e.text or "")
        if t and len(t) <= 45 and ads.is_disclosure(t) and not ads.hidden(e):
            labels[t] += 1
    cue_cards = 0
    for g in gs[:3]:
        cue_cards += sum(1 for i in g.items if (lambda c: c["text"] or c["url"] or c["svg"])(ads.card_cues(i)))
    return {"top_n": top["n"] if top else 0, "top_first": (top["first"][0][:60] if top else ""),
            "disclosures": dict(labels.most_common(4)), "cue_cards": cue_cards, "bytes": len(raw),
            "level": meta.get("level")}


def cmd_probe(a):
    import concurrent.futures as cf
    recs = []
    for x in a.args:
        if os.path.exists(x):
            for r in C.read_jsonl(x):
                for u in r.get("urls", [r.get("url")] if r.get("url") else []):
                    recs.append({"url": u, "geo": r.get("geo"), "level": r.get("level"), "set": "factory-probe"})
        else:
            recs.append({"url": x, "geo": a.geo, "level": a.level, "set": "factory-probe"})

    def one(r):
        try:
            pid, st, cost = fetch_url(r)
            if st.startswith(("ok", "cached")):
                f = page_facts(pid)
                return (f"OK   {r['url'][:95]}\n     pid {pid} level {f['level']} top-group {f['top_n']} items "
                        f"(first: {f['top_first']!r}) ad-labels {f['disclosures']} cards-with-ad-cue {f['cue_cards']}")
            return f"FAIL {r['url'][:95]}\n     {st[:160]}"
        except PermissionError as e:
            return f"REFUSED {r['url'][:95]}  ({e})"
        except Exception as e:  # noqa
            return f"ERR  {r['url'][:95]}  {type(e).__name__}: {str(e)[:100]}"
    wait_resources(label="probe")
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for line in ex.map(one, recs):
            print(line, flush=True)


def cmd_links(a):
    raw, meta = C.load_page(a.args[0], SUB)
    doc = C.parse_doc(raw)
    pat = re.compile(a.args[1], re.I) if len(a.args) > 1 else None
    seen = set()
    from urllib.parse import urljoin
    for el in doc.xpath("//a[@href]"):
        u = urljoin(meta["url"], el.get("href"))
        t = C.ws(el.text_content())[:50]
        if u in seen or not u.startswith("http") or (pat and not pat.search(u + " " + t)):
            continue
        seen.add(u)
        print(f"{u[:140]}  | {t}")
        if len(seen) >= (60 if pat else 150):
            break
    for f in doc.xpath("//form[.//input]")[:6]:
        print("FORM action", f.get("action"), "inputs", [(i.get("name"), i.get("type")) for i in f.xpath(".//input")[:6]])


def cmd_check(a):
    for h in a.args:
        u = h if "://" in h else "https://" + h
        b = C.brand_of(u)
        print(f"{h:38s} " + ("REFUSED (test-set brand: never fetch)" if not BS.training_allowed(u) else
                             "KNOWN (already in the factory)" if os.path.exists(site_path(b)) else "ALLOWED"))


def cmd_ingest(a):
    n_new, n_dup, n_ref, n_bad = 0, 0, 0, 0
    for f in a.args:
        for r in C.read_jsonl(f):
            urls = [u for u in r.get("urls", []) if isinstance(u, str) and u.startswith("http")]
            if not urls or r.get("vertical") not in GROUPS or r.get("entity") not in ENTITIES:
                n_bad += 1
                print("bad line (need urls, vertical, entity):", str(r)[:120])
                continue
            brand = C.brand_of(urls[0])
            if not all(BS.training_allowed(u) and C.brand_of(u) == brand for u in urls):
                n_ref += 1
                print("refused (brand split or mixed brands):", brand)
                continue
            if os.path.exists(site_path(brand)):
                n_dup += 1
                continue
            s = {"brand": brand, "domain": C.reg_domain(urls[0]), "vertical": r["vertical"], "group": GROUPS[r["vertical"]],
                 "lang": r.get("lang", "en"), "geo": r.get("geo"), "entity": r["entity"], "ads_expected": bool(r.get("ads_expected")),
                 "level": r.get("level") or ("render" if r.get("ads_expected") else "plain"), "urls": urls[:6],
                 "scout": r.get("scout") or os.path.basename(f), "pages": [], "state": "seeded"}
            save_site(s, "ingested")
            n_new += 1
    print(f"ingested {n_new} new sites, {n_dup} already known, {n_ref} refused, {n_bad} bad")


def pipe_out(pid, s=None):
    p = os.path.join(D_PIPE, pid + ".json")
    out = C.jload(p)
    if out is None:
        import run as R
        global _PIPE
        if "_PIPE" not in globals():
            _PIPE = R.load_approach("P2-D2-R", argparse.Namespace(ckpt=None, fallback=None, device="cpu", k=10))
        raw, meta = C.load_page(pid, SUB)
        doc = C.parse_doc(raw)
        try:
            out = _PIPE(raw, meta["url"], meta.get("entity", "generic"), doc)
        except Exception as e:  # noqa
            out = {"entity": meta.get("entity"), "lists": [], "pagination": {}, "error": f"{type(e).__name__}: {e}"[:300]}
        out = json.loads(json.dumps(out, default=str))
        jwrite(out, p)
    return out


def fetch_site(s):
    """Fetch a seeded site's pages (plus a page 2 when the seed has none), pre-screen, run the pipeline."""
    from urllib.parse import urljoin
    pages, spent = [], 0
    for u in s["urls"]:
        rec = {"url": u, "geo": s.get("geo"), "level": s.get("level"), "set": "factory", "brand": s["brand"],
               "vertical": page_vertical(s, u), "lang": s["lang"], "entity": s["entity"]}
        try:
            pid, st, cost = fetch_url(rec)
        except PermissionError as e:
            pages.append({"pid": None, "url": u, "ok": False, "why": str(e)})
            continue
        spent += cost
        pages.append({"pid": pid, "url": u, "ok": st.startswith(("ok", "cached")), "why": st[:120]})
    good = [p for p in pages if p["ok"]]
    if good and not any(re.search(r"(page|p|pg|sayfa|seite|pagina|offset|start)[=/-]?\d+", p["url"], re.I) for p in good):
        raw, meta = C.load_page(good[0]["pid"], SUB)      # no page 2 in the seed: follow rel=next once
        doc = C.parse_doc(raw)
        nxt = doc.xpath("//a[@rel='next']/@href | //link[@rel='next']/@href")
        if nxt:
            u2 = urljoin(meta["url"], nxt[0])
            if u2.startswith("http") and C.brand_of(u2) == s["brand"] and u2 not in s["urls"]:
                rec = {"url": u2, "geo": s.get("geo"), "level": meta.get("level") or s.get("level"), "set": "factory",
                       "brand": s["brand"], "vertical": page_vertical(s, good[0]["url"]), "lang": s["lang"],
                       "entity": s["entity"], "page_no": 2}
                try:
                    pid, st, cost = fetch_url(rec)
                    spent += cost
                    pages.append({"pid": pid, "url": u2, "ok": st.startswith(("ok", "cached")), "why": st[:120]})
                except PermissionError:
                    pass
    for p in pages:
        if p["ok"]:
            try:
                f = page_facts(p["pid"])
                p["facts"] = {k: f[k] for k in ("top_n", "disclosures", "cue_cards")}
                if f["top_n"] < 3:
                    p["ok"], p["why"] = False, "no repeated group of 3+ items"
                else:
                    pipe_out(p["pid"])
            except Exception as e:  # noqa
                p["ok"], p["why"] = False, f"prescreen {type(e).__name__}: {e}"[:120]
    s["pages"], s["credits"] = pages, s.get("credits", 0) + spent
    s["state"] = "ready" if len([p for p in pages if p["ok"]]) >= 2 else "failed"
    if s["state"] == "failed":
        s["fail"] = "fetch: fewer than 2 usable list pages"
        for p in pages:                       # keep the disk clean: pages of a failed site go
            drop_page_files(p.get("pid"))
    save_site(s, f"fetched {len(pages)} pages, {sum(p['ok'] for p in pages)} ok, {spent} credits")
    return s


def drop_page_files(pid):
    if not pid:
        return
    for ext in (".html.gz", ".json"):
        try:
            os.remove(os.path.join(FACT, "pages", pid + ext))
        except OSError:
            pass


def cmd_fetchd(a):
    import concurrent.futures as cf
    while True:
        todo = [s for s in all_sites() if s["state"] == "seeded"]
        if todo:
            wait_resources(label="fetchd")
            with cf.ThreadPoolExecutor(a.workers) as ex:
                for s in ex.map(lambda s_: _safe_fetch(s_), todo):
                    print(now(), s["brand"], s["state"], [p["why"][:40] for p in s["pages"]][:3], flush=True)
        if a.once:
            break
        if os.path.exists(os.path.join(FACT, "STOP_FETCH")):
            print("STOP_FETCH present: fetch daemon ends", flush=True)
            break
        time.sleep(20)


def _safe_fetch(s):
    try:
        return fetch_site(s)
    except Exception as e:  # noqa
        s["state"], s["fail"] = "failed", f"fetch error {type(e).__name__}: {e}"[:200]
        save_site(s, "fetch error")
        return s


# ---------------------------------------------------------------- spec -> labels, checks

def wip_spec_path(brand):
    return os.path.join(D_WIP, brand, "spec.json")


def spec_hash(spec):
    return hashlib.sha1(json.dumps({k: spec.get(k) for k in ("entity", "lists", "pagination")}, sort_keys=True).encode()).hexdigest()[:12]


PHONE = re.compile(r"(?<![\w.,/-])(\+?\(?\d[\d\s().\-/]{7,}\d)(?![\w%€$£])")
TEXT_FIELDS = ("title", "snippet", "badge", "location", "company", "author", "category", "brand", "availability")


def scrub_pii(label):
    """Phone numbers never stay in a field value. -> number of redactions."""
    n = 0
    for L in label["lists"]:
        for it in L["items"]:
            for f in TEXT_FIELDS:
                v = it["fields"].get(f)
                if not isinstance(v, str):
                    continue
                def rep(m):
                    digits = re.sub(r"\D", "", m.group(1))
                    looks_date = re.fullmatch(r"\d{1,4}[./-]\d{1,2}[./-]\d{1,4}", m.group(1).strip())
                    return m.group(0) if (len(digits) < 9 or len(digits) > 15 or looks_date) else ""
                v2 = C.ws(PHONE.sub(rep, v))
                if v2 != v:
                    n += 1
                    if v2:
                        it["fields"][f] = v2
                        it["fields_norm"][f] = norm.normalize(f, v2, label["url"])
                    else:
                        it["fields"].pop(f, None)
                        it["fields_norm"].pop(f, None)
    return n


def validate_spec(spec):
    errs = []
    if spec.get("entity") not in ENTITIES:
        errs.append(f"entity must be one of {ENTITIES}")
    if spec.get("overrides") or spec.get("add_items"):
        errs.append("overrides / add_items are not allowed in a site spec (lids differ per page)")
    mains = [L for L in spec.get("lists", []) if L.get("role") == "main"]
    if len(mains) != 1:
        errs.append("exactly one list with role main is required")
    for i, L in enumerate(spec.get("lists", [])):
        if L.get("role") not in ("main", "sponsored", "recommendations", "other"):
            errs.append(f"list {i}: role must be main|sponsored|recommendations|other")
        blob = json.dumps(L)
        if "data-lid" in blob:
            errs.append(f"list {i}: never use @data-lid (rule 7)")
        bad = set(L.get("fields") or {}) - FIELDS_OK
        if bad:
            errs.append(f"list {i}: fields not in the contract: {sorted(bad)} (allowed: {sorted(FIELDS_OK)})")
        for need in ("title", "url"):
            if need not in (L.get("fields") or {}):
                errs.append(f"list {i}: field {need} is required")
    return errs


def materialise(pid, spec, s):
    import gold_tool as GT
    GT.SUB = SUB
    lab = GT.materialise(pid, spec)
    lab.pop("checked", None)
    lab["vertical"] = lab.get("vertical") or page_vertical(s, lab["url"])
    lab["lang"] = lab.get("lang") or s["lang"]
    lab["pii_redacted"] = scrub_pii(lab)
    return lab


NAV_TAGS = {"nav", "footer", "header"}
NAV_ROLES = {"navigation", "contentinfo", "banner", "menu", "menubar"}
NOT_ENTRY = re.compile(r"^(see all|view all|show (more|all)|load more|more results|next|previous|sign up|subscribe|create (a )?(job )?alert|"
                       r"alle (anzeigen|ansehen)|mehr (anzeigen|laden)|weitere|voir (plus|tout)|ver (m[aá]s|todo)|mostra altri|vedi tutt|"
                       r"t[üu]m[üu]n[üu] g[öo]r|daha fazla|toon meer|zobacz wi[ęe]cej|показать (ещ[её]|все)|もっと見る|查看更多|더보기)\b", re.I)


def code_checks(pid, lab, s, site_counts=None):
    """-> (fails, warns): fails block the site, warns must be tile-checked by the writer."""
    import ads
    from dom import sig
    raw, meta = C.load_page(pid, SUB)
    doc = C.parse_doc(raw)
    lm = C.by_lid(doc)
    fails, warns = [], []
    mains = [L for L in lab["lists"] if L["role"] == "main"]
    if not mains or len(mains[0]["items"]) < 2:
        return [f"main list has {len(mains[0]['items']) if mains else 0} items (need 2+; a zero-result or blocked page is "
                f"`unusable`, rule 1)"], warns
    seen_lids = {}
    for L in lab["lists"]:
        its, role = L["items"], L["role"]
        for it in its:
            if it["lid"] in seen_lids:
                fails.append(f"item [{it['lid']}] is in two lists ({seen_lids[it['lid']]} and {role})")
            seen_lids[it["lid"]] = role
        miss_t = [it["lid"] for it in its if not (it["fields"].get("title") or "").strip()]
        miss_u = [it["lid"] for it in its if not it["fields_norm"].get("url")]
        if miss_t:
            fails.append(f"{role}: {len(miss_t)}/{len(its)} items without title, e.g. lids {miss_t[:4]}")
        if miss_u:
            fails.append(f"{role}: {len(miss_u)}/{len(its)} items without their own url, e.g. lids {miss_u[:4]}")
        urls = [it["fields_norm"].get("url") for it in its if it["fields_norm"].get("url")]
        page_u = C.canon_url(meta["url"])
        if any(u == page_u for u in urls):
            fails.append(f"{role}: an item url equals the page url")
        dup = len(urls) - len(set(urls))
        if urls and dup / len(urls) > 0.3:
            fails.append(f"{role}: {dup}/{len(urls)} item urls are duplicates (url must be the entry's own link)")
        elif dup and role == "main":
            warns.append(f"main: {dup} duplicate item urls")
        if role == "main":
            for it in its:
                el = lm.get(it["lid"])
                anc = [x for x in el.iterancestors()] if el is not None else []
                if any(x.tag in NAV_TAGS or (x.get("role") or "") in NAV_ROLES for x in anc):
                    fails.append(f"main item [{it['lid']}] sits inside navigation/header/footer")
                    break
            for which, it in (("first", its[0]), ("last", its[-1])):
                t = (it["fields"].get("title") or "").strip()
                el = lm.get(it["lid"])
                if NOT_ENTRY.match(t) or (el is not None and len(C.text_of(el, 400)) < 6):
                    fails.append(f"{which} main item [{it['lid']}] does not look like a real entry: {t[:50]!r}")
            # cards with the items' signature next to them that the spec left out (edges!)
            els = [lm[it["lid"]] for it in its if it["lid"] in lm]
            if els:
                msig = Counter(sig(e) for e in els).most_common(1)[0][0]
                ids = {id(e) for e in els}
                allm = {id(lm[i]) for i in seen_lids if i in lm}
                left = []
                for p in {id(e.getparent()): e.getparent() for e in els if e.getparent() is not None}.values():
                    for k in p:
                        if isinstance(k.tag, str) and id(k) not in ids and id(k) not in allm and sig(k) == msig \
                                and len(C.text_of(k, 200)) >= 10 and k.xpath(".//a[@href]|self::a[@href]"):
                            left.append(C.lid(k))
                if left:
                    warns.append(f"main: {len(left)} sibling cards with the item signature are NOT in the list: lids {left[:6]}"
                                 f" (entries left out, or non-entries? look at them)")
            tot = (lab.get("pagination") or {}).get("total_results")
            if isinstance(tot, (int, float)) and tot and len(its) > tot:
                fails.append(f"main has {len(its)} items but the page states a total of {int(tot)}")
            if site_counts:
                mode, k = Counter(site_counts).most_common(1)[0]
                if k >= 2 and len(its) != mode and not (isinstance(tot, (int, float)) and tot and len(its) == tot):
                    warns.append(f"main has {len(its)} items; other pages of the site have {mode} (page size?)")
    # ad cues against types
    sp_ids = set()
    for L in lab["lists"]:
        for it in L["items"]:
            el = lm.get(it["lid"])
            if el is None:
                continue
            if it["type"] == "sponsored":
                sp_ids.add(id(el))
            elif L["role"] == "main":
                cu = ads.card_cues(el)
                if cu["text"] or cu["svg"]:
                    warns.append(f"main item [{it['lid']}] is typed organic but shows the label {cu['text'] or cu['svg']!r}")
    sp_conts = {id(lm[L["container"]["lid"]]) for L in lab["lists"] if L["role"] == "sponsored" and L.get("container")
                and L["container"]["lid"] in lm}
    stray = []
    for e in doc.xpath("//body//*"):
        if not isinstance(e.tag, str) or e.tag in C.SKIP_TAGS:
            continue
        t = C.ws(e.text or "")
        if t and len(t) <= 45 and ads.is_disclosure(t) and not ads.hidden(e):
            chain = [e] + list(e.iterancestors())
            if not any(id(x) in sp_ids or id(x) in sp_conts for x in chain):
                stray.append((C.lid(e), t))
    if stray:
        warns.append(f"{len(stray)} ad disclosure labels on the page are outside every sponsored item / sponsored list: "
                     f"{stray[:5]} (a missed ad or ad block? or a footer link?)")
    return fails, warns[:12]


def run_site(s, spec):
    """-> {pid: (label, fails, warns)} for every usable page."""
    out, counts = {}, []
    for p in usable_pages(s):
        lab = materialise(p["pid"], spec, s)
        out[p["pid"]] = lab
        m = [L for L in lab["lists"] if L["role"] == "main"]
        counts.append(len(m[0]["items"]) if m else 0)
    res = {}
    for pid, lab in out.items():
        f, w = code_checks(pid, lab, s, counts)
        res[pid] = (lab, f, w)
    return res


# ---------------------------------------------------------------- outlined tiles

COL = {"main": "#16a34a", "sponsored": "#dc2626", "recommendations": "#2563eb", "other": "#ea580c"}
LET = {"main": "M", "sponsored": "S", "recommendations": "R", "other": "O"}


def marks_of(lab):
    m = []
    for L in lab["lists"]:
        for it in L["items"]:
            sp = it["type"] == "sponsored"
            m.append((it["lid"], COL["sponsored"] if sp else COL.get(L["role"], "#ea580c"),
                      f"{LET.get(L['role'], 'O')}{it['position']}" + ("$" if sp else "") + ("x" if it["type"] == "other" else ""),
                      "solid"))
    return m


def shoot(jobs, max_keep=6):
    """jobs: [(pid, name, marks, focus_labels)] -> {(pid, name): [(path, text)]}. One browser (one slot) for all jobs.
    Tiles kept: the ones holding the first and the last main item and every focus label, plus a contact sheet of the
    whole page."""
    from playwright.sync_api import sync_playwright
    from PIL import Image
    from lxml import html as lhtml
    import render as RD
    os.makedirs(D_SHOTS, exist_ok=True)
    res = {}
    wait_resources(browser=True, label="browser")
    with RD.browser_slot() as slot, sync_playwright() as p:
        b = p.chromium.launch()
        try:
            for pid, name, marks, focus in jobs:
                os.utime(slot.p, None)
                raw, meta = C.load_page(pid, SUB)
                doc = C.parse_doc(raw)
                for bad in doc.xpath("//script|//meta[@http-equiv]|//noscript"):
                    bad.drop_tree()
                lm = C.by_lid(doc)
                css = []
                for l, col, label, style in marks:
                    el = lm.get(l)
                    if el is None:
                        continue
                    el.set("data-gl", label)
                    css.append(f'[data-lid="{l}"]{{outline:3px {style} {col} !important;outline-offset:-3px;position:relative}}'
                               f'[data-lid="{l}"]::before{{content:"{label}";position:absolute;left:0;top:0;z-index:2147483647;'
                               f'background:{col};color:#fff;font:bold 13px/1.1 Arial;padding:1px 3px}}')
                head = doc.find("head")
                if head is None:
                    head = lhtml.Element("head")
                    doc.insert(0, head)
                base = lhtml.Element("base")
                base.set("href", meta.get("url", ""))
                head.insert(0, base)
                st = lhtml.Element("style")
                st.text = "\n".join(css) + "\n*{animation:none!important;transition:none!important}"
                head.append(st)
                ctx = b.new_context(java_script_enabled=False, viewport={"width": 1280, "height": 1600})
                pg = ctx.new_page()
                pg.route("**/*", lambda r: r.abort() if r.request.resource_type in ("media", "font", "script", "websocket")
                         else r.continue_())
                try:
                    pg.set_content(lhtml.tostring(doc, encoding="unicode"), wait_until="load", timeout=15000)
                except Exception:
                    pass
                pg.wait_for_timeout(600)
                try:   # a consent wall, an open menu or a modal drawn over the page would hide the cards
                    pg.evaluate("""() => { const W = innerWidth, H = innerHeight; for (const e of document.querySelectorAll('body *')) {
                        const cs = getComputedStyle(e); if (cs.position !== 'fixed' && cs.position !== 'sticky') continue;
                        const r = e.getBoundingClientRect(); if (r.width * r.height > 0.25 * W * H && !e.querySelector('[data-gl]')) e.style.setProperty('display', 'none', 'important'); }
                        for (const e of [document.documentElement, document.body]) { if (e) { e.style.setProperty('overflow', 'visible', 'important'); e.style.setProperty('height', 'auto', 'important'); e.style.setProperty('position', 'static', 'important'); } } }""")
                except Exception:
                    pass
                try:
                    h = int(pg.evaluate("() => Math.max(document.body ? document.body.scrollHeight : 0, document.documentElement.scrollHeight)") or 3200)
                    pos = pg.evaluate("() => [...document.querySelectorAll('[data-gl]')].map(e => { const r = e.getBoundingClientRect();"
                                      " return [e.getAttribute('data-gl'), r.top + window.scrollY, r.height, r.width] })")
                except Exception:
                    h, pos = 3200, []
                TH = 1600
                n_tiles = max(1, min(60, -(-h // TH)))
                by_tile = {}
                hidden_n = 0
                for label, y, hh, ww in pos:
                    if hh < 2 or ww < 2:
                        hidden_n += 1
                        continue
                    by_tile.setdefault(int(min(max(y, 0), n_tiles * TH - 1) // TH), []).append(label)
                mains = sorted(y for lab, y, hh, ww in pos if lab[0] in "M=AB" and "s" not in lab and hh >= 2)
                want = []
                if mains:
                    want += [int(min(max(mains[0], 0), n_tiles * TH - 1) // TH), int(min(max(mains[-1], 0), n_tiles * TH - 1) // TH)]
                for t, labs in sorted(by_tile.items()):
                    if any(x.endswith(("$", "T")) or x in focus or x[0] in "SAB" for x in labs):
                        want.append(t)
                if n_tiles <= 4:
                    want = list(range(n_tiles))
                keep, seen = [], set()
                for t in want:
                    if t not in seen and 0 <= t < n_tiles:
                        seen.add(t)
                        keep.append(t)
                keep = sorted(keep[:max_keep])
                tiles = {}
                for t in sorted(set(range(min(n_tiles, 12))) | set(keep)):
                    try:
                        png = pg.screenshot(full_page=True, type="png", clip={"x": 0, "y": t * TH, "width": 1280,
                                                                               "height": min(TH, max(1, h - t * TH))})
                        tiles[t] = Image.open(io.BytesIO(png)).convert("RGB")
                    except Exception:
                        break
                ctx.close()
                out = []
                if tiles:
                    n_sheet = len([t_ for t_ in tiles if t_ < 12])
                    cols = min(n_sheet, 4)
                    rows = -(-n_sheet // cols)
                    tw, th = 384, 480
                    sheet = Image.new("RGB", (cols * tw, rows * th), "#888")
                    for t, im in [(t_, im_) for t_, im_ in tiles.items() if t_ < 12]:
                        sheet.paste(im.resize((tw, max(1, int(im.height * tw / 1280)))), ((t % cols) * tw, (t // cols) * th))
                    fp = os.path.join(D_SHOTS, f"{pid}_{name}_sheet.jpg")
                    sheet.save(fp, "JPEG", quality=70)
                    out.append((fp, f"overview: the first {n_sheet} of {n_tiles} tiles (1600 px each), reading order left to right, then down"))
                for t in keep:
                    if t in tiles:
                        fp = os.path.join(D_SHOTS, f"{pid}_{name}_{t + 1}.jpg")
                        tiles[t].save(fp, "JPEG", quality=60)
                        labs = by_tile.get(t, [])
                        out.append((fp, f"tile {t + 1}/{n_tiles}: " + (f"{labs[0]}..{labs[-1]} ({len(labs)} outlined)" if labs else "no outlined item")))
                if hidden_n:
                    out.append(("", f"NOTE: {hidden_n} labelled elements have no visible box in this render (hidden or zero-size)"))
                res[(pid, name)] = out
        finally:
            b.close()
    return res


# ---------------------------------------------------------------- writer commands

def claim(role, worker):
    want = {"writer": "ready", "judge": "adjudicate"}[role]
    done_by_group = Counter(s["group"] for s in all_sites() if s["state"] == "done")
    cands = [s for s in all_sites() if s["state"] == want and not (role == "judge" and s.get("writer") == worker)]
    cands.sort(key=lambda s: (not s.get("ads_expected"), done_by_group[s["group"]], s["brand"]))
    os.makedirs(D_CLAIMS, exist_ok=True)
    for s in cands:
        lock = os.path.join(D_CLAIMS, f"{s['brand']}.{role}")
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{worker} {now()}".encode())
            os.close(fd)
        except OSError:
            continue
        s = load_site(s["brand"])
        if s["state"] != want:
            continue
        s["state"] = {"writer": "writing", "judge": "judging"}[role]
        s[role] = worker
        save_site(s, f"claimed by {role} {worker}")
        return s
    return None


def cmd_next(a):
    if os.path.exists(os.path.join(FACT, "STOP")):
        print("STOP: the lead has closed the queue. End your session now with your one-line report.")
        return
    cnt_p = os.path.join(D_CLAIMS, f"_count.{a.role}.{a.worker}")
    n_claimed = int(open(cnt_p).read() or 0) if os.path.exists(cnt_p) else 0
    if a.max and n_claimed >= a.max:
        print(f"CAP: you have taken {n_claimed} sites, your limit. End your session now with your one-line report.")
        return
    mins = lambda t_: int(t_[:2]) * 60 + int(t_[3:5])
    if a.until and (mins(time.strftime("%H:%M")) - mins(a.until)) % 1440 < 720:
        print(f"CAP: it is past {a.until}. End your session now with your one-line report.")
        return
    roles = ["judge", "writer"] if a.role == "any" else [a.role]
    s, t0 = None, time.time()
    while s is None:
        for role in roles:
            s = claim(role, a.worker)
            if s is not None:
                break
        if s is not None or a.role != "any" or time.time() - t0 > 80:
            break
        time.sleep(10)
    if s is not None:
        os.makedirs(D_CLAIMS, exist_ok=True)
        open(cnt_p, "w").write(str(n_claimed + 1))
    if s is None:
        print("WAIT: nothing is ready yet. Run the same `next` command again." if a.role == "any" else
              "EMPTY: no site is waiting for this role right now. End your session with your one-line report.")
        return
    if a.role == "any":
        print(f"ROLE {role}: follow {'WRITER.md' if role == 'writer' else 'JUDGE.md'} for this site.")
    if role == "writer":
        print(f"SITE {s['brand']}  domain {s['domain']}  vertical {s['vertical']}  entity {s['entity']}  lang {s['lang']}"
              f"  ads expected: {'yes' if s.get('ads_expected') else 'unknown'}")
        for p in usable_pages(s):
            f = p.get("facts") or {}
            print(f"  page {p['pid']}\n       {p['url'][:150]}\n       ad labels seen in text: {f.get('disclosures') or 'none'}")
        print(f"spec file to write: {wip_spec_path(s['brand'])}")
    else:
        print_pack(s)


def cmd_tool(a):
    import gold_tool as GT
    GT.SUB = SUB
    if a.cmd == "propose":
        GT.cmd_propose(a.args[0], False)
    elif a.cmd == "outline":
        GT.cmd_outline(a.args[0], a.args[1], a.depth, a.kids)
    elif a.cmd == "find":
        GT.cmd_find(a.args[0], a.args[1])
    elif a.cmd == "xpath":
        GT.cmd_xpath(a.args[0], a.args[1])


def print_label(pid, lab, f, w):
    print(f"--- page {pid}  {lab['url'][:110]}")
    for L in lab["lists"]:
        its = L["items"]
        types = Counter(it["type"] for it in its)
        cov = Counter(k for it in its for k, v in it["fields_norm"].items() if v is not None)
        print(f"  list {L['role']}: {len(its)} items {dict(types)}  fields {dict((k, f'{v}/{len(its)}') for k, v in cov.items())}")
        show = its[:2] + (its[-1:] if len(its) > 2 else [])
        for it in show:
            print(f"    #{it['position']} [{it['lid']}] {it['type']}: " + "; ".join(f"{k}={str(v)[:44]!r}" for k, v in it["fields"].items()))
        for it in [x for x in its if x["type"] == "sponsored"][:3]:
            if it not in show:
                print(f"    #{it['position']} [{it['lid']}] sponsored: title={str(it['fields'].get('title'))[:60]!r}")
    if lab.get("pagination"):
        print("  pagination:", lab["pagination"])
    for x in f:
        print("  FAIL:", x)
    for x in w:
        print("  WARN:", x)
    if not f and not w:
        print("  code checks: pass, no warnings")


def cmd_apply(a):
    s = load_site(a.args[0])
    spec = C.jload(wip_spec_path(s["brand"]))
    if spec is None:
        sys.exit(f"write the spec first: {wip_spec_path(s['brand'])}")
    errs = validate_spec(spec)
    if errs:
        print("SPEC ERRORS:\n  " + "\n  ".join(errs))
        return
    res = run_site(s, spec)
    for pid, (lab, f, w) in res.items():
        print_label(pid, lab, f, w)
    if a.shots:
        pids = list(res) if a.shots == "all" else [x for x in a.shots.split(",") if x in res]
        jobs = [(pid, "spec", marks_of(res[pid][0]), ()) for pid in pids[:3]]
        shots = shoot(jobs)
        rec = C.jload(os.path.join(D_WIP, s["brand"], "shots.json"), {})
        for (pid, _), out in shots.items():
            rec[pid] = spec_hash(spec)
            print(f"--- tiles of {pid} (green M = main, red $ = sponsored, red S = sponsored list, blue R = recommendations)")
            for fp, txt in out:
                print(f"  {fp}  [{txt}]" if fp else f"  {txt}")
        jwrite(rec, os.path.join(D_WIP, s["brand"], "shots.json"))


def cmd_unusable(a):
    s = load_site(a.args[0])
    for p in s["pages"]:
        if p.get("pid") == a.args[1]:
            p["usable"], p["unusable_why"] = False, a.args[2]
    save_site(s, f"page {a.args[1]} unusable: {a.args[2]}")
    print(f"marked unusable; {len(usable_pages(s))} usable pages left" + ("" if len(usable_pages(s)) >= 2 else
          " (fewer than 2: run giveup)"))


def cmd_giveup(a):
    s = load_site(a.args[0])
    s["state"], s["fail"] = "failed", a.args[1]
    save_site(s, "giveup: " + a.args[1])
    print("site closed as failed")


def agree(pid, lab, pipe):
    import score as S
    D = S.Doc(pid, SUB)
    r = S.score_page(pid, pipe, D=D, gold=lab, fields=set())
    same_sp = r["sp_tp"] == r["sp_pred"] == r["sp_gold"]
    return bool(r["exact_typed"] and same_sp), r, D


def diff_text(pid, A, B, D):
    """Neutral description of how two answers differ (main list items, types, other sponsored items)."""
    import score as S
    lm = D.lm

    def t(l):
        e = lm.get(l)
        return C.text_of(e, 70) if e is not None else "?"
    am, bm = S.main_list(A), S.main_list(B)
    ai = [it["lid"] for it in am["items"]] if am else []
    bi = [it["lid"] for it in bm["items"]] if bm else []
    pairs = S.match(D, bi, ai)                      # (index in B, index in A)
    a_m, b_m = {gi for _, gi in pairs}, {pi for pi, _ in pairs}
    lines = [f"main list: A has {len(ai)} items, B has {len(bi)} items, {len(pairs)} in common"]
    marks = []
    for gi, l in enumerate(ai):
        if gi in a_m:
            both_sp = am["items"][gi]["type"] == "sponsored"
            marks.append((l, "#991b1b" if both_sp else "#6b7280", f"={gi + 1}" + ("$" if both_sp else ""), "solid"))
        else:
            marks.append((l, "#2563eb", f"A{gi + 1}", "solid"))
    a_only = [(gi + 1, l) for gi, l in enumerate(ai) if gi not in a_m]
    b_only = [(pi + 1, l) for pi, l in enumerate(bi) if pi not in b_m]
    for pi, l in b_only:
        marks.append((l, "#ea580c", f"B{pi}", "dashed"))
    for name, only, n in (("A", a_only, len(ai)), ("B", b_only, len(bi))):
        if only:
            lines.append(f"  only in {name} ({len(only)}): " + "; ".join(f"{name}{i} [{l}] {t(l)[:48]!r}" for i, l in only[:8])
                         + (" ..." if len(only) > 8 else ""))
    if ai and bi:
        lines.append(f"  first item: A [{ai[0]}] {t(ai[0])[:50]!r} | B [{bi[0]}] {t(bi[0])[:50]!r}")
        lines.append(f"  last item:  A [{ai[-1]}] {t(ai[-1])[:50]!r} | B [{bi[-1]}] {t(bi[-1])[:50]!r}")
    for name, m_ in (("A", am), ("B", bm)):
        sp_ = [it["position"] for it in (m_["items"] if m_ else []) if it.get("type") == "sponsored"]
        lines.append(f"  {name} types {len(sp_)} main items as sponsored" + (f" (positions {sp_[:12]})" if sp_ else ""))
    td = [(gi, pi) for pi, gi in pairs if am["items"][gi]["type"] != bm["items"][pi].get("type", "organic")]
    if td:
        lines.append(f"  type differs on {len(td)} common items: " + "; ".join(
            f"={gi + 1} [{ai[gi]}] A:{am['items'][gi]['type']} B:{bm['items'][pi].get('type', 'organic')} {t(ai[gi])[:36]!r}"
            for gi, pi in td[:8]))
        for gi, pi in td:
            marks.append((ai[gi], "#a21caf", f"={gi + 1}T", "solid"))
    for name, X, col in (("A", A, "#2563eb"), ("B", B, "#ea580c")):
        other = [it for L in X.get("lists", []) if L is not (am if name == "A" else bm) for it in L.get("items", [])
                 if it.get("type") == "sponsored"]
        if other:
            lines.append(f"  {name} also lists {len(other)} sponsored items outside the main list: " + "; ".join(
                f"[{it['lid']}] {t(it['lid'])[:40]!r}" for it in other[:5]))
            for k, it in enumerate(other, 1):
                marks.append((it["lid"], col, f"{name}s{k}", "dotted"))
    # later marks win in CSS: one mark per lid
    uniq = {}
    for m in marks:
        uniq[m[0]] = m
    return lines, list(uniq.values())


def cmd_submit(a):
    s = load_site(a.args[0])
    if s["state"] not in ("writing", "fixing"):
        sys.exit(f"site is in state {s['state']}, not open for submit")
    spec = C.jload(wip_spec_path(s["brand"]))
    errs = validate_spec(spec or {})
    if errs:
        sys.exit("SPEC ERRORS:\n  " + "\n  ".join(errs))
    if len(usable_pages(s)) < 2:
        sys.exit("fewer than 2 usable pages: run giveup")
    res = run_site(s, spec)
    bad = {pid: f for pid, (lab, f, w) in res.items() if f}
    if bad:
        for pid, (lab, f, w) in res.items():
            if f:
                print(f"page {pid}:")
                for x in f:
                    print("  FAIL:", x)
        sys.exit("NOT SUBMITTED: fix the spec (or mark a page unusable), apply again, look at the tiles, submit again")
    shots = C.jload(os.path.join(D_WIP, s["brand"], "shots.json"), {})
    h = spec_hash(spec)
    tiles = [x for x in (a.tiles or "").split(",") if x in res]
    stale = [x for x in tiles if shots.get(x) != h]
    wclass = {}                                    # one tile-checked page per kind of warning is enough
    for pid, (lab, f, w) in res.items():
        for x in w:
            wclass.setdefault(x[:22], []).append(pid)
    need = sorted({pids[0] for k, pids in wclass.items() if not any(p_ in tiles for p_ in pids)})
    if stale or len(tiles) < 2:
        sys.exit(f"NOT SUBMITTED: --tiles must name 2+ pages whose outlined tiles you looked at AFTER the last spec edit"
                 f" (stale or missing: {stale or 'fewer than 2 pages'}). Run apply --shots, look at the tiles, then submit.")
    if need and not a.fix:
        sys.exit(f"NOT SUBMITTED: pages with warnings must be tile-checked too (add them to apply --shots and --tiles): {need}")
    if s["state"] == "fixing":
        return submit_fix(s, spec, res, tiles, a)
    disputed = {}
    for pid, (lab, f, w) in res.items():
        ok, r, D = agree(pid, lab, pipe_out(pid))
        if not ok:
            disputed[pid] = (r, D)
    s.update({"spec_hash": h, "writer_model": a.model or s.get("writer_model") or "unknown", "tiles": tiles,
              "agree": {pid: pid not in disputed for pid in res}, "warns": {pid: w for pid, (lab, f, w) in res.items() if w}})
    jwrite({pid: lab for pid, (lab, f, w) in res.items()}, os.path.join(D_WIP, s["brand"], "labels_writer.json"))
    if not disputed:
        finalize(s, spec, {pid: lab for pid, (lab, f, w) in res.items()}, adjudicated=set())
        print(f"DONE: {s['brand']} written out ({len(res)} pages). Take the next site.")
        return
    make_pack(s, res, disputed)
    for f_ in os.listdir(D_SHOTS) if os.path.isdir(D_SHOTS) else []:
        if "_spec_" in f_ and any(f_.startswith(pid + "_") for pid in res):
            try:
                os.remove(os.path.join(D_SHOTS, f_))
            except OSError:
                pass
    s["state"] = "adjudicate"
    save_site(s, f"submitted: {len(res) - len(disputed)} pages agree with the pipeline, {len(disputed)} disputed")
    print(f"SUBMITTED: {s['brand']} ({len(res)} pages; a second check follows on {len(disputed)}). Take the next site.")


def make_pack(s, res, disputed):
    key, pages = {}, []
    for pid, (r, D) in disputed.items():
        lab = res[pid][0]
        pipe = pipe_out(pid)
        spec_is = random.choice("AB")
        A, B = (lab, pipe) if spec_is == "A" else (pipe, lab)
        lines, marks = diff_text(pid, A, B, D)
        key[pid] = spec_is
        pages.append({"pid": pid, "url": lab["url"], "diff": lines, "marks": marks})
    jwrite(key, os.path.join(D_KEYS, s["brand"] + ".json"))
    jwrite({"brand": s["brand"], "pages": pages}, os.path.join(D_ADJ, s["brand"] + ".json"))


def print_pack(s):
    pack = C.jload(os.path.join(D_ADJ, s["brand"] + ".json"))
    print(f"SITE {s['brand']}  domain {s['domain']}  vertical {s['vertical']}  entity {s['entity']}  lang {s['lang']}")
    print(f"{len(pack['pages'])} pages where two answers (A and B) differ. Decide per page which is right.")
    jobs = [(p["pid"], "ab", [tuple(m) for m in p["marks"]], ()) for p in pack["pages"][:3]]
    shots = shoot(jobs) if jobs else {}
    for p in pack["pages"]:
        print(f"--- page {p['pid']}  {p['url'][:120]}")
        for ln in p["diff"]:
            print(" ", ln)
        for fp, txt in shots.get((p["pid"], "ab"), []):
            print(f"  tile {fp}  [{txt}]" if fp else f"  {txt}")
        if (p["pid"], "ab") not in shots:
            print(f"  (no tiles yet: python listing/factory.py shot {s['brand']} {p['pid']})")
    print("legend: grey '=n' in both answers (dark red '=n$' = both type it sponsored); blue 'An' only in A; orange dashed 'Bn' only in B; purple '=nT' type differs;"
          " dotted 'As/Bs' sponsored items outside the main list")
    print(f"verdict file to write: {os.path.join(D_ADJ, s['brand'] + '.verdict.json')}")


def cmd_shot(a):
    s = load_site(a.args[0])
    pack = C.jload(os.path.join(D_ADJ, s["brand"] + ".json"))
    for p in pack["pages"]:
        if p["pid"] == a.args[1]:
            for fp, txt in shoot([(p["pid"], "ab", [tuple(m) for m in p["marks"]], ())])[(p["pid"], "ab")]:
                print(f"  tile {fp}  [{txt}]" if fp else f"  {txt}")


def cmd_verdict(a):
    """Verdict file: {"pages": {"<pid>": {"right": "A|B|neither", "problems": "what is wrong in the wrong answer(s)"}}}"""
    s = load_site(a.args[0])
    if s["state"] != "judging":
        sys.exit(f"site is in state {s['state']}")
    v = C.jload(os.path.join(D_ADJ, s["brand"] + ".verdict.json"))
    pack = C.jload(os.path.join(D_ADJ, s["brand"] + ".json"))
    key = C.jload(os.path.join(D_KEYS, s["brand"] + ".json"))
    miss = [p["pid"] for p in pack["pages"] if (v or {}).get("pages", {}).get(p["pid"], {}).get("right") not in ("A", "B", "neither")]
    if miss:
        sys.exit(f"verdict missing or invalid for pages: {miss}")
    s["verdict"] = {}
    for pid, d in v["pages"].items():
        if pid in key:
            s["verdict"][pid] = {"spec_right": d["right"] == key[pid], "pipe_right": d["right"] not in ("neither", key[pid]),
                                 "problems": d.get("problems", "")}
    s["judge_model"] = a.model or "unknown"
    wrong = {pid: d for pid, d in s["verdict"].items() if not d["spec_right"]}
    if not wrong:
        spec = C.jload(wip_spec_path(s["brand"]))
        labs = C.jload(os.path.join(D_WIP, s["brand"], "labels_writer.json"))
        finalize(s, spec, labs, adjudicated=set(s["verdict"]))
        print(f"DONE: on every disputed page your verdict picked the site spec's answer; {s['brand']} is written out. Take the next site.")
        return
    s["state"] = "fixing"
    save_site(s, f"verdict: spec wrong on {len(wrong)} of {len(s['verdict'])} disputed pages")
    print(f"FIX NEEDED. Your verdict is recorded. On {len(wrong)} pages the site spec's answer was not the right one:")
    for pid, d in wrong.items():
        print(f"  page {pid}: the spec's answer was {key[pid]}; the other answer (automatic pipeline) was "
              f"{'right' if d['pipe_right'] else 'also wrong'}. Your note: {d['problems'][:300]}")
    print(f"Now fix the site spec {wip_spec_path(s['brand'])} so every page comes out right (writer brief rules apply),\n"
          f"run apply --shots on the pages you change, look at the tiles, then: submit {s['brand']} --fix --tiles pid,pid\n"
          f"A page that cannot be made right: unresolved {s['brand']} <pid> \"why\".")


def submit_fix(s, spec, res, tiles, a):
    old = C.jload(os.path.join(D_WIP, s["brand"], "labels_writer.json"), {})
    import score as S
    problems, adjudicated = [], set()
    for pid, (lab, f, w) in res.items():
        ok, r, D = agree(pid, lab, pipe_out(pid))
        s["agree"][pid] = ok
        v = s.get("verdict", {}).get(pid)
        changed = True
        if pid in old:
            rr = S.score_page(pid, lab, D=D, gold=old[pid], fields=set())
            changed = not (rr["exact_typed"] and rr["sp_tp"] == rr["sp_pred"] == rr["sp_gold"])
        if v:
            adjudicated.add(pid)
            if v["pipe_right"] and not v["spec_right"] and not ok:
                problems.append(f"page {pid}: your blind verdict picked the other answer, but the spec still differs from it "
                                f"(main: spec {r['n_gold']} items, other {r['n_pred']}, {r['tp']} common; sponsored spec {r['sp_gold']} "
                                f"other {r['sp_pred']}). Make it match, or run unresolved for this page.")
            if not v["spec_right"] and not changed:
                problems.append(f"page {pid}: ruled wrong in the verdict but the spec's answer did not change")
        if changed and pid not in tiles:
            problems.append(f"page {pid}: its labels changed with the fix; look at its tiles (apply --shots {pid}) and add it to --tiles")
    if problems:
        print("\n".join(problems))
        sys.exit("NOT SUBMITTED")
    s["spec_hash"], s["fixed"] = spec_hash(spec), True
    finalize(s, spec, {pid: lab for pid, (lab, f, w) in res.items()}, adjudicated=adjudicated)
    print(f"DONE: {s['brand']} fixed and written out. Take the next site.")


def cmd_unresolved(a):
    s = load_site(a.args[0])
    for p in s["pages"]:
        if p.get("pid") == a.args[1]:
            p["usable"], p["unresolved"] = False, a.args[2]
    save_site(s, f"page {a.args[1]} unresolved: {a.args[2]}")
    print(f"page left out; {len(usable_pages(s))} usable pages left" + ("" if len(usable_pages(s)) >= 2 else " (fewer than 2: run giveup)"))


# ---------------------------------------------------------------- writing a site out

def finalize(s, spec, labels, adjudicated):
    """labels first, then the spec, then ONE manifest line: a manifest line never points at half-written files."""
    pids, n_items, n_sp = [], 0, 0
    for pid, lab in labels.items():
        lab = dict(lab)
        lab["provenance"] = {"site": s["brand"], "writer_model": s.get("writer_model", "unknown"),
                             "tile_checked": pid in (s.get("tiles") or []), "code_checks": "pass",
                             "agrees_with_pipeline": bool(s.get("agree", {}).get(pid)), "adjudicated": pid in adjudicated,
                             "audited": None}
        jwrite(lab, os.path.join(D_LABELS, pid + ".json"))
        pids.append(pid)
        m = [L for L in lab["lists"] if L["role"] == "main"]
        n_items += len(m[0]["items"]) if m else 0
        n_sp += sum(1 for L in lab["lists"] for it in L["items"] if it["type"] == "sponsored")
    spec = dict(spec)
    spec["factory"] = {"brand": s["brand"], "writer_model": s.get("writer_model"), "judge_model": s.get("judge_model"),
                       "pages": pids, "fixed_after_verdict": bool(s.get("fixed")), "ts": now()}
    jwrite(spec, os.path.join(D_SPECS, s["brand"] + ".json"))
    for p in s["pages"]:                           # pages left out (unusable, unresolved) do not stay on disk
        if p.get("pid") and p["pid"] not in pids:
            drop_page_files(p["pid"])
    line = {"brand": s["brand"], "domain": s["domain"], "vertical": s["vertical"], "lang": s["lang"], "pages": pids,
            "n_items": n_items, "n_sponsored": n_sp, "has_ads": n_sp > 0,
            "hard": not all(s.get("agree", {}).get(pid) for pid in pids), "ts": now()}
    with flock("manifest"):
        with open(MANIFEST, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        write_stats()
    s["state"], s["n_items"], s["n_sponsored"], s["done_pages"] = "done", n_items, n_sp, pids
    save_site(s, f"written out: {len(pids)} pages, {n_items} items, {n_sp} sponsored")
    for f in os.listdir(D_SHOTS) if os.path.isdir(D_SHOTS) else []:
        if any(f.startswith(pid + "_") for pid in [p.get("pid") for p in s["pages"] if p.get("pid")]):
            try:
                os.remove(os.path.join(D_SHOTS, f))
            except OSError:
                pass


def write_stats():
    rows = C.read_jsonl(MANIFEST)
    by_v, by_l = {}, {}
    for r in rows:
        g = GROUPS.get(r["vertical"], "other")
        for d, k in ((by_v, g), (by_l, r["lang"])):
            x = d.setdefault(k, {"sites": 0, "pages": 0, "items": 0, "sponsored": 0, "sites_with_ads": 0})
            x["sites"] += 1
            x["pages"] += len(r["pages"])
            x["items"] += r["n_items"]
            x["sponsored"] += r["n_sponsored"]
            x["sites_with_ads"] += bool(r["has_ads"])
    old = C.jload(STATS, {})
    st = {"updated": now(), "sites": len(rows), "pages": sum(len(r["pages"]) for r in rows),
          "items": sum(r["n_items"] for r in rows), "sponsored_items": sum(r["n_sponsored"] for r in rows),
          "sites_with_ads": sum(bool(r["has_ads"]) for r in rows), "hard_sites": sum(bool(r["hard"]) for r in rows),
          "languages": len(by_l), "by_group": by_v, "by_lang": by_l, "audit": old.get("audit", {})}
    jwrite(st, STATS)
    return st


def cmd_status(a):
    sites = all_sites()
    st = Counter(s["state"] for s in sites)
    print("sites by state:", dict(st))
    print("ready by group:", dict(Counter(s["group"] for s in sites if s["state"] == "ready")))
    print("done by group:", dict(Counter(s["group"] for s in sites if s["state"] == "done")))
    fails = Counter((s.get("fail") or "")[:40] for s in sites if s["state"] == "failed")
    print("failed:", dict(fails.most_common(6)))
    if os.path.exists(MANIFEST):
        x = write_stats()
        print({k: x[k] for k in ("sites", "pages", "items", "sponsored_items", "sites_with_ads", "hard_sites", "languages")})
    print("credits (factory sites):", sum(s.get("credits", 0) for s in sites), " ledger total:", C.ledger_totals())


def cmd_reclaim(a):
    """A claimed site whose worker went silent goes back to the queue."""
    n = 0
    for s in all_sites():
        back = {"writing": ("ready", "writer"), "judging": ("adjudicate", "judge"), "fixing": ("adjudicate", "judge")}.get(s["state"])
        if not back:
            continue
        lock = os.path.join(D_CLAIMS, f"{s['brand']}.{back[1]}")
        wip = os.path.join(D_WIP, s["brand"])
        last = max([os.path.getmtime(lock)] if os.path.exists(lock) else [0])
        if os.path.isdir(wip):
            last = max([last] + [os.path.getmtime(os.path.join(wip, f)) for f in os.listdir(wip)])
        last = max(last, os.path.getmtime(site_path(s["brand"])))
        if time.time() - last > a.minutes * 60:
            s["state"] = back[0]
            if s["state"] == "adjudicate" and s.get("verdict"):
                pass
            save_site(s, f"reclaimed after {a.minutes} silent minutes")
            try:
                os.remove(lock)
            except OSError:
                pass
            n += 1
            print("reclaimed", s["brand"], "->", back[0])
    print(n, "sites reclaimed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--role", default="writer")
    ap.add_argument("--worker", default="w")
    ap.add_argument("--model")
    ap.add_argument("--tiles")
    ap.add_argument("--shots")
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--geo")
    ap.add_argument("--level")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--minutes", type=int, default=45)
    ap.add_argument("--max", type=int, default=0)
    ap.add_argument("--until", help="HH:MM local time after which next hands out no more sites")
    ap.add_argument("--depth", type=int, default=5)
    ap.add_argument("--kids", type=int, default=8)
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    fn = {"check": cmd_check, "probe": cmd_probe, "links": cmd_links, "ingest": cmd_ingest, "fetchd": cmd_fetchd, "next": cmd_next,
          "propose": cmd_tool, "outline": cmd_tool, "find": cmd_tool, "xpath": cmd_tool, "apply": cmd_apply,
          "unusable": cmd_unusable, "giveup": cmd_giveup, "submit": cmd_submit, "shot": cmd_shot, "verdict": cmd_verdict,
          "unresolved": cmd_unresolved, "status": cmd_status, "reclaim": cmd_reclaim,
          "stats": lambda a_: print(json.dumps(write_stats(), ensure_ascii=False)[:3000])}.get(a.cmd)
    if not fn:
        sys.exit(__doc__)
    fn(a)


if __name__ == "__main__":
    main()
