"""DOM helpers shared by every approach: signatures, outlines, field value readers, sponsored cues."""
import re
from urllib.parse import urljoin

from common import SKIP_TAGS, text_of, ws, canon_url, lid

HASHED = re.compile(r"^(?:css-[a-z0-9]{4,}|sc-[a-zA-Z0-9]{4,}|jsx-\d+|_[a-zA-Z0-9]{5,}|[a-zA-Z]+_[a-zA-Z]+__[a-zA-Z0-9_-]{4,}|"
                    r"[a-z]{1,3}-[A-Za-z0-9]{5,8}|[a-zA-Z]*[0-9][a-zA-Z0-9]*[A-Z][a-zA-Z0-9]*|.*\d{3,}.*|[a-f0-9]{6,})$")
STATE = re.compile(r"(?:^|[-_])(?:active|selected|hover|focus|first|last|odd|even|visible|hidden|open|closed|loaded|lazy|"
                   r"show|in|out|is-\w+|has-\w+|js-\w+|col-\w+|w-\d+|h-\d+)$", re.I)


def classes(el):
    return [c for c in (el.get("class") or "").split() if c]


def stable_classes(el):
    return sorted(c for c in classes(el) if not HASHED.match(c) and not STATE.search(c) and len(c) < 40)[:6]


def sig(el):
    """Tag + stable classes: the repeat signature of a card."""
    sc = stable_classes(el)
    return el.tag + ("." + ".".join(sc) if sc else "")


def class_tokens(el):
    toks = set()
    for c in classes(el):
        for t in re.split(r"[-_]+", c.lower()):
            if t and not t.isdigit() and len(t) > 1:
                toks.add(t)
    return toks


def sim(a, b):
    """Similarity of two sibling cards: same tag and overlapping class tokens (or both without classes)."""
    if a.tag != b.tag:
        return 0.0
    ta, tb = class_tokens(a), class_tokens(b)
    if not ta and not tb:
        return 0.8
    if not ta or not tb:
        return 0.3
    return len(ta & tb) / len(ta | tb)


def is_content(el):
    return isinstance(el.tag, str) and el.tag not in SKIP_TAGS


def children(el):
    return [c for c in el if is_content(c)]


def depth(el):
    d = 0
    while el.getparent() is not None:
        el = el.getparent()
        d += 1
    return d


def ancestors(el):
    out = []
    p = el.getparent()
    while p is not None:
        out.append(p)
        p = p.getparent()
    return out


def lca(els):
    if not els:
        return None
    paths = [list(reversed(ancestors(e))) + [e] for e in els]
    common = None
    for level in zip(*paths):
        if all(x is level[0] for x in level):
            common = level[0]
        else:
            break
    return common


def tag_path(el, stop=None, with_cls=True):
    parts = []
    e = el
    while e is not None and e is not stop:
        parts.append(sig(e) if with_cls else e.tag)
        e = e.getparent()
    return "/".join(reversed(parts))


def xpath_of(el):
    return el.getroottree().getpath(el)


def outline(el, max_depth=6, max_children=8, text_len=60, indent=0, out=None):
    """Compact view of a subtree with lids, for gold writers: '[lid] tag.cls "text"'."""
    if out is None:
        out = []
    if not is_content(el):
        return out
    own = ws(el.text or "")[:text_len]
    attrs = []
    for a in ("href", "src", "alt", "data-testid", "data-component-type", "id", "aria-label", "title"):
        v = el.get(a)
        if v:
            attrs.append(f'{a}="{v[:50]}"')
    cls = ".".join(classes(el))[:70]
    out.append("  " * indent + f"[{lid(el)}] {el.tag}{'.' + cls if cls else ''} {' '.join(attrs)} {repr(own) if own else ''}".rstrip())
    if max_depth <= 0:
        if len(el):
            out.append("  " * (indent + 1) + f"... ({len(el.xpath('.//*'))} descendants)")
        return out
    kids = children(el)
    for c in kids[:max_children]:
        outline(c, max_depth - 1, max_children, text_len, indent + 1, out)
    if len(kids) > max_children:
        out.append("  " * (indent + 1) + f"... +{len(kids) - max_children} more children")
    return out


# ---------- values ----------

def img_src(img, base):
    for a in ("src", "data-src", "data-lazy-src", "data-original", "data-srcset", "srcset", "data-lazy"):
        v = (img.get(a) or "").strip()
        if not v:
            continue
        v = v.split(",")[0].strip().split(" ")[0]
        if v.startswith("data:") or re.search(r"1x1|blank\.|placeholder|spacer|transparent\.(gif|png)", v, re.I):
            continue
        return urljoin(base, v)
    return None


def value_of(el, attr=None, base=""):
    """Raw value of a selected node: attribute, text node, or element text."""
    if isinstance(el, str):  # xpath returned an attribute or text()
        return ws(el)
    if attr:
        v = el.get(attr)
        if attr in ("href", "src", "data-src", "srcset", "data-srcset") and v:
            v = urljoin(base, v.split(",")[0].strip().split(" ")[0]) if "srcset" in attr else urljoin(base, v)
        return ws(v) if v else None
    if el.tag == "img":
        return img_src(el, base)
    if el.tag == "a" and not text_of(el):
        return urljoin(base, el.get("href") or "") or None
    t = text_of(el)
    if not t:
        t = el.get("aria-label") or el.get("title") or el.get("content") or ""
    return ws(t) or None


# ---------- sponsored cues (multilingual) ----------

AD_WORDS = ["sponsored", "sponsorlu", "reklam", "gesponsert", "anzeige", "patrocinado", "patrocinada", "patrocinados",
            "promocionado", "promoted", "promoted listing", "advertisement", "ad", "ads", "annonce", "sponsorisé", "sponsorisée",
            "sponsorise", "sponsorizzato", "sponsorizzata", "gesponsord", "advertentie", "sponsorowane", "sponsorowany",
            "reklama", "spons.", "[pr]", "pr", "広告", "スポンサー", "광고", "广告", "推广", "реклама", "спонсор", "featured",
            "öne çıkan", "annuncio", "publicidad", "anuncio", "top-angebot", "top angebot", "premium", "promoted job",
            "sponsored job", "sponzorováno", "hirdetés", "διαφήμιση", "إعلان", "ממומן", "विज्ञापन", "ad·", "sponsored ·"]
STRONG_AD = {"sponsored", "sponsorlu", "reklam", "gesponsert", "anzeige", "patrocinado", "patrocinada", "promocionado",
             "promoted", "advertisement", "ad", "ads", "sponsorisé", "sponsorise", "sponsorizzato", "gesponsord", "advertentie",
             "sponsorowane", "reklama", "[pr]", "広告", "광고", "广告", "реклама", "publicidad", "anuncio", "sponsored job",
             "promoted job", "sponsorisée", "sponsorizzata", "annonce"}
AD_URL = re.compile(r"(?:/aclk\?|/pagead/|doubleclick\.net|googleadservices|/sspa/click|adservice|/ads?/|[?&](?:ad|ads|adid|ad_id|"
                    r"sponsored|spon|sp_|cpc|adtype)=|bing\.com/aclick|/y\.js\?ad|clickserve|criteo|/track/click|/adclick|"
                    r"ad_domain|ad_provider|adurl=|/sponsored)", re.I)
AD_ATTR = re.compile(r"sponsor|(?:^|[-_ ])ads?(?:[-_ ]|$)|advert|promoted|adholder|ad-?slot|ad-?unit|is-?ad\b|data-?ad|"
                     r"paid|commercial|tads|bads|sp-sponsored|sponsored-result|pla-unit", re.I)


def own_short_texts(el, maxlen=40):
    """Short text fragments inside an element (badge-like labels), incl. aria-labels and alt texts."""
    out = []
    for e in el.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP_TAGS:
            continue
        for t in (e.text, e.get("aria-label"), e.get("title") if e.tag != "a" else None, e.get("alt") if e.tag == "img" else None,
                  e.get("data-label")):
            t = ws(t or "")
            if t and len(t) <= maxlen:
                out.append(t)
        if e is not el and e.tail:
            t = ws(e.tail)
            if t and len(t) <= maxlen:
                out.append(t)
    return out


def ad_evidence(item, base=""):
    """Sponsored cues inside one item: label texts, ad URLs, ad-ish attributes. -> dict of signals."""
    texts = [t.casefold().strip(" ·•|:-") for t in own_short_texts(item, 30)]
    label = next((t for t in texts if t in STRONG_AD), None)
    weak = next((t for t in texts if t in AD_WORDS and t not in STRONG_AD), None)
    urls = [a.get("href") or "" for a in item.xpath(".//a[@href]")[:6]] + ([item.get("href")] if item.get("href") else [])
    ad_url = next((u for u in urls if AD_URL.search(u)), None)
    attrs = " ".join(f"{k}={v}" for e in [item] + item.xpath(".//*")[:60] for k, v in e.attrib.items()
                     if k in ("class", "id", "data-component-type", "data-testid", "data-type", "data-ad", "data-is-ad",
                              "data-sponsored", "data-adtype", "data-ad-id", "data-tracking", "aria-label") and v)
    ad_attr = AD_ATTR.search(attrs)
    return {"label": label, "weak_label": weak, "ad_url": bool(ad_url), "ad_attr": ad_attr.group(0) if ad_attr else None}
