"""Parser vs Laya: overlap (monitoring) and agreement (validation of a new parser).

overlap   = agreed / union, over the fields either side filled (eval.same per field). Laya fields whose confidence is
            below min_conf are left out of both sides (min_conf 0 = every field, the spec's definition).
agreement = agreed / Laya's confident fields (confidence >= confident and a value), summed over many samples.
"""
from . import laya  # noqa: F401  (sys.path to minimal/engine)
from evalsame import same as _same  # noqa: E402  (eval.same, cut out of ai/eval.py)


def _empty(v):
    return v is None or v == "" or v == [] or v == {}


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, list) or isinstance(b, list):
        la = [str(x).strip().lower() for x in a] if isinstance(a, list) else [str(a).strip().lower()]
        lb = [str(x).strip().lower() for x in b] if isinstance(b, list) else [str(b).strip().lower()]
        return la == lb
    try:
        return bool(_same(a, b))
    except Exception:
        return str(a) == str(b)


def overlap(parser_data, laya_data, laya_conf=None, fields=None, min_conf=0.0, laya_empty="count"):
    """-> (overlap 0..1, per_field {field: {"parser", "laya", "ok"}}).
    laya_empty="skip": a field Laya left empty is not judged (Laya has no opinion); "count" = the spec's union."""
    laya_conf = laya_conf or {}
    names = fields or sorted(set(parser_data) | set(laya_data))
    per, agreed, union = {}, 0, 0
    for n in names:
        a, b = parser_data.get(n), laya_data.get(n)
        if _empty(a) and _empty(b):
            continue
        if laya_empty == "skip" and _empty(b):
            per[n] = {"parser": a, "laya": b, "ok": None, "skipped": "laya empty"}
            continue
        c = laya_conf.get(n)
        if min_conf > 0 and not _empty(b) and c is not None and c < min_conf:
            per[n] = {"parser": a, "laya": b, "ok": None, "skipped": f"laya conf {c:.2f}"}
            continue
        ok = (not _empty(a)) and (not _empty(b)) and same(a, b)
        per[n] = {"parser": a, "laya": b, "ok": ok}
        union += 1
        agreed += ok
    return (agreed / union if union else 1.0), per


def agreement(pairs, confident=0.5, covered=None):
    """pairs: [(parser_data, laya_data, laya_conf)].
    Judged = Laya's confident values (a value, confidence >= confident); with `covered` (the parser's fields) only those
    fields are judged and coverage = judged / all confident values.
    -> (agreement, n_judged, failures [{field, parser, laya, i}], coverage)"""
    agreed = total = confident_all = 0
    failures = []
    for i, (p, l, c) in enumerate(pairs):
        for n, b in l.items():
            if _empty(b) or (c.get(n) is None or c.get(n) < confident):
                continue
            confident_all += 1
            if covered is not None and n not in covered:
                continue
            total += 1
            a = p.get(n)
            if not _empty(a) and same(a, b):
                agreed += 1
            else:
                failures.append({"i": i, "field": n, "parser": a, "laya": b})
    return (agreed / total if total else 0.0), total, failures, (total / confident_all if confident_all else 0.0)


def covered_fields(spec):
    """The fields a parser answers for: its own, plus currency when it reads a price (currency comes from the price)."""
    names = set((spec or {}).get("fields", {}))
    if "price" in names:
        names.add("currency")
    return names


def extras(pairs):
    """Fields the parser fills where Laya has nothing (they lower the overlap later)."""
    out = []
    for i, (p, l, c) in enumerate(pairs):
        for n, a in p.items():
            if not _empty(a) and _empty(l.get(n)):
                out.append({"i": i, "field": n, "parser": a, "laya": None})
    return out


def field_rates(pairs, confident=0.5):
    """Per field: [agreed, judged] over Laya's confident values (the parser's fieldConfidence before any check)."""
    rates = {}
    for p, l, c in pairs:
        for n, b in l.items():
            if _empty(b) or (c.get(n) is None or c.get(n) < confident):
                continue
            r = rates.setdefault(n, [0, 0])
            r[1] += 1
            r[0] += int(not _empty(p.get(n)) and same(p.get(n), b))
    return rates
