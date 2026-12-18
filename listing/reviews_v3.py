"""Reviews reader v3 (17 Dec 2026, phase 7): switch LISTING_REVIEWS_V3=1, off by default (with the switch off nothing
here is imported). Values only; the block finder, the ranker and the pickers are unchanged.

- rating, only where v1/v2 read none:
  a. a group of 3-10 star icons under one parent: given stars by a full/enabled/active class in the icon or inside it,
     empty ones by empty/disabled/deactive/gray, half stars count 0.5; all alike and none empty -> all count (5 at most)
  b. a number beside a star icon (<span>4.5<span class="sstar">)
  c. a number 0-10 inside a rating / rate / score / note element (not a count, total, vote or like box)
  d. three numbers in a row read as worst / value / best ("1 4.8 5")
  e. a percentage in a rating element ("80%" -> 80)
- author: a label is never the author (a text ending in ':', "Author", "Name", "Read more", "Reply" ...), nor one to
  three capitals that are another option's initials (an avatar); the next option is taken.
"""
import re

STARISH = re.compile(r"star|rating|rate|score|stern|étoile|estrell|stell|yildiz|bewert|note|valuta|raty", re.I)
FULL3 = re.compile(r"full|filled|(?<![a-z])active|enabled|\bon\b|is-on|(?<=[_-])on\b|checked|selected|solid|voll|\bfas\b|fa-solid|nocolor|yellow|gold", re.I)
EMPTY3 = re.compile(r"empty|\boff\b|outline|-o\b|blank|grey|gray|disabled|deactiv|inactive|unactive|leer|\bfar\b|fa-regular|none\b", re.I)
HALF3 = re.compile(r"half|-o-half", re.I)
NOT_BOX = re.compile(r"count|total|vote|helpful|like|reply|share|flag|number-of|anzahl", re.I)
NUM = re.compile(r"^(10|[0-9](?:[.,]\d{1,2})?)$")
LABELS = re.compile(r"^(?:автор|author|autor|auteur|autore|nom|name|navn|naam|imię|имя|read\s*more|mehr\s*lesen|lire\s*la\s*suite|"
                    r"leer\s*más|leggi\s*tutto|подробнее|читать\s*далее|ещё|more|reply|antworten|répondre|responder|ответить|share|"
                    r"teilen|report|melden|helpful|hilfreich|overall(?:\s+\w+)?|gesamt\w*|note|rating|bewertung)\s*:?$", re.I)


def _cls(e):
    return " ".join(filter(None, (e.get("class"), e.get("id"))))


def _t(e):
    return re.sub(r"\s+", " ", e.text_content() or "").strip()


def _sub_cls(e):
    return " ".join(_cls(x) for x in e.iter() if isinstance(x.tag, str))


def _star_groups(card):
    for p in card.iter():
        if not isinstance(p.tag, str):
            continue
        kids = [k for k in p if isinstance(k.tag, str) and k.tag not in ("meta", "br")]
        if not 3 <= len(kids) <= 10 or len({k.tag for k in kids}) != 1:
            continue
        if any(len(_t(k)) > 2 and not re.fullmatch(r"[★☆✩✭✮]+", _t(k)) for k in kids):
            continue
        subs = [_sub_cls(k) for k in kids]
        starry = STARISH.search(_cls(p)) or all(STARISH.search(s) for s in subs)
        if not starry or not all(s or k.tag in ("svg", "i", "img", "span", "li", "u") for s, k in zip(subs, kids)):
            continue
        yield p, kids, subs


def _rating_stars(card):
    for p, kids, subs in _star_groups(card):
        if all(not s for s in subs):
            continue
        full = sum(1 for s in subs if FULL3.search(s) and not EMPTY3.search(s) and not HALF3.search(s))
        half = sum(1 for s in subs if HALF3.search(s))
        empty = sum(1 for s in subs if EMPTY3.search(s) and not HALF3.search(s))
        if full + half + empty == len(kids) and (full or half) and len(kids) <= 10:
            v = full + 0.5 * half
            return str(int(v)) if v == int(v) else str(v)
        if not full and not half and empty and len(kids) == 5 and len(set(subs)) == 2:
            return str(len(kids) - empty)
        if len(set(subs)) == 1 and not EMPTY3.search(subs[0]) and len(kids) <= 5:
            return str(len(kids))
        if len(set(subs)) == 2 and len(kids) == 5 and not full and not empty:
            return None
    return None


def _rating_number(card):
    for e in card.iter():   # b. a number with a star icon inside or right after it
        if not isinstance(e.tag, str):
            continue
        own = (e.text or "").strip()
        if NUM.match(own):
            nxt = e.getnext()
            if any(STARISH.search(_cls(k)) for k in e if isinstance(k.tag, str)) or (nxt is not None and isinstance(nxt.tag, str) and STARISH.search(_cls(nxt)) and not _t(nxt)):
                return own
    for e in card.iter():   # c. a number 0-10 inside a rating element
        if not isinstance(e.tag, str):
            continue
        c = _cls(e)
        if not c or not STARISH.search(c) or NOT_BOX.search(c):
            continue
        for d in e.iter():
            if d is e or not isinstance(d.tag, str) or len(d):
                continue
            if NOT_BOX.search(_cls(d)):
                continue
            t = _t(d)
            if NUM.match(t):
                return t
        own = (e.text or "").strip()
        m = re.fullmatch(r"(\d{1,3})\s?%", own) or re.fullmatch(r"(\d{1,3})\s?%", _t(e))   # e. a percentage
        if m and int(m.group(1)) <= 100:
            return m.group(1)
    for e in card.iter():   # d. worst / value / best
        if not isinstance(e.tag, str):
            continue
        kids = [k for k in e if isinstance(k.tag, str)]
        if len(kids) == 3 and all(re.fullmatch(r"\d{1,3}(?:[.,]\d{1,2})?", _t(k) or "x") for k in kids):
            a, b, c = (float(_t(k).replace(",", ".")) for k in kids)
            if a in (0.0, 1.0) and c in (5.0, 10.0, 100.0) and a <= b <= c and b != a:
                return _t(kids[1])
    return None


def rating_v3(card):
    if card is None:
        return None
    return _rating_stars(card) or _rating_number(card)


UIW = re.compile(r"^(?:read\s*more|mehr\s*lesen|weiterlesen|lire\s*la\s*suite|leer\s*más|leggi\s*tutto|подробнее|читать\s*далее|"
                 r"reply|antworten|répondre|responder|ответить|share|teilen|partager|report|melden|signaler|helpful|hilfreich)$", re.I)
BYW = re.compile(r"^(?:by|par|por|von|door|av|od|di|de|от|автор)\s+(.+)$", re.I)


def _initials(s):
    return bool(re.fullmatch(r"[A-ZА-ЯЁ]{1,3}", s or ""))


def fix(out, card, info, order, dates, clean_author, not_author):
    """out: the v2 card values; info/order: the author candidates (element, text) and the picker's ranking.
    Author: only when the read author is a bare label ("Author", "Nom", "Read more") or avatar initials, and the card
    holds the value itself: "<label>: <value>", a by-word line ("Par X"), or for initials the option they start."""
    w = dict(out)
    if w.get("rating") in (None, ""):
        r = rating_v3(card)
        if r:
            w["rating"] = r
    if info and order and w.get("author"):
        texts = [(info[i][1] or "").replace("\xa0", " ").strip() for i in order]
        cur = (w.get("author") or "").strip()
        lab = cur.rstrip(": ").strip()
        val = None
        if UIW.match(lab):
            val = next((o for i_, o in zip(order, texts) if o != cur and re.search(r"[^\W\d_]", o) and len(o) <= 40 and not UIW.match(o)
                        and not LABELS.match(o.rstrip(": ")) and not dates.find_date(o) and not not_author(info[i_][0], info[i_][1])), None)
        elif LABELS.match(lab):
            for o in texts:
                m = re.match(re.escape(lab) + r"\s*:\s*(.+)$", o, re.I)
                if m and re.search(r"[^\W\d_]", m.group(1)) and len(m.group(1)) <= 60:
                    val = m.group(1)
                    break
            if val is None:
                for o in texts:
                    m = BYW.match(o)
                    if m and re.search(r"[^\W\d_]", m.group(1)) and len(m.group(1)) <= 40 and not dates.find_date(m.group(1)):
                        val = m.group(1)
                        break
        elif _initials(cur):
            val = next((o for o in texts if o != cur and o[:1].upper() == cur[:1] and re.match(r"[^\W\d_][a-zа-яё]", o) and len(o) <= 40
                        and not re.match(re.escape(cur) + r"(?![a-zа-яё])", o)
                        and not LABELS.match(o.rstrip(": ")) and not dates.find_date(o)), None)
        if val:
            w["author"] = clean_author(val, dates)
    return w
