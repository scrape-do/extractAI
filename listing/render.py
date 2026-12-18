"""Screenshots of a stored page with list items outlined (gold checks, blind spot-checks, error analysis).

  python listing/render.py <page_id> [--gold] [--pred preds/A/<pid>.json] [--tiles 4] [--out name]

The stored HTML is rendered with JavaScript off (what is in the file is what shows), with <base href> so the site's CSS and
images load. Items are outlined: main list green (M1, M2..), sponsored red (S..), other lists blue (R.., N.., O..);
a sponsored item inside the main list is red with an M label. Output: RUN/shots/<pid>_<name>_<i>.jpg tiles, 1280 px wide.
"""
import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
from lxml import html as lhtml  # noqa: E402

COL = {"main": "#16a34a", "sponsored": "#dc2626", "recommendations": "#2563eb", "navigation": "#7c3aed", "other": "#ea580c"}
LETTER = {"main": "M", "sponsored": "S", "recommendations": "R", "navigation": "N", "other": "O"}


def mark(doc, out):
    lm = C.by_lid(doc)
    css = []
    for L in out.get("lists", []):
        role = L.get("role", "other")
        for it in L.get("items", []):
            el = lm.get(it["lid"])
            if el is None:
                continue
            col = COL["sponsored"] if it.get("type") == "sponsored" else COL.get(role, "#ea580c")
            label = f"{LETTER.get(role, 'O')}{it.get('position', '')}" + ("$" if it.get("type") == "sponsored" else "") + \
                ("x" if it.get("type") == "other" else "")
            el.set("data-gl", label)
            css.append(f'[data-lid="{it["lid"]}"]{{outline:3px solid {col} !important;outline-offset:-3px;position:relative}}'
                       f'[data-lid="{it["lid"]}"]::before{{content:"{label}";position:absolute;left:0;top:0;z-index:2147483647;'
                       f'background:{col};color:#fff;font:bold 13px/1.1 Arial;padding:1px 3px}}')
    return "\n".join(css)


SLOTS = int(os.environ.get("LISTING_BROWSER_SLOTS", "2"))
SLOT_DIR = os.path.join(C.OUT, "browser_slots")


class browser_slot:
    """At most SLOTS browsers at once across every process (coordinator: at most 2 browsers on the shared PC).
    A slot is a lock file created with O_EXCL; a slot older than 3 minutes is stale (its process died) and is taken."""
    def __enter__(self):
        import time
        os.makedirs(SLOT_DIR, exist_ok=True)
        while True:
            for i in range(SLOTS):
                p = os.path.join(SLOT_DIR, f"slot{i}.lock")
                try:
                    if os.path.exists(p) and time.time() - os.path.getmtime(p) > 180:
                        os.remove(p)
                    fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.write(fd, str(os.getpid()).encode())
                    os.close(fd)
                    self.p = p
                    return self
                except OSError:
                    continue
            time.sleep(0.5)

    def __exit__(self, *exc):
        try:
            os.remove(self.p)
        except OSError:
            pass
        return False


def render(pid, out=None, name="page", tiles=4, width=1280, tile_h=1600, sub="pages"):
    from playwright.sync_api import sync_playwright
    from PIL import Image
    raw, meta = C.load_page(pid, sub)
    doc = C.parse_doc(raw)
    for bad in doc.xpath("//script|//meta[@http-equiv]|//noscript"):
        bad.drop_tree()
    css = mark(doc, out) if out else ""
    head = doc.find("head")
    if head is None:
        head = lhtml.Element("head")
        doc.insert(0, head)
    base = lhtml.Element("base")
    base.set("href", meta.get("url", ""))
    head.insert(0, base)
    st = lhtml.Element("style")
    st.text = css + "\n*{animation:none!important;transition:none!important}"
    head.append(st)
    html = lhtml.tostring(doc, encoding="unicode")
    paths = []
    with browser_slot(), sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(java_script_enabled=False, viewport={"width": width, "height": 900})
        pg = ctx.new_page()
        pg.route("**/*", lambda r: r.abort() if r.request.resource_type in ("media", "font", "script", "websocket") else r.continue_())
        try:
            pg.set_content(html, wait_until="load", timeout=25000)
        except Exception:
            pass
        pg.wait_for_timeout(800)
        h = pg.evaluate("() => Math.max(document.body ? document.body.scrollHeight : 0, document.documentElement.scrollHeight)") \
            if True else 4000
        h = min(int(h or 4000), tiles * tile_h)
        pg.set_viewport_size({"width": width, "height": max(900, min(h, 16000))})
        png = pg.screenshot(full_page=False, type="png")
        b.close()
    im = Image.open(io.BytesIO(png)).convert("RGB")
    os.makedirs(C.SHOTS, exist_ok=True)
    for i in range(0, im.height, tile_h):
        t = im.crop((0, i, im.width, min(im.height, i + tile_h)))
        fp = os.path.join(C.SHOTS, f"{pid}_{name}_{i // tile_h + 1}.jpg")
        t.save(fp, "JPEG", quality=62)
        paths.append(fp)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pid")
    ap.add_argument("--gold", action="store_true")
    ap.add_argument("--pred")
    ap.add_argument("--tiles", type=int, default=4)
    ap.add_argument("--name")
    a = ap.parse_args()
    out = None
    name = a.name or "page"
    if a.gold:
        out = C.jload(os.path.join(C.GOLD, a.pid + ".json"))
        name = a.name or "gold"
    elif a.pred:
        out = C.jload(a.pred)
        name = a.name or "pred"
    for pth in render(a.pid, out, name, a.tiles):
        print(pth)


if __name__ == "__main__":
    main()
