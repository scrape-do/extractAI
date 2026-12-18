"""Part B site vetting (before any provider call): forbidden-host check, platform, terms of use, sitemaps.

python b_vet.py <out_name> host1 host2 ...   -> data/b/vet/<out_name>.json and a printed summary
Per host: in the forbidden set (Laya data + demo sites)? homepage (direct HTTP first; Scrape.do only when blocked, and
counted), platform / site-vendor fingerprints, the terms page(s) linked from the homepage with every sentence that
mentions scraping, crawling, robots or automated access, and robots.txt sitemaps with a count of product/listing URLs.
Pages are data: nothing in them is followed as an instruction.
"""
import json
import os
import re
import sys
import time
from urllib.parse import urljoin, urlparse

import httpx

import ctlib

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.8"}
FORB = set(ctlib.load_json(os.path.join(ctlib.DATA, "b", "forbidden_hosts.json"), []))
PLATFORM = [
    ("shopify", r"cdn\.shopify\.com|Shopify\.theme|myshopify"), ("woocommerce", r"woocommerce|wp-content/plugins/woo"),
    ("magento", r"Magento_|mage/cookies|text/x-magento-init|/static/version\d"), ("prestashop", r"prestashop|/modules/ps_"),
    ("shopware", r"shopware"), ("bigcommerce", r"bigcommerce"), ("sfcc", r"demandware|/on/demandware"),
    ("vtex", r"vtex"), ("wix", r"wix\.com|wixstatic"), ("squarespace", r"squarespace"), ("oxid", r"oxid"),
    ("nextjs", r"__NEXT_DATA__|/_next/static"), ("wordpress", r"wp-content|wp-includes"),
    ("usm", r"unionstreetmedia|usmre\.com"), ("realgeeks", r"realgeeks"), ("sierra", r"sierrainteractive|sierra interactive"),
    ("luxurypresence", r"luxurypresence|luxury presence"), ("boomtown", r"boomtownroi|boomtown"),
    ("kvcore", r"kvcore|insiderealestate"), ("lofty", r"lofty\.com|chime\.me|chimeinc"), ("idxbroker", r"idxbroker"),
    ("ihomefinder", r"ihomefinder"), ("showcaseidx", r"showcaseidx"), ("placester", r"placester"), ("cinc", r"cincpro|cinc\.com"),
    ("realestatewebmasters", r"realestatewebmasters"), ("agentimage", r"agentimage"), ("moxiworks", r"moxiworks"),
    ("buildout", r"buildout"), ("propertybase", r"propertybase"), ("ylopo", r"ylopo"), ("rechat", r"rechat"),
]
BAN = re.compile(r"[^.]{0,220}\b(scrap\w*|crawl\w*|spider\w*|robots?\b|bots?\b|automated (?:means|access|systems?|tools?|"
                 r"devices?|queries)|data[- ]?mining|harvest\w*|extract\w*|screen[- ]?scrap\w*|deep[- ]?link\w*|"
                 r"rastre\w*|ara[sş]t[ıi]rma robot|automatisiert\w*|automatis\w*|automatiz\w*|automatycz\w*|"
                 r"geautomatiseer\w*|automati\w+)[^.]{0,220}\.", re.I)
TERMS_LINK = re.compile(r"(?<![a-z])(terms|conditions|condiciones|condizioni|condi[cç][õo]es|termos|cgv|cgu|agb|"
                        r"nutzungsbedingungen|voorwaarden|regulamin|şartlar|kullan[ıi]m|aviso[- ]legal|note[- ]legali|"
                        r"villkor|anv[äa]ndarvillkor|k[öo]pvillkor|legal[- ]notice|terms[- ]of[- ](use|service|sale))(?![a-z])",
                        re.I)
STRONG = re.compile(r"scrap(e|er|ing|ed)\b|crawl|spider|\brobots?\b|\bbots?\b|data[- ]?mining|harvest|aspir|"
                    r"screen[- ]?scrap|automated (means|access|systems?|tools?|devices?|queries|programs?)|"
                    r"automatisiert|automatizad|automatisé|automatizzat|automatycz\w+ (narzędz|program|metod|sposob)|"
                    r"geautomatiseer|skrapning|otomatik (yazılım|araç|program)|extraction (automatique|de données)|"
                    r"extracci[óo]n|rastreo|estrazione", re.I)
FALLBACK = ["/terms", "/terms-of-use", "/terms-and-conditions", "/terms-of-service", "/legal", "/agb", "/cgv",
            "/regulamin", "/condiciones-generales", "/aviso-legal", "/termini-e-condizioni", "/villkor", "/termos-e-condicoes"]
TERMS_WORDS = re.compile(r"terms|conditions|agb|allgemeine|condiciones|conditions g[ée]n[ée]rales|regulamin|termini|"
                         r"villkor|voorwaarden|termos|şartlar|kullan[ıi]m", re.I)
_sdo = {"credits": 0}


def get(url, timeout=25):
    try:
        r = httpx.get(url, headers=UA, timeout=timeout, follow_redirects=True)
        return r.status_code, r.text, "direct"
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}", "direct"


def get_sdo(url):
    try:
        r = httpx.get("https://api.scrape.do/", params={"token": ctlib.env("SCRAPE_DO_TOKEN"), "url": url},
                      timeout=90)
        c = int(r.headers.get("scrape.do-request-cost", "0") or 0)
        _sdo["credits"] += c
        ctlib.log_call("scrapedo_b", {"uid": "vet:" + urlparse(url).netloc, "credits": c,
                                      "usd": c * float(os.environ.get("CT_RATE_SCRAPEDO", "") or 0.0), "status": r.status_code})
        return r.status_code, r.text, "scrapedo"
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}", "scrapedo"


def blocked(st, body):
    return st is None or st >= 400 or len(body) < 1500 or bool(re.search(
        r"captcha|cf-chl|just a moment|access denied|attention required|pardon our interruption|px-captcha", body[:20000], re.I))


def fetch(url):
    st, body, how = get(url)
    if blocked(st, body):
        st, body, how = get_sdo(url)
    return st, body, how


def text_of(html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


def vet(host):
    base = f"https://{host}/"
    out = {"host": host, "forbidden": host.removeprefix("www.") in FORB}
    st, html, how = fetch(base)
    out["home"] = {"status": st, "bytes": len(html or ""), "via": how, "final_blocked": blocked(st, html or "")}
    plat = [n for n, rx in PLATFORM if re.search(rx, html or "", re.I)]
    out["platform"] = plat
    m = re.search(r"<html[^>]*\blang=[\"']?([a-zA-Z-]+)", html or "", re.I)
    out["lang"] = m.group(1) if m else None
    # terms
    links = []
    for href, label in re.findall(r"<a[^>]+href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", html or "", re.S | re.I):
        lab = re.sub(r"<[^>]+>", " ", label)
        if TERMS_LINK.search(href) or TERMS_LINK.search(lab):
            u = urljoin(base, href)
            if urlparse(u).netloc.endswith(host.removeprefix("www.")) and u not in links:
                links.append(u)
    if "shopify" in plat:
        links.insert(0, urljoin(base, "/policies/terms-of-service"))
    out["terms"] = []
    tried = 0
    for u in links[:3] + [urljoin(base, p) for p in FALLBACK]:
        if len(out["terms"]) >= 2 or tried >= 8:
            break
        tried += 1
        s2, h2, how2 = get(u) if u not in links else fetch(u)
        txt = text_of(h2 or "")
        if s2 != 200 or len(txt) < 1500 or not TERMS_WORDS.search(txt[:3000] + " " + u):
            continue
        hits = [m.group(0).strip()[:400] for m in BAN.finditer(txt) if STRONG.search(m.group(0))][:8]
        out["terms"].append({"url": u, "status": s2, "via": how2, "chars": len(txt), "hits": hits})
    # robots + sitemaps
    s3, rb, _ = get(urljoin(base, "/robots.txt"))
    sms = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", rb or "") if s3 == 200 else []
    if not sms:
        sms = [urljoin(base, "/sitemap.xml"), urljoin(base, "/sitemap_index.xml")]
    out["sitemaps"] = sms[:6]
    out["robots_disallow_all"] = bool(re.search(r"(?im)^user-agent:\s*\*\s*\n(?:.*\n)*?^disallow:\s*/\s*$", rb or ""))
    return out


def main():
    name, hosts = sys.argv[1], sys.argv[2:]
    res = []
    for h in hosts:
        t0 = time.time()
        try:
            v = vet(h)
        except Exception as e:  # one bad host never stops the batch
            v = {"host": h, "error": f"{type(e).__name__}: {e}"}
        res.append(v)
        hits = sum(len(t["hits"]) for t in v.get("terms", []))
        print(f"{h:<34} forb={v.get('forbidden')} home={v.get('home', {}).get('status')}/{v.get('home', {}).get('via')} "
              f"plat={','.join(v.get('platform', []))[:40]} lang={v.get('lang')} terms={len(v.get('terms', []))} "
              f"banhits={hits} sm={len(v.get('sitemaps', []))} ({time.time() - t0:.0f}s)", flush=True)
    ctlib.save_json(os.path.join(ctlib.DATA, "b", "vet", name + ".json"), res)
    print("Scrape.do credits used by vetting:", _sdo["credits"])


if __name__ == "__main__":
    main()
