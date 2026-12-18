"""Field equality used by the overlap checks (parser vs Laya): eval.same and its helpers, cut out of ai/eval.py.

The functions below are byte-identical to ai/eval.py (norm, as_instant, as_day, _day_close, same); the corpus
evaluation around them (argparse, the engine import, visible(), main()) is left out, so importing this module never
loads a model.
"""
import json
import re


def norm(v):
    if isinstance(v, dict):
        v = v.get("value", json.dumps(v))
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"\s+", " ", str(v)).strip().lower()
    return s


def as_instant(s):
    """ISO timestamp with a time and an offset -> aware datetime (else None)."""
    from datetime import datetime
    m = re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})", str(s))
    if not m:
        return None
    v = m.group(0).replace(" ", "T").replace("Z", "+00:00")
    v = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", v)
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def as_day(s):
    """(y, m, d) from any date string we see on pages (ISO, numeric day-first, month names in 10 languages)."""
    from dates import day_of
    return day_of(s)


def _day_close(a, b, da, db):
    """Same day, or one day apart when only one side carries a time (a UTC timestamp vs the local date shown)."""
    if da == db:
        return True
    from dates import has_time
    from datetime import date
    if has_time(a) == has_time(b):
        return False
    try:
        return abs((date(*map(int, da)) - date(*map(int, db))).days) <= 1
    except ValueError:
        return False


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):  # availability: True/False compare as booleans, never as 1.0/0.0
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, str) and isinstance(b, str) and a.startswith("http") and b.startswith("http"):
        import product_finders as pf  # photos: one form per image (no query, no size suffix)
        if bool(pf.norm_image(a)) and pf.norm_image(a) == pf.norm_image(b):
            return True
        ka, kb = pf.image_key(a), pf.image_key(b)  # the same file at another size, scheme or CDN folder (25 Oct)
        return bool(ka) and ka == kb
    ia, ib = (as_instant(a), as_instant(b)) if isinstance(a, str) and isinstance(b, str) else (None, None)
    if ia and ib:
        return abs((ia - ib).total_seconds()) <= 60  # the same moment written in two time zones
    da, db = as_day(a) if isinstance(a, str) else None, as_day(b) if isinstance(b, str) else None
    if da and db:
        return _day_close(a, b, da, db)
    a, b = norm(a), norm(b)
    if isinstance(a, str):
        a = a.strip(" ,.;:|-–—")
    if isinstance(b, str):
        b = b.strip(" ,.;:|-–—")
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= max(0.011, abs(b) * 0.01) or (abs(b) <= 10 and abs(a - b) < 0.051)
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(str(a).replace(",", "")) - float(str(b).replace(",", ""))) < 0.011
        except ValueError:
            return False
    if not a or not b:
        return False
    if a == b or (len(a) > 3 and a in b) or (len(b) > 3 and b in a):
        return True
    # punctuation-blind, whole words: "1 Main St, Springfield, IL 62704" vs the key's "1 Main St, Springfield, IL, 62704, US"
    pa, pb = re.sub(r"[\W_]+", " ", a).strip(), re.sub(r"[\W_]+", " ", b).strip()
    return bool(pa and pb) and (pa == pb or (len(pa) > 3 and f" {pa} " in f" {pb} ") or (len(pb) > 3 and f" {pb} " in f" {pa} "))
