"""Reader additions the vehicle-ad, job-posting and hotel models of 16 Dec 2026 were trained with (off by default).

The types-a lane built those models' rows with extra options from an adapter (r2_reader_plus.py in the round
<run folder>/training/2026-12-types-r2) that wrapped engine._finder_candidates. Three versions of that file trained
the three models; this module gives each page type exactly the additions of its own version:

  page type        fields                      version (round sub-folder)        final card
  vehicle_listing  mileage                     plus/_tools/r2_reader_plus.py     final/vehicle_listing.md
  job_posting      location, salary, company   plus3/_tools/r2_reader_plus.py    final/job_posting.md
  hotel_or_travel  address (street lines)      plus5/_tools/r2_reader_plus.py    final/hotel_or_travel.md

Switch: READER_PLUS in the environment, read once by engine.py when it is imported.
  unset, "" or "0"   off: nothing changes for any page type (this module is not even imported)
  "1" or "all"       the three page types above
  a list             some of them: READER_PLUS=job_posting,hotel_or_travel
With it on, a listed page type gets its extra options after the reader's own, as the adapter gave them: at most 18
found, the reader's options first, duplicates dropped (candidates.dedupe), at most 6 more kept. The page type is
recognised by its exact field list (fields.FIELDS), as in the adapter, so every other page type, product and real
estate included, is untouched even with the switch on.

The finder code below is the adapters' own, copied unchanged (each block keeps its section line). Left out: the hotel
rating and review-count additions of the earlier versions and the date additions, which no final model uses. Do not
also install an r2_reader_plus adapter (R2_READER_PLUS=1) in a process with READER_PLUS on.
Tests: autoparser/tests/test_r2_readers.py (with the round folder present it also compares this file with the adapters).
"""
import os
import re

SWITCH = "READER_PLUS"
TRAINED = {"vehicle_listing": ("mileage",), "job_posting": ("location", "salary", "company"), "hotel_or_travel": ("address",)}
LIMIT = 6          # extra options per field at most (as in the adapter)


def enabled(value=None):
    """The page types the switch turns on, as a frozenset (empty when off). An unknown page type is an error."""
    v = (os.environ.get(SWITCH, "") if value is None else str(value)).strip()
    if v in ("", "0"):
        return frozenset()
    if v.lower() in ("1", "all"):
        return frozenset(TRAINED)
    names = {x for x in re.split(r"[\s,+]+", v) if x}
    unknown = sorted(names - set(TRAINED))
    if unknown:
        raise ValueError(f"{SWITCH}: unknown page type {', '.join(unknown)} (known: {', '.join(sorted(TRAINED))}; or 1 for all)")
    return frozenset(names)


# ---------------------------------------------------------------- mileage
_NUM = r"(\d{1,3}(?:[.,\s  ']\d{3})+|\d{1,7})"
_MI = re.compile(_NUM + r"\s*(kms?|kilomet(?:er|re)s?|kil[oó]metros?|quil[oô]metros?|chilometri|miles?|mi)\b", re.I)
_MILAB = ("mileage", "odometer", "kilometerstand", "km-stand", "km stand", "laufleistung", "kilométrage", "kilometrage",
          "chilometraggio", "kilometraje", "quilometragem", "przebieg", "kilometers", "kilometres", "kilometer", "km",
          "kilometri", "kilómetros", "km driven", "kms driven", "miles")
_MILAB_RX = re.compile(r"(?:" + "|".join(re.escape(x) for x in sorted(_MILAB, key=len, reverse=True)) + r")\s*[:：]?\s*" + _NUM, re.I)


def _mile_val(num, unit="km"):
    n = int(re.sub(r"\D", "", num) or 0)
    if not 1 <= n <= 2_000_000:
        return None
    u = "mi" if unit.lower().startswith("mi") else "km"
    return {"value": n, "unit": u}


def mileage_extras(page):
    from candidates import context_of, locator_for, small_elements, clean_ws
    out = []
    for el, txt in small_elements(page):
        if len(txt) > 120:
            continue
        m = _MI.search(txt)
        v = _mile_val(m.group(1), m.group(2)) if m else None
        if v is None:
            m = _MILAB_RX.search(txt)
            v = _mile_val(m.group(1)) if m else None
        if v is not None:
            out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
        if len(out) >= 12:
            break
    for el, own in page.label_els():
        low = (own or "").strip().strip(":：").strip().lower()
        if low not in _MILAB:
            continue
        tgt = el.getnext()
        if tgt is None and el.getparent() is not None:
            tgt = el.getparent().getnext()
        if tgt is None or not isinstance(tgt.tag, str):
            continue
        t = clean_ws(tgt.text_content())[:40]
        m = re.fullmatch(r"\s*" + _NUM + r"\s*(kms?|km\.|mi|miles)?\s*", t, re.I)
        if m:
            v = _mile_val(m.group(1), m.group(2) or ("mi" if low == "miles" else "km"))
            if v is not None:
                out.append({"value": v, "context": f"{low}: {t}", "locator": locator_for(tgt)})
    return out


# ---------------------------------------------------------------- job location (07:10): the town or place of the job
_LOC_LABELS = {"location", "locations", "job location", "work location", "job locations", "city", "place of work", "workplace",
               "based in", "office", "office location", "area", "region", "standort", "arbeitsort", "einsatzort", "dienstort", "ort",
               "lieu", "lieu de travail", "localisation", "ville", "ubicación", "ubicacion", "localización", "ciudad", "lugar de trabajo",
               "sede", "località", "luogo di lavoro", "città", "plaats", "locatie", "standplaats", "werklocatie", "lokalizacja",
               "miejsce pracy", "miasto", "konum", "şehir", "lokasyon", "местоположение", "город", "место работы", "lokalita",
               "místo výkonu práce", "sijainti", "paikkakunta", "arbetsort", "plats", "sted", "arbeidssted", "勤務地", "工作地点",
               "근무지", "지역", "work place", "job site", "duty station", "posting location"}
_LOC_NAMES = re.compile(r"location|city|joblocation|job-location|job_location|workplace|locality|standort|arbeitsort|lieu|ubicacion|"
                        r"localisation|place-of-work|address-locality|addresslocality|geo", re.I)


def _loc_ok(v):
    v = (v or "").strip(" :|-–—•·,")
    if not 2 <= len(v) <= 90 or "http" in v or "@" in v or len(v.split()) > 10:
        return None
    if sum(ch.isdigit() for ch in v) > 8:
        return None
    return v


def location_extras(page):
    from candidates import context_of, locator_for, small_elements, clean_ws
    out = []
    for el, own in page.label_els():
        low = (own or "").strip().rstrip(":：").strip().lower()
        m = None
        if low not in _LOC_LABELS:
            m = re.match(r"^(.{2,30}?)\s*[:：]\s*(.+)$", own or "")
            if not m or m.group(1).strip().lower() not in _LOC_LABELS:
                continue
        if m:
            v = _loc_ok(m.group(2))
            tgt = el
        else:
            tgt = el.getnext()
            if tgt is None and el.getparent() is not None:
                tgt = el.getparent().getnext()
            if tgt is None or not isinstance(tgt.tag, str):
                continue
            v = _loc_ok(clean_ws(tgt.text_content()))
        if v:
            out.append({"value": v, "context": f"{low}: {v[:60]}", "locator": locator_for(tgt)})
        if len(out) >= 6:
            break
    for el, txt in small_elements(page):
        if len(txt) > 90:
            continue
        a = " ".join((el.get(x) or "") for x in ("class", "id", "data-testid", "itemprop", "data-automation", "aria-label"))
        if not _LOC_NAMES.search(a):
            continue
        v = _loc_ok(txt)
        if v:
            out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
        if len(out) >= 12:
            break
    return out


# ---------------------------------------------------------------- job salary (07:58): the pay as the page shows it
_SAL_LABELS = {"salary", "pay", "compensation", "wage", "wages", "remuneration", "salary range", "pay range", "base salary",
               "hourly rate", "rate", "gehalt", "vergütung", "lohn", "salaire", "rémunération", "salario", "sueldo", "retribución",
               "stipendio", "retribuzione", "salaris", "loon", "wynagrodzenie", "maaş", "ücret", "зарплата", "заработная плата",
               "plat", "mzda", "palkka", "lön", "lønn", "løn", "給与", "薪资", "薪酬", "급여", "연봉", "salário", "remuneração"}
_SAL_NAMES = re.compile(r"salary|compensation|pay-range|payrange|pay_range|wage|remuneration|gehalt|salaire|salario|pay-?rate", re.I)
_CUR = r"(?:[$€£¥₹]|USD|EUR|GBP|CHF|CAD|AUD|PLN|zł|SEK|DKK|NOK|kr|R\$|INR|Rs\.?)"
_SAL_RX = re.compile(
    rf"{_CUR}\s?\d[\d.,\s]*\s?[kK]?\s*(?:-|–|—|to|bis|à|a|até)\s*{_CUR}?\s?\d[\d.,]*\s?[kK]?"
    rf"|\d[\d.,]*\s?[kK]?\s*(?:-|–|—|to|bis)\s*\d[\d.,]*\s?[kK]?\s*{_CUR}"
    rf"|{_CUR}\s?\d[\d.,]*\s?[kK]?\s*(?:/|per|an?|par|pro|al|por)\s*(?:hour|hr|year|yr|annum|month|mo|week|day|Stunde|Jahr|Monat|heure|an|mois|hora|año|mes)"
    rf"|\d[\d.,]*\s?[kK]?\s*{_CUR}\s*(?:/|per|pro|par|al|por)?\s*(?:hour|hr|year|yr|annum|month|Stunde|Jahr|Monat|heure|an|mois|hora|año|mes|brutto|gross)", re.I)


def _sal_ok(v):
    v = (v or "").strip(" :|•·")
    if not 2 <= len(v) <= 90 or not re.search(r"\d", v) or "http" in v:
        return None
    return v


def salary_extras(page):
    from candidates import context_of, locator_for, small_elements, clean_ws
    out = []
    for el, own in page.label_els():
        low = (own or "").strip().rstrip(":：").strip().lower()
        m = None
        if low not in _SAL_LABELS:
            m = re.match(r"^(.{2,30}?)\s*[:：]\s*(.+)$", own or "")
            if not m or m.group(1).strip().lower() not in _SAL_LABELS:
                continue
        if m:
            v, tgt = _sal_ok(m.group(2)), el
        else:
            tgt = el.getnext()
            if tgt is None and el.getparent() is not None:
                tgt = el.getparent().getnext()
            if tgt is None or not isinstance(tgt.tag, str):
                continue
            v = _sal_ok(clean_ws(tgt.text_content()))
        if v:
            out.append({"value": v, "context": f"{low}: {v[:60]}", "locator": locator_for(tgt)})
        if len(out) >= 4:
            break
    for el, txt in small_elements(page):
        if len(txt) > 120:
            continue
        a = " ".join((el.get(x) or "") for x in ("class", "id", "data-testid", "itemprop", "data-automation", "aria-label"))
        v = None
        if _SAL_NAMES.search(a):
            v = _sal_ok(txt)
        if v is None:
            mm = _SAL_RX.search(txt)
            v = _sal_ok(mm.group(0)) if mm else None
        if v:
            out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
        if len(out) >= 10:
            break
    return out


# ---------------------------------------------------------------- job company (08:12): the employer as the page names it
_ORG_LABELS = {"company", "employer", "hiring company", "organization", "organisation", "company name", "hiring organization",
               "posted by", "recruiter", "arbeitgeber", "unternehmen", "firma", "entreprise", "société", "employeur", "empresa",
               "empleador", "azienda", "datore di lavoro", "werkgever", "bedrijf", "pracodawca", "şirket", "işveren", "компания",
               "работодатель", "työnantaja", "yritys", "arbetsgivare", "företag", "arbejdsgiver", "virksomhed", "arbeidsgiver",
               "会社名", "企業名", "公司", "회사", "기업", "client", "hiring for"}
_ORG_NAMES = re.compile(r"company|employer|hiring-?org|organi[sz]ation-?name|org-?name|companyname|firm-?name|advertiser", re.I)


def _org_ok(v):
    v = re.sub(r"\s+", " ", (v or "")).strip(" :|-–—•·,")
    if not 2 <= len(v) <= 80 or "http" in v or "@" in v or len(v.split()) > 9:
        return None
    return v


def company_extras(page):
    from candidates import context_of, locator_for, small_elements, clean_ws
    out = []
    for el, own in page.label_els():
        low = (own or "").strip().rstrip(":：").strip().lower()
        m = None
        if low not in _ORG_LABELS:
            m = re.match(r"^(.{2,30}?)\s*[:：]\s*(.+)$", own or "")
            if not m or m.group(1).strip().lower() not in _ORG_LABELS:
                continue
        if m:
            v, tgt = _org_ok(m.group(2)), el
        else:
            tgt = el.getnext()
            if tgt is None and el.getparent() is not None:
                tgt = el.getparent().getnext()
            if tgt is None or not isinstance(tgt.tag, str):
                continue
            v = _org_ok(clean_ws(tgt.text_content()))
        if v:
            out.append({"value": v, "context": f"{low}: {v[:60]}", "locator": locator_for(tgt)})
        if len(out) >= 4:
            break
    for el, txt in small_elements(page):
        if len(txt) > 80:
            continue
        a = " ".join((el.get(x) or "") for x in ("class", "id", "data-testid", "itemprop", "data-automation", "aria-label"))
        if _ORG_NAMES.search(a):
            v = _org_ok(txt)
            if v:
                out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
        if len(out) >= 9:
            break
    for el in page.doc.xpath("//img[@alt]")[:80]:
        alt = el.get("alt") or ""
        if re.search(r"\blogo\b", alt, re.I):
            v = _org_ok(re.sub(r"(?i)\b(company\s+)?logo\b( of| for| von| de)?", "", alt))
            if v:
                out.append({"value": v, "context": "img logo", "locator": locator_for(el)})
                break
    for t in [getattr(page, "title_tag", None)] + [clean_ws(h.text_content()) for h in page.doc.xpath("//h1")[:1]]:
        m = re.search(r"\s(?:at|bei|chez|en|presso|bij|w)\s+([^|\-–—]{2,60})(?:\s[|\-–—]|$)", t or "")
        if m:
            v = _org_ok(m.group(1))
            if v:
                out.append({"value": v, "context": "title", "locator": "title"})
    return out


# ---------------------------------------------------------------- hotel address (11:30): street lines inside longer texts
_STREET_WORDS = (r"str\.|straße|strasse|street|st\.|avenue|ave\.?|road|rd\.?|boulevard|blvd|lane|drive|dr\.|way|place|square|"
                 r"rue|chemin|allée|allee|via|viale|piazza|corso|calle|avenida|av\.|plaza|paseo|carrer|rua|travessa|platz|weg|"
                 r"gasse|ring|damm|ufer|laan|straat|plein|gracht|ulica|ul\.|cesta|utca|út|vej|gade|gatan|vägen|väg|katu|tie|"
                 r"sokak|sok\.|cadde|cad\.|mahalle|mah\.|bulvar|ulitsa|prospekt|odos|nábřeží|náměstí|ulice")
_STREET_RX = re.compile(rf"(?i)(?:\b(?:{_STREET_WORDS})\b|(?:{_STREET_WORDS})(?=\s|\d|,))")
_HAS_NUM = re.compile(r"\b\d{1,5}[a-zA-Z]?\b")
_POSTAL = re.compile(r"\b\d{4,5}\b|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
_SPLIT = re.compile(r"\s*(?:[|•·;\n\u2022]|\s{2,}|\s[-–—]\s|(?<=\D)/(?=\D))\s*")


def address_extras(page):
    from candidates import context_of, locator_for
    out, seen = [], set()
    for el, txt in page.small(300):
        if len(txt) < 8:
            continue
        segs = [x.strip(" ,") for x in _SPLIT.split(txt) if x and x.strip(" ,")]
        for i, seg in enumerate(segs):
            if not 6 <= len(seg) <= 120 or not _HAS_NUM.search(seg):
                continue
            if not (_STREET_RX.search(seg) or (_POSTAL.search(seg) and len(seg.split()) >= 3)):
                continue
            if re.search(r"(?i)\b(tel|phone|fax|e-?mail|@|http|www\.|©|copyright)\b", seg):
                continue
            v = seg
            if i + 1 < len(segs) and _POSTAL.search(segs[i + 1]) and len(segs[i + 1]) <= 60 and not _POSTAL.search(seg):
                v = f"{seg}, {segs[i + 1]}"
            k = v.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append({"value": v[:200], "context": context_of(el), "locator": locator_for(el)})
            if len(out) >= 6:
                return out
    return out


EXTRAS = {("vehicle_listing", "mileage"): mileage_extras, ("job_posting", "location"): location_extras,
          ("job_posting", "salary"): salary_extras, ("job_posting", "company"): company_extras,
          ("hotel_or_travel", "address"): address_extras}


def extras(page, page_type, field_name):
    fn = EXTRAS.get((page_type, field_name))
    if fn is None:
        return []
    try:
        return fn(page)[: LIMIT * 3]
    except Exception:
        return []


# ---------------------------------------------------------------- the page type, by its exact field list (as the adapter)
_TYPES_BY_FIELDS = {}


def type_of(fields):
    if not _TYPES_BY_FIELDS:
        from fields import FIELDS
        for t in TRAINED:
            _TYPES_BY_FIELDS[tuple(sorted(f["name"] for f in FIELDS.get(t, [])))] = t
    return _TYPES_BY_FIELDS.get(tuple(sorted(x["name"] for x in fields)))


def add_options(page, f, fields, cands, types):
    """The adapter's wrapper: for a page type in `types` and one of its trained fields, the extra options appended after
    the reader's own `cands` (engine._finder_candidates calls this when READER_PLUS is on)."""
    t = type_of(fields)
    if t and t in types and f["name"] in TRAINED[t]:
        more = extras(page, t, f["name"])
        if more:
            from candidates import dedupe
            cands = dedupe(list(cands) + more)[: len(cands) + LIMIT]
    return cands
