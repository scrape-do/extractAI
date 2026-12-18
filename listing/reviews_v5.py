"""Reviews reader v5 (17 Dec 2026, phase 7 round 2): switch LISTING_REVIEWS_V5=1 on top of LISTING_REVIEWS_V3=1, off by
default (with the switch off nothing here is imported). Values only, where v1-v4 read no day / a label as author:
  date a. a date glued to the words around it ("James Forster12/15/2026Located", "p.kamtoMay 23, 2026"): the card's
          text outside the review's own text, split where letters meet digits or a lower-case letter meets a capital,
          read again;
       b. an ambiguous numeric date (both parts 12 or less) is read month-first on pages of generic and US domains
          (.com .net .org .us .edu .gov), day-first elsewhere; an unambiguous one either way.
  author c. "<field>: <value>" read as the author (e.g. "State/Province: GA") gives way to the value of a "Name: X" /
          "Nom: X" / "Autor: X" option of the card.
"""
import re

US_TLD = re.compile(r"\.(?:com|net|org|us|edu|gov)(?:[:/]|$)", re.I)
NUMD = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?!\d)")
NAME_LAB = re.compile(r"^\s*(?:name|nom|nombre|naam|nome|navn|imię|имя|имʼя|autor|author|auteur|by|von|par)\s*:\s*(.+)$", re.I)


def _split(t):
    t = re.sub(r"(?<=[a-zà-ÿа-я.])(?=[A-ZÀ-ÞА-Я])", " ", t or "")
    t = re.sub(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])", " ", t)
    return t


def _num_date(t, url):
    for m in NUMD.finditer(t or ""):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not 1990 <= y <= 2035:
            continue
        if a > 12 and 1 <= b <= 12:
            d, mo = a, b
        elif b > 12 and 1 <= a <= 12:
            d, mo = b, a
        elif 1 <= a <= 12 and 1 <= b <= 12:
            if US_TLD.search(url or ""):
                mo, d = a, b
            else:
                d, mo = a, b
        else:
            continue
        if 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def apply(out, card, url, dates, txt, info=None):
    w = dict(out)
    if not dates.day_of(w.get("date")):
        rest = txt(card) if card is not None else ""
        body = w.get("text") or ""
        if body and body in rest:
            rest = rest.replace(body, " ")
        d = _num_date(rest, url)
        if not d:
            f = dates.find_all(_split(rest), limit=5)
            d = f[0][0] if f else None
        if d:
            w["date"] = d
    au = w.get("author") or ""
    if ":" in au and not NAME_LAB.match(au) and info:
        for e, t in info:
            m = NAME_LAB.match(t or "")
            if m and 1 < len(m.group(1).strip()) <= 60:
                w["author"] = m.group(1).strip()
                break
    return w
