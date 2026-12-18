"""Dates as people write them on real pages, in the languages our sites use.
find_date(text) -> ("YYYY-MM-DD", matched text) or None;  day_of(value) -> (y, m, d) or None.
Numeric d.m.y / d/m/y are read day-first (most of the world); y-m-d and month-name forms are unambiguous.
"""
import re

_MONTHS = {
    1: "january jan januar janvier enero janeiro gennaio januari stycznia styczeń ocak января январь янв",
    2: "february feb februar février fevrier febrero fevereiro febbraio februari lutego luty şubat subat февраля февраль фев",
    3: "march mar märz maerz mars marzo março marco maart marca marzec mart марта март",
    4: "april apr avril abril aprile kwietnia kwiecień nisan апреля апрель апр",
    5: "may mai mayo maio maggio mei maja maj mayıs mayis мая май",
    6: "june jun juni juin junio junho giugno czerwca czerwiec haziran июня июнь",
    7: "july jul juli juillet julio julho luglio lipca lipiec temmuz июля июль",
    8: "august aug août aout agosto augustus sierpnia sierpień ağustos agustos августа август авг",
    9: "september sep sept septembre septiembre setembro settembre września wrzesień eylül eylul сентября сентябрь сен",
    10: "october oct oktober octobre octubre outubro ottobre okt października październik ekim октября октябрь окт",
    11: "november nov novembre noviembre novembro listopada listopad kasım kasim ноября ноябрь ноя",
    12: "december dec dezember décembre decembre diciembre dezembro dicembre grudnia grudzień aralık aralik декабря декабрь дек",
}
MONTH = {w: n for n, words in _MONTHS.items() for w in words.split()}
_MW = "|".join(sorted((re.escape(w) for w in MONTH), key=len, reverse=True))


def _month(word):
    """Month number of a matched month word. Python lowercases the Turkish capital İ to 'i' + a combining dot
    ("EKİM" -> "eki̇m"), which no table spells; drop the dot (and read a dotless ı as i) before the lookup."""
    w = word.lower().replace("̇", "")
    return MONTH.get(w) or MONTH.get(w.replace("ı", "i"))

_PATTERNS = [
    # 2026-10-07 / 2026-10-07T12:00
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})"), lambda m: (m.group(1), m.group(2), m.group(3))),
    # 2026/10/07, 2026.10.07
    (re.compile(r"\b(\d{4})[./](\d{1,2})[./](\d{1,2})\b"), lambda m: (m.group(1), m.group(2), m.group(3))),
    # 07.10.2026, 7/10/2026, 07-10-2026 (day first)
    (re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b"), lambda m: (m.group(3), m.group(2), m.group(1))),
    # 7 Ekim 2026, 7. Oktober 2026, 7 de octubre de 2026, 7 октября 2026
    (re.compile(rf"\b(\d{{1,2}})\.?\s*(?:de\s+)?({_MW})\.?,?\s*(?:de\s+)?(\d{{4}})\b", re.I), lambda m: (m.group(3), _month(m.group(2)), m.group(1))),
    # October 7, 2026 / Oct 7 2026
    (re.compile(rf"\b({_MW})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I), lambda m: (m.group(3), _month(m.group(1)), m.group(2))),
]


def _valid(y, m, d):
    try:
        y, m, d = int(y), int(m), int(d)
    except (TypeError, ValueError):
        return None
    return (f"{y:04d}", f"{m:02d}", f"{d:02d}") if 1990 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31 else None


def find_date(text):
    """First date in the text -> ("YYYY-MM-DD", matched string)."""
    s = str(text or "")
    best = None
    for rx, conv in _PATTERNS:
        m = rx.search(s)
        if m:
            v = _valid(*conv(m))
            if v and (best is None or m.start() < best[2]):
                best = ("-".join(v), m.group(0), m.start())
    return (best[0], best[1]) if best else None


def find_all(text, limit=200):
    """Every date in the text -> [("YYYY-MM-DD", matched text)], in page order."""
    s = str(text or "")
    out = []
    for rx, conv in _PATTERNS:
        for m in rx.finditer(s):
            v = _valid(*conv(m))
            if v:
                out.append((m.start(), "-".join(v), m.group(0)))
            if len(out) >= limit:
                break
    return [(iso, raw) for _, iso, raw in sorted(out)]


def day_of(value):
    f = find_date(value)
    return tuple(f[0].split("-")) if f else None


def has_time(value):
    return bool(re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", str(value)))
