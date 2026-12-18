"""Extra candidates from a span extractor (GLiNER2.5-multi, Apache-2.0): one pass per page for the fields
that structured data did not answer. Each span is located back in the page so site memory can store it.
Disable with SPANS=0.
"""
import os

from candidates import PARSERS, clean_ws, context_of, locator_for

LABELS = {"title": "main title / product or item name", "price": "current price", "original_price": "old or list price",
          "rating": "average star rating", "review_count": "number of reviews or ratings", "brand": "brand",
          "author": "author", "published": "publication date", "address": "street address", "company": "hiring company",
          "location": "job location", "salary": "salary", "phone": "phone number", "bedrooms": "number of bedrooms",
          "bathrooms": "number of bathrooms", "area": "floor area", "mileage": "mileage", "year": "model year",
          "servings": "servings", "total_time": "total time", "start_date": "event start date", "venue": "venue",
          "organizer": "organizer", "creator": "creator / director / author", "release_date": "release date",
          "provider": "course provider", "duration": "duration", "sku": "product code / SKU", "dealer": "dealer / seller",
          "date_posted": "date posted", "version": "latest version", "change_percent": "percentage change",
          "market_cap": "market capitalization"}
ENABLED = os.environ.get("SPANS", "1") != "0"
THRESHOLD = float(os.environ.get("SPANS_THRESHOLD", "0.2"))
_model = None


def model():
    global _model
    if _model is None:
        from gliner2 import AutoExtractor
        _model = AutoExtractor.from_pretrained(os.environ.get("SPANS_MODEL", "fastino/gliner2.5-multi-v1"),
                                               map_location=os.environ.get("SPANS_DEVICE", "cuda"))
    return _model


def _locate(page, text):
    """The smallest element whose text contains the span (for a replayable locator)."""
    best = None
    for el, txt in page.small():
        if text in txt and (best is None or len(txt) < len(best[1])):
            best = (el, txt)
    return best


def span_candidates(page, fields, max_per_field=4):
    """{field_name: [candidate dicts]} for the given field specs (only names GLiNER2 has a label for)."""
    if not ENABLED:
        return {}
    names = [f["name"] for f in fields if f["name"] in LABELS]
    if not names:
        return {}
    text = page.title_tag + "\n" + page.text(int(os.environ.get("SPANS_CHARS", "4000")))
    labels = [LABELS[n] for n in names]
    try:
        res = model().extract_entities(text, labels, include_confidence=True, threshold=THRESHOLD)
    except TypeError:
        res = model().extract_entities(text, labels, include_confidence=True)
    except Exception:
        return {}
    ents = res.get("entities", res) if isinstance(res, dict) else {}
    kinds = {f["name"]: f["kind"] for f in fields}
    out = {}
    for n in names:
        vals = ents.get(LABELS[n]) or []
        cands = []
        for v in (vals if isinstance(vals, list) else [vals])[:max_per_field]:
            raw = clean_ws(v.get("text") if isinstance(v, dict) else str(v))
            if not raw:
                continue
            kind = kinds[n]
            parsed = PARSERS[kind](raw) if kind in PARSERS else raw
            if parsed is None:
                continue
            loc = _locate(page, raw)
            cands.append({"value": parsed, "context": (context_of(loc[0]) if loc else raw[:90]) + " [span]",
                          "locator": locator_for(loc[0]) if loc else None})
        if cands:
            out[n] = cands
    return out
