# -*- coding: utf-8 -*-
"""OWN_FIELDS=<file.json, or its text> (off by default): fields of your own on a page type, without editing the engine.
The installed command sets it from ~/.extractai/own/<page type>/own_fields.json (docs/make-it-yours.md).

  {"page_type": "ecommerce_product",
   "fields": [{"name": "gtin",
               "question": "Which is the product's barcode number (EAN, UPC, GTIN or ISBN)?",
               "pattern": "\\d{8}|\\d{12,14}",                               what a value looks like; with a group, the group is the value
               "markup": ["gtin13", "gtin", "gtin12"],                    where the page's own data keeps it (optional)
               "words": ["ean", "gtin", "upc", "barcode"],                words that stand near it (optional)
               "check": "gtin"}]}                                         only numbers with a right check digit (optional)

The engine offers the page's elements that match the pattern as options, the model picks one or none. For a field with a
clear format the served model is good enough as it is (barcodes: 701 of 740 pages of new shops right). A field that needs
judgement has to be trained: training/train_own.py does it and writes this file next to the weights.
install() runs once, when engine.py is imported. With OWN_FIELDS unset this module is never imported."""
import json
import os
import re

KINDS = {}   # kind -> (compiled pattern, check)
WHOLE = r"(?<![\w.,/+-])(%s)(?![\w/-]|[.,]\d)"   # around a pattern without a group: no value out of the middle of a longer one


def _check_digit(v):
    """The last digit of every EAN, UPC, GTIN and ISBN-13 checks the others; one random number in ten passes."""
    d = [int(c) for c in v if c.isdigit()][::-1]
    return bool(d) and sum(x * (3 if i % 2 else 1) for i, x in enumerate(d)) % 10 == 0


def _value(rx, ok, text):
    for m in rx.finditer(str(text or "")):
        v = re.sub(r"\s+", " ", m.group(1) if rx.groups else m.group(0)).strip()
        if v and (ok is None or ok(v)):
            return v
    return None


def install(spec=None):
    import cand_modes
    import candidates
    import fields
    spec = spec or os.environ["OWN_FIELDS"]
    if spec.lstrip().startswith("{"):
        spec = json.loads(spec)
    else:
        with open(spec, encoding="utf-8") as f:
            spec = json.load(f)
    have = fields.FIELDS[spec["page_type"]]
    for f in spec["fields"]:
        if any(x["name"] == f["name"] for x in have):
            raise SystemExit(f"OWN_FIELDS: {spec['page_type']} already has a field named {f['name']}")
        kind, rx = "own_" + f["name"], re.compile(f["pattern"])
        if not rx.groups:
            rx = re.compile(WHOLE % f["pattern"])
        KINDS[kind] = look = (rx, {None: None, "gtin": _check_digit}[f.get("check")])
        candidates.PARSERS[kind] = lambda text, look=look: _value(*look, text)
        keys = f.get("markup") or []
        candidates.LD_KEYS[kind] = keys + [p + k for p in ("offers.", "offers.0.") for k in keys]
        cand_modes.KEYWORDS[kind] = candidates.HINTS[kind] = [w.lower() for w in f.get("words") or []]
        have.append(fields.F(f["name"], kind, f["question"], optional=not f.get("required"), required=bool(f.get("required"))))
    base = candidates.norm_value

    def norm_value(kind, v):   # a value of the page's own data must look like the field too ("N/A" is no barcode)
        if kind not in KINDS:
            return base(kind, v)
        s = base("code", v)
        return _value(*KINDS[kind], s) if s else None
    candidates.norm_value = norm_value
