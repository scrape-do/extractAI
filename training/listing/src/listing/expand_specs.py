"""Spec expansion (12 Nov 2026): training labels for the listing model with no new AI-written specs.

About 88 eval1 sites carry two list specs written independently (the gold spec on the eval1 page, approach E's spec on a
learning page; 20 sites also two factory-calibration specs, calib_a and calib_b, written by two AI models). A spec is a
set of XPaths that works
on any page of the site's template, so new pages of those sites are labelled by running every spec and keeping a page
only when two independent specs give the same main list (wrapper-equivalent items, same types, same sponsored entries
in every list) and factory.code_checks reports no failure. Pages where they differ go to disputed/ for a later judge.
Tightened (12 Nov, after the eval1 trust check): the agreeing group must include the gold spec (both agreements that
missed the checked eval1 gold were groups without it). Also: main list >= 34% of the known pages' size (no detail pages),
the requested query / category word on the page, no repeated entry set, at most 40 pages a site with pages without ads
keeping >= 30% where the site has them; only the contract's field names, no seller / agency fields, scrub_pii.

  python -I listing/expand_specs.py survey             -> ROOT/sites.json (site table: pages, specs, fetch level, geo)
  python -I listing/expand_specs.py trust              -> ROOT/trust_eval1.json (agreement vs gold on the eval1 pages)
  python -I listing/expand_specs.py seeds [--round 2]  -> ROOT/seeds/<brand>.jsonl (pagination, pattern links, queries)
  python -I listing/expand_specs.py run [--fetch-workers 24] [--label-workers 6] [--brands a,b]
                                                       -> fetch, label, write labels/ pages/ disputed/, manifest line
  python -I listing/expand_specs.py stats              -> ROOT/stats.json (totals, ads, agreement rates, trust numbers)
  python -I listing/expand_specs.py trim | clean       -> one-off repairs: cap old sites at 40 pages; re-clean fields
A re-run skips finished sites (results/<site>.json); pages already fetched are reused from ROOT/pages.

ROOT = $LISTING_OUT/factory_expand. Labels: labels/<pid>.json in the materialised gold format plus
"provenance". The known pages (eval1 page and learning page) are never labelled here; only new pages are.
Every fetch goes through factory.gate (brand_split.training_allowed). Test-set folders are never read.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_OUT = os.environ.get("LISTING_OUT", os.path.join(tempfile.gettempdir(), "scrape-ai-listing"))
ROOT = os.path.join(_OUT, "factory_expand")
os.environ["FACTORY_ROOT"] = ROOT     # factory.fetch_url stores pages in ROOT/pages; nothing lands in OUT/factory

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from urllib.parse import urljoin, urlparse, parse_qsl, urlencode, urlunparse, quote, unquote, unquote_plus  # noqa: E402

import common as C  # noqa: E402

RUN = C.RUN
SUB = os.path.relpath(os.path.join(ROOT, "pages"), C.OUT)          # "factory_expand\pages"
D_LAB, D_DIS, D_SEEDS = (os.path.join(ROOT, x) for x in ("labels", "disputed", "seeds"))
MANIFEST, STATS, SITES = (os.path.join(ROOT, x) for x in ("manifest.jsonl", "stats.json", "sites.json"))
CALIB = os.path.join(_OUT, "factory_calib")
SPEC_ORDER = ("gold", "calib_a", "calib_b", "e")        # field priority; every one was written independently


def jwrite(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".tmp{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def strip_spec(spec):
    """Page-specific fixes (overrides / add_items by lid) never travel to another page."""
    return {k: v for k, v in spec.items() if k not in ("overrides", "add_items", "checked", "factory")}


# ---------------------------------------------------------------- survey

def survey():
    import brand_split as BS
    rows = []
    for line in open(os.path.join(_OUT, "seeds", "learn_map.txt"), encoding="utf-8"):
        w = line.split()
        if len(w) < 2:
            continue
        epid, lurl = w[0], w[1]
        gspec = C.jload(os.path.join(RUN, "gold", "specs", epid + ".json"))
        gold = C.jload(os.path.join(RUN, "gold", epid + ".json"))
        emeta = C.jload(os.path.join(RUN, "pages", epid + ".json"))
        lpid = C.page_id(lurl)
        lmeta = C.jload(os.path.join(_OUT, "learn_pages", lpid + ".json"))
        espec = C.jload(os.path.join(_OUT, "e_specs", lpid + ".json"))
        r = {"eval_pid": epid, "learn_pid": lpid, "learn_url": lurl}
        if not (gspec and gold and emeta):
            r["skip"] = "no gold/eval page"
        elif gspec.get("unusable") or gold.get("unusable"):
            r["skip"] = "eval page unusable"
        elif not lmeta:
            r["skip"] = "no learning page"
        elif not espec or not espec.get("lists"):
            r["skip"] = "no E spec"
        url = (emeta or {}).get("url") or lurl
        brand = C.brand_of(url)
        r.update({"brand": brand, "domain": C.reg_domain(url), "url": url, "vertical": (emeta or {}).get("vertical"),
                  "lang": (emeta or {}).get("lang"), "entity": (gspec or {}).get("entity") or (emeta or {}).get("entity"),
                  "level": (emeta or {}).get("level"), "geo": (emeta or {}).get("geo"),
                  "learn_level": (lmeta or {}).get("level"), "learn_geo": (lmeta or {}).get("geo"),
                  "wait": (emeta or {}).get("wait"), "full": (emeta or {}).get("full")})
        if not BS.training_allowed(url):
            r["skip"] = "brand_split refuses"
        r["n_sponsored_eval"] = sum(1 for L in (gold or {}).get("lists", []) for it in L["items"] if it["type"] == "sponsored")
        r["overrides"] = len((gspec or {}).get("overrides") or {}) + len((gspec or {}).get("add_items") or [])
        specs = {}
        if gspec:
            specs["gold"] = os.path.join(RUN, "gold", "specs", epid + ".json")
        if espec:
            specs["e"] = os.path.join(_OUT, "e_specs", lpid + ".json")
        for name in ("calib_a", "calib_b"):
            p = os.path.join(CALIB, name, "specs", brand + ".json")
            if os.path.exists(p) and epid in ((C.jload(p) or {}).get("factory") or {}).get("pages", []):
                specs[name] = p                     # a brand with two templates (otto, newegg): the spec of THIS page
        r["specs"] = specs
        r["target"] = 40 if r["n_sponsored_eval"] else 25
        rows.append(r)
    nb = Counter(r["brand"] for r in rows)
    nd = Counter(r["domain"] for r in rows)
    for r in rows:      # site key: the brand, or the host / host+vertical when a brand has two eval sites
        host = (urlparse(r["url"]).hostname or "").removeprefix("www.")
        r["site"] = r["brand"] if nb[r["brand"]] == 1 else (host if nd[r["domain"]] == 1 else f"{host}-{r['vertical']}")
    jwrite(rows, SITES)
    ok = [r for r in rows if not r.get("skip")]
    print(f"{len(rows)} sites in learn_map, {len(ok)} usable; skipped: {dict(Counter(r['skip'] for r in rows if r.get('skip')))}")
    print("specs per site:", dict(Counter(len(r["specs"]) for r in ok)), " with ads on eval1:",
          sum(1 for r in ok if r["n_sponsored_eval"]), " with overrides:", sum(1 for r in ok if r["overrides"]))
    print("verticals:", dict(Counter(r["vertical"] for r in ok)))
    print("langs:", dict(Counter(r["lang"] for r in ok)))
    print("levels:", dict(Counter(r["level"] for r in ok)), "geo:", dict(Counter(r["geo"] for r in ok)))
    for r in ok:
        print(f"{r['brand'][:14]:14s} {r['vertical'][:13]:13s} {r['lang']} sp{r['n_sponsored_eval']:<3d} {r['level']:6s} "
              f"{','.join(sorted(r['specs']))[:20]:20s} {r['url'][:80]}  ||  {r['learn_url'][:80]}")
    return rows


def sites(usable=True):
    rows = C.jload(SITES) or survey()
    return [r for r in rows if not (usable and r.get("skip"))]


# ---------------------------------------------------------------- labelling one page with every spec

def load_specs(site):
    return {name: strip_spec(C.jload(p)) for name, p in site["specs"].items() if C.jload(p)}


def materialise_doc(doc, url, spec, meta):
    import norm
    from spec import run_spec
    out = run_spec(doc, spec, url)
    for L in out["lists"]:
        for it in L["items"]:
            it["fields_norm"] = {k: norm.normalize(k, v, url) for k, v in it["fields"].items()}
            if "currency" not in it["fields"] and it["fields"].get("price"):
                cur = norm.normalize("currency", it["fields"]["price"])
                if cur and len(cur) == 3 and cur.isalpha() and cur.isupper():
                    it["fields_norm"]["currency"] = cur
    return {"page_id": meta["page_id"], "url": url, "vertical": meta.get("vertical"), "lang": meta.get("lang"),
            "entity": spec.get("entity", meta.get("entity")), **out, "notes": "", "checked": {}, "unusable": False}


NO_PERSON_VERTICALS = {"real_estate", "classifieds", "vehicles", "directory"}


def clean_fields(lab):
    """Personal data out of every field (rule 8): only the contract's field names survive (eval1 gold specs also carried
    agent, agency, phone, address, description ...); no company/author on real-estate, classifieds, vehicle and
    directory cards; then factory.scrub_pii on the text fields. -> number of values removed."""
    import norm
    import factory as F
    keep = set(norm.KIND)
    if (lab.get("vertical") or "") in NO_PERSON_VERTICALS:
        keep -= {"company", "author"}
    n = 0
    for L in lab["lists"]:
        for it in L["items"]:
            for d in (it["fields"], it.get("fields_norm") or {}):
                for k in [k for k in d if k not in keep]:
                    d.pop(k)
                    n += d is it["fields"]
    lab["pii_redacted"] = int(lab.get("pii_redacted") or 0) + F.scrub_pii(lab)
    return n


def cmd_clean(a):
    """Re-clean every written label and every disputed answer (after the field rule was added)."""
    nl = nd = 0
    for f in os.listdir(D_LAB):
        if f.endswith(".json"):
            lab = C.jload(os.path.join(D_LAB, f))
            nl += clean_fields(lab)
            jwrite(lab, os.path.join(D_LAB, f))
    for f in os.listdir(D_DIS) if os.path.isdir(D_DIS) else []:
        if f.endswith(".json"):
            d = C.jload(os.path.join(D_DIS, f))
            for lab in (d.get("answers") or {}).values():
                if lab.get("lists"):
                    lab.setdefault("url", d.get("url"))
                    nd += clean_fields(lab)
            jwrite(d, os.path.join(D_DIS, f))
    print(f"field values removed: labels {nl}, disputed answers {nd}")


def n_main(lab):
    m = [L for L in lab["lists"] if L["role"] == "main"]
    return len(m[0]["items"]) if m else 0


def same_answer(pid, A, B, D):
    """Two labels agree: the same main list (wrapper-equivalent items, in order), the same type on every item, and the
    same sponsored entries over every list (score.score_page with B as the reference)."""
    import score as S
    r = S.score_page(pid, A, D=D, gold=B, fields=set())
    return bool(r["exact_typed"] and r["sp_tp"] == r["sp_pred"] == r["sp_gold"] and r["n_gold"] >= 2), r


def fill_fields(base, others, D):
    """Fields from the base label; a field it lacks on an item comes from the same item in the other labels."""
    import score as S
    n = 0
    for L in base["lists"]:
        for it in L["items"]:
            for o in others:
                for OL in o["lists"]:
                    for oi in OL["items"]:
                        if D.same(it["lid"], oi["lid"]):
                            for k, v in oi["fields"].items():
                                if k not in it["fields"] and v not in (None, ""):
                                    it["fields"][k] = v
                                    it["fields_norm"][k] = oi["fields_norm"].get(k)
                                    n += 1
                            break
    _ = S
    return n


def cluster(names, labs, pid, D):
    """Greedy clusters of agreeing labels, in SPEC_ORDER. -> [[names]]"""
    cl = []
    for n in names:
        for c in cl:
            if same_answer(pid, labs[n], labs[c[0]], D)[0]:
                c.append(n)
                break
        else:
            cl.append([n])
    cl.sort(key=lambda c: -len(c))
    return cl


def label_page(job):
    """job: (pid, site, known_url_sets) -> result dict (no files written here except nothing; caller writes)."""
    pid, site, sub = job["pid"], job["site"], job.get("sub", SUB)
    import factory as F
    import score as S
    F.SUB = sub
    raw, meta = C.load_page(pid, sub)
    meta.setdefault("page_id", pid)
    doc = C.parse_doc(raw)
    url = meta["url"]
    specs = load_specs(site)
    labs = {}
    for name in SPEC_ORDER:
        if name in specs:
            try:
                labs[name] = materialise_doc(doc, url, specs[name], {**meta, "vertical": meta.get("vertical") or site["vertical"],
                                                                      "lang": meta.get("lang") or site["lang"]})
            except Exception as e:  # noqa
                labs[name] = {"lists": [], "error": f"{type(e).__name__}: {e}"[:200]}
    D = S.Doc(pid, sub)
    found = [n for n in labs if n_main(labs[n]) >= 2]
    res = {"pid": pid, "url": url, "n_specs": len(labs), "found": found,
           "counts": {n: n_main(l) for n, l in labs.items()},
           "sp": {n: sum(1 for L in l["lists"] for it in L["items"] if it["type"] == "sponsored") for n, l in labs.items()}}
    # main-list entry urls (for dedup against other pages of the site)
    def urls_of(l):
        m = [L for L in l["lists"] if L["role"] == "main"]
        return sorted({it["fields_norm"].get("url") or "" for it in (m[0]["items"] if m else [])} - {""})
    if len(found) < 2:
        res.update(status="disputed", why=f"only {len(found)} spec(s) find a main list of 2+ items", answers=labs)
        return res
    cl = cluster(found, labs, pid, D)
    res["clusters"] = cl
    # pairwise agreement record (for the trust numbers)
    pair = {}
    for i, a in enumerate(found):
        for b in found[i + 1:]:
            pair[f"{a}~{b}"] = same_answer(pid, labs[a], labs[b], D)[0]
    res["pairs"] = pair
    if len(cl[0]) < 2 or (len(cl) > 1 and len(cl[1]) >= len(cl[0])):
        res.update(status="disputed", why="specs disagree: " + " | ".join("+".join(c) for c in cl), answers=labs)
        return res
    if "gold" in labs and "gold" not in cl[0]:
        # tightened rule (12 Nov): on eval1 both agreements that missed the checked gold were groups without the gold
        # spec (brave: the top text ad put inside the main list against rule 5; otto: four extra sponsored types)
        res.update(status="disputed", why="the agreeing group lacks the gold spec: " + " | ".join("+".join(c) for c in cl),
                   answers=labs)
        return res
    agree = cl[0]
    base = json.loads(json.dumps(labs[agree[0]]))
    fill_fields(base, [labs[n] for n in SPEC_ORDER if n in labs and n != agree[0] and n in agree] +
                [labs[n] for n in SPEC_ORDER if n in labs and n not in agree and n == "gold"], D)
    base["pii_redacted"] = 0
    clean_fields(base)
    s_ = {"vertical": site["vertical"], "lang": site["lang"]}
    try:
        fails, warns = F.code_checks(pid, base, s_)
    except Exception as e:  # noqa
        fails, warns = [f"code_checks error {type(e).__name__}: {e}"[:200]], []
    res["warns"] = warns
    if fails:
        res.update(status="disputed", why="code_checks: " + "; ".join(fails)[:400], answers=labs)
        return res
    res.update(status="exact", label=base, agree=agree, dissent=[n for n in found if n not in agree],
               entry_urls=urls_of(base))
    return res


# ---------------------------------------------------------------- trust on the eval1 pages

def trust():
    import score as S
    out = []
    for site in sites():
        epid = site["eval_pid"]
        full_gold = C.jload(os.path.join(RUN, "gold", epid + ".json"))
        res = label_page({"pid": epid, "site": site, "sub": "pages"})
        D = S.Doc(epid, "pages")
        row = {"brand": site["brand"], "status": res["status"], "found": res["found"], "pairs": res.get("pairs", {}),
               "agree": res.get("agree"), "why": res.get("why", "")[:160]}
        labs = res.get("answers") or {}
        if res["status"] == "exact":
            row["agreed_equals_gold"] = same_answer(epid, res["label"], full_gold, D)[0]
        # each spec vs the full (checked) gold
        raw, meta = C.load_page(epid, "pages")
        doc = C.parse_doc(raw)
        for name, sp in load_specs(site).items():
            try:
                lab = materialise_doc(doc, meta["url"], sp, {**meta, "page_id": epid})
                row[f"{name}_eq_gold"] = same_answer(epid, lab, full_gold, D)[0]
            except Exception:  # noqa
                row[f"{name}_eq_gold"] = False
        _ = labs
        out.append(row)
    n = len(out)
    summ = {"pages": n,
            "e_reproduces_gold": sum(r.get("e_eq_gold", False) for r in out),
            "stripped_gold_reproduces_gold": sum(r.get("gold_eq_gold", False) for r in out),
            "gold_and_e_agree": sum(r["pairs"].get("gold~e", False) for r in out),
            "exact_by_rule": sum(r["status"] == "exact" for r in out),
            "exact_and_equals_gold": sum(bool(r.get("agreed_equals_gold")) for r in out)}
    for nm in ("calib_a", "calib_b"):
        rs = [r for r in out if f"{nm}_eq_gold" in r]
        summ[f"{nm}_reproduces_gold"] = f"{sum(r[f'{nm}_eq_gold'] for r in rs)}/{len(rs)}"
    summ["agreement_precision"] = round(summ["exact_and_equals_gold"] / max(1, summ["exact_by_rule"]), 3)
    jwrite({"summary": summ, "rows": out}, os.path.join(ROOT, "trust_eval1.json"))
    print(json.dumps(summ))
    for r in out:
        if r["status"] == "exact" and not r.get("agreed_equals_gold"):
            print("AGREED BUT NOT GOLD:", r["brand"], r["agree"])
    return summ


# ---------------------------------------------------------------- seeds: pagination, pattern links, query slots

PAGE_PARAM = re.compile(r"([?&/](?:page|p|pg|pag|pageno|pagina|seite|sayfa|strona|_pgn|cp|currentpage|pn)[=/-]?)(\d{1,3})(?=$|[&/#.])", re.I)
PAGE_KEYS = {"page", "p", "pg", "pag", "pageno", "pagina", "seite", "sayfa", "strona", "_pgn", "cp", "currentpage", "pn", "start",
             "first", "offset", "sz", "o", "s_page", "pi", "from", "b"}
NEXT_TXT = re.compile(r"^(next|next page|›|»|>|weiter|nächste( seite)?|suivant(e)?|siguiente|sonraki|następna|successiv[oa]|volgende|"
                      r"nästa|próxima|seguinte|次へ|次のページ|下一页|더보기|more|older posts?|next ›|next »)$", re.I)
SEARCH_KEYS = {"q", "k", "query", "keywords", "keyword", "search_terms", "ntt", "searchtext", "_nkw", "text", "term", "search", "kw",
               "s", "search-term", "search_value", "d", "word", "searchterm"}

Q_PRODUCT = {
    "en": ["laptop", "headphones", "running shoes", "coffee maker", "vacuum cleaner", "office chair", "air fryer", "smart watch",
           "electric toothbrush", "backpack", "gaming mouse", "winter jacket", "television", "blender", "bluetooth speaker",
           "desk lamp", "yoga mat", "phone case", "printer", "microwave", "sofa", "mattress", "car seat", "sunglasses", "kettle"],
    "de": ["laptop", "kopfhörer", "laufschuhe", "kaffeemaschine", "staubsauger", "bürostuhl", "heißluftfritteuse", "smartwatch",
           "elektrische zahnbürste", "rucksack", "gaming maus", "winterjacke", "fernseher", "mixer", "bluetooth lautsprecher",
           "schreibtischlampe", "yogamatte", "handyhülle", "drucker", "mikrowelle", "sofa", "matratze", "kindersitz", "sonnenbrille",
           "wasserkocher"],
    "fr": ["ordinateur portable", "casque", "chaussures running", "machine à café", "aspirateur", "chaise de bureau",
           "friteuse sans huile", "montre connectée", "brosse à dents électrique", "sac à dos", "souris", "doudoune", "télévision",
           "blender", "enceinte bluetooth", "lampe de bureau", "tapis de yoga", "coque iphone", "imprimante", "micro-ondes",
           "canapé", "matelas", "siège auto", "lunettes de soleil", "bouilloire"],
    "es": ["portátil", "auriculares", "zapatillas", "cafetera", "aspiradora", "silla de oficina", "freidora de aire",
           "reloj inteligente", "cepillo eléctrico", "mochila", "ratón", "chaqueta", "televisor", "batidora", "altavoz bluetooth",
           "lámpara", "esterilla yoga", "funda móvil", "impresora", "microondas", "sofá", "colchón", "silla de coche", "gafas de sol",
           "monitor"],
    "it": ["notebook", "cuffie", "scarpe running", "macchina caffè", "aspirapolvere", "sedia ufficio", "friggitrice ad aria",
           "smartwatch", "spazzolino elettrico", "zaino", "mouse", "giacca", "televisore", "frullatore", "cassa bluetooth", "lampada",
           "tappetino yoga", "cover iphone", "stampante", "microonde", "divano", "materasso", "seggiolino auto", "occhiali da sole",
           "tastiera"],
    "nl": ["laptop", "koptelefoon", "hardloopschoenen", "koffiezetapparaat", "stofzuiger", "bureaustoel", "airfryer", "smartwatch",
           "elektrische tandenborstel", "rugzak", "muis", "winterjas", "televisie", "blender", "bluetooth speaker", "bureaulamp",
           "yogamat", "telefoonhoesje", "printer", "magnetron", "bank", "matras", "autostoel", "zonnebril", "waterkoker"],
    "pl": ["laptop", "słuchawki", "buty do biegania", "ekspres do kawy", "odkurzacz", "krzesło biurowe", "frytkownica",
           "smartwatch", "szczoteczka elektryczna", "plecak", "mysz", "kurtka zimowa", "telewizor", "blender", "głośnik bluetooth",
           "lampka biurkowa", "mata do jogi", "etui", "drukarka", "mikrofalówka", "sofa", "materac", "fotelik samochodowy",
           "okulary przeciwsłoneczne", "monitor"],
    "tr": ["laptop", "kulaklık", "koşu ayakkabısı", "kahve makinesi", "süpürge", "ofis koltuğu", "airfryer", "akıllı saat",
           "diş fırçası", "sırt çantası", "mouse", "mont", "televizyon", "blender", "bluetooth hoparlör", "masa lambası", "yoga matı",
           "telefon kılıfı", "yazıcı", "mikrodalga", "koltuk takımı", "yatak", "oto koltuğu", "güneş gözlüğü", "monitör"],
    "pt": ["notebook", "fone de ouvido", "tenis de corrida", "cafeteira", "aspirador de po", "cadeira de escritorio", "air fryer",
           "smartwatch", "escova eletrica", "mochila", "mouse gamer", "jaqueta", "smart tv", "liquidificador", "caixa de som",
           "luminaria", "tapete de yoga", "capinha celular", "impressora", "micro-ondas", "sofa", "colchao", "cadeirinha carro",
           "oculos de sol", "monitor"],
    "ja": ["ノートパソコン", "ヘッドホン", "ランニングシューズ", "コーヒーメーカー", "掃除機", "オフィスチェア", "ノンフライヤー",
           "スマートウォッチ", "電動歯ブラシ", "リュック", "マウス", "ダウンジャケット", "テレビ", "ミキサー", "スピーカー", "デスクライト",
           "ヨガマット", "スマホケース", "プリンター", "電子レンジ", "ソファ", "マットレス", "チャイルドシート", "サングラス", "モニター"],
}
Q_SITE = {
    "chewy": ["dog food", "cat food", "cat litter", "dog treats", "dog toys", "cat tree", "fish tank", "bird seed", "dog leash",
              "puppy pads", "cat toys", "dog bed", "flea treatment", "hamster cage", "dog shampoo", "aquarium filter", "dog crate"],
    "homedepot": ["cordless drill", "ladder", "paint", "lawn mower", "circular saw", "toolbox", "faucet", "ceiling fan",
                  "water heater", "pressure washer", "shovel", "light bulbs", "door lock", "tile", "grill", "leaf blower"],
    "decathlon": ["tente", "velo", "chaussures running", "sac a dos", "raquette tennis", "ballon football", "trottinette",
                  "kayak", "doudoune", "tapis yoga", "gourde", "casque velo", "maillot de bain", "haltere", "skis", "short"],
    "newegg.com-shop_search": ["ssd", "graphics card", "monitor", "keyboard", "mouse", "motherboard", "power supply", "cpu cooler",
                               "ram", "router", "webcam", "laptop", "headset", "pc case", "nvme", "processor"],
    "pccomponentes": ["monitor", "teclado", "raton", "tarjeta grafica", "ssd", "portatil", "auriculares", "placa base",
                      "fuente alimentacion", "memoria ram", "router", "silla gaming", "webcam", "procesador", "disco duro"],
    "x-kom": ["słuchawki", "klawiatura", "monitor", "myszka", "karta graficzna", "dysk ssd", "laptop", "router", "kamera",
              "procesor", "pamięć ram", "zasilacz", "płyta główna", "głośniki", "drukarka"],
}
Q_JOBS = {
    "en": ["nurse", "accountant", "software engineer", "teacher", "driver", "sales", "customer service", "warehouse", "marketing",
           "electrician", "chef", "data analyst", "project manager", "receptionist", "mechanic", "cleaner", "pharmacist",
           "administrator", "engineer", "designer"],
    "de": ["python", "java", "pflege", "buchhaltung", "vertrieb", "lager", "marketing", "elektriker", "koch", "fahrer",
           "projektmanager", "verwaltung", "ingenieur", "erzieher", "kundenservice", "controlling", "personal", "einkauf",
           "mechatroniker", "designer"],
    "tr": ["yazılım", "muhasebe", "satış", "garson", "şoför", "depo", "pazarlama", "elektrik", "aşçı", "güvenlik",
           "insan kaynakları", "mühendis", "öğretmen", "hemşire", "kasiyer", "temizlik", "teknisyen", "grafik tasarım",
           "çağrı merkezi", "lojistik"],
}
Q_TRADES = {
    "en": ["plumber", "electrician", "dentist", "hairdresser", "solicitor", "garage", "accountant", "painter", "roofer",
           "locksmith", "vet", "driving school", "physiotherapist", "removals", "restaurant", "lawyer", "florist", "pharmacy"],
    "de": ["klempner", "elektriker", "zahnarzt", "friseur", "rechtsanwalt", "autowerkstatt", "steuerberater", "maler",
           "dachdecker", "schlüsseldienst", "tierarzt", "fahrschule", "physiotherapie", "umzugsunternehmen", "restaurant",
           "apotheke", "blumen", "optiker"],
}
Q_SERP = {
    "en": ["car insurance", "cheap flights", "best laptop", "buy running shoes", "hotel deals", "mortgage rates", "online degree",
           "vpn", "web hosting", "credit card", "home insurance", "meal delivery", "used cars", "phone plans", "personal loan",
           "standing desk", "electric bike", "air purifier", "noise cancelling headphones", "buy sofa", "dentist", "life insurance",
           "project management software", "crm software", "rent a car"],
    "de": ["kfz versicherung", "günstige flüge", "laptop kaufen", "laufschuhe kaufen", "hotel angebote", "baufinanzierung", "vpn",
           "webhosting", "kreditkarte", "hausratversicherung", "gebrauchtwagen", "handytarif", "kredit", "stehschreibtisch",
           "e-bike kaufen", "luftreiniger", "kopfhörer kaufen", "stromanbieter", "matratze kaufen", "sofa kaufen", "mietwagen",
           "zahnzusatzversicherung", "crm software", "rechtsschutzversicherung", "fernseher kaufen"],
}


def queries_for(site):
    if site["site"] in Q_SITE:
        return Q_SITE[site["site"]]
    v, lang = site["vertical"], site["lang"]
    if v == "serp":
        return Q_SERP.get(lang, Q_SERP["en"])
    if v == "jobs":
        return Q_JOBS.get(lang, Q_JOBS["en"])
    if v == "directory":
        return Q_TRADES.get(lang, Q_TRADES["en"])
    if v in ("shop_search", "marketplace"):
        return Q_PRODUCT.get(lang, Q_PRODUCT["en"])
    return []


def split_url(u):
    p = urlparse(u)
    segs = [s for s in p.path.split("/")]
    return p.hostname or "", segs, parse_qsl(p.query, keep_blank_values=True), p


def _affix(a, b):
    """Shared prefix / suffix of two decoded slot values."""
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    return a[:i], (a[len(a) - j:] if j else "")


def seg_class(v):
    v = unquote_plus(v or "")
    if re.fullmatch(r"\d+", v):
        return "num"
    if re.search(r"\d{6,}", v) or re.search(r"(^|[-_/])[a-z]?\d{5,}", v, re.I):
        return "id"
    return "word"


def ukey(u):
    """Identity of a URL for dedup: host + path + sorted query (only utm/click ids dropped)."""
    if not u:
        return None
    p = urlparse(u)
    q = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
               if not re.match(r"^(utm_|gclid|fbclid|_ga|srsltid)", k, re.I))
    return ((p.hostname or "").removeprefix("www.") + (re.sub(r"/+$", "", p.path) or "/") + "?" + urlencode(q)).lower()


class Template:
    """What varies between a site's two known list URLs: path slots (with a shared prefix/suffix) and query slots."""
    def __init__(self, ua, ub):
        ha, sa, qa, _ = split_url(ua)
        hb, sb, qb, _ = split_url(ub)
        self.host, self.ok = ha, ha == hb and len(sa) == len(sb)
        self.segs, self.pslots, self.qslots, self.qkeys = sa, {}, {}, []
        da, db = dict(qa), dict(qb)
        if not self.ok:
            return
        for i, (x, y) in enumerate(zip(sa, sb)):
            if x != y and not (PAGE_PARAM.search("/" + x) or PAGE_PARAM.search("/" + y)):
                xd, yd = unquote(x), unquote(y)
                pre, suf = _affix(xd, yd)
                self.pslots[i] = (pre if len(pre) >= 3 else "", suf if len(suf) >= 3 else "", xd, yd)
        for k in set(da) & set(db):
            if da[k] != db[k] and k.lower() not in PAGE_KEYS:
                self.qslots[k] = (da[k], db[k])
        self.qkeys = [k for k in da if k.lower() not in PAGE_KEYS]
        self.qa = qa

    def has_slot(self):
        return self.ok and bool(self.pslots or self.qslots)

    def matches(self, u):
        if not self.has_slot():
            return False
        h, s, q, _ = split_url(u)
        if h != self.host or len(s) != len(self.segs):
            return False
        for i, (x, y) in enumerate(zip(s, self.segs)):
            if i in self.pslots:
                pre, suf, a, b = self.pslots[i]
                x = unquote(x)
                if not x or not x.startswith(pre) or not x.endswith(suf) or len(x) < len(pre) + len(suf) + 1:
                    return False
                if seg_class(x[len(pre): len(x) - len(suf) or None]) not in (seg_class(a[len(pre): len(a) - len(suf) or None]),
                                                                            seg_class(b[len(pre): len(b) - len(suf) or None])):
                    return False         # a product id where the known pages have a category word: a detail page
            elif x != y:
                return False
        dq = dict(q)
        if any(k not in dq or not dq[k] for k in self.qslots):
            return False
        if any(k.lower() in PAGE_KEYS and dq.get(k) not in (None, "", "0", "1") for k in dq):
            return False
        return any(unquote(s[i]) not in (self.pslots[i][2], self.pslots[i][3]) for i in self.pslots) or \
            any(dq[k] not in self.qslots[k] for k in self.qslots)

    def slot_words(self, u):
        h, s, q, _ = split_url(u)
        vals = [unquote(s[i])[len(self.pslots[i][0]): len(unquote(s[i])) - len(self.pslots[i][1]) or None]
                for i in self.pslots if i < len(s)]
        vals += [v for k, v in q if k in self.qslots]
        words = []
        for v in vals:
            from urllib.parse import unquote_plus
            v = unquote_plus(v)
            words += [w for w in re.split(r"[\W_]+", v) if len(w) >= 3 and not w.isdigit()]
        return words

    def fill(self, query, path_ok=True):
        """URL with the query put into the search slot (a search-named query slot, else a word-like path slot)."""
        if not self.ok:
            return None
        sk = [k for k in self.qslots if k.lower() in SEARCH_KEYS]
        if sk:
            k = sk[0]
            q = [(kk, query if kk == k else vv) for kk, vv in self.qa if kk.lower() not in PAGE_KEYS]
            _, _, _, p = split_url(self.url_a)
            enc = urlencode(q, safe=",")
            if "%20" in p.query:
                enc = enc.replace("+", "%20")
            return urlunparse((p.scheme, p.netloc, p.path, "", enc, ""))
        if not path_ok:
            return None
        for i, (pre, suf, a, b) in self.pslots.items():
            core = a[len(pre): len(a) - len(suf) or None]
            if seg_class(core) != "word":
                continue
            raw_a = self.segs[i]
            sep = "-" if "-" in core else ("%20" if ("%20" in raw_a or " " in core) else ("+" if "+" in core else "-"))
            val = quote(query.replace(" ", "\x00")).replace("%00", sep)
            segs = list(self.segs)
            segs[i] = quote(pre) + val + quote(suf)
            _, _, _, p = split_url(self.url_a)
            q = [(kk, vv) for kk, vv in self.qa if kk.lower() not in PAGE_KEYS]
            return urlunparse((p.scheme, p.netloc, "/".join(segs), "", urlencode(q), ""))
        return None


def next_url(doc, url, specs):
    for sp in specs:
        xp = (sp.get("pagination") or {}).get("next_xpath")
        if xp:
            try:
                n = doc.xpath(xp)
                if n:
                    v = n[0] if isinstance(n[0], str) else (n[0].get((sp.get("pagination") or {}).get("attr") or "href"))
                    if v and not str(v).startswith(("javascript", "#")):
                        return urljoin(url, str(v))
            except Exception:  # noqa
                pass
    h = doc.xpath("//a[@rel='next']/@href | //link[@rel='next']/@href")
    if h:
        return urljoin(url, h[0])
    for el in doc.xpath("//a[@href]"):
        t = C.ws(el.text_content() or "") or C.ws(el.get("aria-label") or "")
        if NEXT_TXT.match(t) or re.search(r"\bnext\b|weiter|suivant|siguiente|sonraki|nächste", el.get("aria-label") or "", re.I):
            hr = el.get("href")
            if hr and not hr.startswith(("javascript", "#")):
                return urljoin(url, hr)
    return None


def page_series(url, nxt, n_more=5):
    """Pages 2.. from a page and its next link: a numeric parameter that changes (page number or offset)."""
    if not nxt:
        return []
    _, _, qa, pa = split_url(url)
    _, _, qb, pb = split_url(nxt)
    da, db = dict(qa), dict(qb)
    diff = [k for k in db if db[k] != da.get(k) and re.fullmatch(r"\d{1,5}", db[k] or "")]
    if len(diff) == 1:
        k = diff[0]
        v2 = int(db[k])
        v1 = int(da[k]) if re.fullmatch(r"\d{1,5}", da.get(k) or "") else None
        if v1 is None:
            base, step = (1, 1) if v2 == 2 else ((1 if v2 % 10 == 1 else 0), v2 - (1 if v2 % 10 == 1 else 0))
            vals = [base + step * j for j in range(1, n_more + 1)]
        else:
            step = v2 - v1
            vals = [v1 + step * j for j in range(1, n_more + 1)] if step > 0 else [v2]
        out = []
        for v in vals:
            q = [(kk, str(v) if kk == k else vv) for kk, vv in qb]
            out.append(urlunparse((pb.scheme, pb.netloc, pb.path, "", urlencode(q, safe=","), "")))
        return out
    m = PAGE_PARAM.search(pb.path + ("?" + pb.query if pb.query else ""))
    if m and pa.path != pb.path:
        n0 = int(m.group(2))
        full = nxt
        mm = PAGE_PARAM.search(full)
        if mm:
            return [full[:mm.start(2)] + str(n0 + j) + full[mm.end(2):] for j in range(0, n_more)]
    return [nxt]


def known_pages(site):
    return [(site["eval_pid"], "pages"), (site["learn_pid"], "learn_pages")]


def harvest(site, docs_urls, tpl, exclude):
    """Pattern links from stored pages: same template as the two known list URLs, not an entry of any known list."""
    out = []
    for doc, url in docs_urls:
        for h in doc.xpath("//a/@href"):
            u = urljoin(url, h.strip())
            if not u.startswith("http"):
                continue
            u = u.split("#")[0]
            cu = ukey(u)
            if cu in exclude or not tpl.matches(u):
                continue
            exclude.add(cu)
            out.append({"url": u, "kind": "link", "expect": tpl.slot_words(u)})
    return out


def seeds_for(site, specs, known_res):
    """Round-1 candidates: pagination of both known pages, pattern links in them, queries in the search slot."""
    tpl = Template(site["url"], site["learn_url"])
    tpl.url_a = site["url"]
    exclude = {ukey(site["url"]), ukey(site["learn_url"])}
    for r in known_res:
        exclude |= {ukey(u) for u in r.get("entry_urls_all", [])}
    pag, docs = [], []
    for pid, sub in known_pages(site):
        raw, meta = C.load_page(pid, sub)
        doc = C.parse_doc(raw)
        docs.append((doc, meta["url"]))
        for n, u in enumerate(page_series(meta["url"], next_url(doc, meta["url"], list(specs.values()))), 2):
            cu = ukey(u)
            if cu and cu not in exclude and C.brand_of(u) == site["brand"]:
                exclude.add(cu)
                pag.append({"url": u, "kind": "page", "page_no": n})
    links = harvest(site, docs, tpl, exclude)
    qs = []
    ql = queries_for(site)
    # a path slot takes queries only where it holds a search term (not a city: arbeitnow /jobs-in-berlin)
    path_ok = site["vertical"] in ("shop_search", "marketplace", "serp", "directory") or any(
        any(q.casefold() in v.casefold().replace("-", " ") for q in ql) for i, (pre, suf, a, b) in tpl.pslots.items()
        for v in (a[len(pre): len(a) - len(suf) or None],))
    for q in ql:
        u = tpl.fill(q, path_ok)
        if u and ukey(u) not in exclude:
            exclude.add(ukey(u))
            qs.append({"url": u, "kind": "query", "expect": [q]})
    # interleave so that a capped round still gets every kind
    order, pools = [], [pag, qs, links]
    while any(pools):
        for p in pools:
            if p:
                order.append(p.pop(0))
    return order, tpl, exclude


# ---------------------------------------------------------------- the run: fetch, label, write a site out

_FETCH_POOL = None
_LABEL_POOL = None
_PRINT = threading.Lock()


def log(*a):
    with _PRINT:
        print(now()[11:], *a, flush=True)


def fetch_rec(site, cand):
    import factory as F
    rec = {"url": cand["url"], "geo": site.get("geo"), "level": site.get("level") or "plain", "set": "factory-expand",
           "brand": site["brand"], "site": site["site"], "vertical": site["vertical"], "lang": site["lang"],
           "entity": site["entity"], "seed_kind": cand["kind"], "page_no": cand.get("page_no"), "expect": cand.get("expect")}
    try:
        pid, st, cost = F.fetch_url(rec)
    except PermissionError as e:
        return None, f"refused {e}", 0
    except Exception as e:  # noqa
        return None, f"error {type(e).__name__}: {e}"[:120], 0
    return pid, st, cost


def text_has(pid, words):
    """The page shows the requested query / category word (in its text, title or links)."""
    if not words:
        return True
    raw, meta = C.load_page(pid, SUB)
    low = raw.casefold()
    from urllib.parse import unquote_plus
    try:
        low_u = unquote_plus(low)
    except Exception:  # noqa
        low_u = low
    for w in words:
        w = w.casefold()
        parts = [p for p in re.split(r"[\s\-+]+", w) if len(p) >= 3] or [w]
        if all(p[:6] in low or p[:6] in low_u for p in parts):
            return True
    return False


def label_job(job):
    """Process-pool worker: label one page; disputed answers are saved here."""
    try:
        res = label_page(job)
    except Exception as e:  # noqa
        return {"pid": job["pid"], "status": "error", "why": f"{type(e).__name__}: {e}"[:300]}
    if res["status"] == "exact" and job.get("expect") is not None and not text_has(job["pid"], job["expect"]):
        res = {**res, "status": "rejected", "why": "page does not show the requested word " + repr(job["expect"][:2])}
    if res["status"] == "disputed":
        jwrite({"pid": res["pid"], "site": job["site"]["site"], "url": res["url"], "why": res["why"], "found": res["found"],
                "counts": res["counts"], "sp": res["sp"], "answers": res.pop("answers")}, os.path.join(D_DIS, res["pid"] + ".json"))
    res.pop("answers", None)
    return res


def drop_page(pid):
    for ext in (".html.gz", ".json"):
        try:
            os.remove(os.path.join(ROOT, "pages", pid + ext))
        except OSError:
            pass


CAP = 40


def n_sponsored(lab):
    return sum(1 for L in lab["lists"] for it in L["items"] if it["type"] == "sponsored")


AD_SHARE = 0.7


def choose_pages(info, cap=CAP):
    """info: {pid: (n_sponsored, seed kind)} -> the pids kept (at most cap). Where a site has both kinds, pages without
    ads keep at least 30% of the kept pages when there are enough of them (coordinator, 12 Nov: the model must see the
    site's no-ad pages too); the rest go to ad pages. Within each kind the seed kinds take turns."""
    if len(info) <= cap:
        return list(info)
    ads_ = [p for p, (k, _) in info.items() if k]
    rest = [p for p, (k, _) in info.items() if not k]
    n_rest = min(len(rest), max(-(-int(round((1 - AD_SHARE) * cap * 100)) // 100), cap - len(ads_)))
    n_ads = min(len(ads_), cap - n_rest)
    n_rest = min(len(rest), cap - n_ads)

    def rr(pids, n):
        by_kind, out = defaultdict(list), []
        for p in pids:
            by_kind[info[p][1]].append(p)
        while len(out) < n and any(by_kind.values()):
            for k in list(by_kind):
                if by_kind[k] and len(out) < n:
                    out.append(by_kind[k].pop(0))
        return out
    keep = set(rr(ads_, n_ads) + rr(rest, n_rest))
    return [p for p in info if p in keep]


def cmd_trim(a):
    """One-off: sites written before the cap existed are cut to CAP pages; the manifest is rewritten under its lock."""
    import factory as F
    with F.flock("expand_manifest"):
        rows = C.read_jsonl(MANIFEST)
        out = []
        for r in rows:
            if len(r["pages"]) > CAP:
                res = C.jload(os.path.join(ROOT, "results", r["site"] + ".json"))
                kinds = {x["pid"]: x.get("kind") for x in res["results"] if x.get("pid")}
                labs = {p: C.jload(os.path.join(D_LAB, p + ".json")) for p in r["pages"]}
                keep = choose_pages({p: (n_sponsored(l), kinds.get(p)) for p, l in labs.items()})
                for p in r["pages"]:
                    if p not in keep:
                        os.remove(os.path.join(D_LAB, p + ".json"))
                        drop_page(p)
                        res["results"].append({"pid": p, "status": "over_cap", "kind": kinds.get(p)})
                r["pages"] = keep
                r["n_items"] = sum(n_main(labs[p]) for p in keep)
                r["n_sponsored"] = sum(n_sponsored(labs[p]) for p in keep)
                r["has_ads"] = r["n_sponsored"] > 0
                res["summary"].update(pages=len(keep), items=r["n_items"], sponsored=r["n_sponsored"],
                                      ad_pages=sum(1 for p in keep if n_sponsored(labs[p])))
                jwrite(res, os.path.join(ROOT, "results", r["site"] + ".json"))
                print("trimmed", r["site"], len(labs), "->", len(keep))
            out.append(r)
        tmp = MANIFEST + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in out:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, MANIFEST)
    write_stats()


def site_done(key):
    """A site is finished once its results file is written (a manifest line follows only when it has exact pages)."""
    r = C.jload(os.path.join(ROOT, "results", key + ".json"))
    if not r:
        return False
    return r["summary"].get("pages", 0) == 0 or any(x.get("site") == key for x in C.read_jsonl(MANIFEST))


def run_site(site):
    import guard
    key = site["site"]
    if site_done(key):
        return {"site": key, "skipped": "already in manifest"}
    specs = load_specs(site)
    excl_items, known_counts, known_sets, known = known_facts(site, specs)
    cands, tpl, exclude = seeds_for(site, specs, known)
    min_n = max(2, int(0.34 * min(known_counts))) if known_counts else 2
    target, budget = site["target"], int(site["target"] * 2.2)
    results, exact, seen_sets, credits, tried = [], {}, list(known_sets), 0, 0
    rounds = 0
    jwrite({"site": key, "cands": cands, "min_n": min_n}, os.path.join(D_SEEDS, key + ".json"))
    return _run_loop(site, key, specs, cands, tpl, exclude, min_n, known_counts, target, budget, results, exact, seen_sets,
                     credits, tried, rounds)


def known_facts(site, specs):
    """Entry urls of the known pages by every spec (never fetched: detail links) and the known main sizes/entry sets."""
    excl_items, known_counts, known_sets = set(), [], []
    for pid, sub in known_pages(site):
        raw, meta = C.load_page(pid, sub)
        doc = C.parse_doc(raw)
        for name, sp in specs.items():
            try:
                lab = materialise_doc(doc, meta["url"], sp, {**meta, "page_id": pid})
            except Exception:  # noqa
                continue
            for L in lab["lists"]:
                for it in L["items"]:
                    if it["fields_norm"].get("url"):
                        excl_items.add(it["fields_norm"]["url"])
            m = [L for L in lab["lists"] if L["role"] == "main"]
            if name == ("gold" if sub == "pages" else "e") and m:
                known_counts.append(len(m[0]["items"]))
                known_sets.append(frozenset(it["fields_norm"].get("url") for it in m[0]["items"]) - {None})
    return excl_items, known_counts, known_sets, [{"entry_urls_all": sorted(excl_items)}]


def cmd_seeds(a):
    for site in sites():
        if a.brands and site["site"] not in a.brands.split(","):
            continue
        specs = load_specs(site)
        excl, counts, sets_, known = known_facts(site, specs)
        cands, tpl, _ = seeds_for(site, specs, known)
        k = Counter(c["kind"] for c in cands)
        ex = {kk: next((c["url"] for c in cands if c["kind"] == kk), "")[:90] for kk in k}
        print(f"{site['site'][:22]:22s} n{counts} {dict(k)} slots p{list(tpl.pslots)} q{list(tpl.qslots)}")
        for kk, u in ex.items():
            print(f"     {kk:5s} {u}")


def _run_loop(site, key, specs, cands, tpl, exclude, min_n, known_counts, target, budget, results, exact, seen_sets, credits,
              tried, rounds):
    import guard
    while cands and len(exact) < target and tried < budget and rounds < 4:
        rounds += 1
        batch = cands[: max(4, min(budget - tried, int((target - len(exact)) * 1.6) + 2))]
        cands = cands[len(batch):]
        tried += len(batch)
        futs = [(c, _FETCH_POOL.submit(fetch_rec, site, c)) for c in batch]
        fetched = []
        for c, f in futs:
            pid, st, cost = f.result()
            credits += cost
            ok = pid and st.startswith(("ok", "cached"))
            if ok and pid in exact:
                continue
            if ok:
                fetched.append((c, pid))
            else:
                results.append({"pid": pid, "url": c["url"], "kind": c["kind"], "status": "fetch_failed", "why": st[:120]})
        guard.wait_ok(label="expand label")
        jobs = [{"pid": pid, "site": site, "expect": c.get("expect") if c["kind"] in ("query", "link") else None} for c, pid in fetched]
        outs = list(_LABEL_POOL.map(label_job, jobs)) if jobs else []
        for (c, pid), res in zip(fetched, outs):
            res["kind"] = c["kind"]
            if res["status"] == "exact":
                n = n_main(res["label"])
                es = frozenset(res.get("entry_urls") or [])
                if n < min_n:
                    res["status"], res["why"] = "rejected", f"main list has {n} items, known pages have {known_counts} (detail or empty page?)"
                elif es and any(es == s for s in seen_sets):
                    res["status"], res["why"] = "rejected", "same entries as another page of the site"
                else:
                    seen_sets.append(es)
                    exact[pid] = res
            results.append({k: v for k, v in res.items() if k not in ("label",)})
            if res["status"] in ("rejected", "error"):
                drop_page(pid)
        # round 2+: pattern links and next links from the new pages
        if len(exact) < target and tried < budget:
            more = []
            for c, pid in fetched:
                try:
                    raw, meta = C.load_page(pid, SUB)
                except OSError:
                    continue
                doc = C.parse_doc(raw)
                if pid in exact or c["kind"] == "page":
                    nx = next_url(doc, meta["url"], list(specs.values()))
                    if nx and ukey(nx) not in exclude and C.brand_of(nx) == site["brand"]:
                        exclude.add(ukey(nx))
                        more.append({"url": nx, "kind": "page", "page_no": (c.get("page_no") or 1) + 1})
                more += harvest(site, [(doc, meta["url"])], tpl, exclude)
            cands = [x for x in cands] + more
    # at most CAP pages a site: ad pages first, then the seed kinds in turn
    keep = choose_pages({pid: (n_sponsored(res["label"]), res.get("kind")) for pid, res in exact.items()})
    for pid in [p for p in exact if p not in keep]:
        results.append({"pid": pid, "status": "over_cap", "kind": exact[pid].get("kind")})
        exact.pop(pid)
    # write the site out: labels first, then ONE manifest line
    pids, n_items, n_sp, ad_pages = [], 0, 0, 0
    for pid, res in exact.items():
        lab = res["label"]
        lab["provenance"] = {"source": "spec-expansion", "site": key, "specs": res["agree"], "code_checks": "pass",
                             "tile_checked": False, "dissent": res.get("dissent", []), "seed_kind": res.get("kind"),
                             "known_pages": [site["eval_pid"], site["learn_pid"]]}
        jwrite(lab, os.path.join(D_LAB, pid + ".json"))
        pids.append(pid)
        n_items += n_main(lab)
        k = sum(1 for L in lab["lists"] for it in L["items"] if it["type"] == "sponsored")
        n_sp += k
        ad_pages += k > 0
    st = Counter(r["status"] for r in results)
    rec = {"site": key, "tried": tried, "status": dict(st), "credits": credits, "pages": len(pids), "items": n_items,
           "sponsored": n_sp, "ad_pages": ad_pages, "min_n": min_n, "rounds": rounds}
    jwrite({"summary": rec, "results": results}, os.path.join(ROOT, "results", key + ".json"))
    line = {"brand": site["brand"], "domain": site["domain"], "vertical": site["vertical"], "lang": site["lang"], "pages": pids,
            "n_items": n_items, "n_sponsored": n_sp, "has_ads": n_sp > 0, "ts": now(), "site": key}
    import factory as F
    if pids:
        with F.flock("expand_manifest"):
            with open(MANIFEST, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
    log(f"DONE {key:24s} tried {tried:3d} exact {len(pids):3d} ads {ad_pages:2d}/{n_sp:3d} {dict(st)} credits {credits}")
    return rec


def cmd_run(a):
    import concurrent.futures as cf
    import guard
    global _FETCH_POOL, _LABEL_POOL
    C.ledger_totals = lambda: {"credits": 0, "usd": 0.0, "calls": 0}   # the cap is off (unlimited); skip the slow ledger scan
    os.makedirs(os.path.join(ROOT, "pages"), exist_ok=True)
    guard.wait_ok(label="expand start")
    todo = [s for s in sites() if not site_done(s["site"])]
    if a.brands:
        want = set(a.brands.split(","))
        todo = [s for s in todo if s["site"] in want or s["brand"] in want]
    todo.sort(key=lambda s: (-len(s["specs"]), -s["n_sponsored_eval"]))
    log(f"{len(todo)} sites to do")
    _FETCH_POOL = cf.ThreadPoolExecutor(a.fetch_workers)
    _LABEL_POOL = cf.ProcessPoolExecutor(a.label_workers)
    with cf.ThreadPoolExecutor(a.site_workers) as ex:
        futs = {ex.submit(run_site, s): s for s in todo}
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:  # noqa
                import traceback
                log("SITE ERROR", futs[f]["site"], type(e).__name__, str(e)[:200])
                traceback.print_exc()
            write_stats()
    _FETCH_POOL.shutdown()
    _LABEL_POOL.shutdown()
    print(json.dumps(write_stats(), ensure_ascii=False)[:2500])


# ---------------------------------------------------------------- stats

def write_stats():
    import factory as F
    rows = C.read_jsonl(MANIFEST)
    by_site, by_v, by_l, by_g = {}, {}, {}, {}
    tot = Counter()
    pair_n, pair_ok = Counter(), Counter()
    third = {"calib_a": [0, 0], "calib_b": [0, 0]}
    disputed, credits = 0, 0
    for r in rows:
        res = C.jload(os.path.join(ROOT, "results", r["site"] + ".json")) or {"summary": {}, "results": []}
        sm = res["summary"]
        credits += sm.get("credits", 0)
        ad_pages = sm.get("ad_pages", 0)
        by_site[r["site"]] = {"pages": len(r["pages"]), "items": r["n_items"], "sponsored": r["n_sponsored"], "ad_pages": ad_pages,
                              "tried": sm.get("tried"), "status": sm.get("status")}
        for d, k in ((by_v, r["vertical"]), (by_l, r["lang"]), (by_g, F.GROUPS.get(r["vertical"], "other"))):
            x = d.setdefault(k, {"sites": 0, "pages": 0, "items": 0, "sponsored": 0, "ad_pages": 0})
            x["sites"] += 1
            x["pages"] += len(r["pages"])
            x["items"] += r["n_items"]
            x["sponsored"] += r["n_sponsored"]
            x["ad_pages"] += ad_pages
        tot["pages"] += len(r["pages"])
        tot["items"] += r["n_items"]
        tot["sponsored"] += r["n_sponsored"]
        tot["ad_pages"] += ad_pages
        tot["sites_with_ads"] += r["n_sponsored"] > 0
        for x in res["results"]:
            disputed += x.get("status") == "disputed"
            for k, v in (x.get("pairs") or {}).items():
                pair_n[k] += 1
                pair_ok[k] += bool(v)
            pr = x.get("pairs") or {}
            if pr.get("gold~e") and x.get("status") in ("exact", "rejected", "disputed"):
                for nm in ("calib_a", "calib_b"):
                    if nm in (x.get("counts") or {}):
                        third[nm][0] += 1
                        third[nm][1] += bool(pr.get(f"gold~{nm}"))
    trust1 = (C.jload(os.path.join(ROOT, "trust_eval1.json")) or {}).get("summary")
    credits_all = 0
    if os.path.exists(C.LEDGER):
        for line in open(C.LEDGER, encoding="utf-8", errors="replace"):
            if '"factory-expand"' in line:
                try:
                    credits_all += int(json.loads(line).get("cost") or 0)
                except ValueError:
                    pass
    n_dis = len([f for f in os.listdir(D_DIS) if f.endswith(".json")]) if os.path.isdir(D_DIS) else 0
    st = {"updated": now(), "sites": len(rows), **dict(tot), "disputed_pages": disputed, "disputed_files": n_dis,
          "credits": credits, "credits_all_sites": credits_all,
          "rule": "exact = the largest group of agreeing specs has 2+ members, is larger than any other group and includes "
                  "the gold spec; code_checks pass; main list >= 34% of the known pages' size; query/category word on the "
                  "page; no repeated entry set; at most 40 pages a site, pages without ads keep >= 30% where available",
          "agreement_pairs": {k: f"{pair_ok[k]}/{pair_n[k]}" for k in sorted(pair_n)},
          "third_spec_agrees_when_gold_and_e_agree": {k: f"{v[1]}/{v[0]}" for k, v in third.items()},
          "trust_eval1": trust1, "by_group": by_g, "by_vertical": by_v, "by_lang": by_l, "by_site": by_site}
    jwrite(st, STATS)
    return st


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--fetch-workers", type=int, default=24)
    ap.add_argument("--label-workers", type=int, default=6)
    ap.add_argument("--site-workers", type=int, default=8)
    ap.add_argument("--brands")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
    {"survey": lambda: survey(), "trust": lambda: trust(), "run": lambda: cmd_run(a), "seeds": lambda: cmd_seeds(a),
     "trim": lambda: cmd_trim(a), "clean": lambda: cmd_clean(a), "stats": lambda: print(json.dumps(write_stats(), ensure_ascii=False)[:3000])}[a.cmd]()
