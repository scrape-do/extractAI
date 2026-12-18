"""Per-domain parsers written by an AI model (the writer) from reduced HTML + screenshots, then checked by the
model on outlined screenshots.
  python flywheel/parsers.py run --hosts a,b [--threads 3]
Per shop (state in data/shops/<host>/):
  1. write   5 pages: screenshot tiles + reduced HTML -> spec + the values the writer reads on each page ("observed")
  2. self    the spec runs on those 5 pages; mismatches with the writer's own reading -> one fix (same conversation)
  3. verify  4 held-out pages: outlined screenshots + parser values -> per field ok/wrong/missing/na + correct value
  4. fix     when the verifier found errors: one more fix (same conversation), then the final spec runs on all pages
Labels = the final spec's output on every page (data/shops/<host>/parser_labels.json).
"""
import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
import runtime  # noqa: E402
import reduce as hreduce  # noqa: E402
from page_shot import Shooter  # noqa: E402  (scrape-ai/ai, read-only use)
from candidates import Page  # noqa: E402

FIELDS = ["title", "price", "original_price", "currency", "in_stock", "brand", "sku", "image", "description"]
KINDS = {"title": "title", "price": "price", "original_price": "price", "currency": "currency", "in_stock": "bool",
         "brand": "org", "sku": "code", "image": "image", "description": "text"}
N_WRITE, N_VERIFY = 5, 4
PARSER_PHASE_CAP = 11.0  # leave room for the referee

FIELD_DEFS = """Field definitions (the same for every page; this is what "correct" means):
- title: the product's name as shown in the main heading of the product (usually the h1), without a shop-name suffix.
- price: the current selling price a shopper pays for the product as displayed (default/selected variant), near the
  title / add-to-cart. When a sale is shown, the sale price. Text such as "1.299,00 EUR" or "$12.50".
- original_price: the old / list / struck-through ("was", "UVP", "statt") price shown next to the price; null when
  the page shows none.
- currency: ISO 4217 code of the displayed price (EUR, USD, TRY, CZK, JPY, TWD, AUD, CAD, GBP ...).
- in_stock: true when the page offers the product for purchase (an enabled add-to-cart / "in stock" / "available"),
  false when it says sold out / out of stock / unavailable; null when the page gives no signal.
- brand: the product's brand or manufacturer as the page presents it (a brand label, logo link or "Brand:/Marke:/
  Marka:/Hersteller:" row). For a shop that sells only its own products the shop's name is the brand. For a reseller
  of other makers' products, the shop's own name is NOT the brand. null when the page names no brand.
- sku: the product code the page shows (labelled SKU, Art.-Nr., Artikelnummer, Item #, Product code, Model, MPN, EAN,
  Ürün Kodu, Stok Kodu, Kód, 品番, 型號 ...). null when the page shows no code.
- image: the URL of the main product photo (the first / large image of the product gallery).
- description: the product's description text (its first sentences), not the shop's boilerplate."""

RUNTIME = """Parser runtime semantics (exact):
- Per field: try each `xpath` in order, then each `css`; the first selector that yields a non-empty value wins.
- A value is the element's text (whitespace collapsed), or the attribute named by `attr` (e.g. "content" for <meta>,
  "src" / "data-src" for <img>, "href" for <a>). An XPath may also select an attribute or text() directly.
- `regex` (optional, case-insensitive) is applied to each value; group 1 (or the whole match) of the first match wins.
- The value is normalised by `kind`: price -> number (+ currency read from the symbol or code in the same text, so
  select the element whose text holds the price as shown, e.g. "1.299,00 EUR"; do not pre-strip symbols);
  currency -> ISO code from a symbol or code in the text; org/code/title/text -> cleaned text; image -> absolute URL.
- in_stock (kind bool): set bool_mode "exists" (true when any selector matches an element, false otherwise) or
  "match" (true when `regex` matches the selected text, false when an element matches but the regex does not, null
  when nothing matches).
- The DOM is the full page with <script>, <style>, <noscript> and <svg> removed: JSON-LD is NOT readable; <meta> tags
  in <head> are. The HTML you see is reduced (attributes trimmed to a whitelist, header/nav/footer dropped, long pages
  cut around the product), so write selectors that also work on the full page.
- An original_price that is not above the price is dropped."""

WRITER_SYS = f"""You write per-site web parsers for product pages. A parser is a declarative JSON spec of selectors that
a small runtime executes with lxml on every product page of ONE shop; no code you write is executed.

The parsed values become training labels for a small extraction model and the checks that catch its mistakes, so
the one goal is: on every product page of this shop, return exactly what a shopper sees on the page for each field.
You get several of the shop's product pages, each as a screenshot rendered from the stored HTML (the very HTML the
parser will run on; scripts were not executed, so a few widgets may be missing) plus that HTML, reduced.

{FIELD_DEFS}

{RUNTIME}

Rules:
1. Read each field off the screenshot first, then find the element in the HTML that holds that visible value.
   Prefer the visible element; use a <meta> tag only when its content equals the visible value on every sample.
2. Selectors must generalise to every product page of the shop: prefer ids, itemprop, data-* attributes, stable
   class names and structure. Avoid build-hashed class names, positional indexes into long lists, and text that
   names one specific product. Give 1-3 fallback selectors per field when the samples show variation.
3. Main product only: never the price, title or image of a related / recommended / recently viewed product, a
   cart total, a shipping threshold or an instalment ("4 x 9,99").
4. Include every field the shop shows on at least one sample. Leave a field out only when no sample shows it.
5. In `observed`, give for every sample page the value you read on that page for each field (null when the page does
   not show it); description: its first 80 characters only; image: the URL; in_stock: true/false/null.
6. Keep `notes` to one or two short sentences."""

VERIFY_SYS = f"""You check a web parser's output on product pages against what the page shows. For each page you get a
screenshot rendered from the stored HTML the parser ran on (scripts were not executed), with a labelled coloured box
drawn around the element the parser selected for each field (a field whose element is not visible has no box), the
parser's value for each field, and the page's visible text from the product heading on.

{FIELD_DEFS}

For every page and every field give a verdict:
- ok:      the parser's value is correct (same value; formatting differences such as "1.299,00" vs 1299 are fine;
           an image URL is ok when it is the main product photo at any size; a description is ok when it is the
           product's description text, even if it starts with a different sentence than you would pick)
- wrong:   the parser returned a value but it is not the correct one (another product's price, the shop name as
           brand for a reseller, an instalment price, ...) or the page does not show this field at all
- missing: the parser returned nothing but the page shows the field
- na:      the parser returned nothing and the page does not show the field (a correct null)
For wrong and missing, `correct` is the correct value as shown on the page (null when the page does not show the
field); otherwise `correct` repeats the value. Judge from the screenshot and the page text; be strict about prices."""

REFEREE_SYS = f"""You are a referee for product-page data labels. Two independent labelling methods (A and B) proposed a
value for some fields of a product page; sometimes one of them proposes no value. You do not know how either method
works. Decide from the page itself which value is correct. For each page you get a screenshot rendered from the
stored HTML (scripts were not executed, so a few widgets may be missing; an image candidate may be outlined with a
box labelled A or B) and the page's visible text from the product heading on.

{FIELD_DEFS}

For every item give a verdict:
- A:       A is correct and B is not
- B:       B is correct and A is not
- both:    both are correct (same value in different formats, or both acceptable)
- neither: neither is correct; give the correct value in `correct` (null when the page does not show the field)
"no value" from a method means it claims the page does not show the field: that is correct only when the page
indeed shows no such value. Give `correct` = the correct value as shown on the page (null if none) for every item,
and confidence high or low. Be strict about prices (sale vs list price, variant, VAT shown) and about brand
(the shop's own name is the brand only when the shop sells its own products)."""


def spec_schema():
    rule = {"type": "object", "properties": {
        "name": {"type": "string", "enum": FIELDS},
        "kind": {"type": "string", "enum": sorted(set(KINDS.values()))},
        "xpath": {"type": "array", "items": {"type": "string"}},
        "css": {"type": "array", "items": {"type": "string"}},
        "attr": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "regex": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "bool_mode": {"anyOf": [{"type": "string", "enum": ["exists", "match"]}, {"type": "null"}]}},
        "required": ["name", "kind", "xpath", "css", "attr", "regex", "bool_mode"], "additionalProperties": False}
    obs_val = {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}]}
    obs = {"type": "object", "properties": {"page": {"type": "integer"}, **{f: obs_val for f in FIELDS}},
           "required": ["page"] + FIELDS, "additionalProperties": False}
    return {"type": "object", "properties": {"fields": {"type": "array", "items": rule},
                                             "observed": {"type": "array", "items": obs},
                                             "notes": {"type": "string"}},
            "required": ["fields", "observed", "notes"], "additionalProperties": False}


def verdict_schema(item_key="field", verdicts=("ok", "wrong", "missing", "na")):
    val = {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}]}
    item = {"type": "object", "properties": {"page": {"type": "integer"}, item_key: {"type": "string"},
                                             "verdict": {"type": "string", "enum": list(verdicts)},
                                             "correct": val, "confidence": {"type": "string", "enum": ["high", "low"]},
                                             "note": {"type": "string"}},
            "required": ["page", item_key, "verdict", "correct", "confidence", "note"], "additionalProperties": False}
    return {"type": "object", "properties": {"items": {"type": "array", "items": item}}, "required": ["items"],
            "additionalProperties": False}


def to_spec(data):
    fields = {}
    for r in data.get("fields", []):
        n = r.get("name")
        if n in KINDS:
            f = {k: r.get(k) for k in ("xpath", "css", "attr", "regex", "bool_mode")}
            f["kind"] = KINDS[n]
            f["xpath"] = [x for x in (f["xpath"] or []) if x]
            f["css"] = [x for x in (f["css"] or []) if x]
            fields[n] = f
    return {"fields": fields, "notes": data.get("notes", "")}


# ---------------------------------------------------------------- pages and views

_tl = threading.local()


def shooter():
    if getattr(_tl, "sh", None) is None:
        _tl.sh = Shooter(max_tiles=2, out_width=1024).__enter__()
    return _tl.sh


def shop_pages(host):
    rows = [json.loads(l) for l in open(os.path.join(fwlib.OUT, "pages.jsonl"), encoding="utf-8")]
    rows = [r for r in rows if r["host"] == host and r.get("product")]
    rows.sort(key=lambda r: hashlib.md5(r["url"].encode()).hexdigest())
    for r in rows:
        r["html"] = fwlib.load_html(os.path.join(fwlib.HTML_DIR, r["file"]))
    return rows


def reduced(html, cap=30000):
    from lxml import html as lhtml, etree
    try:
        doc = lhtml.fromstring(html)
        for el in doc.xpath("//header|//footer|//nav|//*[@role='navigation']|//aside"):
            if not el.xpath(".//h1"):
                el.drop_tree()
        html2 = etree.tostring(doc, encoding="unicode", method="html")
    except Exception:
        html2 = html
    keys = []
    try:
        h1 = Page(html2).doc.xpath("//h1")
        if h1:
            keys.append(h1[0].text_content().strip()[:50])
    except Exception:
        pass
    keys += ["price", "sku", "cart", "stock", "brand", "descri", "artikel", "warenkorb", "sepet", "kosik", "钱", "価格"]
    return hreduce.reduce_html(html2, keys, cap=cap)


def page_text(html, url, n=3500):
    p = Page(html, url)
    t = p.text(10 ** 6)
    h1 = p.doc.xpath("//h1")
    if h1:
        head = h1[0].text_content().strip()[:40]
        i = t.find(head) if head else -1
        if i > 0:
            t = t[i:]
    return re.sub(r"\n{2,}", "\n", t)[:n]


def shot(html, url, outlines=None, tiles=2):
    sh = shooter()
    sh.max_tiles = tiles
    r = sh.shoot(html, url, outlines=outlines)
    return r


def save_tiles(host, url, tag, tiles):
    d = os.path.join(fwlib.SHOTS, host)
    os.makedirs(d, exist_ok=True)
    stem = hashlib.sha1(url.encode()).hexdigest()[:12]
    paths = []
    for i, t in enumerate(tiles):
        p = os.path.join(d, f"{stem}-{tag}-{i}.png")
        open(p, "wb").write(t)
        paths.append(p)
    return paths


def fmt(v):
    s = json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= 220 else s[:217] + "..."


# ---------------------------------------------------------------- compare

def same_val(field, a, b):
    from eval import same
    if a is None or b is None:
        return a is None and b is None
    if field == "description":
        na = re.sub(r"[\W_]+", " ", str(a).lower()).strip()
        nb = re.sub(r"[\W_]+", " ", str(b).lower()).strip()
        if not na or not nb:
            return False
        if na[:60] in nb or nb[:60] in na:
            return True
        wa, wb = na.split()[:40], nb.split()[:40]
        return len(set(wa) & set(wb)) / max(1, len(set(wa) | set(wb))) >= 0.6
    if field == "currency":
        return str(a).upper() == str(b).upper()
    if field == "in_stock":
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if field in ("price", "original_price"):
        try:
            return abs(float(a) - float(b)) <= max(0.011, abs(float(b)) * 0.005)
        except (TypeError, ValueError):
            return False
    if field == "sku":
        return re.sub(r"[\W_]+", "", str(a).lower()) == re.sub(r"[\W_]+", "", str(b).lower())
    if field == "image":  # the same photo at any size / scheme / CDN transform
        from usable import image_ident
        return same(a, b) or (image_ident(a) is not None and image_ident(a) == image_ident(b))
    return same(a, b)


def obs_value(field, v):
    if v is None or v == "":
        return None
    if field in ("price", "original_price"):
        if isinstance(v, (int, float)):
            return v
        r = runtime.convert("price", [str(v)], {}, "", True)
        return r["value"] if isinstance(r, dict) else r
    if field == "in_stock":
        if isinstance(v, bool):
            return v
        return {"true": True, "false": False}.get(str(v).lower())
    return v


def run_spec(spec, pages):
    out = []
    for p in pages:
        try:
            r = runtime.run(spec, p["html"], p["url"])
        except Exception as e:
            r = {"data": {}, "used": {}, "error": str(e)[:200]}
        out.append(r)
    return out


# ---------------------------------------------------------------- one shop

def log(host, msg):
    line = f"{time.strftime('%H:%M:%S')} {host:30} {msg}"
    print(line, flush=True)
    with open(os.path.join(fwlib.OUT, "parsers.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def writer_content(host, pages):
    blocks = [{"type": "text", "text": f"Shop: {host}. {len(pages)} product pages of this shop follow; your parser will "
                                       f"run on every product page of the shop."}]
    for i, p in enumerate(pages, 1):
        r = shot(p["html"], p["url"], tiles=2)
        save_tiles(host, p["url"], "w", r["tiles"])
        blocks += fwlib.image_blocks(r["tiles"])
        blocks.append({"type": "text", "text": f"=== Page {i}: {p['url']}\nThe screenshot above is the top of page {i} "
                       f"({len(r['tiles'])} tile(s), 1280 px wide, scaled). Reduced HTML of page {i}:\n" + reduced(p["html"])})
    blocks.append({"type": "text", "text": "Write the parser spec for this shop's product pages, with your `observed` "
                                           "reading of every page (page numbers 1.." + str(len(pages)) + ")."})
    return blocks


def self_check(spec, pages, observed):
    """Spec output vs the writer's own reading on the writer pages -> list of mismatches."""
    res = run_spec(spec, pages)
    obs = {o["page"]: o for o in observed}
    bad = []
    for i, (p, r) in enumerate(zip(pages, res), 1):
        o = obs.get(i, {})
        for f in FIELDS:
            want = obs_value(f, o.get(f))
            got = r["data"].get(f)
            if f == "description" and want and got:
                ok = same_val(f, str(got)[:80], want) or str(want).lower()[:40] in str(got).lower()
            else:
                ok = same_val(f, got, want)
            if not ok:
                bad.append({"page": i, "field": f, "parser": got, "your_reading": o.get(f), "selector": r["used"].get(f)})
    return bad, res


def verify(host, spec, pages, base_index):
    res = run_spec(spec, pages)
    blocks, meta = [], []
    for j, (p, r) in enumerate(zip(pages, res)):
        k = base_index + j
        outl = []
        for f in FIELDS:
            sel = r["used"].get(f)
            if sel and ":" in sel and not sel.startswith("from:"):
                how, s = sel.split(":", 1)
                outl.append((f, how, s))
        sh = shot(p["html"], p["url"], outlines=outl, tiles=2)
        save_tiles(host, p["url"], "v", sh["tiles"])
        blocks += fwlib.image_blocks(sh["tiles"])
        vals = "\n".join(f"  {f}: {fmt(r['data'].get(f))}" for f in FIELDS)
        blocks.append({"type": "text", "text": f"=== Page {k}: {p['url']}\nParser values:\n{vals}\n"
                       f"Visible text from the product heading on:\n{page_text(p['html'], p['url'])}"})
        meta.append((k, p, r))
    blocks.append({"type": "text", "text": f"Give a verdict for every field ({', '.join(FIELDS)}) on every page above."})
    data, usage, _ = fwlib.writer(VERIFY_SYS, blocks, verdict_schema(), "verify", host)
    return data["items"], meta, usage


def do_shop(host):
    d = os.path.join(fwlib.OUT, "shops", host)
    os.makedirs(d, exist_ok=True)
    if os.path.exists(os.path.join(d, "parser_labels.json")):
        log(host, "done already")
        return
    if fwlib.writer_spent() > PARSER_PHASE_CAP:
        log(host, f"skipped: parser phase cap ${PARSER_PHASE_CAP} reached")
        return
    t0 = time.time()
    spent0 = fwlib.writer_spent()
    pages = shop_pages(host)
    wp, vp = pages[:N_WRITE], pages[N_WRITE:N_WRITE + N_VERIFY]
    names = FIELDS
    # 1. write
    content = writer_content(host, wp)
    messages = [{"role": "user", "content": content}]
    data, usage, msg = fwlib.writer(WRITER_SYS, None, spec_schema(), "write", host, messages=messages)
    spec = to_spec(data)
    runtime.validate_spec_shape(spec, names)
    observed = data["observed"]
    fwlib.jdump({"spec": spec, "observed": observed, "usage": usage}, os.path.join(d, "spec_v1.json"))
    bad, _ = self_check(spec, wp, observed)
    log(host, f"write: {len(spec['fields'])} fields, self-check mismatches {len(bad)}, ${usage['cost_usd']:.3f}")
    history = {"v1": {"self_mismatch": len(bad)}}
    # 2. self-check fix
    if bad:
        messages += [{"role": "assistant", "content": msg.content},
                     {"role": "user", "content": [{"type": "text", "text":
                         "I ran your spec on the sample pages. Where its output differs from your own reading:\n"
                         + json.dumps(bad[:40], ensure_ascii=False, default=str)[:12000]
                         + "\n\nFix the selectors so the parser returns what the page shows (or, if your reading was "
                           "wrong, keep the selector and correct the reading). Return the full corrected spec and "
                           "your corrected `observed`."}]}]
        data, usage, msg = fwlib.writer(WRITER_SYS, None, spec_schema(), "fix-self", host, messages=messages)
        spec2 = to_spec(data)
        try:
            runtime.validate_spec_shape(spec2, names)
            bad2, _ = self_check(spec2, wp, data["observed"])
            if len(bad2) <= len(bad):
                spec, observed, bad = spec2, data["observed"], bad2
        except runtime.SpecError as e:
            log(host, f"fix-self spec invalid: {e}")
        fwlib.jdump({"spec": spec, "observed": observed, "usage": usage}, os.path.join(d, "spec_v2.json"))
        log(host, f"fix-self: self-check mismatches now {len(bad)}, ${usage['cost_usd']:.3f}")
        history["v2"] = {"self_mismatch": len(bad)}
    # 3. verify on held-out pages
    items, meta, usage = verify(host, spec, vp, N_WRITE + 1)
    fwlib.jdump({"items": items, "spec_used": spec, "usage": usage}, os.path.join(d, "verify_1.json"))
    errs = [it for it in items if it["verdict"] in ("wrong", "missing")]
    log(host, f"verify: {len(items)} verdicts, {len(errs)} wrong/missing, ${usage['cost_usd']:.3f}")
    history["verify1"] = {"items": len(items), "errors": len(errs)}
    # 4. fix from the verifier's findings
    if errs:
        by_page = {k: (p, r) for k, p, r in meta}
        fb_pages = sorted({it["page"] for it in errs})
        fb_blocks = []
        for k in fb_pages:
            if k in by_page:
                p, r = by_page[k]
                fb_blocks.append({"type": "text", "text": f"=== Page {k} (held-out): {p['url']}\nReduced HTML:\n" + reduced(p["html"], cap=20000)})
        fb = [{"page": it["page"], "field": it["field"], "verdict": it["verdict"],
               "parser": by_page[it["page"]][1]["data"].get(it["field"]) if it["page"] in by_page else None,
               "selector": by_page[it["page"]][1]["used"].get(it["field"]) if it["page"] in by_page else None,
               "correct": it["correct"], "note": it["note"]} for it in errs]
        messages += [{"role": "assistant", "content": msg.content},
                     {"role": "user", "content": fb_blocks + [{"type": "text", "text":
                         "A reviewer checked your parser on held-out pages of the same shop against their screenshots "
                         "and found these errors:\n" + json.dumps(fb, ensure_ascii=False, default=str)[:12000]
                         + "\n\nFix the spec so it is right on these pages and still right on the samples. Return the "
                           "full corrected spec; in `observed` return your reading of the original sample pages 1.."
                           + str(len(wp)) + "."}]}]
        data, usage, msg = fwlib.writer(WRITER_SYS, None, spec_schema(), "fix-verify", host, messages=messages)
        spec3 = to_spec(data)
        try:
            runtime.validate_spec_shape(spec3, names)
            # accept when it fixes more verifier errors than it breaks samples
            res3 = run_spec(spec3, [by_page[k][0] for k in sorted(by_page)])
            fixed = 0
            for it in errs:
                kk = sorted(by_page).index(it["page"]) if it["page"] in by_page else None
                if kk is not None:
                    got = res3[kk]["data"].get(it["field"])
                    fixed += same_val(it["field"], got, obs_value(it["field"], it["correct"]))
            bad3, _ = self_check(spec3, wp, data["observed"])
            history["fix_verify"] = {"fixed": fixed, "of": len(errs), "self_mismatch": len(bad3)}
            if fixed > 0 and len(bad3) <= len(bad) + 1:
                spec = spec3
            log(host, f"fix-verify: fixed {fixed}/{len(errs)} verifier errors, self mismatches {len(bad3)}, "
                      f"kept={'new' if spec is spec3 else 'old'}, ${usage['cost_usd']:.3f}")
        except runtime.SpecError as e:
            log(host, f"fix-verify spec invalid: {e}")
        fwlib.jdump({"spec": spec3, "usage": usage}, os.path.join(d, "spec_v3.json"))
    # final labels
    res = run_spec(spec, pages)
    labels = [{"url": p["url"], "role": "write" if i < N_WRITE else ("verify" if i < N_WRITE + N_VERIFY else "rest"),
               "data": r["data"], "used": r["used"]} for i, (p, r) in enumerate(zip(pages, res))]
    fwlib.jdump({"spec": spec, "labels": labels, "history": history,
                 "cost_usd": round(fwlib.writer_spent() - spent0, 4), "minutes": round((time.time() - t0) / 60, 1)},
                os.path.join(d, "parser_labels.json"))
    log(host, f"DONE {len(labels)} pages, ${fwlib.writer_spent() - spent0:.3f}, {(time.time() - t0) / 60:.1f} min")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--hosts", required=True)
    ap.add_argument("--threads", type=int, default=1)
    a = ap.parse_args()
    hosts = a.hosts.split(",")

    def job(h):
        try:
            do_shop(h)
        except Exception as e:
            log(h, f"FAILED {type(e).__name__}: {fwlib.redact(e)[:300]}")
            traceback.print_exc()
        finally:
            sh = getattr(_tl, "sh", None)
            if sh is not None:
                sh.__exit__(None, None, None)
                _tl.sh = None

    with ThreadPoolExecutor(a.threads) as ex:
        list(ex.map(job, hosts))
    print(f"total writer spend: ${fwlib.writer_spent():.3f}")


if __name__ == "__main__":
    main()
