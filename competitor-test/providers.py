"""One adapter per provider: call(item) -> result dict. Configured from each provider's own docs (data/docs/).

Result: {provider, uid, ok, http, ms (end-to-end wall clock, client side), attempts, config, credits, usd (plan-held rate),
         usd_note, data (mapped to our field names), error}
Raw responses go to data/raw/<provider>/<uid>.json; a provider's own page HTML (when it returns one) to
data/html/<provider>/<uid>.html, for adjudication. Keys never leave ctlib.env(); errors pass through ctlib.redact().
Rule from scraping-lab: start from the provider's documented default; when a call fails, fix the config once from the
docs (the escalation below) and record which config produced the data.
"""
import base64
import json
import os
import re
import time

import httpx

import ctlib
import schemas

RAW = ctlib.RAW_DIR  # data/raw, or <run folder>/competitor-test/<b,c2,c3>/raw for the reruns

# $ per credit (or per call) on the plan this account holds; list prices are applied in the report.
def rate(provider):
    """$ per credit (or per call) of a provider: CT_RATE_<PROVIDER> in the environment (e.g. CT_RATE_SCRAPFLY);
    unset, 0.0: the run then records no cost for that provider."""
    try:
        return float(os.environ.get("CT_RATE_" + provider.upper(), "") or 0.0)
    except ValueError:
        return 0.0


HELD = {p: rate(p) for p in ("scrapedo", "scrapfly", "zenrows", "scrapingbee", "firecrawl", "scrapegraphai",
                             "scrapingant")}
# Zyte returns no per-request cost: an estimate from its pay-as-you-go list prices (tier 1 base + extraction per data
# type).
ZYTE_EST = {"http": (rate("zyte_http_lo") * 1000, rate("zyte_http_hi") * 1000),   # $ per 1K: CT_RATE_ZYTE_*
            "browser": (rate("zyte_browser_lo") * 1000, rate("zyte_browser_hi") * 1000)}
ZYTE_TOK = (rate("zyte_tok_in"), rate("zyte_tok_out"))  # custom attributes, text mode, $ per token in/out

_clients = {}


def http(timeout=180):
    if timeout not in _clients:
        _clients[timeout] = httpx.Client(timeout=timeout, follow_redirects=True)
    return _clients[timeout]


def save_raw(provider, uid, obj, html=None):
    os.makedirs(os.path.join(RAW, provider), exist_ok=True)
    if ctlib.GZ_PAGES:  # B/C: gzipped, on D:
        import gzip
        with gzip.open(os.path.join(RAW, provider, uid + ".json.gz"), "wt", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
    else:
        with open(os.path.join(RAW, provider, uid + ".json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False)
    if html:
        ctlib.write_text(ctlib.html_path(uid, provider), html)


def result(provider, item, **kw):
    r = {"provider": provider, "uid": item["uid"], "page_type": item["page_type"], "ok": False, "http": None, "ms": None,
         "attempts": 1, "config": None, "credits": None, "usd": 0.0, "usd_note": None, "data": {}, "error": None}
    r.update(kw)
    return r


def timed(method, url, timeout=180, **kw):
    t0 = time.time()
    try:
        resp = http(timeout).request(method, url, **kw)
        return resp, int((time.time() - t0) * 1000), None
    except httpx.HTTPError as e:
        return None, int((time.time() - t0) * 1000), ctlib.redact(f"{type(e).__name__}: {e}")


def jbody(resp):
    try:
        return resp.json()
    except ValueError:
        return {"_text": resp.text[:2000]}


# ----------------------------------------------------------------------------------------------- generic mapping

SYN = {
    "title": ["title", "name", "productname", "producttitle", "listingtitle", "propertytitle", "heading"],
    "price": ["price", "currentprice", "saleprice", "finalprice", "offerprice", "priceamount", "pricevalue", "value",
              "pricesale", "pricecurrent", "pricefinal", "askingprice", "listprice", "listingprice", "rent"],
    "currency": ["currency", "pricecurrency", "currencycode", "currencyiso"],
    "original_price": ["originalprice", "regularprice", "oldprice", "compareatprice", "wasprice", "pricebeforediscount",
                       "strikethroughprice", "previousprice", "retailprice", "msrp", "priceregular", "priceoriginal",
                       "priceold", "pricelist", "listprice"],
    "in_stock": ["instock", "availability", "available", "isavailable", "stockstatus", "stock", "availabilitystatus"],
    "brand": ["brand", "brandname", "manufacturer", "vendor"],
    "sku": ["sku", "productcode", "mpn", "model", "modelnumber", "asin", "code", "itemnumber", "partnumber", "ean",
            "gtin", "upc", "articlenumber", "reference"],
    "rating": ["rating", "averagerating", "ratingvalue", "stars", "starrating", "reviewrating", "score"],
    "review_count": ["reviewcount", "reviewscount", "ratingcount", "ratingscount", "numreviews", "numberofreviews",
                     "totalreviews", "reviews", "numberofratings"],
    "address": ["address", "fulladdress", "streetaddress", "propertyaddress", "location"],
    "bedrooms": ["bedrooms", "beds", "bedroomcount", "numbedrooms", "numberofbedrooms", "bedroomstotal"],
    "bathrooms": ["bathrooms", "baths", "bathroomcount", "numbathrooms", "numberofbathrooms", "totalbathrooms",
                  "bathroomstotal"],
    "area": ["area", "livingarea", "squarefeet", "sqft", "floorarea", "areasqft", "livingareasqft", "squarefootage",
             "interiorarea", "size", "buildingarea", "livingareasqm", "areasqm"],
    "area_unit": ["areaunit", "livingareaunit", "unit"],
    "image": ["image", "imageurl", "mainimage", "photo", "mainphoto", "thumbnail", "images"],
    "breadcrumbs": ["breadcrumbs", "breadcrumb", "categorypath", "categories"],
}


def _norm_key(k):
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def flatten(obj, prefix="", depth=0, out=None):
    out = [] if out is None else out
    if depth > 6:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            out.append((p, v, depth))
            flatten(v, p, depth + 1, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:3]):
            p = f"{prefix}.{i}"
            if isinstance(v, (dict, list)):
                flatten(v, p, depth + 1, out)
    return out


OTHER_ITEMS = re.compile(r"(?i)(related|complementary|recommend|similar|also|other|variant|swatch|upsell|cross|"
                         r"bundle|accessor|suggest|recent|nearby|comparable|agent|broker|office|schools?\b|history|"
                         r"seller|shipping|payment|breadcrumb|navigation|menu|footer|header|faq)")


def generic_map(obj, page_type):
    """Free-form JSON (site-specific names) -> our fields, by key synonyms. Paths inside groups about other things
    (related products, reviews, variants, agents, breadcrumbs ...) are skipped; then the shallowest match wins, and
    between equally deep matches the earlier synonym."""
    flat = flatten(obj)
    data = {}
    want = schemas.SCORED[page_type] + schemas.SECONDARY[page_type] + (["area_unit"] if page_type != "ecommerce_product" else [])
    for f in want:
        best = None
        for rank, syn in enumerate(SYN.get(f, [f])):
            for path, v, depth in flat:
                leaf = path.split(".")[-1]
                if leaf.isdigit():
                    leaf = path.split(".")[-2]
                if _norm_key(leaf) != syn:
                    continue
                groups = ".".join(p for p in path.split(".")[:-1] if not p.isdigit())
                if f != "breadcrumbs" and OTHER_ITEMS.search(groups):
                    continue
                if re.search(r"(?i)reviews?(_?list)?\.\d", path):
                    continue  # one customer's review, not the product
                if v in (None, "", [], {}):
                    continue
                if f == "price" and syn == "value" and "price" not in path.lower():
                    continue
                if page_type == "ecommerce_product" and f == "price" and syn == "listprice":
                    continue  # on a product page a list price is the pre-discount price
                if page_type != "ecommerce_product" and f == "original_price":
                    continue
                if isinstance(v, dict):
                    if f in ("price", "original_price") and "value" in v:
                        v = v.get("value")
                    elif f == "address":
                        v = v.get("raw") or v.get("address") or v.get("full") or ", ".join(
                            str(x) for x in v.values() if isinstance(x, (str, int)) and x)
                    elif f == "image":
                        v = v.get("url") or v.get("src")
                    elif f == "brand":
                        v = v.get("name")
                    else:
                        continue
                if isinstance(v, list) and f not in ("breadcrumbs",):
                    if f == "image" and v:
                        v = v[0] if not isinstance(v[0], dict) else (v[0].get("url") or v[0].get("src"))
                    else:
                        continue
                cand = (depth, rank, path, v)
                if best is None or cand[:2] < best[:2]:
                    best = cand
        if best is not None:
            data[f] = best[3]
            data.setdefault("_paths", {})[f] = best[2]
    if page_type == "ecommerce_product" and data.get("price") in (None, "") and data.get("original_price") not in (None, ""):
        # a site field like price_regular with no sale price next to it is the current price
        data["price"] = data.pop("original_price")
        data.setdefault("_paths", {})["price"] = data.get("_paths", {}).pop("original_price", None)
    if page_type == "ecommerce_product" and "currency" not in data and isinstance(data.get("price"), str):
        data["currency"] = data["price"]  # the normaliser reads a symbol/code out of a price string
    return data


# ----------------------------------------------------------------------------------------------- providers

def zyte(item, mode="browser"):
    """Zyte API: product data type (trained model); real estate via pageContent + customAttributes (LLM)."""
    pv = "zyte" if mode == "browser" else "zyte_http"
    auth = "Basic " + base64.b64encode((ctlib.env("ZYTE_TOKEN") + ":").encode()).decode()
    body = {"url": item["url"]}
    if item["page_type"] == "ecommerce_product":
        body["product"] = True
        if mode == "http":
            body["productOptions"] = {"extractFrom": "httpResponseBody"}
        else:
            body["browserHtml"] = True  # the AI default source is browserHtml; ask for it back to adjudicate (no extra charge)
    else:
        props = {k: v for k, v in schemas.LISTING_PROPS.items() if k != "image"}
        body["pageContent"] = True
        body["customAttributes"] = props
        if mode == "http":
            body["pageContentOptions"] = {"extractFrom": "httpResponseBody"}
        else:
            body["browserHtml"] = True
    resp, ms, err = timed("POST", "https://api.zyte.com/v1/extract", timeout=200, json=body,
                          headers={"Authorization": auth})
    if resp is None:
        return result(pv, item, ms=ms, error=err, config=mode)
    b = jbody(resp)
    html = b.pop("browserHtml", None) if isinstance(b, dict) else None
    save_raw(pv, item["uid"], {"status": resp.status_code, "headers": {k: v for k, v in resp.headers.items() if k.lower().startswith(("zyte", "x-"))}, "body": b}, html)
    lo, hi = ZYTE_EST[mode]
    usd = hi / 1000
    note = f"list estimate ${lo:.2f}-${hi:.2f}/1K (tier 1)"
    data = {}
    if resp.status_code == 200:
        if item["page_type"] == "ecommerce_product":
            p = b.get("product") or {}
            gt = [g.get("value") for g in (p.get("gtin") or []) if g.get("value")]
            data = {"title": p.get("name"), "price": p.get("price"), "currency": p.get("currency") or p.get("currencyRaw"),
                    "original_price": p.get("regularPrice"), "in_stock": p.get("availability"),
                    "brand": (p.get("brand") or {}).get("name"), "sku": p.get("sku") or p.get("mpn") or (gt[0] if gt else None),
                    "sku_alts": [x for x in [p.get("sku"), p.get("mpn")] + gt if x],
                    "rating": (p.get("aggregateRating") or {}).get("ratingValue"),
                    "review_count": (p.get("aggregateRating") or {}).get("reviewCount"),
                    "image": (p.get("mainImage") or {}).get("url"),
                    "breadcrumbs": [x.get("name") for x in (p.get("breadcrumbs") or []) if x.get("name")],
                    "_probability": (p.get("metadata") or {}).get("probability")}
        else:
            ca = b.get("customAttributes") or {}
            data = dict(ca.get("values") or {})
            md = ca.get("metadata") or {}
            ti, to = md.get("inputTokens") or 0, md.get("outputTokens") or 0
            llm = ti * ZYTE_TOK[0] + to * ZYTE_TOK[1]
            usd = hi / 1000 + llm
            note = f"list estimate: pageContent ${lo:.2f}-${hi:.2f}/1K + LLM {ti} in/{to} out tokens = ${llm:.5f}"
    ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
    return result(pv, item, ok=ok, http=resp.status_code, ms=ms, config=mode, usd=usd if resp.status_code == 200 else 0.0,
                  usd_note=note, data=data, error=None if ok else str(b)[:300])


def zyte_http(item):
    return zyte(item, "http")


def scrapfly(item):
    """Scrapfly Web Scraping API + extraction_model (product / real_estate_property)."""
    model = "product" if item["page_type"] == "ecommerce_product" else "real_estate_property"
    configs = [("default", {}), ("asp", {"asp": "true"})]
    total_ms, attempts, last, usd_all = 0, 0, None, 0.0
    for name, extra in configs:
        attempts += 1
        params = {"key": ctlib.env("SCRAPFLY_TOKEN"), "url": item["url"], "extraction_model": model, **extra}
        resp, ms, err = timed("GET", "https://api.scrapfly.io/scrape", timeout=200, params=params)
        total_ms += ms
        if resp is None:
            last = result("scrapfly", item, ms=ms, error=err, config=name, attempts=attempts)
            continue
        b = jbody(resp)
        res = (b.get("result") or {}) if isinstance(b, dict) else {}
        html = res.pop("content", None)
        cost = None
        for k, v in resp.headers.items():
            if k.lower() in ("x-scrapfly-api-cost",):
                try:
                    cost = float(v)
                except ValueError:
                    pass
        if cost is None:
            try:
                cost = float(((b.get("context") or {}).get("cost") or {}).get("total"))
            except (TypeError, ValueError):
                cost = None
        save_raw("scrapfly", item["uid"] + ("" if attempts == 1 else f".a{attempts}"),
                 {"status": resp.status_code, "cost": cost, "body": b}, html)
        ed = (res.get("extracted_data") or {}).get("data") or {}
        dq = (res.get("extracted_data") or {}).get("data_quality")
        data = {}
        if ed:
            if model == "product":
                off = (ed.get("offers") or [{}])[0] or {}
                ids = ed.get("identifiers") or {}
                codes = [ids.get(k) for k in ("sku", "mpn", "ean13", "upc", "gtin14", "gtin8", "isbn13", "isbn10") if ids.get(k)]
                ar = ed.get("aggregate_rating") or {}
                data = {"title": ed.get("name"), "price": off.get("price"), "currency": off.get("currency"),
                        "original_price": off.get("regular_price"), "in_stock": off.get("availability"),
                        "brand": ed.get("brand") if not isinstance(ed.get("brand"), dict) else ed["brand"].get("name"),
                        "sku": codes[0] if codes else None, "sku_alts": codes,
                        "rating": ar.get("rating_value"), "review_count": ar.get("review_count"),
                        "image": ed.get("main_image"),
                        "breadcrumbs": [x.get("name") for x in (ed.get("breadcrumbs") or []) if isinstance(x, dict) and x.get("name")],
                        "_quality": dq}
            else:
                tr = (ed.get("trade_info") or [{}])[0] or {}
                ad = ed.get("address") or {}
                area = ed.get("area") or {}
                rooms = ed.get("rooms") or []
                beds = [r.get("count") for r in rooms if isinstance(r, dict) and "bed" in str(r.get("room_type", "")).lower()]
                baths = [r.get("count") for r in rooms if isinstance(r, dict) and "bath" in str(r.get("room_type", "")).lower()]
                addr = ad.get("raw") or ", ".join(str(ad.get(k)) for k in ("street_address", "address_locality", "address_region",
                                                                           "postal_code") if ad.get(k))
                data = {"title": ed.get("name"), "price": tr.get("price"), "currency": tr.get("currency"),
                        "address": addr or None, "bedrooms": beds[0] if beds else None,
                        "bathrooms": sum(x for x in baths if isinstance(x, (int, float))) if baths else None,
                        "area": area.get("value"), "area_unit": area.get("unit_code") or area.get("raw"),
                        "image": ed.get("main_image"), "_quality": dq}
        ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
        usd = (cost or 0) * HELD["scrapfly"]
        usd_all += usd
        last = result("scrapfly", item, ok=ok, http=resp.status_code, ms=ms, attempts=attempts, config=name, credits=cost,
                      usd=usd, data=data, error=None if ok else (str(res.get("error") or b.get("message") or b)[:300]))
        if ok:
            break
    last["ms_total"] = total_ms
    last["usd"] = usd_all
    return last


def zenrows(item):
    """ZenRows Extract: extract=auto (product) / standard (real estate). Prepared domains only (403 REQS007 otherwise)."""
    mode = "auto" if item["page_type"] == "ecommerce_product" else "standard"
    # docs: "For JavaScript-heavy websites, add JavaScript Rendering with a short wait ... For protected websites, add
    # Premium Proxy" -> one retry with both when the default fails
    configs = [("default", {}), ("js+premium", {"js_render": "true", "wait": "3000", "premium_proxy": "true"})]
    attempts, total_ms, last, usd_all = 0, 0, None, 0.0
    for name, extra in configs:
        attempts += 1
        params = {"apikey": ctlib.env("ZENROWS_TOKEN"), "url": item["url"], "extract": mode, **extra}
        resp, ms, err = timed("GET", "https://api.zenrows.com/v1/", timeout=200, params=params)
        total_ms += ms
        if resp is None:
            last = result("zenrows", item, ms=ms, error=err, config=name, attempts=attempts)
            continue
        b = jbody(resp)
        html = b.pop("html", None) if isinstance(b, dict) else None
        cost = resp.headers.get("X-Request-Cost")
        try:
            cost = float(cost) if cost is not None else None
        except ValueError:
            cost = None
        save_raw("zenrows", item["uid"] + ("" if attempts == 1 else f".a{attempts}"),
                 {"status": resp.status_code, "cost_header": cost, "body": b}, html)
        parsed = b.get("parsed") if isinstance(b, dict) else None
        data = generic_map(parsed, item["page_type"]) if parsed else {}
        ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
        # X-Request-Cost is in USD (0.00027996 = 1 credit on this plan; 422/403 answers are not charged)
        usd = cost if cost is not None else 0.0
        credits = round(usd / HELD["zenrows"], 2)
        usd_all += usd
        last = result("zenrows", item, ok=ok, http=resp.status_code, ms=ms, attempts=attempts, config=f"{mode}/{name}",
                      credits=credits, usd=usd, data=data, error=None if ok else str(b)[:300])
        code = str(b.get("code", "")) if isinstance(b, dict) else ""
        if ok or code in ("REQS007", "REQS004"):
            break  # not prepared / not recognised: a JS retry does not change it
    last["ms_total"] = total_ms
    last["usd"] = usd_all
    return last


def scrapingbee(item):
    """ScrapingBee: ai_extract_rules (typed rules), default render_js (true); retry once with premium_proxy."""
    rules = {}
    for k, v in schemas.PROPS[item["page_type"]].items():
        t = {"string": "string", "number": "number", "integer": "number", "boolean": "boolean", "array": "list"}[v["type"]]
        rules[k] = {"type": t, "description": v["description"]}
    configs = [("default", {}), ("premium", {"premium_proxy": "true"})]
    attempts, last, usd_all = 0, None, 0.0
    for name, extra in configs:
        attempts += 1
        params = {"api_key": ctlib.env("SCRAPINGBEE_TOKEN"), "url": item["url"], "ai_extract_rules": json.dumps(rules), **extra}
        resp, ms, err = timed("GET", "https://app.scrapingbee.com/api/v1/", timeout=200, params=params)
        if resp is None:
            last = result("scrapingbee", item, ms=ms, error=err, config=name, attempts=attempts)
            continue
        b = jbody(resp)
        cost = resp.headers.get("Spb-Cost")
        try:
            cost = float(cost) if cost is not None else None
        except ValueError:
            cost = None
        save_raw("scrapingbee", item["uid"] + ("" if attempts == 1 else f".a{attempts}"),
                 {"status": resp.status_code, "cost": cost, "resolved": resp.headers.get("Spb-Resolved-Url"),
                  "initial_status": resp.headers.get("Spb-Initial-Status-Code"), "body": b})
        data = {k: b.get(k) for k in schemas.PROPS[item["page_type"]]} if resp.status_code == 200 and isinstance(b, dict) else {}
        ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
        usd = (cost or 0) * HELD["scrapingbee"]
        usd_all += usd
        last = result("scrapingbee", item, ok=ok, http=resp.status_code, ms=ms, attempts=attempts, config=name,
                      credits=cost, usd=usd, data=data, error=None if ok else str(b)[:300])
        if ok:
            break
    last["usd"] = usd_all
    return last


def firecrawl(item, main_only=True):
    """Firecrawl v2 /scrape with a json format (schema + prompt). maxAge=0: a fresh fetch, no 2-day cache.
    main_only=False is the docs' fix when the facts sit outside the main content (onlyMainContent defaults to true)."""
    fmt = {"type": "json", "schema": schemas.json_schema(item["page_type"]), "prompt": schemas.PROMPT[item["page_type"]]}
    body = {"url": item["url"], "formats": [fmt, "rawHtml"], "maxAge": 0}
    if not main_only:
        body["onlyMainContent"] = False
    resp, ms, err = timed("POST", "https://api.firecrawl.dev/v2/scrape", timeout=200, json=body,
                          headers={"Authorization": "Bearer " + ctlib.env("FIRECRAWL_TOKEN")})
    if resp is None:
        return result("firecrawl", item, ms=ms, error=err, config="json")
    b = jbody(resp)
    d = (b.get("data") or {}) if isinstance(b, dict) else {}
    html = d.pop("rawHtml", None)
    md = d.get("metadata") or {}
    cost = md.get("creditsUsed")
    save_raw("firecrawl", item["uid"] + ("" if main_only else ".a2"), {"status": resp.status_code, "body": b}, html)
    data = d.get("json") or {}
    ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
    credits = cost if cost is not None else (5 if resp.status_code == 200 else 0)
    return result("firecrawl", item, ok=ok, http=resp.status_code, ms=ms,
                  config="json+rawHtml,maxAge=0" + ("" if main_only else ",onlyMainContent=false"),
                  credits=credits, usd=credits * HELD["firecrawl"], data=data,
                  usd_note=None if cost is not None else "creditsUsed missing: 5 assumed",
                  error=None if ok else str(b)[:300])


def scrapegraphai(item):
    """ScrapeGraphAI v2 /api/extract (url + prompt + JSON schema), 5 credits per call."""
    body = {"url": item["url"], "prompt": schemas.PROMPT[item["page_type"]], "schema": schemas.json_schema(item["page_type"])}
    resp, ms, err = timed("POST", "https://v2-api.scrapegraphai.com/api/extract", timeout=200, json=body,
                          headers={"SGAI-APIKEY": ctlib.env("SCRAPEGRAPHAI_TOKEN")})
    if resp is None:
        return result("scrapegraphai", item, ms=ms, error=err, config="extract")
    b = jbody(resp)
    save_raw("scrapegraphai", item["uid"], {"status": resp.status_code, "body": b})
    data = (b.get("json") or {}) if isinstance(b, dict) else {}
    if isinstance(data, dict) and len(data) == 1 and isinstance(list(data.values())[0], dict):
        data = list(data.values())[0]
    ok = resp.status_code == 200 and isinstance(data, dict) and any(v not in (None, "", []) for v in data.values())
    credits = 5 if resp.status_code == 200 else 0
    return result("scrapegraphai", item, ok=ok, http=resp.status_code, ms=ms, config="extract", credits=credits,
                  usd=credits * HELD["scrapegraphai"], data=data if isinstance(data, dict) else {},
                  usd_note="5 credits per Extract call (docs)", error=None if ok else str(b)[:300])


def scrapingant(item):
    """ScrapingAnt /v2/extract (free-text property list; billed per characters of page markdown + output)."""
    params = {"url": item["url"], "x-api-key": ctlib.env("SCRAPINGANT_TOKEN"),
              "extract_properties": schemas.field_list_text(item["page_type"])}
    before = _ant_credits()
    resp, ms, err = timed("GET", "https://api.scrapingant.com/v2/extract", timeout=200, params=params)
    after = _ant_credits()
    if resp is None:
        return result("scrapingant", item, ms=ms, error=err, config="extract")
    b = jbody(resp)
    save_raw("scrapingant", item["uid"], {"status": resp.status_code, "credits_before": before, "credits_after": after, "body": b})
    data = generic_map(b, item["page_type"]) if resp.status_code == 200 and isinstance(b, dict) else {}
    ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
    credits = (before - after) if (before is not None and after is not None) else None
    return result("scrapingant", item, ok=ok, http=resp.status_code, ms=ms, config="extract", credits=credits,
                  usd=(credits or 0) * HELD["scrapingant"], data=data, usd_note="usage endpoint delta",
                  error=None if ok else str(b)[:300])


def _ant_credits():
    try:
        r = http(60).get("https://api.scrapingant.com/v2/usage", params={"x-api-key": ctlib.env("SCRAPINGANT_TOKEN")})
        return float(r.json().get("remained_credits"))
    except Exception:
        return None


def apify(item):
    """Apify apify/ai-web-scraper, single-page mode, prompt only (the actor takes no schema). Pay per event."""
    prompt = (schemas.PROMPT[item["page_type"]] + " Fields: " + schemas.field_list_text(item["page_type"]) +
              ". Return one JSON object with exactly these keys.")
    inp = {"startUrls": [{"url": item["url"]}], "extractionMode": "single", "prompt": prompt}
    h = {"Authorization": "Bearer " + ctlib.env("APIFY_TOKEN")}
    t0 = time.time()
    resp, ms, err = timed("POST", "https://api.apify.com/v2/acts/apify~ai-web-scraper/runs?waitForFinish=240",
                          timeout=300, json=inp, headers=h)
    if resp is None:
        return result("apify", item, ms=ms, error=err, config="single")
    run = (jbody(resp).get("data") or {})
    rid = run.get("id")
    while run.get("status") in ("READY", "RUNNING") and time.time() - t0 < 400:
        r2, _, _ = timed("GET", f"https://api.apify.com/v2/actor-runs/{rid}?waitForFinish=60", timeout=120, headers=h)
        run = (jbody(r2).get("data") or {}) if r2 is not None else run
    items = []
    if run.get("defaultDatasetId"):
        r3, _, _ = timed("GET", f"https://api.apify.com/v2/datasets/{run['defaultDatasetId']}/items?clean=true",
                         timeout=120, headers=h)
        items = jbody(r3) if r3 is not None else []
    ms = int((time.time() - t0) * 1000)
    time.sleep(5)  # pay-per-event charges land a few seconds after the run ends
    r4, _, _ = timed("GET", f"https://api.apify.com/v2/actor-runs/{rid}", timeout=60, headers=h)
    run2 = (jbody(r4).get("data") or {}) if r4 is not None else run
    usd = float(run2.get("usageTotalUsd") or 0)
    ev = run2.get("chargedEventCounts") or {}
    got = isinstance(items, list) and items and isinstance(items[0], dict) and items[0].get("data")
    ppe = 0.025 * (ev.get("scraped_page") or (1 if got else 0)) + 0.00025 * (ev.get("apify-actor-start") or 4)
    save_raw("apify", item["uid"], {"status": run.get("status"), "run_id": rid, "usageTotalUsd": usd, "events": ev,
                                    "stats": run.get("stats"), "items": items})
    src = items[0] if isinstance(items, list) and items else {}
    if isinstance(src, dict) and isinstance(src.get("data"), list) and src["data"]:
        src = src["data"][0] if isinstance(src["data"][0], dict) else src
    elif isinstance(src, dict) and isinstance(src.get("data"), dict):
        src = src["data"]
    data = generic_map(src, item["page_type"]) if src else {}
    ok = run.get("status") == "SUCCEEDED" and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
    return result("apify", item, ok=ok, http=resp.status_code, ms=ms, config="single", credits=None,
                  usd=max(usd, ppe), usd_note=f"run usage ${usd:.4f}, events {ev}", data=data,
                  error=None if ok else str(run.get("statusMessage") or items)[:300])


def scraperapi(item):
    """ScraperAPI AI Parser: GET /parse/{parser_id}?api_key&url with the per-site parser trained by scraperapi_parser.py."""
    st = ctlib.load_json(os.path.join(ctlib.DATA, "scraperapi_parser.json"), {})
    if not st.get("id") or st.get("host") != item["host"]:
        return result("scraperapi", item, error="no parser for this site", config="ai-parser")
    resp, ms, err = timed("GET", f"https://aiparser.scraperapi.com/parse/{st['id']}", timeout=200,
                          params={"api_key": ctlib.env("SCRAPERAPI_TOKEN"), "url": item["url"]})
    if resp is None:
        return result("scraperapi", item, ms=ms, error=err, config="ai-parser")
    b = jbody(resp)
    save_raw("scraperapi", item["uid"], {"status": resp.status_code, "body": b})
    src = (b.get("result") if isinstance(b, dict) else None) or {}
    if isinstance(src, list) and src:
        src = src[0]
    data = {k: src.get(k) for k in schemas.PROPS[item["page_type"]]} if isinstance(src, dict) else {}
    if not any(v not in (None, "", []) for v in data.values()) and isinstance(src, dict):
        data = generic_map(src, item["page_type"])
    ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if not k.startswith("_"))
    credits = 1 if resp.status_code == 200 else 0
    return result("scraperapi", item, ok=ok, http=resp.status_code, ms=ms, config="ai-parser v0", credits=credits,
                  usd=credits * rate("scraperapi"), usd_note="parse free + 1 standard scraping credit at the plan rate",
                  data=data, error=None if ok else str(b)[:300])


def oxylabs_probe(item):
    """Oxylabs Classic token (user:pass). Probe only: universal source without parse."""
    tok = ctlib.env("OXYLABS_TOKEN") or ""
    auth = "Basic " + base64.b64encode(tok.encode()).decode()
    resp, ms, err = timed("POST", "https://realtime.oxylabs.io/v1/queries", timeout=120,
                          json={"source": "universal", "url": item["url"]}, headers={"Authorization": auth})
    st = resp.status_code if resp is not None else None
    return result("oxylabs", item, http=st, ms=ms, error=err or (resp.text[:200] if resp is not None else None),
                  config="classic universal probe")


def decodo_probe(item):
    """Decodo legacy token on the Web Scraping API v2 (no AI mode exists now). Probe only."""
    resp, ms, err = timed("POST", "https://scraper-api.decodo.com/v2/scrape", timeout=120,
                          json={"url": item["url"]}, headers={"Authorization": "Basic " + (ctlib.env("DECODO_TOKEN") or "")})
    st = resp.status_code if resp is not None else None
    return result("decodo", item, http=st, ms=ms, error=err or (resp.text[:200] if resp is not None else None),
                  config="legacy v2 probe")


PROVIDERS = {"zyte": zyte, "zyte_http": zyte_http, "scrapfly": scrapfly, "zenrows": zenrows,
             "scrapingbee": scrapingbee, "firecrawl": firecrawl, "scrapegraphai": scrapegraphai,
             "scrapingant": scrapingant, "apify": apify, "scraperapi": scraperapi,
             "firecrawl_full": lambda item: firecrawl(item, main_only=False)}
