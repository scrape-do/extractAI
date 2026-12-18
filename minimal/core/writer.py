"""The parser writer: from a key's samples (URL, reduced HTML, JSON-LD, Laya's output) to a declarative parser spec
that is right on every page of the site. Accuracy over speed (25 Oct 2026). The writer model is reached over an
OpenAI-compatible API in this copy (the demo's coding-agent brain, PARSER_BRAIN=agent, is left out).

One job, in one conversation:
  start   screenshots of 3+ diverse samples (background, core/visual.py) and the site's backend endpoint for 2-3 of
          them (core/backend.py) begin while the writer writes the first spec
  write   the writer writes the spec: per field an ordered list of sources (JSON-LD paths, meta, itemprop, DOM
          selectors)
  review  (up to WRITER_MAX_ATTEMPTS) the spec runs on every sample held at that moment (requests that arrived during
          the job included) and is judged (core/checks.py); the screenshot pages are rendered again with each field's
          element outlined + labelled; the writer sees the screenshots, the values, the backend's values and the check
          report, gives a verdict per page per field (ok / wrong / missing / not_shown) and returns a corrected spec
          when anything is off. A spec is accepted when every check holds, its screenshot verdicts included.
Transport: POST {WRITER_BASE_URL}/chat/completions on any OpenAI-compatible server (Ollama, vLLM, LM Studio or a hosted
API; default http://127.0.0.1:11434/v1, the model in the WRITER_MODEL setting, WRITER_API_KEY optional), the response
schema as response_format. Every call's usage and cost (WRITER_PRICE_IN / WRITER_PRICE_OUT, $ per million tokens,
default 0) goes to data/writer_ledger.jsonl (never reset) and to the job's attempt log.
"""
import concurrent.futures
import copy
import json
import os
import re
import threading
import time
from types import SimpleNamespace

from . import backend, checks, parser_runtime, settings, visual
from .htmlreduce import reduce_html
from .laya import fields_for
from .secrets_env import redact, secret
from . import sources as structured
from candidates import Page  # noqa: E402

LEDGER = os.path.join(settings.DATA, "writer_ledger.jsonl")
JOB_COST_CAP = 6.0  # $ per job: a runaway conversation stops here and the best attempt so far is reported
_ledger_lock = threading.Lock()
# Another writer (17 Dec 2026, the playground's provider layer, playground/core/providers.py): a callable
# PROVIDER(kw, page_type=, phase=) -> (message, usage) taking the request exactly as call() builds it; message has
# .model, .stop_reason and .content (text blocks), usage is _cost()'s dict. None (the default) = the OpenAI-compatible
# server at WRITER_BASE_URL (openai_compatible below).
PROVIDER = None
_BG = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="writer-side")

KIND_HELP = {
    "title": "the product/listing name as shown (usually the h1)",
    "price": "the current price the buyer pays, as shown ('$1,299.00'); the currency symbol in the same text fills currency",
    "currency": "ISO code; filled from the price text's symbol, or give it its own source (JSON-LD offers.priceCurrency, "
                "meta product:price:currency, an element whose text holds the symbol or code)",
    "bool": "yes/no; a DOM source needs bool_mode 'exists' (true when the selector matches anything) or 'match' (true when "
            "regex matches the selected text); JSON-LD availability URLs read as true/false",
    "rating": "average star rating number", "count": "number of reviews/ratings", "org": "brand or company name",
    "code": "SKU / product code / model number of the main item", "text": "description text of the main item",
    "image": "main image URL (attr src/content/href, og:image, JSON-LD image)",
    "breadcrumbs": "the breadcrumb trail: a selector matching every crumb element in order, or JSON-LD "
                   "BreadcrumbList itemListElement.*.name",
    "beds": "number of bedrooms (text like '4 bd')", "baths": "number of bathrooms (text like '3 ba')",
    "area": "floor area (text like '1,884 sqft', or JSON-LD floorSize)", "address": "full street address",
}

SYSTEM = """You build web-page parsers for a scraping API. A parser is a declarative JSON spec that a small runtime
executes on every page of one site and page type; no code you write is executed. It will run on thousands of pages of
the site, so it must be right on every page the site has, not only on the samples you see. Accuracy matters more than
speed: the build takes as long as it needs.

What you get: sample pages of the site, each with its URL, a reduced HTML, the page's JSON-LD as flat `path = value`
lines, and the output of Laya, a fast AI extractor that served these pages until now. Laya is usually right but not
always: it sometimes picks a related product, an announcement bar, a size guide or the wrong price. Treat its output as
a strong hint, never as the truth. The truth is what the page visibly shows for its MAIN item (the product, or the
listing), not for recommendations, recently viewed items, bundles, menus or the footer.

Spec: per field, an ordered list of sources. The runtime tries them in order and the first one that yields a value
serves the field, so later sources are backups: give a field 2-3 independent sources whenever the page offers them
(e.g. a DOM element and the JSON-LD), so a template change that breaks one source does not empty the field. Every
source of a field is also run on every sample and they must agree with each other. Source types:
- jsonld: {"path": "offers.price", "ld_type": "Product"} - a dotted path into the page's JSON-LD (see the JSON-LD
  lines per sample). A digit indexes a list (offers.0.price), "*" maps over a list (itemListElement.*.name), a list met
  on a plain key gives its first item. ld_type picks the node type ("Product", "Product|ProductGroup",
  "BreadcrumbList"; found at any depth); null = the page's main entity. Values are normalised by the field's kind
  (availability URLs -> true/false, "1299.00" -> 1299, HTML stripped from text).
- meta: {"name": "og:image"} - a <meta> tag by property / name / itemprop.
- itemprop: {"name": "sku", "attr": null} - the first element with that itemprop: its content attribute (or attr),
  else its text.
- dom: {"xpath": [...], "css": [...], "attr": null, "regex": null, "bool_mode": null} - XPath selectors in order, then
  CSS; the first selector that yields a non-empty value wins. The value is the element's text (whitespace collapsed,
  block elements separated by newlines) or the attribute named by attr; an XPath may also select an attribute or
  text() directly. regex (case-insensitive) keeps group 1 (or the whole match). Bool fields: bool_mode "exists" (true
  when the selector matches anything, false otherwise) or "match" (true when regex matches the selected text).
Unused keys of a source are null / []. Text values are normalised by the field's kind with the cleaners Laya uses, so
select text in the form the page shows it ("$185", "4.6 out of 5", "1,234 reviews", "4 bd"); do not pre-strip symbols.
A price whose text holds a currency symbol also fills currency. An old price that is not above the price is dropped.
The DOM is the full page with scripts, styles, noscript and svg removed; <meta> tags are available. The HTML you see is
reduced (attributes trimmed, long pages cut to the regions around the values): write selectors for the full page.

Choosing sources:
- price: what the buyer pays now for the main item as shown (the sale price when on sale). JSON-LD offers.price is a
  good backup but can be another variant, a range's low end or stale; when it differs from the visible price, the
  visible price is right.
- currency: "$" alone is ambiguous (USD, AUD, CAD, NZD, MXN, ...) and "kr" too: when the page states the ISO code
  (JSON-LD offers.priceCurrency, meta product:price:currency or og:price:currency, "AUD" next to the price), give
  currency its own source with that code first; the price text's symbol is only a fallback.
- original_price: only a struck-through / "was" / compare-at price of the main item, never the current price.
- in_stock: the main item's availability (JSON-LD offers.availability, an enabled add-to-cart button, a sold-out label).
- sku, brand: the main item's own (JSON-LD sku / mpn / brand.name, itemprop, a labelled spec row), never one of a
  related item, a size, a category, or the shop's own name unless the shop is the brand.
- description: the main item's description (the DOM block, with JSON-LD description or meta description as backups).
- image: the main item's photo (og:image, JSON-LD image, or the first gallery image).
- Selectors must hold on every page of the site: ids, itemprop, data-* attributes, stable class names and structure;
  no hashed or build-generated classes (css-1x2y3z, sc-abc123, jsx-123, random suffixes), no positional indexes into
  long lists, no text that names one specific item.

Required fields, which must not be empty on any page that shows them:
  ecommerce_product: title, price, currency, in_stock, brand, sku, description, image; original_price whenever the
    page shows a struck-through / old price
  real_estate_listing: title, price, currency, bedrooms, bathrooms, area, address, description, image
Include other fields when the pages show them consistently.

A parser is accepted only when all of this holds on every sample the site has sent so far (pages you have not seen
included), and it is re-checked whenever new pages arrive:
1. Values equal the best reference for each value: your own screenshot verdicts first, then the site's backend API
   (when one was found), then the page's own JSON-LD / microdata (for values your parser read from the DOM), then
   Laya's confident values (left out for fields where the stronger references show Laya is wrong on this site).
   At least @ACCEPT@ of the judged values must agree.
2. Required fields are filled on every page that shows them (proof: JSON-LD / meta / itemprop on the page, your
   screenshot verdict "missing", or Laya with high confidence).
3. No two sources of a field disagree on any page: a disagreement is a defect, so fix the wrong source or drop it.
4. Screenshot review: you see rendered pages with the element each field came from outlined and labelled with the
   field name, and you confirm each value; every value you judge must be confirmed.
Samples that are not a page of this type at all (the URL redirected to the home page or a category, a 404 page, an
empty shell) can be set aside in not_product_pages with the reason; at most @EXCLUDE@ of the samples.
Live, the parser serves the traffic and Laya re-checks it every K-th request on the fields where Laya proved reliable.

Response (one JSON object):
- fields: the full spec, every field you include with all its sources. In a review turn: [] keeps the current spec
  unchanged; otherwise return the full corrected spec.
- verdicts: one per (page, field) you were asked to judge in the last message; [] when it had no screenshots.
- not_product_pages: sample URLs that are not pages of this type, with the reason ([] if none).
- screenshot_requests: up to 3 sample URLs you want rendered and judged next, e.g. to settle a disagreement where you
  believe the reference is wrong ([] if none).
- notes: one or two short sentences on what you relied on."""


def system_prompt(s):
    """SYSTEM with the live thresholds (stable while the settings are, so it stays cached)."""
    return SYSTEM.replace("@ACCEPT@", f"{s['AGREEMENT_ACCEPT']:.0%}").replace("@EXCLUDE@", f"{s.get('EXCLUDE_MAX', 0.3):.0%}")


def schema(page_type):
    """One response schema for every call of a job (write and review), so the conversation's cache holds."""
    names = [f["name"] for f in fields_for(page_type)]
    kinds = sorted({f["kind"] for f in fields_for(page_type)} | {"text"})
    nstr = {"anyOf": [{"type": "string"}, {"type": "null"}]}
    source = {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": ["jsonld", "meta", "itemprop", "dom"]},
            "path": nstr, "ld_type": nstr, "name": nstr,
            "xpath": {"type": "array", "items": {"type": "string"}},
            "css": {"type": "array", "items": {"type": "string"}},
            "attr": nstr, "regex": nstr,
            "bool_mode": {"anyOf": [{"type": "string", "enum": ["exists", "match"]}, {"type": "null"}]},
        },
        "required": ["type", "path", "ld_type", "name", "xpath", "css", "attr", "regex", "bool_mode"],
        "additionalProperties": False,
    }
    rule = {
        "type": "object",
        "properties": {"name": {"type": "string", "enum": names}, "kind": {"type": "string", "enum": kinds},
                       "sources": {"type": "array", "items": source}},
        "required": ["name", "kind", "sources"],
        "additionalProperties": False,
    }
    verdict = {
        "type": "object",
        "properties": {"page": {"type": "string"}, "field": {"type": "string", "enum": names},
                       "verdict": {"type": "string", "enum": ["ok", "wrong", "missing", "not_shown"]},
                       "shown_value": nstr, "note": nstr},
        "required": ["page", "field", "verdict", "shown_value", "note"],
        "additionalProperties": False,
    }
    excl = {"type": "object", "properties": {"url": {"type": "string"}, "why": {"type": "string"}},
            "required": ["url", "why"], "additionalProperties": False}
    return {
        "type": "object",
        "properties": {"fields": {"type": "array", "items": rule}, "verdicts": {"type": "array", "items": verdict},
                       "not_product_pages": {"type": "array", "items": excl},
                       "screenshot_requests": {"type": "array", "items": {"type": "string"}},
                       "notes": {"type": "string"}},
        "required": ["fields", "verdicts", "not_product_pages", "screenshot_requests", "notes"],
        "additionalProperties": False,
    }


def _fmt_val(v, n=160):
    s = json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n - 3] + "..."


def _laya_table(sample, names):
    rows = []
    for n in names:
        v = (sample.get("laya") or {}).get(n)
        c = (sample.get("conf") or {}).get(n)
        rows.append(f"  {n}: {_fmt_val(v)}" + (f"  (confidence {c:.2f})" if c is not None and v is not None else ""))
    loc = sample.get("locators") or {}
    if loc:
        rows.append("  Laya's element for confident picks: " + "; ".join(f"{k} -> {v}" for k, v in list(loc.items())[:8]))
    return "\n".join(rows)


def _jsonld_lines(smp, cap=3500):
    try:
        return structured.ld_summary(Page(smp["html"], smp["url"]), cap=cap) or "(no JSON-LD)"
    except Exception:
        return "(no JSON-LD)"


def build_messages(key, page_type, samples, s, old_spec=None, failing=None):
    """samples: [{"url", "html", "laya", "conf", "locators"}]. Returns the first user turn's content blocks."""
    fl = fields_for(page_type)
    names = [f["name"] for f in fl]
    field_lines = "\n".join(f"- {f['name']} (kind {f['kind']}{', required' if f.get('required') else ''}): "
                            f"{f.get('question') or ''} [{KIND_HELP.get(f['kind'], '')}]" for f in fl)
    stats = []
    for n in names:
        vals = [x["laya"].get(n) for x in samples if not checks.empty((x.get("laya") or {}).get(n))]
        conf = [x for x in samples if not checks.empty((x.get("laya") or {}).get(n))
                and ((x.get("conf") or {}).get(n) or 0) >= s["LAYA_CONFIDENT"]]
        distinct = len({json.dumps(v, sort_keys=True, default=str) for v in vals})
        stats.append(f"  {n}: filled {len(vals)}, confident {len(conf)}, distinct values {distinct}")
    parts = [f"URL pattern (key): {key}\nPage type: {page_type}\n\nFields:\n{field_lines}\n\n"
             f"Laya on the {len(samples)} samples, per field:\n" + "\n".join(stats)]
    k_html = s["WRITER_HTML_SAMPLES"]
    for i, smp in enumerate(samples):
        head = (f"\n\n=== Sample {i + 1}: {smp['url']}\nLaya's output:\n{_laya_table(smp, names)}\n"
                f"JSON-LD:\n{_jsonld_lines(smp, 3500 if i < k_html else 1500)}")
        if i < k_html:
            vals = [smp["laya"].get(n) for n in names if (smp.get("laya") or {}).get(n) is not None]
            parts.append(head + "\nReduced HTML:\n" + reduce_html(smp["html"], vals, cap=s["WRITER_HTML_CHARS"]))
        else:
            parts.append(head + "\n(HTML not shown; your parser is validated on this page too.)")
    blocks = [{"type": "text", "text": "".join(parts)}]
    if old_spec is not None:
        blocks.append({"type": "text", "text": "This site already has a parser that stopped matching (a repair). "
                       "Current spec:\n" + json.dumps(old_spec.get("fields", {}), ensure_ascii=False, indent=1)[:12000]
                       + ("\n\nRecent live checks where it disagreed with Laya:\n" + json.dumps(failing, ensure_ascii=False, default=str)[:6000]
                          if failing else "")
                       + "\n\nWrite a corrected spec for the samples above (they are the latest pages)."})
    blocks.append({"type": "text", "text": "Write the parser spec for this site and page type (verdicts: [], since no "
                   "screenshots yet)."})
    return blocks


def _prices():
    """$ per million tokens (input, output): WRITER_PRICE_IN / WRITER_PRICE_OUT (environment, then .env); unset = 0, a
    model on your own hardware. With prices set, JOB_COST_CAP and the WRITER_BUDGET_USD setting cap the spend."""
    out = []
    for name in ("WRITER_PRICE_IN", "WRITER_PRICE_OUT"):
        try:
            out.append(max(0.0, float(secret(name) or 0)))
        except ValueError:
            out.append(0.0)
    return out


def _cost(model, usage):
    """One answer's token counts (an OpenAI-compatible usage dict, or an object with the same names) -> the usage dict
    every caller keeps. model: the model that answered (one price pair holds for every model)."""
    get = usage.get if isinstance(usage, dict) else (lambda k, d=None: getattr(usage, k, d))
    tin = int(get("prompt_tokens") or get("input_tokens") or 0)
    tout = int(get("completion_tokens") or get("output_tokens") or 0)
    p_in, p_out = _prices()
    return {"tokens_in": tin, "tokens_out": tout, "cache_write": 0, "cache_read": 0,
            "cost_usd": round((tin * p_in + tout * p_out) / 1e6, 5)}


_ledger_sum = [None]


def ledger_total():
    """All-time writer spend in USD (data/writer_ledger.jsonl, never reset)."""
    with _ledger_lock:
        if _ledger_sum[0] is None:
            _ledger_sum[0] = _read_ledger()
        return round(_ledger_sum[0], 4)


def _read_ledger():
    tot = 0.0
    try:
        with open(LEDGER, encoding="utf-8") as f:
            for line in f:
                try:
                    tot += json.loads(line).get("cost_usd", 0)
                except json.JSONDecodeError:
                    pass
    except FileNotFoundError:
        pass
    return tot


def _ledger(rec):
    with _ledger_lock:
        if _ledger_sum[0] is None:
            _ledger_sum[0] = _read_ledger()
        os.makedirs(settings.DATA, exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        _ledger_sum[0] += rec.get("cost_usd", 0)


# ---------------------------------------------------------------- the default transport: an OpenAI-compatible server

DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"  # a server on this machine (Ollama's port; vLLM, LM Studio: same API)
TIMEOUT_S = 900.0


def _blocks(content):
    """One message's content (a string, or text and image blocks as dicts or objects) -> [("text", str) |
    ("image", media_type, base64)]. Blocks of any other type carry no answer and are left out."""
    if isinstance(content, str):
        return [("text", content)]
    out = []
    for b in content or []:
        get = b.get if isinstance(b, dict) else (lambda k, d=None, b=b: getattr(b, k, d))
        t = get("type")
        if t == "text":
            out.append(("text", get("text") or ""))
        elif t == "image":
            src = get("source") or {}
            src = src if isinstance(src, dict) else vars(src)
            if src.get("type") == "base64":
                out.append(("image", src.get("media_type") or "image/png", src.get("data")))
    return out


def chat_request(kw):
    """call()'s request -> the JSON body of POST /chat/completions: the system prompt as the first message, each turn's
    text and screenshots (image_url data URLs), the response schema as response_format. output_config.effort is for
    providers that take an effort (PROVIDER); this transport sends none."""
    sysb = kw.get("system") or []
    system = sysb if isinstance(sysb, str) else "\n\n".join(b.get("text", "") for b in sysb if isinstance(b, dict))
    msgs = [{"role": "system", "content": system}]
    for m in kw["messages"]:
        parts = _blocks(m["content"])
        if m["role"] == "assistant":
            msgs.append({"role": "assistant", "content": "".join(p[1] for p in parts if p[0] == "text")})
            continue
        msgs.append({"role": "user", "content": [
            {"type": "text", "text": p[1]} if p[0] == "text"
            else {"type": "image_url", "image_url": {"url": f"data:{p[1]};base64,{p[2]}"}} for p in parts]})
    body = {"model": kw["model"], "messages": msgs, "max_tokens": int(kw["max_tokens"])}
    sch = ((kw.get("output_config") or {}).get("format") or {}).get("schema")
    if sch:
        body["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "parser_spec", "schema": sch, "strict": True}}
    return body


def _json_text(text):
    """The answer's JSON object: a leading reasoning block (<think>...</think>), a code fence or words around it (some
    servers and models add them) are dropped."""
    t = re.sub(r"(?s)^\s*<think>.*?</think>", "", text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if i >= 0 and j > i else t


def chat_answer(r, model):
    """The server's answer -> (message, usage) as call() reads them. finish_reason "length" -> stop_reason "max_tokens",
    a refusal -> "refusal", anything else -> "end_turn"."""
    ch = (r.get("choices") or [{}])[0]
    m = ch.get("message") or {}
    text = m.get("content") or ""
    if isinstance(text, list):  # content parts
        text = "".join(p.get("text") or "" for p in text if isinstance(p, dict))
    fr = ch.get("finish_reason")
    stop = "refusal" if m.get("refusal") or fr == "content_filter" else "max_tokens" if fr == "length" else "end_turn"
    msg = SimpleNamespace(model=r.get("model") or model, stop_reason=stop,
                          content=[SimpleNamespace(type="text", text=_json_text(text))])
    return msg, _cost(msg.model, r.get("usage") or {})


def _post(url, body, headers):
    """POST the JSON body -> the answer as a dict. A refused connection, 429 and 5xx are tried 3 times (2 s and 4 s
    apart); error texts are redacted."""
    import httpx
    for i in range(3):
        last = i == 2
        try:
            with httpx.Client(timeout=httpx.Timeout(TIMEOUT_S, connect=20.0)) as c:
                r = c.post(url, json=body, headers={"Content-Type": "application/json", **headers})
        except httpx.ConnectError as e:
            if last:
                raise RuntimeError(redact(f"writer server unreachable at {url} ({type(e).__name__})")) from None
            time.sleep(2 ** (i + 1))
            continue
        except httpx.HTTPError as e:
            raise RuntimeError(redact(f"writer server error at {url} ({type(e).__name__}: {e})")[:400]) from None
        if (r.status_code == 429 or r.status_code >= 500) and not last:
            time.sleep(2 ** (i + 1))
            continue
        if r.status_code >= 400:
            raise RuntimeError(redact(f"writer server {r.status_code}: {r.text[:300]}"))
        try:
            return r.json()
        except ValueError:
            raise RuntimeError("writer server: the answer is not JSON") from None


def openai_compatible(kw, page_type=None, phase=None, post=None):
    """The default transport: POST {WRITER_BASE_URL}/chat/completions (environment, then .env; default a server on this
    machine), WRITER_API_KEY as a Bearer token when one is set (none: no Authorization header). post: the HTTP call
    (url, body, headers) -> the answer dict; None = _post (tests pass a fake: no network)."""
    base = (secret("WRITER_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    key = secret("WRITER_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = (post or _post)(f"{base}/chat/completions", chat_request(kw), headers)
    return chat_answer(r, kw["model"])


def call(page_type, messages, s, key="", attempt=1, phase="write", tag=None):
    """One writer call -> (data dict, usage dict, message). Raises on server errors / refusals / truncation."""
    kw = dict(
        model=s["WRITER_MODEL"],
        max_tokens=s["WRITER_MAX_TOKENS"],
        system=[{"type": "text", "text": system_prompt(s)}],
        messages=messages,
        output_config={"effort": s["WRITER_EFFORT"], "format": {"type": "json_schema", "schema": schema(page_type)}},
    )
    t0 = time.time()
    if PROVIDER is not None:
        msg, usage = PROVIDER(kw, page_type=page_type, phase=phase)
    else:
        msg, usage = openai_compatible(kw, page_type=page_type, phase=phase)
    _ledger({"ts": time.time(), "key": key, "attempt": attempt, "phase": phase, "model": msg.model, "stop": msg.stop_reason,
             "secs": round(time.time() - t0, 1), **usage})
    if msg.stop_reason == "refusal":
        raise RuntimeError("the model declined the request (refusal)")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("output hit max_tokens")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    data = json.loads(text)
    usage["secs"] = round(time.time() - t0, 1)
    return data, usage, msg


SOURCE_KEYS = {"jsonld": ("path", "ld_type", "regex"), "meta": ("name", "regex"), "itemprop": ("name", "attr", "regex"),
               "dom": ("xpath", "css", "attr", "regex", "bool_mode")}


def to_spec(data):
    """Structured output (fields as a list) -> runtime spec (fields keyed by name, format 2, Laya as the last resort)."""
    fields = {}
    for r in data.get("fields") or []:
        n = r.get("name")
        if not n:
            continue
        srcs = []
        for src in r.get("sources") or []:
            t = src.get("type") or "dom"
            x = {"type": t, **{k: src.get(k) for k in SOURCE_KEYS.get(t, ())}}
            if t == "dom":
                x["xpath"] = [v for v in (x.get("xpath") or []) if v]
                x["css"] = [v for v in (x.get("css") or []) if v]
            srcs.append(x)
        fields[n] = {"kind": r.get("kind") or "text", "sources": srcs, "fallback": "laya"}
    return {"fields": fields, "format": 2, "notes": data.get("notes", "")}


def validate(spec, samples, page_type, s):
    """Backward-compatible single report (no referees): used by tools and the old offline scorer."""
    rep = checks.validate(spec, samples, page_type, s)
    return {"agreement": rep["agreement"], "judged": rep["judged"], "coverage": rep["coverage"],
            "failures": rep["failures"], "mean_overlap": rep["mean_overlap"], "extras": [],
            "field_rates": rep["field_rates"], "report": rep}


# ---------------------------------------------------------------- the review turn

def _vtext(v):
    return "(empty)" if checks.empty(v) else _fmt_val(v, 140)


def _src_text(o, f):
    lab = (o.get("used") or {}).get(f)
    if not lab:
        return ""
    if lab.startswith(("xpath:", "css:")):
        return f"[DOM, outlined '{f}']"
    if lab == "from:price":
        return "[from the price text]"
    if f == "image":
        return f"[{lab}; the <img> with this file name is outlined when found]"
    return f"[{lab}]"


def report_text(rep, s, max_items=40):
    """The check report for the writer: what holds, what fails (grouped, capped)."""
    lines = [f"Checks of the current spec on all {rep['n']} sample pages"
             + (f" ({rep['n_excluded']} set aside as not product pages)" if rep["n_excluded"] else "") + ":"]
    br = ", ".join(f"{k} {a}/{t}" for k, (a, t) in rep["by_ref"].items())
    lines.append(f"- agreement {rep['agreement']:.1%} of {rep['judged']} judged values (needed {s['AGREEMENT_ACCEPT']:.0%}); "
                 f"by reference: {br or 'none'}; coverage of Laya's confident values {rep['coverage']:.0%}")
    req = ", ".join(f"{f} {a}/{t}" for f, (a, t) in sorted(rep["required"].items()))
    lines.append(f"- required fields filled / pages that show them: {req or 'none'}")
    lines.append(f"- source conflicts: {rep['conflicts']} of {rep['multi_source_values']} values with 2+ sources")
    e = rep["endpoint"]
    if e["pages"]:
        lines.append(f"- backend API values: agree on {e['agree']} of {e['judged']} judged values ({e['pages']} pages)")
    if rep["laya_unreliable"]:
        lines.append(f"- Laya proved wrong on this site for: {', '.join(rep['laya_unreliable'])} (its values for these are not used)")
    if rep["why"]:
        lines.append("- NOT accepted yet: " + "; ".join(rep["why"]))
    else:
        lines.append("- all checks hold")
    groups = {}
    for f in rep["failures"]:
        groups.setdefault((f["kind"], f["field"]), []).append(f)
    shown = 0
    for (kind, field), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if shown >= max_items:
            lines.append(f"  ... {sum(len(v) for v in groups.values()) - shown} more")
            break
        lines.append(f"  {kind} {field}: {len(items)} page(s)")
        for x in items[:4]:
            shown += 1
            if kind == "disagree":
                lines.append(f"    {x['url']}: parser {_vtext(x['parser'])} vs {x['ref']} {_vtext(x['expected'])}"
                             + (f"  (via {x['used']})" if x.get("used") else ""))
            elif kind == "required_missing":
                lines.append(f"    {x['url']}: empty; the page shows {_vtext(x['value'])} ({x['evidence']})")
            elif kind == "conflict":
                lines.append(f"    {x['url']}: " + "  vs  ".join(f"{k} = {_vtext(v)}" for k, v in x["sources"].items()))
    return "\n".join(lines)


def review_content(pages, shots, rep, st, s, last, extra_html):
    """User turn of a review: per page a label + its screenshot tiles, then the values to judge, the backend's values,
    the check report and the instructions. pages: urls in letter order; shots: {url: [png]}."""
    names = [f["name"] for f in fields_for(st["page_type"])]
    req = set(checks.required_fields(st["page_type"]))
    by_url = {o["url"]: o for o in rep["outputs"]}
    smp = {x["url"]: x for x in st["samples_seen"]}
    content = []
    for u in pages:
        tiles = shots.get(u) or []
        content.append({"type": "text", "text": f"Page {st['letters'][u]}: {u}  ({len(tiles)} screenshot tile(s), top of "
                        "the page first; boxes = the element each field came from, labelled with the field name)"})
        content.extend(visual.image_blocks(tiles))
    lines = []
    for u in pages:
        o = by_url.get(u)
        if not o:
            continue
        lines.append(f"\nPage {st['letters'][u]} ({u}): parser values")
        todo = []
        for f in names:
            a = o["data"].get(f)
            v = st["verdicts"].get((u, f))
            judged = v and checks._vkey(v.get("value")) == checks._vkey(a)
            if checks.empty(a) and f not in req and not judged:
                continue
            mark = f"already judged {v['verdict']}" if judged else "JUDGE"
            if not judged:
                todo.append(f)
            lines.append(f"  {f}: {_vtext(a)} {_src_text(o, f)}  -> {mark}")
        laya = (smp.get(u) or {}).get("laya") or {}
        conf = (smp.get(u) or {}).get("conf") or {}
        lt = "; ".join(f"{f} {_vtext(laya[f])} ({conf.get(f) or 0:.2f})" for f in names if not checks.empty(laya.get(f)))
        if lt:
            lines.append(f"  Laya read: {lt}")
        ep = st["endpoint"].get(u)
        if ep:
            lines.append(f"  Site backend API ({st['recipe']}): " + "; ".join(f"{f} {_vtext(v)}" for f, v in ep.items()))
        st["asked"][u] = todo
    text = ("Screenshot review. Judge each value marked JUDGE against what the page visibly shows for its main item:\n"
            "  ok        the value is what the page shows (for an empty value: the page shows no such value)\n"
            "  wrong     the page shows a different value; put the value it shows in shown_value\n"
            "  missing   the parser is empty but the page shows the value; put it in shown_value\n"
            "  not_shown the parser has a value the screenshot does not show (e.g. a SKU that is not printed)\n"
            "Use the page letter in verdicts. Prices: compare the number and the currency the page shows for the main "
            "item; text: the beginning of the text is enough; image: is the outlined image the main item's photo.\n"
            + "\n".join(lines))
    content.append({"type": "text", "text": text})
    content.append({"type": "text", "text": report_text(rep, s)})
    for u, h in extra_html:
        content.append({"type": "text", "text": f"Reduced HTML of {u} (a failing page you have not seen):\n{h}"})
    if last:
        tail = ("This is the last review of this job: give the verdicts only and return fields: [] (no further spec "
                "can be judged).")
    else:
        tail = ("Then: if any verdict is wrong/missing or any check fails, return the full corrected spec in fields "
                "(fix selectors, add or reorder backup sources, drop a source that disagrees); else return fields: []. "
                "If you believe a reference is wrong on a page, ask for its screenshot in screenshot_requests.")
    content.append({"type": "text", "text": tail})
    return content


def _apply(st, data, judged_outputs=None):
    """Fold one response into the job state: not-product pages, verdicts (keyed by page URL + field, with the value
    that was judged), screenshot requests."""
    urls = {x["url"] for x in st["samples_seen"]}
    for x in data.get("not_product_pages") or []:
        if x.get("url") in urls:
            st["excluded"][x["url"]] = x.get("why", "")[:200]
    by_letter = {v: k for k, v in st["letters"].items()}
    outs = {o["url"]: o for o in (judged_outputs or [])}
    n = 0
    for v in data.get("verdicts") or []:
        u = by_letter.get(str(v.get("page", "")).strip().upper()[:1]) or (v.get("page") if v.get("page") in outs else None)
        if not u or u not in outs:
            continue
        f = v.get("field")
        st["verdicts"][(u, f)] = {"verdict": v.get("verdict"), "value": outs[u]["data"].get(f),
                                  "shown_value": v.get("shown_value"), "note": v.get("note")}
        n += 1
    st["requests"] = [u for u in (data.get("screenshot_requests") or []) if u in urls and u not in st["excluded"]][:3]
    return n


def _render_pages(st, pages, rep, folder, attempt):
    """Outlined screenshots of the pages (in parallel on the shot pool). -> {url: [png kept]}, files per url."""
    by_url = {o["url"]: o for o in rep["outputs"]}
    html = {x["url"]: x["html"] for x in st["samples_seen"]}
    futs = {u: visual.render(html[u], u, visual.outlines_for(by_url[u])) for u in pages if u in by_url}
    shots, files = {}, {}
    for u, fu in futs.items():
        try:
            shot = fu.result(timeout=120)
        except Exception as e:
            st["shot_errors"].append(f"{u}: {redact(str(e))[:160]}")
            continue
        tiles = visual.keep_tiles(shot)
        if not tiles:
            st["shot_errors"].append(f"{u}: {shot.get('error') or 'no tiles'}")
            continue
        shots[u] = tiles
        files[u] = {"letter": st["letters"][u], "outlined": visual.save(tiles, folder, f"{st['letters'][u]}-a{attempt}"),
                    "boxes": {k: {kk: b.get(kk) for kk in ("found", "visible")} for k, b in (shot.get("boxes") or {}).items()}}
    return shots, files


def _choose_visual_pages(st, plain, folder, n):
    """The first n candidates whose plain screenshot is not blank (scripts off can leave a client-rendered page
    empty); their plain tiles are kept on disk."""
    chosen = []
    for u, fu in plain.items():
        try:
            shot = fu.result(timeout=150)
        except Exception as e:
            st["shot_errors"].append(f"{u}: {redact(str(e))[:160]}")
            continue
        tiles = shot.get("tiles") or []
        if not tiles or visual.blank(tiles[0]):
            st["shot_errors"].append(f"{u}: renders blank without scripts" if tiles else f"{u}: {shot.get('error')}")
            continue
        if u in st["excluded"]:
            continue
        if len(chosen) < n:
            chosen.append(u)
            _letter(st, u)
            st["files"].setdefault(u, {})["plain"] = visual.save(tiles[:2], folder, f"{st['letters'][u]}-plain")
    return chosen


def _letter(st, u):
    if u not in st["letters"]:
        st["letters"][u] = visual.LETTERS[len(st["letters"]) % 26]
    return st["letters"][u]


def _needs_judging(st, u, rep):
    o = next((x for x in rep["outputs"] if x["url"] == u), None)
    if not o:
        return False
    req = set(checks.required_fields(st["page_type"]))
    for f in [x["name"] for x in fields_for(st["page_type"])]:
        a = o["data"].get(f)
        if checks.empty(a) and f not in req:
            continue
        v = st["verdicts"].get((u, f))
        if not v or checks._vkey(v.get("value")) != checks._vkey(a):
            return True
    return False


def _score(rep):
    v = rep["visual"]
    req = [a / t for a, t in rep["required"].values() if t] or [1.0]
    return (1 if rep["accepted"] else 0, round(v["share"] if v["share"] is not None else 1.0, 3),
            round(min(req), 3), -rep["conflicts"], round(rep["agreement"], 3))


def run_job(key, page_type, samples, s, old_spec=None, failing=None, on_event=None, samples_fn=None, shots_dir=None,
            tag=None):
    """Write + validate + screenshot review (+ fixes). samples: the stack at the start; samples_fn() -> the stack now
    (re-validated at the end). -> dict(ok, spec, report (checks.summary), attempts, attempt_log, usage, model, ...)"""
    emit = on_event or (lambda *a, **k: None)
    samples_fn = samples_fn or (lambda: samples)
    tag = tag or f"job-{int(time.time())}"
    folder = os.path.join(shots_dir or visual.SHOTS, visual.key_safe(key), tag)
    names = [f["name"] for f in fields_for(page_type)]
    st = {"page_type": page_type, "samples_seen": list(samples), "verdicts": {}, "excluded": {}, "letters": {},
          "requests": [], "asked": {}, "files": {}, "shot_errors": [], "endpoint": {}, "recipe": None,
          "visual_pages": [], "html_shown": {x["url"] for x in samples[:s["WRITER_HTML_SAMPLES"]]}}
    tot = {"tokens_in": 0, "tokens_out": 0, "cache_write": 0, "cache_read": 0, "cost_usd": 0.0}
    vis_on = bool(s.get("VISUAL_CHECK", True))
    t_start = time.time()
    # side tasks, concurrently with the first write call
    cand = visual.pick_pages(samples, s["VISUAL_PAGES"] + 2) if vis_on else []
    plain = {}
    if vis_on:
        for u in cand:
            plain[u] = visual.render(next(x["html"] for x in samples if x["url"] == u), u, None)
        emit("visual.started", pages=len(cand))
    bfut = _BG.submit(backend.check, samples, page_type, s, cand[:3])

    def account(usage):
        for k in tot:
            tot[k] += usage[k]

    emit("writer.call", attempt=1, phase="write")
    messages = [{"role": "user", "content": build_messages(key, page_type, samples, s, old_spec, failing)}]
    data, usage, msg = call(page_type, messages, s, key=key, attempt=1, phase="write", tag=tag)
    model = msg.model
    account(usage)
    calls = [{"phase": "write", **usage}]
    _apply(st, data)
    spec = to_spec(data)
    ep = None
    attempts, best, best_score = [], None, None
    cache = {}
    max_att = max(1, int(s.get("WRITER_MAX_ATTEMPTS", 4)))
    final_rep = None
    for attempt in range(1, max_att + 1):
        latest = samples_fn()
        seen = {x["url"] for x in st["samples_seen"]}
        st["samples_seen"] += [x for x in latest if x["url"] not in seen]
        if ep is None:
            try:
                ep = bfut.result(timeout=180)
            except Exception as e:
                ep = {"values": {}, "checked": [], "note": f"backend check failed: {type(e).__name__}", "recipe": None,
                      "platform": "?", "credits": 0, "requests": 0}
            st["endpoint"], st["recipe"] = ep.get("values") or {}, (ep.get("recipe") or {}).get("name")
            emit("backend.checked", platform=ep.get("platform"), recipe=st["recipe"], pages=len(st["endpoint"]),
                 credits=ep.get("credits", 0), note=ep.get("note"))
        if vis_on and plain and not st["visual_pages"]:
            st["visual_pages"] = _choose_visual_pages(st, plain, folder, s["VISUAL_PAGES"])
            plain = {}
            emit("visual.pages", pages=len(st["visual_pages"]), errors=len(st["shot_errors"]))
        spec_err = None
        try:
            parser_runtime.validate_spec_shape(spec, names)
            rep = checks.validate(spec, latest, page_type, s, endpoint=st["endpoint"], verdicts=st["verdicts"],
                                  excluded=st["excluded"], visual_pages=st["visual_pages"], cache=cache)
        except parser_runtime.SpecError as e:
            spec_err = str(e)
            rep = None
        if rep is not None and rep["accepted"]:
            # every check holds before a review: visual off / nothing renderable, or a fix that changed no value on the
            # screenshot pages (their verdicts carry over by value)
            attempts.append({"attempt": attempt, "spec": spec, "report": checks.summary(rep), "verdicts": [], "pages": [],
                             "shots": {}, "notes": "accepted without a new review (verdicts carried over)",
                             "cost_usd": round(tot["cost_usd"], 4), "fields": sorted(spec["fields"])})
            emit("writer.validated", attempt=attempt, agreement=round(rep["agreement"], 3), coverage=round(rep["coverage"], 3),
                 fields=sorted(spec["fields"]), checked=rep["judged"], ok=True, verdicts=0, visual=rep["visual"], why=[],
                 cost_usd=round(tot["cost_usd"], 4), n=rep["n"])
            final_rep = rep
            break
        last = attempt == max_att
        if rep is None:
            content = [{"type": "text", "text": f"Your spec cannot run: {spec_err}. Return the full corrected spec."}]
            judged_outputs, shots, files = [], {}, {}
        else:
            asked_for = [u for u in st["requests"] if vis_on and u not in st["excluded"]]
            for u in asked_for:  # pages the writer asked to see: rendered (again) even when judged before
                if u not in st["visual_pages"]:
                    st["visual_pages"].append(u)
                    _letter(st, u)
            st["asked"] = {}
            pages = [u for u in st["visual_pages"] if u not in st["excluded"] and (u in asked_for or _needs_judging(st, u, rep))][:6]
            shots, files = _render_pages(st, pages, rep, folder, attempt) if pages else ({}, {})
            st["visual_pages"] = [u for u in st["visual_pages"] if u in shots or u not in pages]  # a page that failed to render leaves the check
            pages = [u for u in pages if u in shots]
            for u, fi in files.items():
                st["files"].setdefault(u, {}).update(fi)
            emit("visual.rendered", attempt=attempt, pages=len(pages))
            extra = []
            failing_urls = [f["url"] for f in rep["failures"] if f["url"] not in st["html_shown"]]
            for u in list(dict.fromkeys(failing_urls))[:2]:
                h = next(x["html"] for x in st["samples_seen"] if x["url"] == u)
                o = next((o for o in rep["outputs"] if o["url"] == u), {"data": {}})
                extra.append((u, reduce_html(h, [v for v in o["data"].values() if v is not None], cap=12000)))
                st["html_shown"].add(u)
            content = review_content(pages, shots, rep, st, s, last, extra)
            judged_outputs = rep["outputs"]
        messages = messages + [{"role": "assistant", "content": msg.content}, {"role": "user", "content": content}]
        emit("writer.call", attempt=attempt, phase="review", pages=len(shots))
        data, usage, msg = call(page_type, messages, s, key=key, attempt=attempt + 1, phase="review", tag=tag)
        account(usage)
        calls.append({"phase": "review", "attempt": attempt, **usage})
        nv = _apply(st, data, judged_outputs)
        if rep is not None:
            rep = checks.validate(spec, latest, page_type, s, endpoint=st["endpoint"], verdicts=st["verdicts"],
                                  excluded=st["excluded"], visual_pages=st["visual_pages"], cache=cache)
            sm = checks.summary(rep)
            verd = [{"url": u, "page": st["letters"].get(u), "field": f, **v} for (u, f), v in st["verdicts"].items()
                    if u in st["asked"] and f in st["asked"].get(u, [])]
            attempts.append({"attempt": attempt, "spec": spec, "report": sm, "verdicts": verd, "pages": pages,
                             "shots": {u: files.get(u, {}) for u in pages}, "notes": data.get("notes", ""),
                             "cost_usd": round(tot["cost_usd"], 4), "fields": sorted(spec["fields"])})
            emit("writer.validated", attempt=attempt, agreement=round(rep["agreement"], 3), coverage=round(rep["coverage"], 3),
                 fields=sorted(spec["fields"]), checked=rep["judged"], ok=rep["accepted"], verdicts=nv,
                 visual=rep["visual"], why=rep["why"][:4], cost_usd=round(tot["cost_usd"], 4), n=rep["n"])
            sc = _score(rep)
            if best_score is None or sc > best_score:
                best, best_score = (spec, rep), sc
            if rep["accepted"]:
                now = samples_fn()
                if len({x["url"] for x in now} - {x["url"] for x in latest}):
                    st["samples_seen"] += [x for x in now if x["url"] not in {y["url"] for y in st["samples_seen"]}]
                    rep2 = checks.validate(spec, now, page_type, s, endpoint=st["endpoint"], verdicts=st["verdicts"],
                                           excluded=st["excluded"], visual_pages=st["visual_pages"], cache=cache)
                    emit("writer.revalidated", n=rep2["n"], ok=rep2["accepted"], why=rep2["why"][:3])
                    if rep2["accepted"]:
                        final_rep = rep2
                        break
                    rep = rep2
                else:
                    final_rep = rep
                    break
        if tot["cost_usd"] >= JOB_COST_CAP:
            emit("writer.capped", cost_usd=round(tot["cost_usd"], 4))
            break
        if not data.get("fields") and (rep is None or not st["requests"]):
            emit("writer.stuck", attempt=attempt, why=rep["why"][:3] if rep else ["spec cannot run"])  # no fix, nothing new: stop paying
            break
        if data.get("fields"):
            spec = to_spec(data)
    ok = final_rep is not None
    if ok:
        best = (spec, final_rep)
    if best is None:
        rep = checks.validate(spec, samples_fn(), page_type, s, endpoint=st["endpoint"], excluded=st["excluded"]) \
            if not _bad_shape(spec, names) else None
        best = (spec, rep)
    spec, rep = best
    out_spec = _finish_spec(spec, rep, st, ep, s)
    fin_verdicts = []
    if rep:
        by = {o["url"]: o for o in rep["outputs"]}
        for (u, f), v in st["verdicts"].items():
            o = by.get(u)
            if o and u in st["visual_pages"] and checks._vkey(o["data"].get(f)) == checks._vkey(v.get("value")):
                fin_verdicts.append({"url": u, "page": st["letters"].get(u), "field": f, **v})
    summ = checks.summary(rep) if rep else {"why": ["spec cannot run"], "accepted": False}
    return {"ok": ok, "spec": out_spec, "agreement": rep["agreement"] if rep else 0.0,
            "coverage": rep["coverage"] if rep else 0.0, "mean_overlap": rep["mean_overlap"] if rep else 0.0,
            "attempts": len(attempts) or 1, "attempt_log": attempts, "report": summ,
            # the accepted spec's output on every validated page: the verified answers failure capture grades Laya with
            "outputs": [{"url": o["url"], "data": o["data"]} for o in (rep or {}).get("outputs", [])],
            "failures": (rep or {}).get("failures", [])[:20], "field_rates": (rep or {}).get("field_rates", {}),
            "model": model, "calls": calls, "secs": round(time.time() - t_start, 1),
            "visual": {"pages": [{"url": u, **st["files"].get(u, {})} for u in st["visual_pages"]],
                       "errors": st["shot_errors"][:10], "summary": (rep or {}).get("visual"), "verdicts": fin_verdicts},
            "backend": {k: v for k, v in (ep or {}).items() if k != "values"},
            "excluded": st["excluded"], **tot}


def _bad_shape(spec, names):
    try:
        parser_runtime.validate_spec_shape(spec, names)
        return False
    except parser_runtime.SpecError:
        return True


def _finish_spec(spec, rep, st, ep, s):
    """The stored spec: the fields, plus what the checks found (endpoint recipe, fields Laya cannot monitor, pages set
    aside). An endpoint source is appended to the fields the backend's values confirmed."""
    spec = copy.deepcopy(spec)
    if not rep:
        return spec
    ep = ep or {}
    confirmed = []
    if st["endpoint"]:
        agree, judged = {}, {}
        for o in rep["outputs"]:
            vals = st["endpoint"].get(o["url"]) or {}
            for f, v in vals.items():
                if f in spec["fields"] and not checks.empty(o["data"].get(f)):
                    kind = spec["fields"][f].get("kind", "text")
                    judged[f] = judged.get(f, 0) + 1
                    agree[f] = agree.get(f, 0) + checks.agree(kind, o["data"][f], v)
        confirmed = sorted(f for f in judged if agree[f] == judged[f])
        for f in confirmed:
            srcs = parser_runtime.sources_of(spec["fields"][f])
            if not any(x.get("type") == "endpoint" for x in srcs):
                spec["fields"][f]["sources"] = list(srcs) + [{"type": "endpoint"}]
        tj, ta = sum(judged.values()), sum(agree.values())
        spec["endpoint"] = {"platform": ep.get("platform"), **(ep.get("recipe") or {}), "market": backend.market_of(ep.get("checked")),
                            "pages": len(st["endpoint"]),
                            "judged": tj, "agree": ta, "fields": confirmed,
                            "validated": bool(len(st["endpoint"]) >= 2 and tj and ta / tj >= 0.9),
                            "credits": ep.get("credits", 0)}
    elif ep.get("platform"):
        spec["endpoint"] = {"platform": ep.get("platform"), "validated": False, "note": ep.get("note")}
    skip = checks.monitor_skip(rep)
    if skip:
        spec["monitor"] = {"skip_laya": skip, "cross_check": True}
    if st["excluded"]:
        spec["excluded"] = [{"url": u, "why": w} for u, w in st["excluded"].items()]
    return spec
