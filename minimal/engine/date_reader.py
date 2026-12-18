"""Date reader for the event, article and job-posting models (17 Dec 2026, phase 7, types lane). OFF BY DEFAULT.

Why: with the page's own markup hidden, the right start date / published date / date posted was missing from the
reader's options on 52 of 281, 64 of 303 and 366 of 522 own test pages. Many of those pages do show the date, in
forms ai/dates.py does not read: abbreviated month names with a dot in French, Italian, Polish, German, Spanish,
Portuguese ("20 déc. 2026", "03 dic 2023", "23 paź 2021", "09. Dez. 2022", "2024 Abr 23"), day ranges ("26.–30.08.2026",
"12-14 March 2024": the first day), and dates inside a longer line ("Heure et lieu 20 déc. 2026, 14 h 30 – 16 h 30").
Written from the own test pages and training pages of the types-a lane only (no comparison or held-out page).

What it adds: for a date question of one of the three page types (recognised by its exact field list, as
ai/r2_readers.py does), options whose value is the ISO day ("YYYY-MM-DD") read from <time> elements (datetime
attribute and text), title / data-* date attributes, and short elements (<= 120 characters) holding a date. Appended
after the reader's own options, duplicates dropped, at most LIMIT more. ai/dates.py is not changed.

Switch: DATE_READER in the environment, read once by engine.py when it is imported.
  unset, "" or "0"   off: nothing changes (this module is not even imported)
  "1" or "all"       the three page types: event, news_article, job_posting
  a list             some of them: DATE_READER=event,news_article
Every other page type, product and real estate included, is untouched even with the switch on.
"""
import os
import re

SWITCH = "DATE_READER"
TYPES = ("event", "news_article", "job_posting")
FIELD = {"event": "start_date", "news_article": "published", "job_posting": "date_posted"}
LIMIT = 6

# month words: ai/dates.py's table plus the short forms and spellings seen on the training and own test pages
_EXTRA = {
    1: "janv jan. ene gen sty oca ian",
    2: "févr fevr fév fev feb. febr lut şub sub fevereiro",
    3: "mär mrz marz mars mar. mart",
    4: "avr abr kwi nis apr.",
    5: "mai. mayo mag maj",
    6: "juin giu cze haz jun.",
    7: "juil lug lip tem jul.",
    8: "août aout ago sie ağu agu aug.",
    9: "sept set wrz eyl sep.",
    10: "okt ott out paź paz eki oct.",
    11: "lis kas nov.",
    12: "déc dez dic gru ara dec.",
}


def _months():
    try:
        from dates import MONTH
        m = dict(MONTH)
    except Exception:
        m = {}
    for n, words in _EXTRA.items():
        for w in words.split():
            m.setdefault(w.rstrip("."), n)
    return m


MONTH = _months()
_MW = "|".join(sorted((re.escape(w) for w in MONTH), key=len, reverse=True))


def _month(word):
    w = word.lower().rstrip(".").replace("̇", "")
    return MONTH.get(w) or MONTH.get(w.replace("ı", "i"))


def _ok(y, m, d):
    try:
        y, m, d = int(y), int(m), int(d)
    except (TypeError, ValueError):
        return None
    if not (1990 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


_D = r"(\d{1,2})"
_Y = r"(\d{4})"
_SEP = r"\s*[-–—~]\s*"
PATTERNS = [
    # ISO and y/m/d: 2026-12-20, 2026-12-20T14:30, 2026/12/20, 2026.12.20
    (re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"), lambda m: (m.group(1), m.group(2), m.group(3))),
    # CJK: 2026年12月20日
    (re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"), lambda m: (m.group(1), m.group(2), m.group(3))),
    # day range, numeric: 26.–30.08.2026 / 26-30/08/2026 -> the first day
    (re.compile(r"(?<!\d)" + _D + r"\.?" + _SEP + r"\d{1,2}[./](\d{1,2})[./]" + _Y + r"(?!\d)"), lambda m: (m.group(3), m.group(2), m.group(1))),
    # numeric day first: 20.12.2026, 20/12/2026, 20-12-2026 (month first when the first number cannot be a month day-first)
    (re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-]" + _Y + r"(?!\d)"),
     lambda m: (m.group(3), m.group(2), m.group(1)) if int(m.group(2)) <= 12 else (m.group(3), m.group(1), m.group(2))),
    # day range with a month word: 12-14 March 2024, 12.–14. März 2024 -> the first day
    (re.compile(r"(?<!\d)" + _D + r"\.?" + _SEP + r"\d{1,2}\.?\s*(?:de\s+)?(" + _MW + r")\.?,?\s*(?:de\s+)?" + _Y + r"(?!\d)", re.I),
     lambda m: (m.group(3), _month(m.group(2)), m.group(1))),
    # 20 déc. 2026, 09. Dez. 2022, 1er mars 2024, 7 de octubre de 2026, 23 paź 2021
    (re.compile(r"(?<!\d)" + _D + r"(?:er|\.|st|nd|rd|th)?\s*(?:de\s+)?(" + _MW + r")\.?,?\s*(?:de\s+)?" + _Y + r"(?!\d)", re.I),
     lambda m: (m.group(3), _month(m.group(2)), m.group(1))),
    # Dec. 20, 2026 / AUG 04, 2023 / Oct 7 2026 / Sat, Dec 20 2026
    (re.compile(r"(?<![^\W\d_])(" + _MW + r")\.?\s+" + _D + r"(?:st|nd|rd|th)?,?\s+" + _Y + r"(?!\d)", re.I),
     lambda m: (m.group(3), _month(m.group(1)), m.group(2))),
    # 2024 Abr 23 / 2026 Dec 20
    (re.compile(r"(?<!\d)" + _Y + r"\s+(" + _MW + r")\.?\s+" + _D + r"(?!\d)", re.I), lambda m: (m.group(1), _month(m.group(2)), m.group(3))),
]


def find_dates(text, limit=12):
    """Every date in the text -> [(iso, matched text)] in text order (first match wins where patterns overlap)."""
    s = str(text or "")
    hits = []
    for rx, conv in PATTERNS:
        for m in rx.finditer(s):
            try:
                iso = _ok(*conv(m))
            except Exception:
                iso = None
            if iso:
                hits.append((m.start(), m.end(), iso, m.group(0)))
    hits.sort()
    out, last_end = [], -1
    for st, en, iso, raw in hits:
        if st < last_end:
            continue
        out.append((iso, raw))
        last_end = en
        if len(out) >= limit:
            break
    return out


def enabled(value=None):
    v = (os.environ.get(SWITCH, "") if value is None else str(value)).strip()
    if v in ("", "0"):
        return frozenset()
    if v.lower() in ("1", "all"):
        return frozenset(TYPES)
    names = {x for x in re.split(r"[\s,+]+", v) if x}
    unknown = sorted(names - set(TYPES))
    if unknown:
        raise ValueError(f"{SWITCH}: unknown page type {', '.join(unknown)} (known: {', '.join(TYPES)}; or 1 for all)")
    return frozenset(names)


_TYPES_BY_FIELDS = {}


def type_of(fields):
    if not _TYPES_BY_FIELDS:
        from fields import FIELDS
        for t in TYPES:
            _TYPES_BY_FIELDS[tuple(sorted(f["name"] for f in FIELDS.get(t, [])))] = t
    return _TYPES_BY_FIELDS.get(tuple(sorted(x["name"] for x in fields)))


_DATE_ATTRS = ("datetime", "title", "data-date", "data-datetime", "data-time", "data-start", "data-published", "aria-label")


def extras(page):
    """Date options of the page (markup already hidden by the caller when serving with hide_structured)."""
    from candidates import clean_ws, context_of, locator_for
    out = []

    def add(iso, el, ctx):
        out.append({"value": iso, "context": ctx[:120], "locator": locator_for(el)})

    doc = page.doc
    for el in doc.iter("time"):
        for src in (el.get("datetime") or "", clean_ws(el.text_content())):
            for iso, raw in find_dates(src, 2):
                add(iso, el, f"<time> {raw}")
    for el in doc.iter():
        if not isinstance(el.tag, str) or el.tag in ("script", "style", "time", "head", "meta"):
            continue
        for a in _DATE_ATTRS[1:]:
            v = el.get(a)
            if v and len(v) <= 80:
                for iso, raw in find_dates(v, 2):
                    add(iso, el, f"@{a} {raw}")
    for el, txt in page.small(120):
        if el.tag == "time":
            continue
        found = find_dates(txt, 3)
        if found:
            ctx = context_of(el)
            for iso, raw in found:
                add(iso, el, f"{raw} | {ctx}")
    return out


def add_options(page, f, fields, cands, types):
    """engine._finder_candidates calls this when DATE_READER is on: for the date question of a listed page type, the
    extra date options appended after the reader's own `cands` (duplicates by value dropped, at most LIMIT more)."""
    t = type_of(fields)
    if not t or t not in types or f.get("name") != FIELD[t]:
        return cands
    try:
        more = extras(page)
    except Exception:
        return cands
    if not more:
        return cands
    from candidates import dedupe
    return dedupe(list(cands) + more)[: len(cands) + LIMIT]
