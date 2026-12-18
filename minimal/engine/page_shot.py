"""Screenshots of stored page HTML for visual checks (25 Oct 2026: the writer confirms each value on a screenshot).

The page is rendered from the same HTML Laya and the parsers saw (scripts removed, <base href> = the page URL so CSS and
images load from the site), so a screenshot shows exactly what was parsed, with no second fetch and no geo drift.
Optional outlines draw a labelled box around the element each selector picks (xpath or css, evaluated in the browser).

  from page_shot import Shooter
  with Shooter() as sh:
      shot = sh.shoot(html, url, outlines=[("price", "xpath", "//span[@class='price']")])
      shot["tiles"]   -> [png bytes, ...] (1280 px wide pages cut into at most `max_tiles` tiles)
      shot["boxes"]   -> {"price": {"found": True, "x": .., "y": .., "w": .., "h": ..}}
One Shooter per thread (Playwright's sync API is not thread-safe); it owns its browser and closes it on exit.
"""
import base64
import io
import re

_SCRIPT = re.compile(r"<script\b[^>]*>.*?</script\s*>|<noscript\b[^>]*>.*?</noscript\s*>", re.I | re.S)
_BASE = re.compile(r"<base\b[^>]*>", re.I)
_HEAD = re.compile(r"<head\b[^>]*>", re.I)

_OUTLINE_JS = """(items) => {
  const out = {};
  const colors = ['#d62828', '#1d4ed8', '#047857', '#b45309', '#7c3aed', '#be185d', '#0e7490', '#4d7c0f', '#9a3412', '#374151'];
  items.forEach(([label, how, sel], i) => {
    let el = null;
    try {
      if (how === 'xpath') {
        const r = document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
        el = r && r.nodeType === 2 ? r.ownerElement : (r && r.nodeType === 3 ? r.parentElement : r);
      } else { el = document.querySelector(sel); }
    } catch (e) { out[label] = {found: false, error: String(e)}; return; }
    if (!el || !el.getBoundingClientRect) { out[label] = out[label] || {found: false}; return; }
    const b = el.getBoundingClientRect();
    const box = {found: true, x: Math.round(b.left + scrollX), y: Math.round(b.top + scrollY), w: Math.round(b.width), h: Math.round(b.height),
                 visible: b.width > 0 && b.height > 0 && getComputedStyle(el).visibility !== 'hidden'};
    out[label] = box;
    if (!box.visible) return;
    const c = colors[i % colors.length];
    const d = document.createElement('div');
    d.style.cssText = `position:absolute;left:${box.x - 3}px;top:${box.y - 3}px;width:${box.w + 6}px;height:${box.h + 6}px;` +
      `border:3px solid ${c};z-index:2147483646;pointer-events:none;box-sizing:border-box`;
    const t = document.createElement('div');
    t.textContent = label;
    t.style.cssText = `position:absolute;left:${box.x - 3}px;top:${Math.max(0, box.y - 22)}px;background:${c};color:#fff;` +
      `font:bold 13px/18px Arial,sans-serif;padding:1px 5px;z-index:2147483647;pointer-events:none`;
    document.body.appendChild(d); document.body.appendChild(t);
  });
  return out;
}"""


def prepare(html, url):
    """Scripts out, <base href> in: the static page as parsed, with the site's CSS and images."""
    h = _BASE.sub("", _SCRIPT.sub("", html or ""))
    base = f'<base href="{url}">'
    m = _HEAD.search(h)
    return h[:m.end()] + base + h[m.end():] if m else base + h


class Shooter:
    def __init__(self, width=1280, tile_h=1400, max_tiles=2, timeout_ms=15000, out_width=1024):
        self.width, self.tile_h, self.max_tiles, self.timeout_ms, self.out_width = width, tile_h, max_tiles, timeout_ms, out_width
        self._pw = self._browser = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(args=["--disable-gpu"])
        return self

    def __exit__(self, *exc):
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    def shoot(self, html, url, outlines=None):
        """-> {"tiles": [png bytes], "boxes": {...}, "height": page height, "error": None|str}"""
        ctx = self._browser.new_context(viewport={"width": self.width, "height": self.tile_h}, java_script_enabled=True,
                                        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                                   "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
        # only what a static view needs: documents, CSS, images, fonts; no xhr/fetch/media/websockets
        ctx.route("**/*", lambda r: r.continue_() if r.request.resource_type in ("document", "stylesheet", "image", "font")
                  else r.abort())
        page = ctx.new_page()
        page.set_default_timeout(self.timeout_ms)
        err = None
        try:
            try:
                page.set_content(prepare(html, url), wait_until="domcontentloaded", timeout=self.timeout_ms)
            except Exception as e:  # a slow stylesheet: shoot what has rendered
                err = f"load: {type(e).__name__}"
            try:
                page.wait_for_load_state("load", timeout=8000)
            except Exception:
                pass
            boxes = page.evaluate(_OUTLINE_JS, [list(o) for o in outlines]) if outlines else {}
            height = page.evaluate("() => Math.max(document.body ? document.body.scrollHeight : 0, document.documentElement.scrollHeight)")
            tiles = []
            for i in range(self.max_tiles):
                y = i * self.tile_h
                if i and y >= height:
                    break
                png = page.screenshot(clip={"x": 0, "y": y, "width": self.width, "height": self.tile_h}, full_page=True)
                tiles.append(self._shrink(png))
            return {"tiles": tiles, "boxes": boxes, "height": height, "error": err}
        except Exception as e:
            return {"tiles": [], "boxes": {}, "height": 0, "error": f"{type(e).__name__}: {e}"[:300]}
        finally:
            ctx.close()

    def _shrink(self, png):
        if not self.out_width or self.out_width >= self.width:
            return png
        from PIL import Image
        im = Image.open(io.BytesIO(png))
        im = im.resize((self.out_width, round(im.height * self.out_width / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        return buf.getvalue()


def image_blocks(tiles):
    """Image content blocks for the tiles (base64 PNG), as the writer's requests carry them."""
    return [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(t).decode()}}
            for t in tiles]
