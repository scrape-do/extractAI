"""Reviews of a page (author, rating, date, text per review), for serving, behind the switch LISTING_REVIEWS=1 (off by
default: serve_reviews() returns None and nothing else in listing/ imports this module). 16 Dec 2026, lists lane.

  serve_reviews(html, url)           -> None with the switch off; else {"reviews": [...], "source": "markup" | "model" | None}
  read_reviews(html, url, mode)      mode "served": the page's own review markup first (the marked-up reviews the page
                                     also shows in its text), else the model; "model": the model alone

The model: the list model's block finder (groups.candidate_groups) proposes repeated blocks; a listwise ranker
(reviews_models/reviews_v0.json, re-fitted 16 Dec 19:05 on 1,097 training pages of 389 sites, two-source labels:
marked-up reviews found in the visible text and one block holding each in its own card) picks the review list; in each
card trained pickers (reviews_models/card_v1.json: the text picker re-fitted on 10,372 cards, the author picker of the
first night, 4,085 cards) read the text and the author, rules read rating and date, and reader v2
(date fallback to the card's first date, author from "posted by" texts with by-words and dates cut, rating from a
label in other digits or stars drawn in a star box) fills what the plain readers miss.

The functions below started as the round's measured code (<run folder>/training/2026-12-lists-r1/tools/:
b2_reviews.py, b3_model.py, b5_cardmodel.py, a5_stage_cards.py, c3_review_e2e.py, c4_as_served.py), copied verbatim by
<scratch>/night/lists/gen/make_reviews_module.py at 18:4x; this file is the master since. Value readers added 19:50-20:40
(the model's inputs unchanged; tests/test_reviews.py): dates in more languages and year-first forms (_DatesX), a score
label read whole ("10/10" was read as 0), star class tokens and CSS rating variables, Font Awesome and "inactive" star
states, the author picker's choice passed over when it is a label, the stars' words, an icon word, avatar initials or
an e-mail address, the text picker's choice passed over when it is the "posted by" line or a reply nested in the card;
(20:45) the picked block joined by its container's other cards of the same tag and class word (with_siblings: the
block finder splits a WooCommerce list by "byuser bypostauthor" and "odd alt" classes); (20:55) dates glued to a word
("køber15 januar 2025"), spaced ("24. 9. 2018") and US "4/23/2019" when the day-first reading is no date. Checked on
250 training sites too (one page each; values never tuned there): found 2,000 -> 2,017, date 82.7 -> 84.0, author and
rating better on 9 and 13 pages, worse on 1 and 1 (the old reader read 5 from "2025/10" by luck). (21:00) More star
forms: any data-*rating* attribute (data-initial-rating, data-rateyo-rating), a score element out of ten, the stars'
own "★★★★☆" element, a width on the class-less child of a star box, meta tags left in a star box; CSS rating variables
never named best/max/fill/count. Training sites rating 91.3 -> 93.2 (18 page-fields better, none worse). (21:05) The
author picker's choice is also passed over when it is a date, a label ("Grade", "From", "Response") or a name in the
shop's nested answer; a displayed author is cut at its separators to the first named part ("5/5 · Haroon R. · Verified
buyer" -> "Haroon R."). Training sites author 92.8 -> 93.3. (21:10) Persian (Jalali) dates, "1403/05/13" and
"13 مرداد 1403", read as their Gregorian day: training sites date 84.0 -> 85.7. (22:05) An author-named part is taken
when the rest of the picked author is a place in brackets or a repeat ("J (United States)", "P P"); "verifiedVerified
purchase" is a label.
Numbers at 22:05 (<scratch>/night/lists/rv_unseen.py; found / author / rating / date):
  135 unseen-site pages (1,296 shown marked-up reviews), model alone: 1,269 (97.9%) / 96.5 / 98.8 / 95.4;
      structured data removed: 1,277 (98.5%) / 96.5 / 96.2 / 93.4
  60 comparison pages (509): served 509 / 99.2 / 100 / 99.0; model alone 498 / 96.0 / 99.0 / 96.1 (Scrapfly 502 / 98.8 /
      99.8 / 98.6); structured data removed 495 / 96.6 / 99.0 / 95.4 (Scrapfly 480 / 97.9 / 99.0 / 95.7)
"""
import html as htmllib
import json
import math
import os
import re

import numpy as np
from lxml import html as lhtml

import common as C
import dates   # ai/dates.py (on sys.path wherever listing/ runs with ai/)
import rank

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.environ.get("LISTING_REVIEWS_MODELS") or os.path.join(HERE, "reviews_models")
_M = {}


def _models():
    if not _M:
        with open(os.path.join(MODELS, "reviews_v0.json"), encoding="utf-8") as f:
            _M["ranker"] = json.load(f)
        with open(os.path.join(MODELS, "card_v1.json"), encoding="utf-8") as f:
            _M["cards"] = json.load(f)
    return _M["ranker"], _M["cards"]


SKIP = {"script", "style", "noscript", "template", "svg", "head", "title", "option", "select", "textarea", "iframe"}
REVIEW_WORDS = re.compile(r"review|rezension|bewertung|avis|opinion|opinie|recens|rese[nñ]a|valora|yorum|değerlendirme|otzyv|отзыв|"
                          r"comment|testimon|feedback|erfahrung|beoordeling|anmeldelse|omd[oö]me|arvostel|hodnocen|レビュー|口コミ|评价|評價|리뷰|후기", re.I)
RATING_CUE = re.compile(r"star|rating|stars|rate\b|bewert|puan|note\b|valuta|ocen|estrel|[eé]toile|stern|★|☆", re.I)
EXTRA = ["date_frac", "rating_frac", "mean_len_long", "head_review", "words_review"]
AUTH = re.compile(r"author|reviewer|review-?name|user-?name|username|nick|customer|kunde|auteur|autor|consumer|member|profile|byline|\bname\b", re.I)
RATE_ATTR = re.compile(r"(\d(?:[.,]\d+)?)\s*(?:/|out of|von|sur|su|de|z|of|из|üzerinden)\s*(5|10)\b", re.I)
RATE_CLS = re.compile(r"star|rating|rate|review-score|score|bewert|note|valuta", re.I)
EMPTY = re.compile(r"empty|off\b|outline|-o\b|blank|grey|gray|disabled|inactive|unactive|half|leer|\bfar\b|fa-regular", re.I)   # far = Font Awesome's outline star (20:30)
FULL = re.compile(r"full|filled|(?<![a-z])active|\bon\b|(?<=[_-])on\b|checked|selected|solid|voll|\bfas\b|fa-solid", re.I)   # not "inactive"; star_on; fas (20:30)
POS_T = re.compile(r"review|comment|content|body|text|descr|message|excerpt|opinion|testimon|bewert|avis|quote|rezens|recens", re.I)
NEG_T = re.compile(r"author|user|name|date|time|rating|star|title|head|meta|verif|reply|response|helpful|footer|vote|badge|avatar|image|photo|product|variant|answer|label", re.I)
POS_A = re.compile(r"author|user|name|reviewer|nick|customer|byline|profile|kunde|auteur|autor|client|member|consumer", re.I)
NEG_A = re.compile(r"date|time|rating|star|title|verif|helpful|reply|badge|product|variant|location|country|content|body|text|descr|vote|label|count", re.I)
TAGS_T = ["p", "div", "span", "blockquote", "q", "li", "td", "dd", "section", "article"]
TAGS_A = ["span", "strong", "b", "a", "div", "p", "cite", "h3", "h4", "h5", "h6", "li", "dt", "figcaption"]
GENERIC = re.compile(r"^(verified( buyer| purchase| reviewer| customer)?|anonymous|reply|helpful|report|read more|show more|share|like|"
                     r"zweryfikowan\w*|verifizierter? k\w+|achat vérifié|compra verificada|\d+)$", re.I)
K = 9
BY = re.compile(r"^\s*(?:posted by|reviewed by|written by|review by|by|von|par|por|di|door|od|av|autor|author|name)\s*:?\s+", re.I)
BY_PREF = re.compile(r"^\s*(?:posted by|reviewed by|written by|review by)\s", re.I)
TAIL = re.compile(r"(?:[\s,;:|·•\-–—(]+(?:on|am|le|el|il|op|den|dne|the|at))?[\s,;:|·•\-–—(]*$", re.I)
DIG = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
STAR_BOX = re.compile(r"star|rating|rate|score|bewert|note|valuta", re.I)
FULL_C = re.compile(r"full|filled|(?<![a-z])active|\bon\b|is-on|(?<=[_-])on\b|checked|selected|solid|voll|\bfas\b|fa-solid", re.I)
EMPTY_C = re.compile(r"empty|\boff\b|outline|-o\b|blank|grey|gray|disabled|inactive|unactive|half|leer|\bfar\b|fa-regular", re.I)


class _DatesX:
    """Dates for the values the reviews reader returns (16 Dec 19:50): ai/dates.py's forms with the month names of more
    languages (Czech, Slovak, Hungarian, Nordic, Finnish, Romanian, Ukrainian, Baltic, South Slavic, Bulgarian, Greek,
    Catalan, Indonesian, Arabic) and the usual abbreviations (French janv. févr. avr. juil., Spanish, Italian,
    Portuguese, Dutch, Polish, Turkish, Russian), plus year-first forms (2026年1月18日, 2026년 1월 18일, 2026. január 18.,
    2026 m. sausio 18 d., 2026. gada 18. janvāris). The model's inputs keep ai/dates.py (the ranker and the pickers were
    trained on it); only the values read use this."""
    EXTRA = {
        1: "ledna leden januára január januara janv tammikuuta tammikuu ianuarie ian січня січень janvāris janvārī sausio jaanuar "
           "siječnja siječanj јануар януари ιανουαρίου ιανουάριος gener ene gen sty oca янв. يناير",
        2: "února únor unora februára február februara febr helmikuuta helmikuu februarie лютого лютий februāris februārī vasario "
           "veebruar veljače veljača februar фебруар февруари φεβρουαρίου φεβρουάριος febrer fév févr fev lut şub фев. فبراير",
        3: "března březen brezna marca marec március marts maaliskuuta maaliskuu martie березня березень martā kovo märts "
           "ožujka ožujak mart март μαρτίου μάρτιος març maret mrt مارس",
        4: "dubna duben apríla apríl aprila április huhtikuuta huhtikuu aprilie квітня квітень aprīlis aprīlī balandžio aprill "
           "travnja travanj април απριλίου απρίλιος abril avr abr kwi nis",
        5: "května květen kvetna mája máj maja május toukokuuta toukokuu травня травень maijs maijā gegužės svibnja svibanj мај "
           "μαΐου μαΐου μάιος maig mag مايو",
        6: "června červen cervna júna jún juna június kesäkuuta kesäkuu iunie iun червня червень jūn jūnijs jūnijā birželio juuni "
           "lipnja lipanj junij јун юни ιουνίου ιούνιος juny giu cze haz июн يونيو",
        7: "července červenec cervence júla júl jula július heinäkuuta heinäkuu iulie iul липня липень jūl jūlijs jūlijā liepos "
           "juuli srpnja srpanj julij јул юли ιουλίου ιούλιος juliol juil lug lip tem июл يوليو",
        8: "srpna srpen augusta augusztus augusti elokuuta elokuu серпня серпень augusts augustā rugpjūčio kolovoza kolovoz "
           "avgust август αυγούστου αύγουστος agost agustus ago sie ağu أغسطس",
        9: "září zari septembra szeptember syyskuuta syyskuu septembrie вересня вересень septembris septembrī rugsėjo rujna rujan "
           "septembar септембар септември σεπτεμβρίου σεπτέμβριος setembre set wrz eyl سبتمبر",
        10: "října říjen rijna októbra október oktobra lokakuuta lokakuu octombrie жовтня жовтень oktobris oktobrī spalio "
            "oktoober oktobar октобар октомври οκτωβρίου οκτώβριος octubre ott paź eki окт. أكتوبر",
        11: "listopadu novembra marraskuuta marraskuu noiembrie листопада листопад novembris novembrī lapkričio "
            "studenoga studenog studeni novembar новембар ноември νοεμβρίου νοέμβριος novembre lis kas نوفمبر",
        12: "prosince prosinec decembra joulukuuta joulukuu decembrie грудня грудень decembris decembrī gruodžio detsember "
            "desember prosinca prosinac decembar децембар декември δεκεμβρίου δεκέμβριος desembre desember dez déc dic des gru ara ديسمبر",
    }

    def __init__(self):
        words = dict(dates.MONTH)
        for n, ws_ in self.EXTRA.items():
            for w in ws_.split():
                w = w.rstrip(".").lower()
                if w and w not in words:
                    words[w] = n
        self.MONTH = words
        mw = "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))
        mon = self._month
        self.P = [
            (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})"), lambda m: (m.group(1), m.group(2), m.group(3))),
            (re.compile(r"\b(\d{4})[./](\d{1,2})[./](\d{1,2})\b"), lambda m: (m.group(1), m.group(2), m.group(3))),
            (re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b"), lambda m: (m.group(3), m.group(2), m.group(1))),
            (re.compile(rf"(?<!\d)(\d{{1,2}})\.?\s*(?:de\s+)?({mw})\.?,?\s*(?:de\s+)?(\d{{4}})\b", re.I), lambda m: (m.group(3), mon(m.group(2)), m.group(1))),
            (re.compile(rf"\b({mw})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I), lambda m: (m.group(3), mon(m.group(1)), m.group(2))),
            (re.compile(r"(\d{4})\s*[年년]\s*(\d{1,2})\s*[月월]\s*(\d{1,2})"), lambda m: (m.group(1), m.group(2), m.group(3))),
            (re.compile(rf"\b(\d{{4}})\.?\s*(?:m\.\s*)?({mw})\.?\s+(\d{{1,2}})\b", re.I), lambda m: (m.group(1), mon(m.group(2)), m.group(3))),
            (re.compile(rf"\b(\d{{4}})\.\s*gada\s+(\d{{1,2}})\.\s*({mw})", re.I), lambda m: (m.group(1), mon(m.group(3)), m.group(2))),
            # (20:55) "24. 9. 2018" (Czech, Slovak, German with spaces); a US "4/23/2019" only when the day-first reading is no date
            (re.compile(r"(?<!\d)(\d{1,2})\.\s(\d{1,2})\.\s?(\d{4})\b"), lambda m: (m.group(3), m.group(2), m.group(1))),
            (re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})\b"), lambda m: (m.group(3), m.group(1), m.group(2)) if int(m.group(2)) > 12 else (None, None, None)),
            # (21:10) Persian dates: 1403/05/13 and "13 مرداد 1403" (years 1300-1499 of the Jalali calendar), as Gregorian days
            (re.compile(r"(?<!\d)(1[34]\d\d)[/.-](\d{1,2})[/.-](\d{1,2})(?!\d)"), lambda m: self.jalali(m.group(1), m.group(2), m.group(3))),
            (re.compile(r"(?<!\d)(\d{1,2})\s+(" + "|".join(self.JALALI_M) + r")\s+(1[34]\d\d)(?!\d)"),
             lambda m: self.jalali(m.group(3), self.JALALI_M[m.group(2)], m.group(1))),
        ]

    def _month(self, word):
        w = word.lower().replace("̇", "")
        return self.MONTH.get(w) or self.MONTH.get(w.replace("ı", "i"))

    JALALI_M = {w: i + 1 for i, w in enumerate("فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند".split())}

    @staticmethod
    def jalali(jy, jm, jd):
        """(21:10) A Persian (Jalali) date -> the Gregorian one (the usual jdf arithmetic); Iranian shops show 1403/05/13."""
        jy, jm, jd = int(jy) + 1595, int(jm), int(jd)
        if not (1 <= jm <= 12 and 1 <= jd <= 31):
            return None, None, None
        days = -355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + jd + ((jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186)
        gy = 400 * (days // 146097)
        days %= 146097
        if days > 36524:
            days -= 1
            gy += 100 * (days // 36524)
            days %= 36524
            if days >= 365:
                days += 1
        gy += 4 * (days // 1461)
        days %= 1461
        if days > 365:
            gy += (days - 1) // 365
            days = (days - 1) % 365
        gd = days + 1
        mdays = [31, 29 if (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        gm = 0
        while gm < 12 and gd > mdays[gm]:
            gd -= mdays[gm]
            gm += 1
        return gy, gm + 1, gd

    @staticmethod
    def _valid(y, m, d):
        return dates._valid(y, m, d)

    def find_all(self, text, limit=200):
        s = str(text or "")
        out = []
        for rx, conv in self.P:
            for m in rx.finditer(s):
                v = self._valid(*conv(m))
                if v:
                    out.append((m.start(), "-".join(v), m.group(0)))
                if len(out) >= limit:
                    break
        out.sort()
        seen, res = set(), []
        for st, iso, raw in out:      # one date per place in the text (two forms can read the same words)
            if st in seen:
                continue
            seen.add(st)
            res.append((iso, raw))
        return res

    def find_date(self, text):
        f = self.find_all(text, limit=50)
        return f[0] if f else None

    def day_of(self, value):
        f = self.find_date(value)
        return tuple(f[0].split("-")) if f else None


DX = _DatesX()

# (16 Dec 19:55) rating and author reading, values only (the model's inputs are unchanged):
#  - a rating label is a value of 1-2 digits not glued to other digits and at most its scale ("10/10" read 0 before)
#  - when nothing else gives a rating: one class token naming the stars ("star5", "rating-45", "betyg5"), or a CSS
#    variable holding it ("--el-rating-val: 5.0")
#  - the author picker's choice is passed over when it is a label ("Von", "Written by", "verified", "Note", "out of 5")
#    or sits in a rating box (the stars' own words, "Excelente") without an author class: the picker's next option is
#    taken ("Anonymous" stays: shops show it as the author)
RATE_ATTR2 = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d+)?)\s*(?:/|out of|von|sur|su|de|z|of|из|üzerinden)\s*(5|10)\b", re.I)
STAR_TOK = re.compile(r"(?:^|\s)[\w-]*?(?:stars?|rating|rate|score|betyg|stjern\w*|stern\w*)[-_]?(\d{1,2})(?=\s|$)", re.I)
CSS_RATE = re.compile(r"--(?![\w-]*(?:best|worst|max|min|fill|percent|count|size|gap|width|height|color|spacing))[\w-]*(?:rating|stars?|score)[\w-]*\s*:\s*(\d(?:\.\d+)?)\b", re.I)
DATA_RATE = re.compile(r"^data-[\w-]*(?:rating|score|stars?)[\w-]*$", re.I)
DATA_NOT = re.compile(r"count|total|num|max|best|worst|min|size|color|id$|read|spacing|width|height|step|half|precision", re.I)
LABEL_A = re.compile(r"^\s*(?:(?:posted|reviewed|written|review)\s+by|by|von|par|por|di|door|od|av|autor|author|name|"
                     r"am|on|le|el|il|op|den|dne|date|datum|fecha|data|grade|from|reply|response|"
                     r"verified\w*(?:\s+(?:buyer|purchase|reviewer|customer|owner))?|rated|note|rating|valutazione|bewertung|"
                     r"évaluation|beoordeling|calificación|avaliação|ocena|değerlendirme|оценка|"
                     r"(?:\d+(?:[.,]\d+)?\s*)?out of \d+)\s*:?\s*$", re.I)
RATE_BOX = re.compile(r"rating|ranking|score|stars?\b|star[-_]|valutaz|bewert|notation", re.I)


def _ratt(s):
    for m in RATE_ATTR2.finditer(s or ""):
        try:
            if float(m.group(1).replace(",", ".")) <= float(m.group(2)):
                return m
        except ValueError:
            pass
    return None


def _star_token(card):
    vals = set()
    for e in card.iter():
        if isinstance(e.tag, str):
            for m in STAR_TOK.finditer(e.get("class") or ""):
                vals.add(int(m.group(1)))
    if len(vals) != 1:          # numbered stars ("star1 ... star5") name positions, not the rating
        return None
    v = vals.pop()
    if v <= 5:
        return str(v)
    if 10 <= v <= 50 and v % 5 == 0:
        return str(v / 10)
    return None


def _css_rating(card):
    for e in card.iter():
        if isinstance(e.tag, str):
            m = CSS_RATE.search(e.get("style") or "")
            if m and float(m.group(1)) <= 10:
                return m.group(1)
    return None


META_TEXT = re.compile(r"^\s*(?:posted|reviewed|written|submitted|published)\s+(?:by|on)\b", re.I)
REPLY_BOX = re.compile(r"reply|replies|response|answer|antwort|réponse|respuesta|risposta|odpowied|yanıt|cevap|ответ|"
                       r"(?:^|\s)children(?:\s|$)|merchant|store-?comment|shop-?comment|admin", re.I)


def _not_text(e, card):
    t = txt(e)
    if META_TEXT.match(t) and len(t) <= 80:   # "Posted by Unknown on 2025 Sep 9th"
        return True
    x = e
    while x is not None and x is not card:
        if REPLY_BOX.search(" ".join(filter(None, (x.get("class"), x.get("id"))))):
            return True
        x = x.getparent()
    return False


ICON_C = re.compile(r"(?:^|[\s_-])(?:material-(?:icons|symbols)[\w-]*|icons?|fa[srlb]?|glyphicon\w*)(?=$|[\s_-])", re.I)
EMAIL = re.compile(r"\S+@\S+\.[A-Za-z]{2,}")
AVATAR_C = re.compile(r"avatar|initials|(?:^|[\s_-])av(?=$|[\s_-])", re.I)


def _not_author(e, t):
    if LABEL_A.match(htmllib.unescape(t or "").replace("\xa0", " ")):
        return True
    if EMAIL.search(t or ""):          # (20:15) an e-mail address is no reviewer name ...
        return True
    if ICON_C.search(e.get("class") or ""):   # ... nor an icon font's word ("ios_share", "verified")
        return True
    if AVATAR_C.search(e.get("class") or "") and not POS_A.search(e.get("class") or ""):   # ... nor an avatar's initials
        return True                                                                       # ("ГН"; "av-name" is a name)
    f = DX.find_date(t or "")
    if f and len(f[1]) >= 0.6 * len((t or "").strip()):   # (21:05) ... nor a date ("9/28/2026")
        return True
    x = e.getparent()
    for _ in range(6):                                     # (21:05) ... nor a name in the shop's nested answer; the card
        if x is None or x.getparent() is None or x.getparent().getparent() is None:   # itself and the parse wrapper are not
            break                                                                      # looked at ("comment-author-shopadmin")
        if REPLY_BOX.search(" ".join(filter(None, (x.get("class"), x.get("id"))))):
            return True
        x = x.getparent()
    own = " ".join(filter(None, (e.get("class"), e.get("id"))))
    if RATE_BOX.search(own) and not POS_A.search(own):   # "r-reviewratings-reviews--author" names the author
        return True
    par = e.getparent()
    pc = " ".join(filter(None, (par.get("class"), par.get("id")))) if par is not None else ""
    return bool(pc) and not POS_A.search(own) and bool(RATE_BOX.search(pc)) and not POS_A.search(pc)   # "productRatingName" names the author


def _txt(v):
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return _txt(v.get("name") or v.get("@value") or "")
    if isinstance(v, list):
        return _txt(v[0]) if v else ""
    return ""


def _is_review(node):
    t = node.get("@type")
    ts = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.split("/")[-1] in ("Review", "UserReview", "CriticReview") for x in ts)


def _walk(o, out, depth=0):
    if depth > 12:
        return
    if isinstance(o, dict):
        if _is_review(o):
            body = _txt(o.get("reviewBody") or o.get("description") or "")
            rr = o.get("reviewRating") if isinstance(o.get("reviewRating"), dict) else {}
            out.append({"text": body, "author": _txt(o.get("author")), "rating": _txt(rr.get("ratingValue")), "best": _txt(rr.get("bestRating")),
                        "date": _txt(o.get("datePublished") or o.get("dateCreated")), "title": _txt(o.get("name") or o.get("headline")), "via": "jsonld"})
        for v in o.values():
            if isinstance(v, (dict, list)):
                _walk(v, out, depth + 1)
    elif isinstance(o, list):
        for v in o:
            _walk(v, out, depth + 1)


def markup_reviews(doc):
    out = []
    for s in doc.xpath("//script[contains(translate(@type,'LDJSON','ldjson'),'ld+json')]"):
        t = (s.text or "").strip()
        if "eview" not in t:
            continue
        try:
            _walk(json.loads(t, strict=False), out)
        except ValueError:
            try:
                _walk(json.loads(re.sub(r",\s*([}\]])", r"\1", t), strict=False), out)
            except ValueError:
                pass
    for e in doc.xpath("//*[@itemprop='review' or @itemprop='reviews' or contains(@itemtype,'schema.org/Review')]"):
        def prop(name, _e=e):
            xs = _e.xpath(f".//*[@itemprop='{name}']")
            if not xs:
                return ""
            x = xs[0]
            return (x.get("content") or x.get("datetime") or C.text_of(x) or "").strip()
        body = prop("reviewBody") or prop("description")
        au = e.xpath(".//*[@itemprop='author']")
        author = ""
        if au:
            nm = au[0].xpath(".//*[@itemprop='name']")
            author = ((nm[0].get("content") or C.text_of(nm[0])) if nm else (au[0].get("content") or C.text_of(au[0])) or "").strip()
        out.append({"text": body, "author": author, "rating": prop("ratingValue"), "best": prop("bestRating"), "date": prop("datePublished"),
                    "title": prop("name") if not author or prop("name") != author else "", "via": "microdata"})
    seen, uniq = set(), []
    for r in out:
        k = compact(r["text"])
        if len(k) < 25 or k in seen:
            continue
        seen.add(k)
        r["_k"] = k
        uniq.append(r)
    return uniq


def text_stream(doc):
    from lxml import etree
    body = doc.find("body")
    pos, starts, owners, parts = 0, [], [], []
    if body is None:
        return "", starts, owners
    skip = 0

    def emit(s, owner):
        nonlocal pos
        c = compact(s) if s else ""
        if c and owner is not None:
            starts.append(pos)
            owners.append(owner)
            parts.append(c)
            pos += len(c)
    for ev, el in etree.iterwalk(body, events=("start", "end")):
        if not isinstance(el.tag, str):
            if ev == "end" and skip == 0:
                emit(el.tail, el.getparent())
            continue
        if ev == "start":
            if el.tag in SKIP:
                skip += 1
            elif skip == 0:
                emit(el.text, el)
        else:
            if el.tag in SKIP:
                skip -= 1
            if skip == 0 and el is not body:
                emit(el.tail, el.getparent())
    return "".join(parts), starts, owners


def extra_feats(g, C, dates):
    items = g.items
    n = len(items)
    texts = [C.text_of(i, 3000) for i in items]
    d = r = 0
    for it, t in zip(items[:40], texts[:40]):
        if it.xpath(".//time") or dates.find_date(t[:400]):
            d += 1
        cue = RATING_CUE.search(t[:300]) or re.search(r"\b[0-5](?:[.,]\d)?\s*/\s*(?:5|10)\b", t[:300])
        if not cue:
            for x in it.iter():
                if not isinstance(x.tag, str):
                    continue
                if RATING_CUE.search(" ".join(filter(None, (x.get("class"), x.get("aria-label"), x.get("title"), x.get("alt"), x.get("itemprop"))))):
                    cue = True
                    break
        r += bool(cue)
    m = min(n, 40)
    words = " ".join(filter(None, [g.container.get("class"), g.container.get("id")] + [i.get("class") for i in items[:3]]))
    import groups as G
    head = G._heading_before(g.container)
    mean = sum(len(t) for t in texts) / n
    return {"date_frac": d / m, "rating_frac": r / m, "mean_len_long": min(mean, 3000) / 3000,
            "head_review": 1.0 if REVIEW_WORDS.search(head or "") else 0.0, "words_review": 1.0 if REVIEW_WORDS.search(words) else 0.0}


def compact(s):
    return re.sub(r"[\W_]+", "", htmllib.unescape(str(s or "")).lower())


def xvec(g):
    f, e = g["feats"], g["extra"]
    base = rank.vec(f)   # the list ranker's inputs (ends with the constant 1)
    ex = [float(e.get(k, 0.0)) for k in EXTRA]
    ex += [ex[0] * ex[1], ex[2] * (1.0 - float(f.get("link_frac", 0.0))), 1.0 - float(f.get("link_frac", 0.0)), 1.0 - float(f.get("img_frac", 0.0))]
    return np.concatenate([base[:-1], np.array(ex), [1.0]])


def _t(e):
    return re.sub(r"\s+", " ", e.text_content() or "").strip()


def read_card(card_html):
    out = {"author": None, "rating": None, "date": None, "text": None}
    try:
        el = lhtml.fragment_fromstring(card_html, create_parent="div")
    except Exception:  # noqa
        return out
    for bad in el.xpath(".//script|.//style|.//noscript|.//template"):
        bad.drop_tree()
    # text: the element whose own text (inline children included) is longest; its parent when the review runs over several paragraphs
    best, best_len = None, 0
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        own = (e.text or "") + "".join((c.tail or "") + (_t(c) if c.tag in ("a", "b", "i", "em", "strong", "span", "br", "u", "mark") else "") for c in e)
        n = len(own.strip())
        if n > best_len:
            best, best_len = e, n
    if best is not None:
        par = best.getparent()
        if par is not None and par is not el and sum(1 for c in par if isinstance(c.tag, str) and c.tag == best.tag and len(_t(c)) >= 40) >= 2:
            best = par
        out["text"] = _t(best)
    # date
    tm = el.xpath(".//time[@datetime]")
    if tm:
        out["date"] = tm[0].get("datetime")
    else:
        dp = el.xpath(".//*[@itemprop='datePublished']")
        v = (dp[0].get("content") or _t(dp[0])) if dp else None
        if not v:
            txt = _t(el)
            body = out["text"] or ""
            f = DX.find_date(re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", txt.replace(body, " ") if body else txt))
            v = f[0] if f else None
        out["date"] = v
    # rating
    rv = el.xpath(".//*[@itemprop='ratingValue']")
    val = None
    if rv:
        val = rv[0].get("content") or _t(rv[0])
    if not val:
        for e in el.iter():
            if not isinstance(e.tag, str):
                continue
            cls = " ".join(filter(None, (e.get("class"), e.get("id"), e.get("role"))))
            for k, v in e.attrib.items():
                if k in ("data-rating", "data-score", "data-rate", "data-stars", "data-value", "rating") and re.fullmatch(r"\d(?:[.,]\d+)?", v.strip()):
                    val = v
                    break
                if DATA_RATE.search(k) and not DATA_NOT.search(k) and re.fullmatch(r"(?:10|\d(?:[.,]\d+)?)", v.strip()):
                    val = v.strip()   # (21:00) data-initial-rating="5", data-rateyo-rating="5.0"
                    break
                if k in ("aria-label", "title", "alt"):
                    m = _ratt(v) or (re.search(r"(\d(?:[.,]\d+)?)\s*(?:star|stern|étoile|estrel|stelle|yıldız|звезд)", v, re.I))
                    if not m and RATE_CLS.search(cls):   # "Gewaardeerd 4 uit 5", "Oceniono 5 na 5": a value, a few words, the scale
                        m = re.search(r"(?<![\d.,])([0-5](?:[.,]\d+)?)\D{1,24}(?:5|10)(?![\d.,])", v)
                    if m:
                        val = m.group(1)
                        break
            if val:
                break
    if not val:
        for e in el.iter():   # <strong class="rating">5</strong>
            if isinstance(e.tag, str) and RATE_CLS.search(e.get("class") or "") and re.fullmatch(r"[0-5](?:[.,]\d+)?", _t(e)):
                val = _t(e)
                break
            if isinstance(e.tag, str) and re.search(r"score", e.get("class") or "", re.I) and re.fullmatch(r"10|[0-9](?:[.,]\d)?", _t(e)):
                val = _t(e)   # (21:00) a score out of ten: <p class="review-card__score"><span ...></span> 10</p>
                break
    if not val:
        m = _ratt(_t(el)[:400])
        if m:
            val = m.group(1)
    if not val:
        txt = _t(el)
        for e in el.iter():   # (21:00) the stars' own element first: "★★★★★" beside a "★ Review" badge
            if isinstance(e.tag, str) and re.search(r"star|rating", e.get("class") or "", re.I) and re.fullmatch(r"[★☆\s]{3,}", _t(e) or "x") and _t(e).count("★") <= 5:
                val = str(_t(e).count("★"))
                break
        if not val and "★" in txt:
            val = str(txt.count("★")) if txt.count("★") <= 5 else None
    if not val:
        stars = [e for e in el.iter() if isinstance(e.tag, str) and re.search(r"star", e.get("class") or "", re.I) and len(e) == 0]
        if 3 <= len(stars) <= 10:
            n = sum(1 for e in stars if FULL.search(e.get("class") or ""))
            if not n and len(stars) <= 5 and not any(EMPTY.search(e.get("class") or "") for e in stars):
                n = len(stars)          # only the given stars are drawn
            elif not n:
                n = sum(1 for e in stars if not EMPTY.search(e.get("class") or ""))
            if n:
                val = str(n)
    if not val:
        for e in el.iter():
            if isinstance(e.tag, str) and (re.search(r"star|rating", e.get("class") or "", re.I) or (   # (21:00) or its class-less child
                    not e.get("class") and e.getparent() is not None and re.search(r"star|rating", e.getparent().get("class") or "", re.I))):
                m = re.search(r"width:\s*(\d+(?:\.\d+)?)%", e.get("style") or "")
                if m and float(m.group(1)) <= 100:
                    val = str(round(float(m.group(1)) / 20, 1))
                    break
    out["rating"] = val
    # author
    au = el.xpath(".//*[@itemprop='author']")
    if au:
        nm = au[0].xpath(".//*[@itemprop='name']")
        out["author"] = (nm[0].get("content") or _t(nm[0])) if nm else (au[0].get("content") or _t(au[0]))
    else:
        for e in el.iter():
            if not isinstance(e.tag, str):
                continue
            cls = " ".join(filter(None, (e.get("class"), e.get("id"), e.get("data-testid"))))
            t = _t(e)
            if cls and AUTH.search(cls) and 1 < len(t) <= 60 and not DX.find_date(t) and not re.fullmatch(r"[\d\s.,/★☆-]+", t):
                out["author"] = t
                break
    return out


def attrs(e):
    return " ".join(filter(None, (e.get("class"), e.get("id"), e.get("itemprop"), e.get("data-testid"), e.get("data-hook"))))


def txt(e):
    return re.sub(r"\s+", " ", e.text_content() or "").strip()


def parse(card_html):
    el = lhtml.fragment_fromstring(card_html, create_parent="div")
    for bad in el.xpath(".//script|.//style|.//noscript|.//template"):
        bad.drop_tree()
    return el


def cand_text(card):
    Lc = max(1, len(compact(txt(card))))
    els = [e for e in card.iter() if isinstance(e.tag, str)]
    info = []
    for e in els:
        c = compact(txt(e))
        if len(c) < 15:
            continue
        own = (e.text or "") + "".join((k.tail or "") for k in e)
        info.append((e, c, len(compact(own))))
    if not info:
        return [], None
    best_own = max(info, key=lambda x: x[2])[0]
    par_best = best_own.getparent()
    X = []
    for e, c, own in info:
        kids = [k for k in e if isinstance(k.tag, str)]
        blocks = sum(1 for k in kids if len(compact(txt(k))) >= 40)
        d = sum(1 for _ in e.iterancestors())
        a, pa = attrs(e), attrs(e.getparent()) if e.getparent() is not None else ""
        t = txt(e)
        f = [len(c) / Lc, math.log1p(len(c)) / 8, min(d, 20) / 20, own / max(1, len(c)), min(blocks, 5) / 5,
             float(bool(POS_T.search(a))), float(bool(NEG_T.search(a))), float(bool(POS_T.search(pa))), float(bool(NEG_T.search(pa))),
             float(e is best_own), float(e is par_best), float(bool(e.xpath(".//time")) or bool(dates.find_date(t[:80]))),
             float(bool(e.xpath(".//img|.//svg|.//button|.//input|.//form"))), float(not any(len(compact(txt(k))) >= 15 for k in kids)),
             float(e.get("itemprop") in ("reviewBody", "description")), float(len(c) / Lc > 0.9)]
        f += [float(e.tag == tg) for tg in TAGS_T]
        X.append(f + [1.0])
    return [(e, c) for e, c, _ in info], np.array(X)


def cand_author(card):
    """Candidates: short leaf-like elements, and the text an element holds directly next to its children
    ("Jane D. <span>Verified buyer</span>" -> "Jane D.")."""
    els = [e for e in card.iter() if isinstance(e.tag, str)]
    info = []
    for e in els:
        t = txt(e)
        leafish = not any(len(txt(k)) >= 2 for k in e if isinstance(k.tag, str) and k.tag not in ("b", "strong", "i", "em", "span", "a", "br", "bdi"))
        if 2 <= len(t) <= 60 and leafish:
            info.append((e, t, 0))
        own = re.sub(r"\s+", " ", (e.text or "") + " ".join((k.tail or "") for k in e)).strip(" -–—|·,:")
        if 2 <= len(own) <= 60 and own != t and any(ch.isalpha() for ch in own):
            info.append((e, own, 1))
    if not info:
        return [], None
    X = []
    n = len(info)
    for i, (e, t, is_own) in enumerate(info):
        a, pa = attrs(e), attrs(e.getparent()) if e.getparent() is not None else ""
        digits = sum(ch.isdigit() for ch in t) / len(t)
        words = t.split()
        f = [i / n, float(i == 0), len(t) / 60, digits, min(len(words), 6) / 6, float(bool(dates.find_date(t))),
             float(bool(POS_A.search(a))), float(bool(NEG_A.search(a))), float(bool(POS_A.search(pa))), float(bool(NEG_A.search(pa))),
             float(bool(GENERIC.match(t))), float(all(w[:1].isupper() for w in words if w[:1].isalpha()) and any(w[:1].isalpha() for w in words)),
             float(bool(re.search(r"[★☆/]|\d\s*(?:out of|von|sur)\s*\d", t))), float(e.get("itemprop") in ("author", "name")),
             float(bool(re.match(r"(by|von|par|por|di|door|od)\s", t, re.I))), float(t.endswith((".", "!", "?"))), float(is_own),
             float(bool(POS_A.search(a)) and is_own)]
        f += [float(e.tag == tg) for tg in TAGS_A]
        X.append(f + [1.0])
    return [(e, t) for e, t, _ in info], np.array(X)


def pick(model, X):
    return int(np.argmax(((X - np.array(model["mu"])) / np.array(model["sd"])) @ np.array(model["w"])))


def read_card_v1(card_html, models):
    """b3's plain readers, with the trained pickers for text and author."""
    out = read_card(card_html)
    try:
        card = parse(card_html)
        info, X = cand_text(card)
        if info:
            out["text"] = txt(info[pick(models["text"], X)][0])
        info, X = cand_author(card)
        if info:
            out["author"] = info[pick(models["author"], X)][1]
    except Exception:  # noqa
        pass
    return out


def ranked(model, X):
    s = ((X - np.array(model["mu"])) / np.array(model["sd"])) @ np.array(model["w"])
    return list(np.argsort(-s))


def clean_author(t, dates):
    """'Posted by Jane on 12 May 2024' -> 'Jane'; 'Kristine S., 18. jan 2025' -> 'Kristine S.' (reader v2)."""
    if not t:
        return t
    s = BY.sub("", t)
    s2 = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", s)
    f = dates.find_all(s2, limit=1)
    if f and re.search(r"\d", f[0][1]):
        i = s2.find(f[0][1])
        if i > 0:
            s = s2[:i]
    else:
        m = re.search(r"(?:\s+(?:on|am|le|el|il|op|den|dne)\s+|,\s*)(?=[^,]*\d{4})", s)
        if m and m.start() > 0:
            s = s[:m.start()]
    s = TAIL.sub("", s).strip()
    parts = [x.strip(" ·•|—–") for x in re.split(r"\s+[—–·•|]\s*|\s*[·•|]\s+", s)]   # (21:05) "Tamara A. · Compra verificada",
    s = next((x for x in parts if re.search(r"[^\W\d_]", x) and not LABEL_A.match(x)), s)   # "5/5 · Haroon R.": the first named part
    return s if 1 <= len(s) <= 60 and any(ch.isalpha() for ch in s) else t


def rating_v2(card):
    """When the plain reader finds no rating: a rating label in other digits ("4 از ۵"), or the stars drawn as the
    children of a star or rating box (svg or icon children, the given ones named on/full/active)."""
    if card is None:
        return None
    for e in card.iter():
        if not isinstance(e.tag, str):
            continue
        cls = " ".join(filter(None, (e.get("class"), e.get("id"), e.get("role"))))
        if not STAR_BOX.search(cls):
            continue
        for k in ("aria-label", "title", "data-rating", "data-score"):
            v = (e.get(k) or "").translate(DIG)
            m = re.search(r"(?<![\d.,])([0-5](?:[.,]\d+)?)\D{1,24}(?:5|10)(?![\d.,])", v) if v else None
            if m:
                return m.group(1).replace(",", ".")
        kids = [k for k in e if isinstance(k.tag, str) and k.tag != "meta"]   # (21:00) left-over meta tags are no stars
        if 3 <= len(kids) <= 10 and len({k.tag for k in kids}) == 1:
            full = sum(1 for k in kids if FULL_C.search(k.get("class") or ""))
            empty = sum(1 for k in kids if EMPTY_C.search(k.get("class") or ""))
            if full and full <= 5:
                return str(full)
            if empty and len(kids) - empty <= 5 and len(kids) == 5:
                return str(len(kids) - empty)
    return _star_token(card) or _css_rating(card)


def reader_v2(v, opts, dates, card=None):
    """Reviews reader v2 (switch REVIEWS_READER_V2, here a scoring arm): the author from a 'posted by' text when the card has
    one, cleaned of by-words and dates; the date: the plain reader's when it reads as a day, else the first date of the
    card (time[@datetime], then the first date written in the card's text)."""
    w = dict(v)
    au = opts.get("author") or []
    pref = next((o for o in au if BY_PREF.match(o or "")), None)
    if pref and not BY_PREF.match(w.get("author") or ""):
        w["author"] = pref
    if w.get("author") and not re.search(r"[^\W\d_]", w["author"]):   # stars or digits only: the next option with letters
        nxt = next((o for o in au if o and re.search(r"[^\W\d_]", o) and not re.fullmatch(r"(?i)(?:verified|anonymous|rated|note|out of)\b.*", o)), None)
        if nxt:
            w["author"] = nxt
    if w.get("author"):
        w["author"] = clean_author(w["author"], dates)
    if not dates.day_of(w.get("date")) and opts.get("date"):
        w["date"] = opts["date"][0]
    if w.get("rating") in (None, ""):
        r2 = rating_v2(card)
        if r2:
            w["rating"] = r2
    return w


def shown_markup(doc):
    g_all = markup_reviews(doc)
    T, _, _ = text_stream(doc)
    return g_all, [g for g in g_all if T.find(g["_k"][:80]) >= 0]



def read_card_served(card_html, cards):
    """One review card -> {author, rating, date, text}: the plain readers with the trained pickers, then reader v2
    (the options it uses are built as in c3_review_e2e.page_rows)."""
    v = read_card_v1(card_html, cards)
    card = parse(card_html)
    opts = {}
    tinfo, Xt = cand_text(card)
    if tinfo:   # (20:10) the text picker's choice is passed over when it is the card's "posted by ... on <date>" line, or sits
        torder = ranked(cards["text"], Xt)    # in a reply nested in the card (the shop's answer): the next candidate is taken
        okt = [i for i in torder if not _not_text(tinfo[i][0], card)]
        if okt and okt[0] != torder[0] and v.get("text") == txt(tinfo[torder[0]][0]):
            v["text"] = txt(tinfo[okt[0]][0])
    info, Xa = cand_author(card)
    if info:
        order = ranked(cards["author"], Xa)
        opts["author"] = [info[i][1] for i in order][:K]
        ok = [i for i in order if not _not_author(info[i][0], info[i][1])]
        if ok and ok[0] != order[0] and v.get("author") == info[order[0]][1]:
            v["author"] = info[ok[0]][1]
        cur = v.get("author") or ""
        for e_, t_ in info:   # (22:05) "J (United States)", "P P": the author-named part when the rest is a place or a repeat
            rest = cur[len(t_):].strip() if t_ and cur.startswith(t_) and len(t_) < len(cur) else None
            if rest is not None and POS_A.search(e_.get("class") or "") and (re.fullmatch(r"\(.*\)", rest) or rest == t_.strip()):
                v["author"] = t_
                break
    text = txt(card)
    cand, seen = [], set()
    for t in card.xpath(".//time[@datetime]"):
        d = DX.day_of(t.get("datetime"))
        if d and d not in seen:
            seen.add(d)
            cand.append("-".join(d))
    for iso, rawd in DX.find_all(text, limit=12):
        d = tuple(iso.split("-"))
        if d not in seen:
            seen.add(d)
            cand.append(iso)
    if cand:
        opts["date"] = cand[:K]
    out = reader_v2(v, opts, DX, card)
    if os.environ.get("LISTING_REVIEWS_V3") == "1":   # (17 Dec, phase 7) reader v3: ratings and labels; off by default
        import reviews_v3 as RV3
        out = RV3.fix(out, card, info, order if info else [], DX, clean_author, _not_author)
        if os.environ.get("LISTING_REVIEWS_V4") == "1":   # (17 Dec, phase 7) more rating forms; off by default
            import reviews_v4 as RV4
            out = RV4.apply(out, card)
        if os.environ.get("LISTING_REVIEWS_V5") == "1":   # (17 Dec, phase 7 round 2) glued and US dates; off by default
            import reviews_v5 as RV5
            out = RV5.apply(out, card, _CTX.get("url"), DX, txt, info)
    if out.get("date") and re.search(r"(?<!\d)1[34]\d\d[/.-]\d", str(out["date"])):   # (21:10) a Persian date as its Gregorian day
        d = DX.day_of(out["date"])
        if d:
            out["date"] = "-".join(d)
    return {k: out.get(k) for k in ("author", "rating", "date", "text")}


def with_siblings(items):
    """(20:45) The block finder splits one list by class shape ("review even thread-even" against "review byuser
    comment-author-x bypostauthor odd alt"): the picked block's cards are joined, in page order, by the other children of
    their container that have the same tag, carry a class word every picked card has, and hold 20+ letters of text."""
    from collections import Counter
    items = list(items)
    if not items:
        return items
    parents = [it.getparent() for it in items]   # held, so lxml hands back the same proxy for the same node
    par, n_ = None, 0
    for p_ in parents:
        if p_ is not None:
            k_ = sum(1 for q in parents if q is p_)
            if k_ > n_:
                par, n_ = p_, k_
    if par is None or n_ < 0.8 * len(items):
        return items
    tag = Counter(it.tag for it in items).most_common(1)[0][0]
    toks = Counter(t for it in items for t in set((it.get("class") or "").split()))
    common = {t for t, c in toks.items() if c == len(items)}
    if not common:
        return items
    have = {id(it) for it in items}
    extra = [k for k in par if isinstance(k.tag, str) and k.tag == tag and id(k) not in have
             and common & set((k.get("class") or "").split()) and len(compact(k.text_content())) >= 20]
    if not extra:
        return items
    pos = {id(k): i for i, k in enumerate(par)}
    return sorted(items + extra, key=lambda k: pos.get(id(k), 10 ** 9))


_CTX = {}


def model_reviews(html_text, url):
    """The model alone; with LISTING_REVIEWS_FINDER set (17 Dec, off by default) the review-card finder model adds the
    reviews of the blocks it calls one review (reviews_finder.py)."""
    _CTX["url"] = url
    out = _model_reviews_blocks(html_text, url)
    if not os.environ.get("LISTING_REVIEWS_FINDER"):
        return out
    import reviews_finder as RF
    from lxml import etree
    model, cards = _models()
    doc = C.parse_doc(html_text)
    found = []
    for e in RF.find_cards(doc, url):
        v = read_card_served(etree.tostring(e, encoding="unicode", method="html", with_tail=False)[:40000], cards)
        if v.get("text"):
            found.append(v)
    if os.environ.get("LISTING_REVIEWS_FINDER_MODE", "union") == "finder":
        return found
    seen = {compact(r.get("text"))[:60] for r in out}
    return out + [r for r in found if compact(r.get("text"))[:60] not in seen]


def _model_reviews_blocks(html_text, url):
    """The model alone: candidate blocks -> the ranker's pick -> one record per card that has a text."""
    import groups as G
    from lxml import etree
    model, cards = _models()
    doc = C.parse_doc(html_text)
    gs = G.candidate_groups(doc, url)
    if not gs:
        return []
    w, mu, sd = (np.array(model[k]) for k in ("w", "mu", "sd"))
    X = np.stack([xvec({"feats": g.feats, "extra": extra_feats(g, C, dates)}) for g in gs])
    g = gs[int(np.argmax(((X - mu) / sd) @ w))]
    out = []
    for it in with_siblings(g.items):
        h = etree.tostring(it, encoding="unicode", method="html", with_tail=False)[:40000]
        v = read_card_served(h, cards)
        if v.get("text"):
            out.append(v)
    return out


def read_reviews(html_text, url, mode="served"):
    if mode == "served":
        doc = C.parse_doc(html_text)
        _, shown = shown_markup(doc)
        if shown:
            return {"reviews": [{"author": g.get("author") or None, "rating": g.get("rating") or None, "date": g.get("date") or None,
                                 "text": g.get("text") or None} for g in shown], "source": "markup"}
    revs = model_reviews(html_text, url)
    return {"reviews": revs, "source": "model" if revs else None}


def enabled():
    return os.environ.get("LISTING_REVIEWS") == "1"


def serve_reviews(html_text, url):
    """The serving entry point: None unless LISTING_REVIEWS=1."""
    if not enabled():
        return None
    return read_reviews(html_text, url, "served")
