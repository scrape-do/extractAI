"""Browser check of the playground page with Playwright: the 2D map and the 3D scene, light and dark, 1440 and 1024
wide, every control, a tooltip on every map element (inside the screen, on hover, focus and tap), no layout shift from
a hover or a click, the whole Tab order, a 2D | 3D switch in the middle of the demo, the old design addresses, the site
inspector from the legend, no console error, no failed request, no new tab, AA text contrast and reduced motion.
Screenshots and report.json go to --out (never into the repo).

  PG_DATA_DIR=<temp dir> .venv/Scripts/python.exe playground/server.py --mock --port 8767     # a server of its own
  .venv/Scripts/python.exe playground/tests/ui_check.py --base http://127.0.0.1:8767 --out <folder> [--views 2d 3d]

The check saves settings and a fake key on that server: never point it at a server whose data you keep.
Exit code 1 when a check fails. Browsers: Playwright's own folder, or set PLAYWRIGHT_BROWSERS_PATH to yours.
"""
import argparse
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright  # noqa: E402

WIDTHS = [1440, 1024]
VIEWS = ["2d", "3d"]
SVG_CLASS = {"2d": "schematic", "3d": "iso"}
FAKE_KEY = "sk-test-UICHECK-0000000000000000ABC"
TIPS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "play", "tooltips.json")
CORE = ["url", "fetch", "router", "pick", "result", "stack", "writer", "checks", "parser", "kloop"]
MODELS = ["ecommerce_product", "real_estate_listing", "listing_page", "news_article", "job_posting", "vehicle_listing",
          "hotel_or_travel", "local_business", "reviews", "event", "discussion"]
# every element of each map that has a tooltip; "manual" (the chip in the router's place) shows with the router off
EXPECT = {
    "2d": set(CORE) | {"model." + m for m in MODELS} | {"titleblock", "lane.read", "lane.learn", "edge.fast",
                                                         "edge.recheck", "edge.sample", "edge.newparser", "edge.golive",
                                                         "markup", "manual", "site"},
    "3d": set(CORE) | {"model." + m for m in MODELS} | {"models", "markup", "manual", "site"},
}
OLD_WORDS = ("Schematic", "Workshop", "Ledger")
TIP_SHOTS = ("router", "model.ecommerce_product", "checks", "kloop", "writer", "site", "edge.recheck", "models")


def settle_scroll(pg, max_ms=1500):
    """Wait until a smooth scroll has stopped, so a screenshot shows where the page lands, not a frame in between."""
    last, waited = None, 0
    while waited < max_ms:
        y = pg.evaluate("Math.round(scrollY)")
        if y == last:
            return
        last = y
        pg.wait_for_timeout(100)
        waited += 100


CONTRAST_JS = r"""() => {
  const parse = (c) => { const m = c && c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,/]+/).filter(Boolean).map(parseFloat); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const blend = (t, b) => ({ r: t.r * t.a + b.r * (1 - t.a), g: t.g * t.a + b.g * (1 - t.a), b: t.b * t.a + b.b * (1 - t.a), a: 1 });
  const page = parse(getComputedStyle(document.body).backgroundColor) || { r: 255, g: 255, b: 255, a: 1 };
  const bgOf = (el) => { const st = []; let e = el; while (e && e.nodeType === 1) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) { st.push(c); if (c.a >= 1) break; } e = e.parentElement; } let bg = page; for (let i = st.length - 1; i >= 0; i--) bg = blend(st[i], bg); return bg; };
  const opac = (el) => { let o = 1, e = el; while (e && e.nodeType === 1) { o *= +getComputedStyle(e).opacity; e = e.parentElement; } return o; };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const out = [], faded = []; let n = 0;
  const check = (el, fgStr, isSvg) => {
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') return;
    const r = el.getBoundingClientRect(); if (!r.width || !r.height) return;
    if (el.closest('[hidden], [disabled], :disabled, .sr, [aria-hidden="true"]')) return;
    const fg0 = parse(fgStr); if (!fg0 || fg0.a === 0) return;
    const bg = bgOf(isSvg ? el.ownerSVGElement || el : el);
    const fg = fg0.a < 1 ? blend(fg0, bg) : fg0;
    const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight, 10) >= 700;
    const need = size >= 24 || (bold && size >= 18.66) ? 3 : 4.5;
    const v = ratio(fg, bg), o = opac(el); n++;
    const rec = { text: (el.textContent || '').trim().slice(0, 50), ratio: +v.toFixed(2), need, size, cls: (el.getAttribute('class') || '') + '', tag: el.tagName };
    if (o < 0.7) { if (v < need) faded.push(rec); return; }
    if (v < need) out.push(rec);
  };
  document.querySelectorAll('body *').forEach((el) => {
    if (el.closest('svg') || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') return;
    if (!Array.from(el.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim())) return;
    check(el, getComputedStyle(el).color, false);
  });
  document.querySelectorAll('svg text').forEach((t) => { if (t.textContent.trim()) check(t, getComputedStyle(t).fill, true); });
  return { checked: n, fails: out.slice(0, 40), failCount: out.length, faded: faded.slice(0, 10), fadedCount: faded.length };
}"""

# the map's elements with a tooltip (as core.js finds them), each with a point where it is on top, so a real mouse
# reaches it; data-uic numbers them for this check
MAP_JS = r"""() => {
  const SEL = '[data-tip], #viz [data-id]';
  const inScope = (e) => e.closest('#viz') || e.closest('#legend');
  const vis = (e) => { const r = e.getBoundingClientRect(); if (!r.width && !r.height) return false; for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const cs = getComputedStyle(x); if (cs.display === 'none' || cs.visibility === 'hidden') return false; } return true; };
  const idOf = (e) => { const t = e.getAttribute('data-tip'); if (t) return t; const id = e.getAttribute('data-id'); return id && id.startsWith('m:') ? 'model.' + id.slice(2) : id; };
  document.querySelectorAll('[data-uic]').forEach((e) => e.removeAttribute('data-uic'));
  const els = [...document.querySelectorAll(SEL)].filter((e) => inScope(e) && vis(e));
  return els.map((e, i) => {
    e.setAttribute('data-uic', String(i));
    const r = e.getBoundingClientRect();
    let pt = null;
    for (const fy of [0.5, 0.35, 0.65, 0.2, 0.8]) { for (const fx of [0.5, 0.35, 0.65, 0.2, 0.8]) {
      const x = r.left + r.width * fx, y = r.top + r.height * fy;
      if (x < 1 || y < 1 || x >= innerWidth - 1 || y >= innerHeight - 1) continue;
      const hit = document.elementFromPoint(x, y);
      if (hit && hit.closest(SEL) === e) { pt = [Math.round(x * 10) / 10, Math.round(y * 10) / 10]; break; } }
      if (pt) break; }
    const key = e.getAttribute('data-key');
    const host = key && PG.S.sites[key] ? PG.S.sites[key].host : null;
    return { i, id: idOf(e), tag: e.tagName.toLowerCase(), legend: !!e.closest('#legend'), pt, host,
             focusable: e.tabIndex >= 0, label: e.getAttribute('aria-label') || (e.textContent || '').trim().slice(0, 40) };
  });
}"""

TIP_JS = r"""() => { const t = document.getElementById('tip'); if (!t || t.hidden) return null; const r = t.getBoundingClientRect();
  const a = document.querySelector('[aria-describedby="tip"]');
  return { title: ((t.querySelector('.tip-t') || {}).textContent || '').trim(), text: t.textContent, role: t.getAttribute('role'),
           l: r.left, t: r.top, r: r.right, b: r.bottom, vw: document.documentElement.clientWidth, vh: innerHeight,
           pinned: t.classList.contains('pinned'), uic: a ? a.getAttribute('data-uic') : null, pe: getComputedStyle(t).pointerEvents,
           live: t.querySelectorAll('.tip-live li').length }; }"""

# the page's section boxes in page coordinates: a hover or a click must not move any of them
BOXES_JS = r"""() => {
  const sel = 'header.top, .top-in, .top-actions, #view-switch, main > *, .stage, .stage-head, #legend, .dock, .scene-scroll, #viz, p.now, .stats, .bento > *, footer.foot';
  const out = {};
  document.querySelectorAll(sel).forEach((e, i) => { const r = e.getBoundingClientRect(); out[(e.id || String(e.className).split(' ')[0] || e.tagName) + '#' + i] = [r.left + scrollX, r.top + scrollY, r.width, r.height].map((v) => Math.round(v * 2) / 2); });
  out.__doc = [document.documentElement.scrollWidth, document.documentElement.scrollHeight, Math.round(scrollX), Math.round(scrollY)];
  return out; }"""

FOCUS_JS = r"""() => {
  const a = document.activeElement; if (!a || a === document.body) return null;
  const r = a.getBoundingClientRect(); const cs = getComputedStyle(a);
  let ring = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0;
  if (!ring && a.matches('.switch input, .mchip input')) { const i = a.parentElement.querySelector('i'); ring = !!i && getComputedStyle(i).outlineStyle !== 'none' || !!a.closest('.mchip'); }
  if (!ring && a instanceof SVGElement) { const f = a.querySelector('.focusbox'); ring = !!f && getComputedStyle(f).display !== 'none'; }
  if (!ring) ring = cs.boxShadow && cs.boxShadow !== 'none';
  const name = a.getAttribute('aria-label') || a.id || (a.textContent || '').trim().slice(0, 30) || a.tagName;
  const SEL = '[data-tip], #viz [data-id]';
  const host = a.closest(SEL), inMap = host && (host.closest('#viz') || host.closest('#legend')) && host === a;
  const idOf = (e) => { const t = e.getAttribute('data-tip'); if (t) return t; const id = e.getAttribute('data-id'); return id && id.startsWith('m:') ? 'model.' + id.slice(2) : id; };
  const t = document.getElementById('tip'), tr = t && !t.hidden ? t.getBoundingClientRect() : null;
  return { name, tag: a.tagName, w: Math.round(r.width), h: Math.round(r.height), ring: !!ring, inView: r.bottom > 0 && r.top < innerHeight,
           tipId: inMap ? idOf(a) : null, sw: a.closest('#view-switch') ? a.getAttribute('data-view') : null,
           tip: tr ? { title: ((t.querySelector('.tip-t') || {}).textContent || '').trim(), l: tr.left, t: tr.top, r: tr.right, b: tr.bottom,
                       vw: document.documentElement.clientWidth, vh: innerHeight, mine: a.getAttribute('aria-describedby') === 'tip' } : null };
}"""

SNAP_JS = r"""() => {
  const SEL = '[data-tip], #viz [data-id]';
  const idOf = (e) => { const t = e.getAttribute('data-tip'); if (t) return t; const id = e.getAttribute('data-id'); return id && id.startsWith('m:') ? 'model.' + id.slice(2) : id; };
  const texts = { url: [], router: [], pick: [], result: [] };
  document.querySelectorAll('#viz text, #viz tspan').forEach((t) => {
    if (!Array.from(t.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim())) return;
    const r = t.getBoundingClientRect(); if (!r.width) return;
    const h = t.closest(SEL); if (!h) return; const id = idOf(h); const s = t.textContent.trim();
    if (texts[id] && s.length > 1) texts[id].push(s);
  });
  const svg = document.querySelector('#viz svg');
  return { counters: JSON.stringify(PG.S.counters), log: document.querySelectorAll('#logl li:not(.emptyl)').length,
           sites: Object.keys(PG.S.sites).length, demo: PG.S.demo, paused: PG.S.paused, view: PG.view(),
           dv: document.documentElement.dataset.view, svg: svg ? svg.getAttribute('class') : null, svgs: document.querySelectorAll('#viz svg').length,
           texts, pressed: [...document.querySelectorAll('#view-switch button')].map((b) => b.dataset.view + ':' + b.getAttribute('aria-pressed')).join(' ') };
}"""

WORDS_JS = r"""(words) => {
  const parts = [document.title, document.body.innerText];
  document.querySelectorAll('[aria-label], [title], [alt], [placeholder]').forEach((e) => ['aria-label', 'title', 'alt', 'placeholder'].forEach((a) => { const v = e.getAttribute(a); if (v) parts.push(v); }));
  const all = parts.join(' \n ');
  return words.filter((w) => all.includes(w));
}"""


def load_tips():
    with open(TIPS_FILE, encoding="utf-8") as f:
        return json.load(f)["entries"]


class Run:
    def __init__(self, base, out):
        self.base, self.out = base, out
        self.report = {"base": base, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "configs": []}
        self.fail = 0
        self.tips = load_tips()
        self.coverage = {v: {} for v in VIEWS}  # view -> tip id -> number of elements that showed it

    def new_page(self, browser, view, theme, width, reduced=False, touch=False, path=None, height=None):
        ctx = browser.new_context(viewport={"width": width, "height": height or (900 if width > 500 else 844)},
                                  color_scheme=theme, has_touch=touch,
                                  reduced_motion="reduce" if reduced else "no-preference")
        ctx.add_init_script(f"""try {{ localStorage.setItem('sdo-pg.theme', '{theme}'); localStorage.setItem('sdo-pg.speed', '4');
          localStorage.removeItem('sdo-pg.urls'); }} catch (e) {{}}
          window.__opened = 0; window.open = function () {{ window.__opened++; return null; }};""")
        pg = ctx.new_page()
        log = {"console": [], "failed": []}
        pg.on("console", lambda m: log["console"].append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: log["console"].append("pageerror: " + str(e)))
        # the event stream, and requests a navigation cut short (ERR_ABORTED), are not failures
        pg.on("requestfailed", lambda r: None if "/pg/events" in r.url or "ERR_ABORTED" in (r.failure or "")
              else log["failed"].append(f"{r.url} {r.failure}"))
        pg.on("response", lambda r: log["failed"].append(f"{r.status} {r.url}") if r.status >= 400 else None)
        pg.goto(self.base + (path if path is not None else f"/?view={view}"), wait_until="domcontentloaded")
        pg.wait_for_function("document.documentElement.classList.contains('pg-ready')", timeout=20000)
        pg.wait_for_timeout(400)
        return ctx, pg, log

    def shot(self, pg, view, theme, width, name, full=False):
        d = os.path.join(self.out, view, theme, str(width))
        os.makedirs(d, exist_ok=True)
        pg.screenshot(path=os.path.join(d, name + ".png"), full_page=full)

    def check(self, res, name, ok, detail=""):
        res["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            self.fail += 1
            print(f"    FAIL {name}: {str(detail)[:400]}")

    def want_title(self, it):
        """The tooltip title an element must show: its entry's title, the model's name, the site's host."""
        if it["id"].startswith("model."):
            return "Laya model: "
        if it["id"] == "site":
            return it["host"] or ""
        return self.tips.get(it["id"], {}).get("title", "?")

    def tip_ok(self, it, tip):
        if not tip:
            return False, "no tooltip"
        want = self.want_title(it)
        entry = self.tips.get(it["id"], {})
        if not tip["title"].startswith(want):
            return False, f"title {tip['title']!r}, want {want!r}"
        if entry.get("text") and entry["text"][:40] not in tip["text"]:
            return False, "text is not the entry's"
        inside = tip["l"] >= -0.5 and tip["t"] >= -0.5 and tip["r"] <= tip["vw"] + 0.5 and tip["b"] <= tip["vh"] + 0.5
        if not inside:
            return False, f"outside the screen {[round(tip[k]) for k in ('l', 't', 'r', 'b')]} of {tip['vw']}x{tip['vh']}"
        if tip["role"] != "tooltip" or tip["pe"] != "none":
            return False, f"role {tip['role']}, pointer-events {tip['pe']}"
        return True, ""

    @staticmethod
    def box_diff(a, b):
        out = []
        for k in set(a) | set(b):
            x, y = a.get(k), b.get(k)
            if x is None or y is None or any(abs(p - q) > 0.5 for p, q in zip(x, y)):
                out.append((k, x, y))
        return out[:6]

    # ------------------------------------------------------------------ one view, theme and width
    def run_config(self, browser, view, theme, width, full_controls=False):
        res = {"view": view, "theme": theme, "width": width, "checks": []}
        self.report["configs"].append(res)
        print(f"  {view} {theme} {width}")
        ctx, pg, log = self.new_page(browser, view, theme, width)
        S = lambda expr: pg.evaluate(f"() => {expr}")  # noqa: E731
        other = "3d" if view == "2d" else "2d"
        snap = pg.evaluate(SNAP_JS)
        self.check(res, "theme applied", S("document.documentElement.dataset.theme") == theme)
        self.check(res, "?view opens the view", snap["view"] == view and snap["dv"] == view and snap["svg"] == SVG_CLASS[view]
                   and snap["svgs"] == 1, snap)
        self.check(res, "the switch shows the view", snap["pressed"] == f"2d:{str(view == '2d').lower()} 3d:{str(view == '3d').lower()}",
                   snap["pressed"])
        self.check(res, "no old design name on the page", not pg.evaluate(WORDS_JS, list(OLD_WORDS)), pg.evaluate(WORDS_JS, list(OLD_WORDS)))
        self.shot(pg, view, theme, width, "01-empty")
        self.check(res, "no sideways overflow (empty)", S("document.documentElement.scrollWidth <= innerWidth + 1"),
                   S("document.documentElement.scrollWidth"))
        c = pg.evaluate(CONTRAST_JS)
        res["contrast_empty"] = c
        self.check(res, "AA contrast (empty)", c["failCount"] == 0, json.dumps(c["fails"][:6]))
        # the demo, with a 2D | 3D switch while it plays: nothing restarts, no event is lost
        pg.click("#btn-demo")
        pg.wait_for_function("() => PG.S.demo === true", timeout=5000)
        pg.wait_for_timeout(5000)
        pg.click("#btn-replay-pause")
        pg.wait_for_timeout(300)
        a, ba = pg.evaluate(SNAP_JS), pg.evaluate(BOXES_JS)
        pg.click(f'#view-switch [data-view="{other}"]')
        pg.wait_for_timeout(400)
        b, bb = pg.evaluate(SNAP_JS), pg.evaluate(BOXES_JS)
        self.check(res, f"the switch to {other} moves no section of the page", not self.box_diff(ba, bb), self.box_diff(ba, bb))
        same = a["counters"] == b["counters"] and a["log"] == b["log"] and a["sites"] == b["sites"] and b["demo"] and b["paused"]
        self.check(res, f"switch to {other} mid-demo keeps the counters, log and sites", same,
                   {k: (a[k], b[k]) for k in ("counters", "log", "sites", "demo", "paused")})
        self.check(res, f"switch to {other} mid-demo draws the {other} map", b["view"] == other and b["dv"] == other
                   and b["svg"] == SVG_CLASS[other] and b["svgs"] == 1 and other + ":true" in b["pressed"], b)
        self.check(res, f"the {other} map shows the same request", all(a["texts"][k] == b["texts"][k] for k in ("url", "router", "pick")),
                   {k: (a["texts"][k], b["texts"][k]) for k in ("url", "router", "pick")})
        self.shot(pg, view, theme, width, f"02-switched-to-{other}")
        pg.click("#btn-replay-pause")
        pg.wait_for_timeout(3000)
        pg.click("#btn-replay-pause")
        pg.wait_for_timeout(300)
        a = pg.evaluate(SNAP_JS)
        pg.click(f'#view-switch [data-view="{view}"]')
        pg.wait_for_timeout(400)
        b = pg.evaluate(SNAP_JS)
        same = a["counters"] == b["counters"] and a["log"] == b["log"] and b["demo"] and b["paused"] and b["view"] == view \
            and b["svg"] == SVG_CLASS[view]
        self.check(res, f"switch back to {view} keeps everything", same,
                   {k: (a[k], b[k]) for k in ("counters", "log", "demo", "paused", "view", "svg")})
        self.check(res, "the choice is kept", S("localStorage.getItem('sdo-pg.view')") == view and f"view={view}" in S("location.search"),
                   [S("localStorage.getItem('sdo-pg.view')"), S("location.search")])
        # the demo paused in the middle: every map element's tooltip, by mouse
        self.tooltips(pg, res, view, theme, width, S)
        self.shot(pg, view, theme, width, "02-demo-mid")
        c = pg.evaluate(CONTRAST_JS)
        res["contrast_demo"] = c
        self.check(res, "AA contrast (demo)", c["failCount"] == 0, json.dumps(c["fails"][:6]))
        pg.click("#btn-replay-pause")
        self.check(res, "demo resumes", S("PG.S.paused") is False)
        pg.click("#btn-replay-pause")
        self.check(res, "demo pauses", S("PG.S.paused") is True)
        pg.wait_for_timeout(200)
        pg.click("#btn-replay-pause")
        for sp in ("1", "0.5", "2", "4"):
            pg.click(f'#demo-speed [data-speed="{sp}"]')
            self.check(res, f"speed {sp}", abs(S("PG.S.speed") - float(sp)) < 1e-6)
        pg.wait_for_function("() => PG.S.demo === false", timeout=90000)
        pg.wait_for_timeout(400)
        self.check(res, "demo finishes", S("PG.S.demoDone") is True)
        self.check(res, "counters after the demo (switches included)", S("PG.S.counters.requests") == 42, S("PG.S.counters.requests"))
        self.shot(pg, view, theme, width, "03-demo-end")
        self.check(res, "no sideways overflow (demo end)", S("document.documentElement.scrollWidth <= innerWidth + 1"),
                   S("document.documentElement.scrollWidth"))
        self.legend_inspector(pg, res, view, theme, width, S)
        self.manual_chip(pg, res, view, theme, width, S)
        # result views
        for v in ("options", "json", "fields"):
            pg.click(f'#res-view [data-v="{v}"]')
            pg.wait_for_timeout(120)
            if v != "fields":
                self.shot(pg, view, theme, width, f"06-result-{v}")
            self.check(res, f"result view {v}", S(f"document.querySelector('#res-view [data-v=\"{v}\"]').getAttribute('aria-selected')") == "true")
        if full_controls:
            self.full_controls(pg, res, view, theme, width, S)
        # settings drawer screenshots; the router and model switches live there (the side pop-up's controls)
        for tab in ("tab-pipe", "tab-auto", "tab-writer"):
            pg.evaluate(f"PG.openDrawer({tab!r})")
            pg.wait_for_timeout(250)
            self.shot(pg, view, theme, width, f"07-settings-{tab[4:]}")
            self.check(res, f"settings tab {tab}", S(f"document.getElementById({tab!r}).getAttribute('aria-selected')") == "true")
            if tab == "tab-pipe":
                n = S("document.querySelectorAll('#set-models input[data-model]').length")
                self.check(res, "the router switch and the 11 model switches are in the settings",
                           S("!!document.getElementById('set-router')") and n == 11, n)
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(150)
        self.check(res, "Esc closes the settings", S("document.getElementById('drawer').hidden") is True)
        self.shot(pg, view, theme, width, "10-full", full=True)
        self.check(res, "no target=_blank", S("document.querySelectorAll('[target=_blank]').length") == 0)
        self.check(res, "no window.open", S("window.__opened") == 0)
        self.check(res, "no sideways overflow (end)", S("document.documentElement.scrollWidth <= innerWidth + 1"),
                   S("document.documentElement.scrollWidth"))
        self.check(res, "no old design name on the page (end)", not pg.evaluate(WORDS_JS, list(OLD_WORDS)), pg.evaluate(WORDS_JS, list(OLD_WORDS)))
        self.check(res, "0 console errors", not log["console"], log["console"][:5])
        self.check(res, "0 failed requests", not log["failed"], log["failed"][:5])
        ctx.close()

    def tooltips(self, pg, res, view, theme, width, S):
        """Hover then click every map element (the demo paused): its tooltip shows, inside the screen, with its own text;
        the page's boxes never move."""
        pg.locator("#viz").scroll_into_view_if_needed()
        settle_scroll(pg)
        pg.mouse.move(2, 2)
        pg.wait_for_timeout(150)
        items = pg.evaluate(MAP_JS)
        base = pg.evaluate(BOXES_JS)
        found, bad, unreachable, shifts, unknown = {}, [], [], [], []
        shot_done = set()
        for it in items:
            if it["id"] not in self.tips:
                unknown.append(it["id"])
                continue
            if not it["pt"]:
                unreachable.append(f"{it['id']} ({it['label']})")
                continue
            pg.mouse.move(2, 2)
            pg.wait_for_timeout(40)
            pg.mouse.move(*it["pt"])
            pg.wait_for_timeout(90)
            tip = pg.evaluate(TIP_JS)
            ok, why = self.tip_ok(it, tip)
            if ok and tip["uic"] != str(it["i"]):
                ok, why = False, f"aria-describedby on element {tip['uic']}, not {it['i']}"
            if not ok:
                bad.append(f"hover {it['id']} ({it['label']}): {why}")
            else:
                found[it["id"]] = found.get(it["id"], 0) + 1
            if it["id"] in TIP_SHOTS and it["id"] not in shot_done and ok:
                shot_done.add(it["id"])
                self.shot(pg, view, theme, width, f"04-tip-{it['id'].replace('.', '-')}")
            d = self.box_diff(base, pg.evaluate(BOXES_JS))
            if d:
                shifts.append(f"hover {it['id']}: {d}")
            if it["legend"]:
                continue  # a click there opens the site inspector: legend_inspector checks it
            pg.mouse.click(*it["pt"])
            pg.wait_for_timeout(90)
            tip = pg.evaluate(TIP_JS)
            ok, why = self.tip_ok(it, tip)
            if not ok:
                bad.append(f"click {it['id']}: {why}")
            if S("!document.getElementById('drawer').hidden || !!(window.SiteInspector && SiteInspector._state.open)"):
                bad.append(f"click {it['id']} opened a panel")
            d = self.box_diff(base, pg.evaluate(BOXES_JS))
            if d:
                shifts.append(f"click {it['id']}: {d}")
        pg.mouse.move(2, 2)
        pg.wait_for_timeout(120)
        self.check(res, "the tooltip hides when the mouse leaves", pg.evaluate(TIP_JS) is None)
        want = EXPECT[view] - {"manual"}
        cov = self.coverage[view]
        for k, n in found.items():
            cov[k] = cov.get(k, 0) + n
        res["tooltips"] = {"elements": len(items), "ids": sorted(found), "per_id": found}
        self.check(res, f"every map element has a tooltip ({len(items)} elements, {len(set(found))} ids)",
                   not unknown and want <= set(found), {"missing": sorted(want - set(found)), "no entry": unknown})
        self.check(res, "every map element is reachable by the mouse", not unreachable, unreachable[:8])
        self.check(res, "each tooltip shows its own text, inside the screen (hover and click)", not bad, bad[:8])
        self.check(res, "no layout shift from a hover or a click on the map", not shifts, shifts[:4])
        # Esc hides it
        rt = next((it for it in items if it["id"] == "router" and it["pt"]), None)
        if rt:
            pg.mouse.move(*rt["pt"])
            pg.wait_for_timeout(90)
            shown = pg.evaluate(TIP_JS) is not None
            c = pg.evaluate(CONTRAST_JS)
            self.check(res, "AA contrast with a tooltip open", c["failCount"] == 0, json.dumps(c["fails"][:4]))
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(90)
            self.check(res, "Esc hides the tooltip", shown and pg.evaluate(TIP_JS) is None)
        pg.mouse.move(2, 2)

    def legend_inspector(self, pg, res, view, theme, width, S):
        """A site in the legend: hover shows its tooltip, a click still opens the site inspector (the tooltip never
        takes the click)."""
        site = pg.locator("#legend [data-tip='site']").first
        if not site.count():
            self.check(res, "the legend lists the sites", False, "no site in the legend")
            return
        site.scroll_into_view_if_needed()
        settle_scroll(pg)
        site.hover()
        pg.wait_for_timeout(120)
        tip = pg.evaluate(TIP_JS)
        self.check(res, "a legend site shows its tooltip", bool(tip and tip["title"]), tip)
        site.click()
        pg.wait_for_timeout(500)
        opened = S("!!(window.SiteInspector && SiteInspector._state.open) && !document.querySelector('.si-root').hidden")
        self.check(res, "a click on a legend site opens the site inspector", opened)
        self.check(res, "no tooltip over the site inspector", pg.evaluate(TIP_JS) is None)
        if opened:
            pg.wait_for_timeout(400)
            self.shot(pg, view, theme, width, "05-site-inspector")
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(400)
            self.check(res, "Esc closes the site inspector", S("!SiteInspector._state.open"))

    def manual_chip(self, pg, res, view, theme, width, S):
        """A page type picked: the router is off and the chip in its place has its tooltip (and the Tab order reaches it)."""
        pg.select_option("#run-type", "news_article")
        pg.wait_for_timeout(500)
        self.check(res, "page type picks off the router", S("PG.S.config.router.enabled") is False)
        pg.locator("#viz").scroll_into_view_if_needed()
        settle_scroll(pg)
        items = [it for it in pg.evaluate(MAP_JS) if it["id"] == "manual"]
        ok = bool(items) and bool(items[0]["pt"])
        if ok:
            pg.mouse.move(2, 2)
            pg.wait_for_timeout(40)
            pg.mouse.move(*items[0]["pt"])
            pg.wait_for_timeout(90)
            tip = pg.evaluate(TIP_JS)
            ok, why = self.tip_ok(items[0], tip)
            if ok:
                self.coverage[view]["manual"] = self.coverage[view].get("manual", 0) + 1
                self.shot(pg, view, theme, width, "04-tip-manual")
            pg.focus("[data-tip='manual']")
            f = pg.evaluate(FOCUS_JS)
            self.check(res, "the router-off chip takes the focus and shows its tooltip", bool(f and f["tipId"] == "manual" and f["tip"]), f)
        else:
            why = "no chip on the map"
        self.check(res, "the router-off chip has its tooltip", ok, why)
        pg.mouse.move(2, 2)
        pg.select_option("#run-type", "auto")
        pg.wait_for_timeout(500)
        self.check(res, "auto turns the router on", S("PG.S.config.router.enabled") is True)

    def full_controls(self, pg, res, view, theme, width, S):
        # the theme button cycles Auto, Light, Dark and is remembered
        before = S("document.documentElement.dataset.themePref")
        prefs = []
        for _ in range(3):
            pg.click("#btn-theme")
            prefs.append(S("document.documentElement.dataset.themePref"))
        self.check(res, "theme button cycles", sorted(prefs) == ["auto", "dark", "light"] and prefs[-1] == before, prefs)
        pg.click("#btn-theme")
        stored = S("localStorage.getItem('sdo-pg.theme')")
        self.check(res, "theme remembered", stored == S("document.documentElement.dataset.themePref"), stored)
        while S("document.documentElement.dataset.themePref") != theme:
            pg.click("#btn-theme")
        # URLs: add good and bad, the list, parse once, examples, clear
        pg.locator("#urls-in").scroll_into_view_if_needed()
        pg.fill("#urls-in", "https://shop.example.com/p/1\nnot a url\nshop.example.com/p/2")
        pg.click("#btn-add")
        pg.wait_for_timeout(200)
        self.check(res, "add URLs", S("PG.S.urls.length") == 2, S("PG.S.urls"))
        self.check(res, "bad URL message", "skipped" in S("document.getElementById('add-note').textContent"))
        self.shot(pg, view, theme, width, "08-urls-added")
        pg.evaluate("() => { PG.S.last.result = null; }")
        pg.locator("[data-parse-url]").first.click()
        pg.wait_for_function("() => PG.S.last.result && PG.S.last.result.recorded", timeout=10000)
        self.check(res, "parse once from the list (labelled as an example)", "Example answer" in S("document.getElementById('res-body').textContent"))
        pg.locator("[data-del-url]").first.click()
        self.check(res, "remove a URL", S("PG.S.urls.length") == 1)
        pg.click("#btn-examples")
        self.check(res, "load the examples", S("PG.S.urls.length") >= 6, S("PG.S.urls.length"))
        pg.locator("[data-del-host]").first.click()
        self.check(res, "remove a site", S("PG.S.urls.length") >= 4)
        pg.fill("#urls-in", "https://www.example.org/item/9")
        pg.evaluate("() => { PG.S.last.result = null; }")
        pg.click("#btn-parse-now")
        pg.wait_for_function("() => PG.S.last.result && PG.S.last.result.recorded", timeout=10000)
        self.check(res, "parse once from the box", "Example answer" in S("document.getElementById('res-body').textContent"))
        self.shot(pg, view, theme, width, "09-parse-once")
        # the run on the mock server, a switch while it runs, stop, run a site, run a URL, replay, reset
        pg.fill("#run-repeat", "2")
        pg.click("#btn-run")
        pg.wait_for_function("() => PG.S.counters.requests > 3", timeout=20000)
        self.check(res, "run plays on the server", S("PG.S.running") is True)
        other = "3d" if view == "2d" else "2d"
        pg.click(f'#view-switch [data-view="{other}"]')
        pg.wait_for_timeout(300)
        pg.click(f'#view-switch [data-view="{view}"]')
        pg.wait_for_timeout(300)
        self.check(res, "a switch during a run keeps it running", S("PG.S.running") is True and S("PG.view()") == view)
        pg.click("#btn-stop")
        pg.wait_for_timeout(600)
        self.check(res, "stop", S("PG.S.running") is False)
        pg.click("#log-replay")
        pg.wait_for_timeout(500)
        self.check(res, "replay the last run", S("PG.S.demo") is True)
        pg.click("#btn-replay-exit")
        pg.locator("[data-run-host]").first.click()
        pg.wait_for_function("() => PG.S.running === true", timeout=10000)
        pg.click("#btn-stop")
        pg.wait_for_timeout(400)
        pg.locator("[data-run-url]").first.click()
        pg.wait_for_function("() => PG.S.running === true", timeout=10000)
        self.check(res, "run a site, run a URL", True)
        pg.click("#btn-stop")
        pg.wait_for_timeout(400)
        for f in ("request", "model", "writer", "parser", "error", ""):
            pg.select_option("#log-filter", f)
        pg.click("#log-follow")
        pg.click("#log-follow")
        pg.click("#log-clear")
        self.check(res, "log filter, follow, clear", S("document.querySelectorAll('#logl li:not(.emptyl)').length") == 0)
        pg.click("#btn-reset")
        pg.wait_for_timeout(500)
        self.check(res, "reset", S("PG.S.counters.requests") == 0)
        pg.click("#btn-clear-urls")
        self.check(res, "clear the list", S("PG.S.urls.length") == 0)
        # the settings drawer: every control, Save, Cancel
        pg.click("#btn-settings")
        pg.wait_for_timeout(250)
        self.check(res, "settings open", S("!document.getElementById('drawer').hidden"))
        pg.focus("#tab-pipe")
        pg.keyboard.press("ArrowRight")
        self.check(res, "tabs move with the arrow keys", S("document.activeElement.id") == "tab-auto")
        pg.click("#tab-pipe")
        pg.locator("#set-router").click(force=True)
        self.check(res, "router switch", S("document.getElementById('row-manual-type').hidden") is False)
        pg.select_option("#set-type", "job_posting")
        pg.locator("#set-router").click(force=True)
        pg.locator('#set-models input[data-model="discussion"]').click(force=True)
        pg.locator("#set-markup").click(force=True)
        pg.click('#set-fetch [data-v="replay"]')
        pg.click('#set-fetch [data-v="live"]')
        pg.click("#tab-auto")
        pg.click('[data-for="set-nlearn"][data-step="1"]')
        pg.click('[data-for="set-nlearn"][data-step="-1"]')
        pg.click('[data-for="set-nlearn"][data-step="1"]')
        pg.fill("#set-kstart", "5")
        pg.locator("#set-kstart").dispatch_event("change")
        pg.fill("#set-ladder", "abc")
        pg.locator("#set-ladder").dispatch_event("change")
        pg.fill("#set-ladder", "5, 10, 20, 40")
        pg.locator("#set-ladder").dispatch_event("change")
        pg.locator("#set-double").click(force=True)
        pg.fill("#set-double-at", "12")
        pg.locator("#set-double-at").dispatch_event("change")
        for v in ("backend", "laya", "both"):
            pg.click(f'#set-double-method [data-v="{v}"]')
        pg.locator("#set-shots").click(force=True)
        pg.locator("#set-shots").click(force=True)
        pg.fill("#set-shots-pages", "4")
        pg.locator("#set-shots-pages").dispatch_event("change")
        self.check(res, "unsaved changes counted", "not saved" in S("document.getElementById('save-state').textContent"))
        self.shot(pg, view, theme, width, "12-settings-edited")
        pg.click("#tab-writer")
        for p in ("local", "google", "openai"):
            pg.click(f'.prov[data-p="{p}"]')
            if p == "local":
                pg.fill("#pv-base", "http://127.0.0.1:1234/v1")
                pg.locator("#pv-base").dispatch_event("change")
        pg.fill("#pv-model", "gpt-test-model")
        pg.locator("#pv-model").dispatch_event("change")
        pg.fill("#pv-key", FAKE_KEY)
        pg.click("#pv-save")
        pg.wait_for_timeout(500)
        shown = S("document.querySelector('.keyshow') ? document.querySelector('.keyshow').textContent : ''")
        self.check(res, "key stored and shown masked", "sk-t" in shown and FAKE_KEY not in S("document.body.innerHTML"), shown)
        pg.click("#pv-test")
        pg.wait_for_function("() => /no call made|Failed|Connected/.test((document.querySelector('.testres')||{}).textContent||'')", timeout=8000)
        self.check(res, "test connection says no call in mock mode", "no call made" in S("document.querySelector('.testres').textContent"))
        self.shot(pg, view, theme, width, "13-provider")
        pg.click("#pv-del")
        pg.wait_for_timeout(400)
        self.check(res, "key removed", "No key stored" in S("document.getElementById('prov-edit').textContent"))
        pg.click(".skillbox summary")
        pg.wait_for_function("() => document.getElementById('skill-text').textContent.length > 200", timeout=8000)
        self.check(res, "the SKILL.md shows", True)
        pg.click("#btn-save")
        pg.wait_for_function("() => document.getElementById('drawer').hidden", timeout=8000)
        cfg = pg.evaluate("() => fetch('/pg/config').then(r => r.json())")
        a = cfg["autoparser"]
        ok = (a["k_ladder"] == [5, 10, 20, 40] and a["double_check"]["enabled"] and a["double_check"]["method"] == "both"
              and a["screenshots"]["pages"] == 4 and cfg["models"]["discussion"] is False and cfg["llm"]["models"]["openai"] == "gpt-test-model")
        self.check(res, "Save sends every change", ok, json.dumps({"autoparser": a, "discussion": cfg["models"]["discussion"]})[:300])
        pg.click("#btn-settings")
        pg.click("#tab-auto")
        pg.fill("#set-nlearn", "33")
        pg.locator("#set-nlearn").dispatch_event("change")
        pg.click(".drawer-foot [data-close-drawer]")
        pg.wait_for_timeout(300)
        cfg2 = pg.evaluate("() => fetch('/pg/config').then(r => r.json())")
        self.check(res, "Cancel drops the changes", cfg2["autoparser"]["n_learn"] != 33)
        # focus trap: Tab from the last control comes back inside
        pg.click("#btn-settings")
        pg.wait_for_timeout(200)
        for _ in range(60):
            pg.keyboard.press("Tab")
        self.check(res, "focus stays in the settings", S("!!document.activeElement.closest('#drawer')"))
        pg.keyboard.press("Escape")
        # put the settings back for the next configuration
        pg.evaluate("() => fetch('/pg/config', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({reset: true})}).then((r) => r.json())")
        pg.wait_for_timeout(600)
        pg.reload()
        pg.wait_for_function("document.documentElement.classList.contains('pg-ready')", timeout=20000)

    def focus_order(self, browser, view, theme, width=1440):
        """The whole Tab order, the demo paused in the middle: every map element is reached, each shows its tooltip
        inside the screen, the 2D | 3D switch is reached, every stop is ringed; Esc and leaving hide the tooltip."""
        ctx, pg, log = self.new_page(browser, view, theme, width)
        pg.click("#btn-demo")
        pg.wait_for_function("() => PG.S.demo === true", timeout=5000)
        pg.wait_for_timeout(7000)
        pg.click("#btn-replay-pause")
        pg.wait_for_timeout(300)
        pg.mouse.move(2, 2)
        pg.evaluate("() => { document.body.tabIndex = -1; document.body.focus(); document.body.removeAttribute('tabindex'); }")
        seq = []
        for _ in range(260):  # the whole Tab order: stop when the focus comes back to the first stop
            pg.keyboard.press("Tab")
            f = pg.evaluate(FOCUS_JS)
            if not f:
                continue
            if len(seq) > 3 and f["name"] == seq[0]["name"]:
                break
            seq.append(f)
        bad = [f for f in seq if not f["ring"] or not f["w"] or not f["h"]]
        names = [f["name"] for f in seq]
        reached = {f["tipId"] for f in seq if f["tipId"]}
        tip_bad = []
        for f in seq:
            if f["tipId"]:
                t = f["tip"]
                inside = t and t["l"] >= -0.5 and t["t"] >= -0.5 and t["r"] <= t["vw"] + 0.5 and t["b"] <= t["vh"] + 0.5
                if not (t and t["mine"] and inside):
                    tip_bad.append({"stop": f["name"], "tip": t})
            elif f["tip"]:
                tip_bad.append({"stop": f["name"], "left over": f["tip"]["title"]})
        res = {"view": view, "theme": theme, "width": width, "focus_order": names, "focus_stops": len(seq), "checks": [],
               "map_ids_by_tab": sorted(reached)}
        want = EXPECT[view] - {"manual"}
        self.check(res, "every focus stop is visible and ringed", not bad, json.dumps(bad[:6]))
        self.check(res, "focus starts at the skip link", bool(seq) and "Skip" in seq[0]["name"], seq[0]["name"] if seq else "")
        self.check(res, f"Tab reaches every map element ({len(reached)} ids)", want <= reached, sorted(want - reached))
        self.check(res, "Tab reaches the 2D | 3D switch", {"2d", "3d"} <= {f["sw"] for f in seq if f["sw"]})
        self.check(res, "focus shows the tooltip, inside the screen; leaving hides it", not tip_bad, tip_bad[:5])
        if pg.evaluate("() => !!document.querySelector('[data-si-index], .si-allsites') || [...document.querySelectorAll('button')].some((b) => /All sites/.test(b.textContent))"):
            self.check(res, "the site inspector's All sites is in the Tab order", any("All sites" in n for n in names), len(seq))
        # Esc hides the tooltip and keeps the focus where it was
        pg.focus('#viz [data-id="router"]')
        pg.wait_for_timeout(80)
        shown = pg.evaluate(TIP_JS) is not None
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(80)
        self.check(res, "Esc hides a focus tooltip, the focus stays", shown and pg.evaluate(TIP_JS) is None
                   and pg.evaluate("() => document.activeElement.getAttribute('data-id')") == "router")
        self.check(res, "0 console errors (Tab walk)", not log["console"], log["console"][:3])
        ctx.close()
        self.report["configs"].append(res)

    def touch(self, browser, view, width=390):
        """A phone: a tap shows the tooltip (pinned), inside the screen; a second tap or a tap elsewhere hides it."""
        ctx, pg, log = self.new_page(browser, view, "light", width, touch=True)
        res = {"view": view, "theme": "light", "width": width, "touch": True, "checks": []}
        S = lambda expr: pg.evaluate(f"() => {expr}")  # noqa: E731
        results = []
        for nid in ("router", "writer", "stack", "m:event"):
            loc = pg.locator(f'#viz [data-id="{nid}"]').first
            loc.scroll_into_view_if_needed()
            settle_scroll(pg)
            loc.tap(force=True)
            pg.wait_for_timeout(150)
            tip = pg.evaluate(TIP_JS)
            inside = tip and tip["l"] >= -0.5 and tip["t"] >= -0.5 and tip["r"] <= tip["vw"] + 0.5 and tip["b"] <= tip["vh"] + 0.5
            results.append({"id": nid, "shown": bool(tip), "pinned": bool(tip and tip["pinned"]), "inside": bool(inside)})
            if nid == "router":
                d = os.path.join(self.out, view)
                os.makedirs(d, exist_ok=True)
                pg.screenshot(path=os.path.join(d, f"touch-{width}-tip.png"))
        self.check(res, "a tap shows the tooltip, pinned, inside the screen", all(r["shown"] and r["pinned"] and r["inside"] for r in results), results)
        pg.locator('#viz [data-id="m:event"]').first.tap()
        pg.wait_for_timeout(150)
        self.check(res, "a second tap hides it", pg.evaluate(TIP_JS) is None)
        pg.locator('#viz [data-id="router"]').first.tap()
        pg.wait_for_timeout(150)
        pg.locator(".stats").first.tap()
        pg.wait_for_timeout(150)
        self.check(res, "a tap elsewhere hides it", pg.evaluate(TIP_JS) is None)
        self.check(res, "no sideways overflow (phone)", S("document.documentElement.scrollWidth <= innerWidth + 1"), S("document.documentElement.scrollWidth"))
        self.check(res, "0 console errors (touch)", not log["console"], log["console"][:3])
        ctx.close()
        self.report["configs"].append(res)

    def addresses(self, browser):
        """The old design addresses land on the one page with their query; the choice is kept; ?view wins over it."""
        res = {"view": "-", "theme": "light", "width": 1440, "addresses": True, "checks": []}
        for path, want, view in (("/v1/?fixture=real&x=1", "/?fixture=real&x=1&view=2d", "2d"), ("/v3/", "/?view=3d", "3d"),
                                 ("/v2/?a=b", "/?a=b", "3d"), ("/v1", "/?view=2d", "2d"), ("/ui/v3/?k=1", "/?k=1&view=3d", "3d"),
                                 ("/ui/", "/", "3d"), ("/play/?view=2d", "/play/?view=2d", "2d")):
            ctx, pg, log = self.new_page(browser, view, "light", 1440, path=path)
            got = pg.evaluate("() => location.pathname + location.search")
            v = pg.evaluate("() => [document.documentElement.dataset.view, PG.view()]")
            self.check(res, f"{path} opens {want}", got == want and v == [view, view], {"url": got, "view": v})
            self.check(res, f"{path}: 0 console errors, 0 failed requests", not log["console"] and not log["failed"], log)
            ctx.close()
        ctx, pg, log = self.new_page(browser, "3d", "light", 1440, path="/")
        self.check(res, "/ opens 3D by default", pg.evaluate("() => PG.view()") == "3d")
        pg.click('#view-switch [data-view="2d"]')
        pg.wait_for_timeout(300)
        self.check(res, "a switch without ?view leaves the address alone", pg.evaluate("() => location.search") == "")
        pg.goto(self.base + "/", wait_until="domcontentloaded")
        pg.wait_for_function("document.documentElement.classList.contains('pg-ready')", timeout=20000)
        self.check(res, "the choice is kept (localStorage)", pg.evaluate("() => [document.documentElement.dataset.view, PG.view()]") == ["2d", "2d"])
        pg.goto(self.base + "/?view=3d", wait_until="domcontentloaded")
        pg.wait_for_function("document.documentElement.classList.contains('pg-ready')", timeout=20000)
        self.check(res, "?view wins over the kept choice", pg.evaluate("() => PG.view()") == "3d")
        pg.click('#view-switch [data-view="2d"]')
        pg.wait_for_timeout(300)
        self.check(res, "a switch updates ?view", pg.evaluate("() => location.search") == "?view=2d")
        title = pg.title()
        self.check(res, "the page title names no design", title == "Laya playground · Scrape.do" and not any(w in title for w in OLD_WORDS), title)
        # ?theme=dark (a recording, a link) wins for the visit and leaves the stored choice alone until a click
        pg.goto(self.base + "/?view=2d&theme=dark", wait_until="domcontentloaded")
        pg.wait_for_function("document.documentElement.classList.contains('pg-ready')", timeout=20000)
        got = pg.evaluate("() => [document.documentElement.dataset.theme, PG.S.theme, PG.view(), localStorage.getItem('sdo-pg.theme')]")
        self.check(res, "?theme=dark&view=2d opens the 2D view in dark", got == ["dark", "dark", "2d", "light"], got)
        self.check(res, "0 console errors (addresses)", not log["console"] and not log["failed"], log)
        ctx.close()
        self.report["configs"].append(res)

    def reduced_motion(self, browser, view):
        ctx, pg, log = self.new_page(browser, view, "light", 1440, reduced=True)
        pg.click("#btn-demo")
        pg.wait_for_timeout(4000)
        running = pg.evaluate("() => document.getAnimations().filter(a => a.playState === 'running' && (a.effect && a.effect.getTiming().iterations === Infinity || (a.effect && a.effect.getTiming().duration > 50))).length")
        res = {"view": view, "theme": "light", "width": 1440, "reduced_motion": True, "checks": []}
        self.check(res, "reduced motion: no long or endless animation", running == 0, running)
        self.check(res, "reduced motion: the demo still plays", pg.evaluate("() => PG.S.counters.requests") > 0)
        d = os.path.join(self.out, view)
        os.makedirs(d, exist_ok=True)
        pg.screenshot(path=os.path.join(d, "reduced-motion.png"))
        self.check(res, "reduced motion: 0 console errors", not log["console"], log["console"][:3])
        ctx.close()
        self.report["configs"].append(res)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8767")
    ap.add_argument("--out", required=True)
    ap.add_argument("--views", nargs="*", default=VIEWS)
    ap.add_argument("--widths", nargs="*", type=int, default=WIDTHS)
    ap.add_argument("--themes", nargs="*", default=["light", "dark"])
    ap.add_argument("--quick", action="store_true", help="skip the full controls walk")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    r = Run(a.base.rstrip("/"), a.out)
    # start from a quiet server: a run left by an interrupted check would keep Run disabled
    import urllib.request
    for path, body in (("/pg/run/stop", {}), ("/pg/config", {"reset": True}), ("/pg/reset", {})):
        try:
            urllib.request.urlopen(urllib.request.Request(r.base + path, data=json.dumps(body).encode(), method="POST",
                                                          headers={"Content-Type": "application/json"}), timeout=10).read()
        except Exception as e:  # noqa: BLE001 - an older server: the checks say what is wrong
            print(f"  note: POST {path} failed: {e}")

    def guarded(fn, *args, **kw):
        try:
            fn(*args, **kw)
        except Exception as e:  # a crashed step is a failure with its reason, the rest goes on
            r.fail += 1
            r.report["configs"].append({"step": fn.__name__, "args": [str(x) for x in args[1:]],
                                        "error": f"{type(e).__name__}: {e}"[:600], "checks": []})
            print(f"    ERROR {fn.__name__} {args[1:]}: {type(e).__name__}: {str(e)[:300]}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        guarded(r.addresses, browser)
        for view in a.views:
            for theme in a.themes:
                for w in a.widths:
                    guarded(r.run_config, browser, view, theme, w, full_controls=(w == max(a.widths) and not a.quick))
                guarded(r.focus_order, browser, view, theme)
            guarded(r.touch, browser, view)
            guarded(r.reduced_motion, browser, view)
        browser.close()
    # the tooltip file against what the maps showed: every entry used, every element covered
    tips = set(load_tips())
    seen = set().union(*[set(c) for c in r.coverage.values()])
    want = set().union(*[EXPECT[v] for v in a.views])
    res = {"tooltip_file": TIPS_FILE, "entries": len(tips), "shown": {v: sorted(c) for v, c in r.coverage.items()}, "checks": []}
    r.check(res, f"every element on the list showed its tooltip ({len(seen)} of {len(want)})", want <= seen, sorted(want - seen))
    if set(a.views) == set(VIEWS):
        r.check(res, f"every entry of tooltips.json is used ({len(tips)})", tips <= seen, sorted(tips - seen))
    r.report["configs"].append(res)
    r.report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    r.report["failures"] = r.fail
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(r.report, f, indent=1)
    total = sum(len(c.get("checks", [])) for c in r.report["configs"])
    print(f"{total} checks, {r.fail} failed; report: {os.path.join(a.out, 'report.json')}")
    sys.exit(1 if r.fail else 0)


if __name__ == "__main__":
    main()
