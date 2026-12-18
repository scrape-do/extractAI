"""Screenshot answer key: an AI model reads each page's screenshot and visible text and writes down what the page
shows for the main product. Independent of the page's markup (the task's `hidden` HTML has JSON-LD, meta tags and
itemprop removed), so it can judge both our markup-built answer key and the models. 25 Oct 2026.
  python bench/gold_label.py --tasks product_demo_v5.jsonl --out gold_demo.jsonl [--per-host 12] [--limit 300] [--workers 6]
Resumable: URLs already in --out are skipped. Every call's tokens and $ go into the output rows.
The model: any OpenAI-compatible server, POST {WRITER_BASE_URL}/chat/completions (default http://127.0.0.1:11434/v1),
WRITER_MODEL (default qwen3.5-27b), WRITER_API_KEY optional; $ per 1M tokens: WRITER_PRICE_IN / WRITER_PRICE_OUT.
"""
import argparse
import collections
import concurrent.futures
import html as htmllib
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "ai"))
sys.path.insert(0, os.path.join(ROOT, "autoparser"))
from page_shot import Shooter, image_blocks  # noqa: E402
from core.secrets_env import secret  # noqa: E402

BASE_URL = (os.environ.get("WRITER_BASE_URL") or "http://127.0.0.1:11434/v1").rstrip("/")
MODEL = os.environ.get("WRITER_MODEL") or "qwen3.5-27b"
PRICE = (float(os.environ.get("WRITER_PRICE_IN") or 0), float(os.environ.get("WRITER_PRICE_OUT") or 0))  # $/M: in, out

SYSTEM = """You build a ground-truth answer key for a web-scraping benchmark. You get a screenshot of a product page
(top of the page first, then the part below it) and the page's visible text. Write down exactly what the page SHOWS
for its MAIN product: the one the page is about, normally under the main heading next to the add-to-cart button.

Rules:
- Use only what is visible to a shopper (screenshot or visible text). Never guess a value that is not shown; use null.
- Ignore related/recommended products, recently viewed items, the cart, banners, shipping thresholds, coupons and
  instalment amounts ("4 x $25").
- price: the current price a shopper pays for the default selection, as a number (decimal point, no thousands
  separators). If a sale is shown, price is the sale price and original_price the struck-through / "was" price.
  price_text: the price exactly as displayed. If only a range or "from" price is shown, give its first number and say
  so in price_note. Prices per unit (per kg, per m2) only when nothing else is shown; say so in price_note.
- currency: ISO 4217 code of the displayed price (e.g. "€" on a German shop -> EUR, "₹" -> INR, "zł" -> PLN, "$" ->
  decide from the shop's country/language: USD, CAD, AUD, ARS, MXN...).
- in_stock: true if the main product can be bought now (add to cart enabled, "in stock"); false if shown as sold out /
  unavailable / out of stock; null if the page does not say either way.
- brand: the product's brand or manufacturer as shown on the page (a "Brand:" line, a brand link near the title, the
  brand in the title). brand_where: "label" (an explicit brand field or link), "title" (only inside the product name),
  "shop" (the page only shows the shop's own name/logo and the shop sells its own products), or "none".
- sku: a product code shown on the page (SKU, Art.-Nr., Item #, Model, Ref., Código, Артикул, EAN/UPC/GTIN, MPN),
  copied exactly; sku_label: the label printed next to it. null when no code is visible.
- rating: average star rating as shown (number); review_count: number of reviews/ratings shown; null when not shown
  (a row of empty stars with no number is null).
- title: the main product name as shown in its heading.
- page_ok: false when this is not a single-product page (category, search, error, captcha, empty render)."""

SCHEMA = {
    "type": "object",
    "properties": {
        "page_ok": {"type": "boolean"},
        "title": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "price": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "price_text": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "price_note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "original_price": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "currency": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "in_stock": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
        "brand": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "brand_where": {"type": "string", "enum": ["label", "title", "shop", "none"]},
        "sku": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "sku_label": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "rating": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "review_count": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "notes": {"type": "string"},
    },
    "required": ["page_ok", "title", "price", "price_text", "price_note", "original_price", "currency", "in_stock",
                 "brand", "brand_where", "sku", "sku_label", "rating", "review_count", "notes"],
    "additionalProperties": False,
}

SYSTEM_RE = """You build a ground-truth answer key for a web-scraping benchmark. You get a screenshot of a real-estate
listing page (top of the page first, then the part below it) and the page's visible text. Write down exactly what the page
SHOWS for its MAIN listing: the one property the page is about.

Rules:
- Use only what is visible (screenshot or visible text). Never guess a value that is not shown; use null.
- Ignore similar/nearby listings, recently viewed homes, mortgage calculators, agent ads and banners.
- price: the asking price or rent as a number (no separators); price_text exactly as displayed; currency: ISO code.
- bedrooms, bathrooms: numbers as shown (a "2.5 baths" or "2 full, 1 half" listing: give the total shown, 2.5).
- area: the floor/living area number as shown, with area_unit ("sqft", "m2", ...); not the lot size.
- address: the full street address as shown (street, city, state/region, postal code when shown).
- title: the main heading of the listing.
- page_ok: false when this is not a single-listing page (search results, error, captcha, empty render)."""

SCHEMA_RE = {
    "type": "object",
    "properties": {
        "page_ok": {"type": "boolean"},
        "title": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "price": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "price_text": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "currency": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "bedrooms": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "bathrooms": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "area": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "area_unit": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "address": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "notes": {"type": "string"},
    },
    "required": ["page_ok", "title", "price", "price_text", "currency", "bedrooms", "bathrooms", "area", "area_unit", "address", "notes"],
    "additionalProperties": False,
}
PROMPTS = {"ecommerce_product": (SYSTEM, SCHEMA, "main product"), "real_estate_listing": (SYSTEM_RE, SCHEMA_RE, "main listing")}

_DROP = re.compile(r"<(script|style|noscript|svg|template|head)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_BLOCK = re.compile(r"</?(p|div|li|ul|ol|h[1-6]|tr|td|th|table|section|article|header|footer|nav|br|dd|dt|dl|form|"
                    r"button|select)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def visible_text(html, cap=9000):
    t = _DROP.sub(" ", html or "")
    h1 = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", t, re.I | re.S)
    t = _BLOCK.sub("\n", t)
    t = htmllib.unescape(_TAG.sub(" ", t))
    lines = [re.sub(r"[ \t ]+", " ", x).strip() for x in t.split("\n")]
    t = "\n".join(x for x in lines if x)
    start = 0
    if h1:
        head = re.sub(r"\s+", " ", htmllib.unescape(_TAG.sub(" ", h1.group(1)))).strip()
        i = t.find(head[:40]) if head else -1
        start = max(0, i - 1500) if i >= 0 else 0
    return t[start:start + cap]


_local = threading.local()


def shooter():
    if getattr(_local, "sh", None) is None:
        _local.sh = Shooter(tile_h=1400, max_tiles=2, out_width=1024).__enter__()
    return _local.sh


JSON_RULE = ("\n\nAnswer with one JSON object only, no prose and no code fence, matching this JSON schema exactly "
             "(every property present; null where it has no value):\n")


def post(body, timeout=600.0, retries=4):
    """POST {BASE_URL}/chat/completions -> the answer (dict). WRITER_API_KEY, when set, goes in the Authorization
    header; 408 / 429 / 5xx and connection errors are retried."""
    key = secret("WRITER_API_KEY")
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
    data = json.dumps(body).encode("utf-8")
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(f"{BASE_URL}/chat/completions", data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if attempt < retries and (e.code in (408, 429) or e.code >= 500):
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"writer HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}") from None
        except OSError as e:
            if attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"writer connection error: {type(e).__name__}: {e}") from None


def json_text(text):
    """The JSON object in a model's answer (a code fence or words around it dropped)."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if i >= 0 and j > i else t


def label(task, page_type="ecommerce_product"):
    shot = shooter().shoot(task["hidden"], task["url"])
    if not shot["tiles"]:
        return {"url": task["url"], "error": f"render: {shot['error']}"}
    system, schema, what = PROMPTS[page_type]
    content = [{"type": "image_url", "image_url": {"url": f"data:{b['source']['media_type']};base64,{b['source']['data']}"}}
               for b in image_blocks(shot["tiles"])] + [{"type": "text", "text":
        f"URL: {task['url']}\n\nVisible text of the page (from around the main heading):\n{visible_text(task['hidden'])}\n\n"
        f"Write the answer key for the {what}."}]
    t0 = time.time()
    r = post({"model": MODEL, "max_tokens": 8000,
              "messages": [{"role": "system", "content": system + JSON_RULE + json.dumps(schema)},
                           {"role": "user", "content": content}],
              "response_format": {"type": "json_schema", "json_schema": {"name": "answer_key", "schema": schema}}})
    ch = (r.get("choices") or [{}])[0]
    u = r.get("usage") or {}
    tin, tout = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    stop = {"length": "max_tokens", "content_filter": "refusal"}.get(ch.get("finish_reason"), "end_turn")
    row = {"url": task["url"], "model": r.get("model") or MODEL, "stop": stop, "secs": round(time.time() - t0, 1),
           "cost_usd": round((tin * PRICE[0] + tout * PRICE[1]) / 1e6, 5), "tokens_in": tin, "tokens_out": tout,
           "tiles": len(shot["tiles"])}
    if stop in ("refusal", "max_tokens"):
        return {**row, "error": stop}
    return {**row, "gold": json.loads(json_text((ch.get("message") or {}).get("content")))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--type", default="ecommerce_product")
    ap.add_argument("--per-host", type=int, default=0, help="at most this many pages per host (spread over hosts)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-usd", type=float, default=30.0)
    a = ap.parse_args()
    tasks = [t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t.get("site_type") == a.type and t.get("hidden")]
    random.Random(a.seed).shuffle(tasks)
    if a.per_host:
        seen = collections.Counter()
        keep = []
        for t in tasks:
            h = re.sub(r"^www\.", "", t["url"].split("/")[2])
            if seen[h] < a.per_host:
                seen[h] += 1
                keep.append(t)
        tasks = keep
    done = set()
    if os.path.exists(a.out):
        done = {json.loads(l)["url"] for l in open(a.out, encoding="utf-8") if l.strip()}
    todo = [t for t in tasks if t["url"] not in done][: (a.limit - len(done)) if a.limit else None]
    print(f"{len(tasks)} pages selected, {len(done)} already labelled, {len(todo)} to go", flush=True)
    spent, n, lock = 0.0, 0, threading.Lock()
    with open(a.out, "a", encoding="utf-8") as out, concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        futs = {pool.submit(label, t, a.type): t for t in todo}
        for f in concurrent.futures.as_completed(futs):
            try:
                row = f.result()
            except Exception as e:
                row = {"url": futs[f]["url"], "error": f"{type(e).__name__}: {e}"[:300]}
            with lock:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                spent += row.get("cost_usd", 0)
                n += 1
                if n % 20 == 0 or "error" in row:
                    print(f"{n}/{len(todo)} ${spent:.2f}" + (f" ERROR {row['url'][:60]}: {row['error']}" if "error" in row else ""), flush=True)
                if spent >= a.max_usd:
                    print(f"STOP: spend cap ${a.max_usd} reached", flush=True)
                    for x in futs:
                        x.cancel()
                    break
    print(f"DONE {n} pages ${spent:.2f}", flush=True)


if __name__ == "__main__":
    main()
