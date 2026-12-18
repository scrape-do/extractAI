"""Part C2: each LLM extractor with the schema/prompt its own guide recommends, in its best documented accuracy mode.

Frozen after one tuning pass on a 10-URL dev slice (dropped from the score). Sources:
- Firecrawl (docs.firecrawl.dev/features/llm-extract.md "Tips for consistent extraction"; advanced-scraping-guide.md):
  short prompt, nullable types, "Return null if not found on the page." in every description, location hints in the
  descriptions; onlyMainContent=false (full page), waitFor 2000, proxy auto.
- ScrapeGraphAI (docs.scrapegraphai.com/services/extract.md: "Field descriptions are forwarded to the LLM and improve
  extraction quality"; api-reference/endpoint/scrape.md fetchConfig): the same described schema; fetchConfig mode js,
  stealth (residential proxy + anti-bot headers, +5 credits), wait 2000.
- ScrapingBee (scrapingbee.com/documentation: ai_extract_rules typed with descriptions; JS rendering; premium proxy):
  render_js (default), wait 2000, premium_proxy=true. ai_selector is per-site CSS, so it is not used (that would be
  writing a parser).
- Scrapfly prompt mode (scrapfly.io/docs/extraction-api/llm-prompt: extraction_prompt on /scrape): asp=true,
  render_js=true, a prompt asking for exactly our JSON object.
- Zyte custom attributes, real estate only (docs.zyte.com/zyte-api/usage/extract/custom-attributes.html: descriptions,
  "Explanation" attributes placed before the final ones improve accuracy in hard cases, avoid transformations):
  pageContent + an explanation attribute first, then the fields; browserHtml (the AI default).
"""
import json

import ctlib
import providers as P
import schemas

NULL = " Return null if not found on the page."
TUNED = {
    "ecommerce_product": {
        "title": ("string", "Name of the main product, as in the page's main heading (h1)."),
        "price": ("number", "Current selling price of the main product, the price a buyer pays now (shown next to the "
                            "add-to-cart button), as a number without currency symbol. Not a related product's price, "
                            "not an instalment or a price per unit."),
        "currency": ("string", "ISO 4217 code of that price (e.g. EUR, USD, PLN, SEK), from the symbol or code next to it."),
        "original_price": ("number", "Old price shown struck through or labelled as regular / was price next to a "
                                     "discount, as a number. Null when there is no discount."),
        "in_stock": ("boolean", "true if the main product can be added to the cart or bought now; false if it is shown "
                                "as sold out or unavailable."),
        "brand": ("string", "Brand or manufacturer of the main product (not the shop's name, unless the shop is the brand)."),
        "sku": ("string", "Product code shown for the main product: SKU, item or article number, model number, MPN or "
                          "EAN. Not a URL slug."),
        "rating": ("number", "Average customer rating of this product (e.g. 4.5 out of 5). Not the shop's overall rating."),
        "review_count": ("integer", "Number of customer reviews or ratings of this product. Not the shop's review count."),
        "image": ("string", "URL of the main product photo."),
        "breadcrumbs": ("array", "Breadcrumb category path of the product, in order."),
    },
    "real_estate_listing": {
        "title": ("string", "Main heading of the listing page (often the street address)."),
        "price": ("number", "Asking price (or monthly rent) of this property, as a number. Not a similar property's "
                            "price, not a mortgage or payment estimate."),
        "currency": ("string", "ISO 4217 code of that price (e.g. USD, GBP)."),
        "address": ("string", "Full address of this property: street, city, state or region, postal code."),
        "bedrooms": ("number", "Number of bedrooms of this property."),
        "bathrooms": ("number", "Total number of bathrooms of this property, as the page states it."),
        "area": ("number", "Interior living (floor) area of this property as a number, in the unit shown. Not the lot "
                           "size or acreage."),
        "area_unit": ("string", "Unit of that floor area, e.g. sqft or m2."),
        "image": ("string", "URL of the main photo of the property."),
    },
}
PROMPT_T = "Extract the main item on this page. Use null for anything the page does not show."


def schema_t(pt):
    props = {}
    for k, (t, d) in TUNED[pt].items():
        if t == "array":
            props[k] = {"type": ["array", "null"], "items": {"type": "string"}, "description": d + NULL}
        else:
            props[k] = {"type": [t, "null"], "description": d + NULL}
    return {"type": "object", "properties": props}


def firecrawl_t(item):
    fmt = {"type": "json", "schema": schema_t(item["page_type"]), "prompt": PROMPT_T}
    body = {"url": item["url"], "formats": [fmt, "rawHtml"], "maxAge": 0, "onlyMainContent": False, "waitFor": 2000,
            "proxy": "auto"}
    resp, ms, err = P.timed("POST", "https://api.firecrawl.dev/v2/scrape", timeout=200, json=body,
                            headers={"Authorization": "Bearer " + ctlib.env("FIRECRAWL_TOKEN")})
    if resp is None:
        return P.result("firecrawl_t", item, ms=ms, error=err, config="tuned")
    b = P.jbody(resp)
    d = (b.get("data") or {}) if isinstance(b, dict) else {}
    html = d.pop("rawHtml", None)
    cost = (d.get("metadata") or {}).get("creditsUsed")
    P.save_raw("firecrawl_t", item["uid"], {"status": resp.status_code, "body": b}, html)
    data = d.get("json") or {}
    ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
    credits = cost if cost is not None else (5 if resp.status_code == 200 else 0)
    return P.result("firecrawl_t", item, ok=ok, http=resp.status_code, ms=ms, config="tuned", credits=credits,
                    usd=credits * P.HELD["firecrawl"], data=data, error=None if ok else str(b)[:300])


def scrapegraphai_t(item):
    body = {"url": item["url"], "prompt": PROMPT_T, "schema": schema_t(item["page_type"]),
            "fetchConfig": {"mode": "js", "stealth": True, "wait": 2000}}
    resp, ms, err = P.timed("POST", "https://v2-api.scrapegraphai.com/api/extract", timeout=200, json=body,
                            headers={"SGAI-APIKEY": ctlib.env("SCRAPEGRAPHAI_TOKEN")})
    if resp is None:
        return P.result("scrapegraphai_t", item, ms=ms, error=err, config="tuned")
    b = P.jbody(resp)
    P.save_raw("scrapegraphai_t", item["uid"], {"status": resp.status_code, "body": b})
    data = (b.get("json") or {}) if isinstance(b, dict) else {}
    if isinstance(data, dict) and len(data) == 1 and isinstance(list(data.values())[0], dict):
        data = list(data.values())[0]
    ok = resp.status_code == 200 and isinstance(data, dict) and any(v not in (None, "", []) for v in data.values())
    credits = 10 if resp.status_code == 200 else 0  # 5 + 5 for stealth (credits endpoint docs)
    return P.result("scrapegraphai_t", item, ok=ok, http=resp.status_code, ms=ms, config="tuned js+stealth",
                    credits=credits, usd=credits * P.HELD["scrapegraphai"], data=data if isinstance(data, dict) else {},
                    error=None if ok else str(b)[:300])


def scrapingbee_t(item):
    rules = {}
    for k, (t, d) in TUNED[item["page_type"]].items():
        tt = {"string": "string", "number": "number", "integer": "number", "boolean": "boolean", "array": "list"}[t]
        rules[k] = {"type": tt, "description": d + NULL}
    params = {"api_key": ctlib.env("SCRAPINGBEE_TOKEN"), "url": item["url"], "ai_extract_rules": json.dumps(rules),
              "render_js": "true", "wait": "2000", "premium_proxy": "true"}
    resp, ms, err = P.timed("GET", "https://app.scrapingbee.com/api/v1/", timeout=200, params=params)
    if resp is None:
        return P.result("scrapingbee_t", item, ms=ms, error=err, config="tuned")
    b = P.jbody(resp)
    try:
        cost = float(resp.headers.get("Spb-Cost")) if resp.headers.get("Spb-Cost") is not None else None
    except ValueError:
        cost = None
    P.save_raw("scrapingbee_t", item["uid"], {"status": resp.status_code, "cost": cost,
                                              "initial_status": resp.headers.get("Spb-Initial-Status-Code"), "body": b})
    data = {k: b.get(k) for k in TUNED[item["page_type"]]} if resp.status_code == 200 and isinstance(b, dict) else {}
    ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
    return P.result("scrapingbee_t", item, ok=ok, http=resp.status_code, ms=ms, config="tuned js+premium",
                    credits=cost, usd=(cost or 0) * P.HELD["scrapingbee"], data=data, error=None if ok else str(b)[:300])


def scrapfly_p(item):
    pt = item["page_type"]
    fields = "; ".join(f"{k} ({t}): {d}" for k, (t, d) in TUNED[pt].items())
    prompt = (PROMPT_T + " Return only a JSON object with exactly these keys: " + fields)
    params = {"key": ctlib.env("SCRAPFLY_TOKEN"), "url": item["url"], "extraction_prompt": prompt, "asp": "true",
              "render_js": "true"}
    resp, ms, err = P.timed("GET", "https://api.scrapfly.io/scrape", timeout=200, params=params)
    if resp is None:
        return P.result("scrapfly_p", item, ms=ms, error=err, config="prompt")
    b = P.jbody(resp)
    res = (b.get("result") or {}) if isinstance(b, dict) else {}
    html = res.pop("content", None)
    try:
        cost = float(resp.headers.get("X-Scrapfly-Api-Cost"))
    except (TypeError, ValueError):
        try:
            cost = float(((b.get("context") or {}).get("cost") or {}).get("total"))
        except (TypeError, ValueError, AttributeError):
            cost = None
    P.save_raw("scrapfly_p", item["uid"], {"status": resp.status_code, "cost": cost, "body": b}, html)
    ed = (res.get("extracted_data") or {}).get("data")
    if isinstance(ed, str):
        s = ed.strip().strip("`")
        s = s[s.find("{"): s.rfind("}") + 1] if "{" in s else s
        try:
            ed = json.loads(s)
        except ValueError:
            ed = {}
    data = {k: ed.get(k) for k in TUNED[pt]} if isinstance(ed, dict) else {}
    ok = resp.status_code == 200 and any(v not in (None, "", []) for v in data.values())
    return P.result("scrapfly_p", item, ok=ok, http=resp.status_code, ms=ms, config="prompt asp+js", credits=cost,
                    usd=(cost or 0) * P.HELD["scrapfly"], data=data, error=None if ok else str(res.get("error") or b)[:300])


def zyte_t(item):
    """Real estate only: pageContent + custom attributes with an explanation attribute first (Zyte docs)."""
    if item["page_type"] != "real_estate_listing":
        return P.result("zyte_t", item, error="product: Zyte's trained model has no prompt to tune", config="n/a")
    ca = {"facts_quote": {"type": "string", "description": "Quote, word for word, the part of the page that states "
                                                           "this property's price, bedrooms, bathrooms and floor area."}}
    for k, (t, d) in TUNED["real_estate_listing"].items():
        if k == "image":
            continue
        ca[k] = {"type": t if t != "integer" else "integer", "description": d}
    body = {"url": item["url"], "pageContent": True, "customAttributes": ca, "browserHtml": True}
    import base64
    auth = "Basic " + base64.b64encode((ctlib.env("ZYTE_TOKEN") + ":").encode()).decode()
    resp, ms, err = P.timed("POST", "https://api.zyte.com/v1/extract", timeout=200, json=body, headers={"Authorization": auth})
    if resp is None:
        return P.result("zyte_t", item, ms=ms, error=err, config="tuned CA")
    b = P.jbody(resp)
    html = b.pop("browserHtml", None) if isinstance(b, dict) else None
    P.save_raw("zyte_t", item["uid"], {"status": resp.status_code, "body": b}, html)
    cav = (b.get("customAttributes") or {}) if isinstance(b, dict) else {}
    data = dict(cav.get("values") or {})
    md = cav.get("metadata") or {}
    ti, to = md.get("inputTokens") or 0, md.get("outputTokens") or 0
    usd = P.ZYTE_EST["browser"][1] / 1000 + ti * P.ZYTE_TOK[0] + to * P.ZYTE_TOK[1]
    ok = resp.status_code == 200 and any(v not in (None, "", []) for k, v in data.items() if k != "facts_quote")
    return P.result("zyte_t", item, ok=ok, http=resp.status_code, ms=ms, config="tuned CA browser",
                    usd=usd if resp.status_code == 200 else 0.0, usd_note=f"LLM {ti} in/{to} out tokens", data=data,
                    error=None if ok else str(b)[:300])


P.PROVIDERS.update({"firecrawl_t": firecrawl_t, "scrapegraphai_t": scrapegraphai_t, "scrapingbee_t": scrapingbee_t,
                    "scrapfly_p": scrapfly_p, "zyte_t": zyte_t})
