"""Training seeds at scale (11 Nov 2026, unlimited credits): mostly custom-platform list pages, every vertical.

  python listing/seeds_scale.py  ->  OUT/seeds/train2_pages.jsonl (+ summary)
Sources:
  shops      category pages of custom-platform shops: the parent path of a product URL from earlier product corpora,
             Shopify/WooCommerce-pattern hosts left out
  news       home pages of news sites from earlier corpora (WordPress left out); their RSS feed is fetched in a
             second pass (feeds.py) and is the second label source
  jobs, real_estate, marketplaces, classifieds   search/list URLs on known sites (hand-written below)
Excluded: brands of the fresh eval set (eval2 candidates) and of the sealed phase-1 eval set, except the sponsored
marketplaces listed in SPONSORED_OK (amazon, ebay: kept for sponsored labels; the phase-1 eval is already "seen").
"""
import json
import os
import random
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

SPONSORED_OK = {"amazon", "ebay"}
QUERIES = {"en": ["laptop", "headphones", "coffee maker", "running shoes", "desk chair"],
           "de": ["laptop", "kopfhoerer", "kaffeemaschine"], "fr": ["ordinateur", "casque"], "es": ["portatil", "auriculares"],
           "it": ["portatile", "cuffie"]}
MARKETS = [  # (url template, lang); {q} = query
    ("https://www.walmart.com/search?q={q}", "en"), ("https://www.target.com/s?searchTerm={q}", "en"),
    ("https://www.etsy.com/search?q={q}", "en"), ("https://www.amazon.com/s?k={q}", "en"), ("https://www.amazon.co.uk/s?k={q}", "en"),
    ("https://www.amazon.fr/s?k={q}", "fr"), ("https://www.amazon.it/s?k={q}", "it"), ("https://www.amazon.es/s?k={q}", "es"),
    ("https://www.amazon.ca/s?k={q}", "en"), ("https://www.ebay.com/sch/i.html?_nkw={q}", "en"), ("https://www.ebay.co.uk/sch/i.html?_nkw={q}", "en"),
    ("https://www.wayfair.com/keyword.php?keyword={q}", "en"), ("https://www.kohls.com/search.jsp?search={q}", "en"),
    ("https://www.macys.com/shop/featured/{q}", "en"), ("https://www.overstock.com/search?keywords={q}", "en"),
    ("https://www.kogan.com/au/shop/?q={q}", "en"), ("https://www.catch.com.au/search?query={q}", "en"),
    ("https://www.takealot.com/all?qsearch={q}", "en"), ("https://www.real.de/item/search/?search_value={q}", "de"),
    ("https://www.mercadolibre.com.ar/jm/search?as_word={q}", "es"), ("https://www.falabella.com.co/falabella-co/search?Ntt={q}", "es"),
    ("https://www.ceneje.si/search_new.aspx?q={q}", "sl"), ("https://www.pricerunner.com/results?q={q}", "en"),
]
JOBS = [
    "https://www.indeed.com/jobs?q={q}&l=Austin", "https://uk.indeed.com/jobs?q={q}&l=London", "https://de.indeed.com/jobs?q={q}&l=Berlin",
    "https://www.ziprecruiter.com/jobs-search?search={q}", "https://www.monster.com/jobs/search?q={q}",
    "https://www.glassdoor.co.uk/Job/jobs.htm?sc.keyword={q}", "https://www.jooble.org/SearchResult?ukw={q}",
    "https://www.jobsite.co.uk/jobs/{q}", "https://www.cwjobs.co.uk/jobs/{q}", "https://www.cv-library.co.uk/{q}-jobs",
    "https://www.efinancialcareers.com/search?q={q}", "https://www.jobserve.com/gb/en/JobSearch.aspx?shid={q}",
    "https://www.simplyhired.co.uk/search?q={q}", "https://www.careerjet.co.uk/search/jobs?s={q}", "https://www.jobrapido.com/?q={q}",
    "https://www.gumtree.com/search?search_category=jobs&q={q}", "https://www.stepstone.at/jobs/{q}", "https://www.stepstone.be/jobs/{q}",
    "https://www.jobware.de/jobsuche?q={q}", "https://www.kimeta.de/search?q={q}", "https://www.yourfirm.de/suche/?q={q}",
    "https://www.meinestadt.de/deutschland/stellenangebote?words={q}", "https://www.jobboerse.arbeitsagentur.de/vamJB/stellenangeboteFinden.html?was={q}",
    "https://www.apec.fr/candidat/recherche-emploi.html/emploi?motsCles={q}", "https://www.regionsjob.com/emploi/recherche?k={q}",
    "https://www.cadremploi.fr/emploi/liste_offres?motscles={q}", "https://www.monster.fr/emploi/recherche?q={q}",
    "https://www.infojobs.net/jobsearch/search-results/list.xhtml?keyword={q}", "https://www.tecnoempleo.com/ofertas-trabajo/?te={q}",
    "https://www.indeed.es/ofertas?q={q}", "https://it.indeed.com/offerte-lavoro?q={q}", "https://www.monster.it/lavoro/cerca?q={q}",
    "https://www.kariyer.net/is-ilanlari/{q}", "https://www.yenibiris.com/is-ilanlari?q={q}", "https://www.eleman.net/is-ilanlari?q={q}",
    "https://www.nationalevacaturebank.nl/vacature/zoeken?query={q}", "https://www.werk.nl/werkzoekenden/vacatures/?zoekterm={q}",
    "https://www.pracuj.pl/praca/{q};kw", "https://www.olx.pl/praca/q-{q}/", "https://www.jobs.at/j/{q}", "https://www.jobscout24.ch/de/jobs/{q}/",
    "https://www.seek.co.nz/{q}-jobs", "https://www.jora.com/j?q={q}", "https://au.jora.com/j?q={q}", "https://www.careerone.com.au/jobs?q={q}",
    "https://www.naukrigulf.com/{q}-jobs", "https://www.jobstreet.com.my/{q}-jobs", "https://www.mycareersfuture.gov.sg/search?search={q}",
    "https://www.workopolis.com/jobsearch/find-jobs?ak={q}", "https://www.jobbank.gc.ca/jobsearch/jobsearch?searchstring={q}",
    "https://www.usajobs.gov/Search/Results?k={q}", "https://www.snagajob.com/search?q={q}", "https://www.flexjobs.com/search?search={q}",
    "https://weworkremotely.com/remote-jobs/search?term={q}", "https://remotive.com/remote-jobs?query={q}", "https://www.hireremote.io/remote-jobs?q={q}",
]
JOB_Q = ["developer", "nurse", "sales", "accountant"]
REAL = [
    "https://www.realtor.ca/", "https://www.redfin.com/city/1387/WA/Bellevue", "https://www.homes.com/seattle-wa/",
    "https://www.movoto.com/seattle-wa/", "https://www.century21.com/real-estate/seattle-wa/LCWASEATTLE/",
    "https://www.coldwellbankerhomes.com/wa/seattle/", "https://www.remax.com/homes-for-sale/wa/seattle/city/5363000",
    "https://www.compass.com/homes-for-sale/seattle-wa/", "https://www.loopnet.com/search/commercial-real-estate/seattle-wa/for-sale/",
    "https://www.zoopla.co.uk/for-sale/property/bristol/", "https://www.primelocation.com/for-sale/property/bristol/",
    "https://www.onthemarket.com/for-sale/property/bristol/", "https://www.purplebricks.co.uk/search/property-for-sale/bristol",
    "https://www.immowelt.de/suche/hamburg/wohnungen/kaufen", "https://www.immonet.de/hamburg/wohnung-kaufen.html",
    "https://www.kleinanzeigen.de/s-wohnung-kaufen/hamburg/c196l9409", "https://www.immobilo.de/mieten/wohnung/hamburg",
    "https://www.wohnungsboerse.net/Hamburg/mieten/wohnungen", "https://www.immoscout24.ch/de/immobilien/mieten/ort-basel",
    "https://www.comparis.ch/immobilien/marktplatz/basel/mieten", "https://www.willhaben.at/iad/immobilien/eigentumswohnung/wien",
    "https://www.funda.nl/zoeken/koop?selected_area=%5B%22utrecht%22%5D", "https://www.pararius.com/apartments/utrecht",
    "https://www.jaap.nl/koophuizen/utrecht/utrecht", "https://www.immoweb.be/fr/recherche/appartement/a-vendre/bruxelles/1000",
    "https://www.zimmo.be/fr/bruxelles-1000/a-vendre/", "https://www.logic-immo.com/vente-immobilier-lyon,108_99/options/groupprptypesids=1",
    "https://www.bienici.com/recherche/achat/lyon-69000", "https://www.paruvendu.fr/immobilier/vente/lyon-69000/",
    "https://www.idealista.com/venta-viviendas/valencia-valencia/", "https://www.habitaclia.com/viviendas-valencia.htm",
    "https://www.yaencontre.com/venta/pisos/valencia", "https://www.immobiliare.it/vendita-case/torino/",
    "https://www.idealista.it/vendita-case/torino-torino/", "https://www.casa.it/vendita/residenziale/torino/",
    "https://www.sahibinden.com/satilik-daire/ankara", "https://www.emlakjet.com/satilik-daire/izmir/", "https://www.hurriyetemlak.com/izmir-satilik",
    "https://www.otodom.pl/pl/wyniki/sprzedaz/mieszkanie/dolnoslaskie/wroclaw/wroclaw/wroclaw", "https://gratka.pl/nieruchomosci/mieszkania/wroclaw",
    "https://www.morizon.pl/mieszkania/wroclaw/", "https://www.reality.idnes.cz/s/prodej/byty/praha/", "https://www.bezrealitky.cz/vypis/nabidka-prodej/byt/praha",
    "https://www.hemnet.se/bostader?location_ids%5B%5D=17989", "https://www.booli.se/sok/till-salu?areaIds=1", "https://www.boligsiden.dk/by/aarhus",
    "https://www.domain.com.au/sale/melbourne-vic-3000/", "https://www.realestate.com.au/buy/in-melbourne,+vic+3000/list-1",
    "https://www.allhomes.com.au/sale/search?region=canberra", "https://www.propertyguru.com.sg/property-for-sale",
    "https://www.99.co/singapore/sale", "https://www.magicbricks.com/property-for-sale-in-pune-pppfs",
    "https://www.nobroker.in/property/sale/bangalore/", "https://www.privateproperty.co.za/for-sale/western-cape/cape-town/55",
    "https://www.property24.com/for-sale/cape-town/western-cape/432", "https://www.inmuebles24.com/departamentos-en-venta-en-ciudad-de-mexico.html",
    "https://www.portalinmobiliario.com/venta/departamento/santiago-metropolitana", "https://www.zapimoveis.com.br/venda/apartamentos/rj+rio-de-janeiro/",
]
CLASSIFIEDS = ["https://www.kijiji.ca/b-cell-phone/canada/c760l0", "https://www.gumtree.co.za/s-cellphones/v1c9035p1",
               "https://jiji.ng/mobile-phones", "https://www.dubizzle.com/dubai/mobile-phones-pdas/", "https://www.olx.com.br/celulares",
               "https://www.olx.bg/elektronika/telefoni/", "https://www.olx.ua/uk/elektronika/telefony-i-aksesuary/",
               "https://www.leboncoin.fr/recherche?category=17", "https://www.milanuncios.com/moviles/", "https://www.marktplaats.nl/l/telecommunicatie/mobiele-telefoons-apple-iphone/",
               "https://www.2dehands.be/l/telecommunicatie/", "https://www.sahibinden.com/cep-telefonu", "https://www.letgo.com/",
               "https://www.donedeal.ie/all?words=iphone", "https://www.adverts.ie/phones/", "https://www.blocket.se/annonser/hela_sverige/elektronik/telefoner_tillbehor",
               "https://www.dba.dk/mobiltelefoner-og-tilbehoer/", "https://www.tori.fi/koko_suomi/puhelimet", "https://www.avito.ma/fr/maroc/t%C3%A9l%C3%A9phones",
               "https://www.carousell.sg/categories/mobile-phones-gadgets-1091/"]


def eval_brands():
    b = {C.brand_of(r["domain"]) for r in C.jload(os.path.join(C.GOLD, "_summary.json"))["rows"]}
    b2 = {C.brand_of(r["url"]) for r in C.read_jsonl(os.path.join(C.OUT, "seeds", "eval2_candidates.jsonl"))}
    return b, b2


def main():
    rnd = random.Random(7)
    ev1, ev2 = eval_brands()
    out, seen_hosts = [], set()

    def add(url, vertical, entity, lang="", level=None, extra=None):
        b = C.brand_of(url)
        if b in ev2 or (b in ev1 and b not in SPONSORED_OK):
            return
        rec = {"url": url, "vertical": vertical, "entity": entity, "lang": lang, "set": "train2", "max_level": level or "render"}
        rec.update(extra or {})
        out.append(rec)

    # custom-platform shop category pages from product URLs
    shop_pat = re.compile(r"/products?/[^/?#]+/?$|/produkt/|/produit/|/producto/|/prodotto/|/urun/", re.I)
    cands = {}
    for fn in [os.path.join(C.RUN_ROOT, "prod", "urls_wdc_product.jsonl"), os.path.join(C.RUN_ROOT, "prod", "fetch_urls.jsonl")]:
        for line in open(fn, encoding="utf-8"):
            r = json.loads(line)
            u = r["url"]
            if shop_pat.search(u):
                continue
            p = urlparse(u)
            segs = [s for s in p.path.split("/") if s]
            if len(segs) < 2:
                continue
            parent = f"{p.scheme}://{p.hostname}/" + "/".join(segs[:-1]) + "/"
            cands.setdefault(p.hostname, parent)
    hosts = list(cands.items())
    rnd.shuffle(hosts)
    for h, u in hosts[:2600]:
        add(u, "shop_category", "product")
    # news home pages (non-WordPress) from the task corpora
    news = {}
    for fn in ["tasks_1500_v4.jsonl", "tasks_crux_dev_v4.jsonl", "tasks_crux_test_v4.jsonl"]:
        for line in open(os.path.join(C.RUN_ROOT, "data", fn), encoding="utf-8"):
            if '"news_article"' not in line[:600] and '"news_index"' not in line[:600]:
                continue
            i = line.find('"hidden"')
            r = json.loads(line[:i].rstrip(", ") + "}") if i > 0 else json.loads(line)
            p = urlparse(r["url"])
            if "wp-content" in line[:400000]:
                continue
            news.setdefault(p.hostname, f"{p.scheme}://{p.hostname}/")
    for h, u in list(news.items())[:700]:
        add(u, "news_index", "article", extra={"discover_feed": True})
    for tpl, lang in MARKETS:
        for q in QUERIES.get(lang, QUERIES["en"])[:4]:
            add(tpl.format(q=q.replace(" ", "+")), "marketplace", "product", lang, level="super+render")
    for tpl in JOBS:
        for q in JOB_Q:
            add(tpl.format(q=q), "jobs", "job", level="super+render")
    for u in REAL:
        add(u, "real_estate", "listing", level="super+render")
    for u in CLASSIFIEDS:
        add(u, "classifieds", "listing", level="super+render")
    with open(os.path.join(C.OUT, "seeds", "train2_pages.jsonl"), "w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    from collections import Counter
    print(len(out), Counter(r["vertical"] for r in out))


if __name__ == "__main__":
    main()
