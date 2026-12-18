"""Make the generic demo (three made-up shops) from the source fixture. Run after build_fixtures.py:

  python playground/fixtures/make_generic.py

Kept from the source fixture: the shape and pace of the run (42 requests over three sites, the stack, the writer's
attempts, the checks, K moving, one repair) and its numbers (scores, confidences, timings, tokens, costs, prices,
ratings, rooms, areas). The source fixture is itself assembled (build_fixtures.py: one router score distribution
reused, option scores spread from the stored confidence, the repair is part of the story), so the demo is labelled as
an illustrative replay, never as measured results.
Replaced: the shops' names and hosts, the URLs, every text value on the pages (titles, descriptions, brands, SKUs,
categories, addresses, image links) and the screenshots, which become drawn page cards (no capture of a real site).
Why: the repo's demo shows generic content only (the owner's rule: big sites or made-up names, never small real sites).

Writes:
  fixtures/run_generic.jsonl             what `server.py --mock` plays (PG_FIXTURE=real plays run_demo.jsonl)
  fixtures/parse_samples_generic.json    what mock /pg/parse answers
  fixtures/shots/generic_*.svg           the drawn page cards, served at /pg/shots/demo/
  ui/shared/demo-run.json, ui/shared/shots/*.svg   the in-page demo of the three UIs (works without /pg/*)
It refuses to write if any text value of the recorded run survives in the output.
"""
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PG = os.path.dirname(HERE)
SRC_RUN = os.path.join(HERE, "run_demo.jsonl")
SRC_PARSE = os.path.join(HERE, "parse_samples.json")
OUT_RUN = os.path.join(HERE, "run_generic.jsonl")
OUT_PARSE = os.path.join(HERE, "parse_samples_generic.json")
OUT_SHOTS = os.path.join(HERE, "shots")
UI_SHARED = os.path.join(PG, "ui", "shared")

SITES = {  # recorded host -> the made-up shop
    "cecotec.es": dict(host="homeware.example", brand="Acme Home", kind="home", path="/p/", sku="AH"),
    "lucardi.nl": dict(host="jewelry.example", brand="Acme Jewels", kind="jewel", path="/item/", sku="AJ"),
    "junehomes.com": dict(host="rentals.example", brand="Acme Rentals", kind="rent", path="/homes/", sku="AR"),
}
TITLES = {
    "home": ["Ceiling fan 650, black", "Air fryer 5.5 L", "Pool robot filter", "Folding bed base 160x180",
             "Scooter front cover", "Steam mop 3030", "Frying pan 28 cm", "Hand blender 1500 W", "Tower fan 1000",
             "Mattress 90x200", "Bed base 150x190", "Cordless vacuum battery", "Kettle 1.7 L", "Heater 2000 W",
             "Desk lamp LED", "Pillow pair, memory foam", "Toaster, two slots", "Coffee grinder",
             "Robot vacuum 2090", "Fridge 60 cm, white", "Petrol lawn mower"],
    "jewel": ["Silver hoop earrings", "Gold initial earring", "Steel link bracelet", "Flower stud earrings",
              "Charm bracelet, flat link", "Laurel bracelet, silver", "Gold chain with blocks", "Note stud earrings",
              "Letter pendant bracelet", "Emerald ring, gold", "Ring with ten small stones", "Pearl drop earrings",
              "Signet ring, steel", "Birthstone necklace", "Silver jewelry set", "Twisted hoop earrings"],
    "rent": ["Residence 125, Riverside", "Residence 716, Old Town", "Residence 3, Theatre District",
             "Residence 1306, West Park", "Residence 194, Harbor Side", "Residence 138, Market Quarter",
             "Residence 52, North Gardens", "Residence 77, Canal Street", "Residence 410, Hilltop",
             "Residence 9, Station Square"],
}
CRUMBS = {
    "home": ["Spare parts", "Garden parts", "Ventilation", "Ceiling fans", "Rest", "Bed bases", "Kitchen", "Air fryers",
             "Cleaning", "Steam mops", "Cookware", "Pans", "Mobility parts", "Mattresses", "Blenders", "Heating",
             "Small appliances", "Hand blenders", "Lawn care", "Mowers", "Fridges", "Climate", "Fans", "Irons",
             "Coffee", "Grinders", "Laundry", "Vacuums", "Robot vacuums", "Lighting", "Outdoor", "Bathroom"],
    "jewel": ["Jewelry and watches", "Earrings", "Bracelets", "Necklaces", "Rings", "Sets", "Pendants", "Watches",
              "Gifts", "Gift sets", "Studs", "Chains"],
    "rent": ["Homes", "City", "District", "Area"],
}
ALTS = {  # page snippets that stand in for the other options a model was offered
    "title": ["Free delivery over 50", "New arrivals", "Customer reviews", "Related products", "Shop by category",
              "Recently viewed", "Sign up for news"],
    "other": ["See details", "More options", "Compare", "Add to list"],
}
DESCS = {
    "home": ["Spare part", "Bed base", "Front cover", "Battery", "Ceiling fan", "Air fryer", "Steam mop", "Frying pan",
             "Hand blender", "Mattress", "Tower fan", "Kettle", "Heater", "Desk lamp", "Pillow", "Toaster", "Grinder",
             "Iron", "Fridge", "Mower"],
    "jewel": ["Earrings in polished silver, sold as a pair.", "A light bracelet with a flat link and a clasp.",
              "Gold earring with one letter, sold per piece.", "A chain with small blocks, 45 cm long.",
              "Stud earrings shaped like a small flower.", "A ring with a green stone in a gold setting.",
              "A steel bracelet with a letter pendant and a 3 cm extender.", "Silver set: a necklace and two studs.",
              "Hoop earrings with a twisted wire.", "A signet ring in brushed steel.",
              "A thin necklace with a round pendant.", "Small studs shaped like a music note.",
              "A charm bracelet with room for five charms.", "A ring with ten small stones in a row.",
              "Drop earrings with a freshwater pearl.", "A watch with a steel band and a white dial.",
              "A gift box with a bracelet and matching studs.", "A chain bracelet in rose gold."],
    "rent": ["A bright furnished home near the park, shared by four roommates.",
             "Furnished rooms with a shared kitchen, close to the station.",
             "A calm apartment with high ceilings and a large living room.",
             "Rooms for students and young professionals, bills included.",
             "A renovated flat with two bathrooms and a small balcony.",
             "A shared home with a garden, ten minutes from the center.",
             "A compact apartment with a modern kitchen.", "A furnished townhouse with a roof terrace.",
             "A quiet flat on the top floor with a view of the river.",
             "A large shared home with a study room and a laundry.",
             "Bright rooms close to the market and two bus lines.", "A furnished loft with a big window."],
}
ADDRS = ["Riverside, Northport", "Old Town, Northport", "Theatre District, Northport", "West Park, Northport",
         "Harbor Side, Southbay", "Market Quarter, Northport", "North Gardens, Northport", "Canal Street, Southbay"]
KEEP = {"Home", "EUR", "USD", "Loading...", "null", "laya", "parser", "both"}
PLACEHOLDER = re.compile(r"^[\d\s.,:%€$£#+\-/()x]*$")


def norm(s):
    return re.sub(r"\W+", " ", str(s).lower()).strip()


class Faker:
    def __init__(self):
        self.map = {}
        self.count = {}
        self.originals = set()
        self.titles = {}  # host -> [(norm(real title), fake title)]

    def _next(self, bucket, pool, fmt=None):
        i = self.count.get(bucket, 0)
        self.count[bucket] = i + 1
        if pool:  # titles get a number once their pool is used up; other pools simply repeat
            base = pool[i % len(pool)]
            return base if i < len(pool) or bucket[0] != "title" else f"{base} {i // len(pool) + 1}"
        return fmt(i)

    def url(self, real):
        if real in self.map:
            return self.map[real]
        self.originals.add(real)
        site = None
        for h, s in SITES.items():  # the shop's own host, or its media host or path (an image CDN)
            if h.split(".")[0] in real.lower():
                site = s
                break
        site = site or SITES["cecotec.es"]
        host = re.sub(r"^https?://(www\.)?", "", real).split("/")[0]
        if any(real.lower().split("?")[0].endswith(x) for x in (".png", ".jpg", ".jpeg", ".webp", ".gif")) or \
                "/image" in real or "media" in host or "storage" in host:
            out = self._next(("img", site["host"]), None, lambda i: f"https://{site['host']}/img/{2101 + i}.jpg")
        else:
            out = self._next(("url", site["host"]), None, lambda i: f"https://{site['host']}{site['path']}{1001 + i}")
        self.map[real] = out
        return out

    def similar_title(self, site, s):
        n = norm(s)
        if len(n) < 6:
            return None
        for rn, fake in self.titles.get(site["host"], []):
            k = min(len(rn), len(n), 18)
            if k >= 6 and (n[:k] == rn[:k] or rn in n or n in rn):
                return fake
        return None

    def text(self, site, field, real, picked=True):
        """A made-up value for one text value of one field; the same real value always gets the same made-up one.
        picked=False: an option the model did not pick (it may not use up the pools that picked values draw from)."""
        if real is None or isinstance(real, (bool, int, float)):
            return real
        if isinstance(real, list):
            return self.crumbs(site, real) if field == "breadcrumbs" else \
                [self.text(site, field, x, picked) for x in real]
        s = str(real)
        if s in KEEP or PLACEHOLDER.match(s):
            return s
        if s.startswith(("http://", "https://")):
            return self.url(s)
        key = (site["host"], field, s)
        if key in self.map:
            return self.map[key]
        self.originals.add(s)
        kind = site["kind"]
        if field in ("title", "name", "headline"):
            same = self.similar_title(site, s)
            if same:
                out = same if len(s) < 60 else f"{same} | {site['brand']}"
            elif picked:
                out = self._next(("title", kind), TITLES[kind])
                self.titles.setdefault(site["host"], []).append((norm(s), out))
            elif any(w in s.lower() for w in ("cecotec", "lucardi", "june homes", "junehomes")):
                out = site["brand"]
            else:
                out = self._next(("alt-title", kind), ALTS["title"])
        elif field == "description":
            out = self._next(("desc" if picked else "desc-alt", kind), DESCS[kind])
        elif field == "brand":
            out = self._next(("brand", kind), [site["brand"], "Acme Basics", "House label", "Studio line",
                                                "Classic line", "Gift line"])
        elif field == "sku":
            out = self._next(("sku", kind), None, lambda i: f"{site['sku']}-{4100 + 7 * i}")
        elif field == "address":
            out = self._next(("addr", kind), ADDRS)
        elif field == "currency":
            out = s
        elif field in ("price", "original_price"):  # a price written as text, e.g. "49 EUR"
            out = re.sub(r"[^\d.,]", "", s) or "0"
        else:
            out = self._next(("other", kind, field), ALTS["other"])
        self.map[key] = out
        return out

    def crumbs(self, site, real):
        out = []
        for j, x in enumerate(real):
            s = "null" if x is None else str(x)
            if s in KEEP:
                out.append(x)
                continue
            same = self.similar_title(site, s)
            if same:
                out.append(same)
                continue
            key = (site["host"], "crumb", s)
            if key not in self.map:
                self.originals.add(s)
                if len(s) > 28:  # a product name in the trail
                    self.map[key] = self.text(site, "title", s)
                else:
                    self.map[key] = self._next(("crumb", site["kind"]), CRUMBS[site["kind"]])
            out.append(self.map[key])
        return out

    def prime(self, events, samples):
        """Picked titles first, in the order they appear, so they draw the pools in order."""
        for e in events:
            site = site_of(e.get("key") or "")
            if not site:
                continue
            d = e.get("data") or {}
            if e["type"] == "model.pick":
                for f in d.get("fields", []):
                    if f.get("name") == "title" and f.get("value"):
                        self.text(site, "title", f["value"])
            elif e["type"] == "result" and (d.get("data") or {}).get("title"):
                self.text(site, "title", d["data"]["title"])
        for smp in samples:
            site = site_of(smp.get("key") or "")
            for f in smp.get("fields", []):
                if site and f.get("name") == "title" and f.get("value"):
                    self.text(site, "title", f["value"])


F = Faker()


def site_of(key_or_host):
    host = (key_or_host or "").split("|")[0]
    host = re.sub(r"^www\.", "", host)
    return SITES.get(host)


def new_key(key):
    if not key:
        return key
    parts = key.split("|")
    s = site_of(parts[0])
    return "|".join([s["host"]] + parts[1:]) if s else key


SHOT_NAMES = {}


def shot_name(real_url):
    m = re.search(r"/([a-z_]+)_([A-Z])\.png$", real_url)
    if not m:
        return real_url
    host = m.group(1).replace("_", ".")
    site = SITES.get(host)
    name = f"generic_{site['kind']}_{m.group(2)}.svg"
    SHOT_NAMES[name] = (site, m.group(2))
    return f"/pg/shots/demo/{name}"


def fix_fields_list(site, fields):
    for f in fields:
        name = f.get("name")
        if "value" in f:
            f["value"] = F.text(site, name, f["value"])
        for j, o in enumerate(f.get("options") or []):
            o["value"] = F.text(site, name, o["value"], picked=(j == 0))
    return fields


def transform_event(e):
    e = json.loads(json.dumps(e))
    site = site_of(e.get("key") or "")
    e["key"] = new_key(e.get("key"))
    d = e.get("data") or {}
    t = e["type"]
    if t == "run.start":
        d["urls"] = [F.url(u) for u in d.get("urls", [])]
        d["sites"] = [SITES[h]["host"] for h in d.get("sites", [])]
    elif t == "request.start":
        site = site or site_of(d.get("host"))
        d["url"] = F.url(d["url"])
        d["host"] = site["host"]
    elif t in ("model.options", "model.pick"):
        fix_fields_list(site, d.get("fields", []))
    elif t == "result":
        dd = d.get("data") or {}
        for k in list(dd):
            dd[k] = F.text(site, k, dd[k])
    elif t == "laya.check":
        for k, v in (d.get("per_field") or {}).items():
            for side in ("parser", "laya"):
                if side in v:
                    v[side] = F.text(site, k, v[side])
    elif t == "shot.ready":
        d["url"] = shot_name(d["url"])
        d["page_url"] = F.url(d["page_url"])
    elif t == "writer.attempt" and d.get("why"):
        d["why"] = [re.sub(r"\b(Cecotec|Lucardi|June Homes)\b", "the shop", w) for w in d["why"]]
    return e


def transform_sample(s):
    s = json.loads(json.dumps(s))
    site = site_of(s.get("key") or "") or site_of(re.sub(r"^https?://", "", s["url"]))
    s["url"] = F.url(s["url"])
    s["key"] = new_key(s.get("key"))
    fix_fields_list(site, s.get("fields", []))
    return s


# ------------------------------------------------------------------ drawn page cards (the screenshots)

LAYOUT = {  # field -> box (x, y, w, h) on a 1200 x 780 card; rows 34 px apart so each label chip has its own space
    "breadcrumbs": (64, 108, 520, 26), "image": (64, 178, 480, 480), "brand": (600, 178, 180, 26),
    "title": (600, 240, 520, 66), "rating": (600, 342, 150, 26), "review_count": (790, 342, 150, 26),
    "price": (600, 404, 170, 44), "original_price": (800, 408, 140, 36), "currency": (960, 408, 90, 36),
    "sku": (600, 484, 220, 26), "in_stock": (600, 546, 260, 50), "description": (600, 632, 520, 92),
    "bedrooms": (600, 404, 150, 40), "bathrooms": (790, 404, 150, 40), "area": (980, 404, 150, 40),
    "address": (600, 484, 400, 30),
}
LABELS = {"in_stock": "In stock", "review_count": "Review count", "original_price": "Original price", "sku": "SKU"}


def label(f):
    return LABELS.get(f, f.replace("_", " ").capitalize())


def card_svg(site, letter, outlined):
    """A drawn page (bars, blocks, a button: nothing of a real site) with the checked fields outlined."""
    kind = site["kind"]
    W, H = 1200, 780
    L = LAYOUT
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
         f'font-family="Geist, Inter, Segoe UI, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
         f'<rect width="{W}" height="72" fill="#f2f2f2"/>',
         f'<rect x="64" y="24" width="150" height="24" rx="4" fill="#cfcfcf"/>',
         f'<text x="72" y="41" font-size="15" font-weight="600" fill="#2e2e2e">{site["host"]}</text>']
    for x in (760, 860, 960, 1060):
        p.append(f'<rect x="{x}" y="30" width="72" height="12" rx="3" fill="#d9d9d9"/>')
    bx = lambda f: L[f]  # noqa: E731
    x, y, w, h = bx("breadcrumbs"); p.append(f'<rect x="{x + 6}" y="{y + 6}" width="{w - 160}" height="14" rx="3" fill="#e6e6e6"/>')
    x, y, w, h = bx("image")
    p.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#ececec"/>')
    p.append(f'<path d="M{x + 60} {y + h - 44} L{x + 180} {y + h - 224} L{x + 260} {y + h - 124} L{x + 320} {y + h - 184} L{x + 420} {y + h - 44} Z" fill="#dcdcdc"/>')
    p.append(f'<circle cx="{x + 366}" cy="{y + 106}" r="34" fill="#dcdcdc"/>')
    x, y, w, h = bx("brand"); p.append(f'<rect x="{x + 6}" y="{y + 6}" width="{w - 60}" height="14" rx="3" fill="#e0e0e0"/>')
    x, y, w, h = bx("title")
    p.append(f'<rect x="{x + 6}" y="{y + 8}" width="{w - 50}" height="22" rx="4" fill="#d4d4d4"/>')
    p.append(f'<rect x="{x + 6}" y="{y + 38}" width="{w - 170}" height="22" rx="4" fill="#d4d4d4"/>')
    if kind == "rent":
        for f in ("bedrooms", "bathrooms", "area"):
            x, y, w, h = bx(f); p.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#eeeeee"/>')
        x, y, w, h = bx("address"); p.append(f'<rect x="{x + 6}" y="{y + 8}" width="{w - 80}" height="14" rx="3" fill="#e0e0e0"/>')
        x, y, w, h = bx("in_stock")
        p.append(f'<rect x="{x}" y="{y}" width="{w - 40}" height="{h}" rx="8" fill="#2e2e2e"/>')
        p.append(f'<text x="{x + 26}" y="{y + 31}" font-size="17" font-weight="600" fill="#ffffff">Book a viewing</text>')
    else:
        x, y, w, h = bx("rating")
        for i in range(5):
            p.append(f'<circle cx="{x + 14 + i * 26}" cy="{y + 13}" r="9" fill="#cccccc"/>')
        x, y, w, h = bx("review_count"); p.append(f'<rect x="{x + 6}" y="{y + 6}" width="{w - 40}" height="14" rx="3" fill="#e0e0e0"/>')
        x, y, w, h = bx("price"); p.append(f'<rect x="{x + 4}" y="{y + 4}" width="{w - 8}" height="{h - 8}" rx="4" fill="#cfcfcf"/>')
        x, y, w, h = bx("original_price")
        p.append(f'<rect x="{x + 6}" y="{y + 8}" width="{w - 20}" height="20" rx="3" fill="#e6e6e6"/>')
        p.append(f'<line x1="{x + 6}" y1="{y + 18}" x2="{x + w - 14}" y2="{y + 18}" stroke="#bdbdbd" stroke-width="2"/>')
        x, y, w, h = bx("currency"); p.append(f'<rect x="{x + 6}" y="{y + 8}" width="{w - 30}" height="20" rx="3" fill="#e6e6e6"/>')
        x, y, w, h = bx("sku"); p.append(f'<rect x="{x + 6}" y="{y + 6}" width="{w - 40}" height="14" rx="3" fill="#e6e6e6"/>')
        x, y, w, h = bx("in_stock")
        p.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#2e2e2e"/>')
        p.append(f'<text x="{x + 36}" y="{y + 31}" font-size="17" font-weight="600" fill="#ffffff">Add to cart</text>')
    x, y, w, h = bx("description")
    for j, ww in enumerate((500, 470, 430, 300)):
        p.append(f'<rect x="{x + 6}" y="{y + 10 + j * 20}" width="{ww - 12}" height="11" rx="3" fill="#ececec"/>')
    # the outlined fields: what the screenshot check confirmed; each label chip sits in the gap above its box
    for f in outlined:
        if f not in L:
            continue
        x, y, w, h = L[f]
        p.append(f'<rect x="{x - 4}" y="{y - 4}" width="{w + 8}" height="{h + 8}" rx="6" fill="none" '
                 f'stroke="#362490" stroke-width="3"/>')
        tw = 14 + 8.6 * len(label(f))
        p.append(f'<rect x="{x - 4}" y="{y - 29}" width="{tw:.0f}" height="22" rx="4" fill="#362490"/>')
        p.append(f'<text x="{x + 3}" y="{y - 13}" font-size="14" font-weight="600" fill="#ffffff">{label(f)}</text>')
    p.append(f'<text x="{W - 64}" y="{H - 22}" font-size="15" fill="#707070" text-anchor="end">'
             f'Drawn page card {letter}: made-up shop, outlined fields as checked</text>')
    p.append("</svg>")
    return "\n".join(p)


def leaks(text):
    """Recorded text values that survived (anything of 6+ characters that is not a field name or a kept word)."""
    bad = []
    for s in F.originals:
        if len(s) >= 6 and s not in KEEP and s in text:
            bad.append(s)
    for word in ("cecotec", "lucardi", "junehomes", "june homes", "studex"):
        if word in text.lower():
            bad.append(word)
    return bad


def main():
    events = [json.loads(line) for line in open(SRC_RUN, encoding="utf-8") if line.strip()]
    samples = json.load(open(SRC_PARSE, encoding="utf-8"))
    F.prime(events, samples)
    out_events = [transform_event(e) for e in events]
    out_samples = [transform_sample(s) for s in samples]
    shots = {}
    for e in out_events:
        if e["type"] == "shot.ready":
            name = e["data"]["url"].rsplit("/", 1)[-1]
            site, letter = SHOT_NAMES[name]
            shots[name] = card_svg(site, letter, e["data"].get("outlined") or [])
    text = json.dumps(out_events, ensure_ascii=False) + json.dumps(out_samples, ensure_ascii=False) + \
        "".join(shots.values())
    bad = leaks(text)
    if bad:
        sys.exit(f"refused: {len(bad)} recorded values survive, e.g. {bad[:5]}")
    with open(OUT_RUN, "w", encoding="utf-8", newline="\n") as f:
        for e in out_events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    with open(OUT_PARSE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out_samples, f, ensure_ascii=False, indent=1)
    os.makedirs(OUT_SHOTS, exist_ok=True)
    ui_shots = os.path.join(UI_SHARED, "shots")
    os.makedirs(ui_shots, exist_ok=True)
    for name, svg in shots.items():
        for d in (OUT_SHOTS, ui_shots):
            with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(svg)
    ui_events = json.loads(json.dumps(out_events))
    for e in ui_events:
        if e["type"] == "shot.ready":
            e["data"]["url"] = "../shared/shots/" + e["data"]["url"].rsplit("/", 1)[-1]
    with open(os.path.join(UI_SHARED, "demo-run.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(ui_events, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(out_events)} events, {len(out_samples)} parse samples, {len(shots)} page cards; "
          f"{len(F.originals)} recorded text values replaced, 0 left")


if __name__ == "__main__":
    shutil.os.makedirs(UI_SHARED, exist_ok=True)
    main()
