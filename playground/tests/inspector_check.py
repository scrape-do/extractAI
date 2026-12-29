"""Browser check of the site inspector on the playground page, on a running playground server.

  .venv/Scripts/python.exe playground/tests/inspector_check.py --base http://127.0.0.1:8810 --mode mock \
      --designs 2d,3d --out <folder for the screenshots>

For every view (2d, 3d; or a UI folder's name), width (1440, 1024, 390) and theme (light, dark): every place a site
appears opens the overlay (and
Esc gives the focus back), the close button and the browser's Back close it, the site list, the header, every tab, the
route filters, a request's detail (response JSON, Laya vs parser, router, key, page, options), the parser build
(stack, jobs, checks, screenshot check, spec, K ladder), the screenshots and their lightbox, Tab stays inside, the page
behind does not scroll, nothing overflows sideways; 0 console errors, 0 failed requests, no target=_blank, no
window.open. Mock mode plays the in-page demo; live mode adds a URL of a site in minimal's store to the list.
"""
import argparse
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

WIDTHS = {1440: 900, 1024: 768, 390: 844}
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    if not ok:
        print("  FAIL", name, str(detail)[:200], flush=True)
    return bool(ok)


def is_open(pg):
    return pg.evaluate("() => { const r = document.querySelector('.si-root'); return !!r && !r.hidden; }")


def focus_inside(pg):
    return pg.evaluate("() => !!document.activeElement && !!document.activeElement.closest('.si-root')")


def wait_open(pg, host=None, t=6000):
    pg.wait_for_function("() => { const r = document.querySelector('.si-root'); return r && !r.hidden; }", timeout=t)
    if host:
        pg.wait_for_function(f"() => (document.querySelector('#si-title')||{{}}).textContent === {json.dumps(host)}",
                             timeout=t)
    pg.wait_for_function("() => !document.querySelector('#si-body .si-loading')", timeout=t)


def shot(pg, out, name):
    pg.screenshot(path=os.path.join(out, name + ".png"))


def hooks(pg):
    return pg.evaluate("""() => [...document.querySelectorAll('[data-si-target], [data-site]')].filter(e => {
        const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !e.closest('[hidden]'); })
        .map((e, i) => ({i, tag: e.tagName, label: e.getAttribute('aria-label'),
                         where: e.closest('#sitecards') ? 'site cards' : e.closest('#legend') ? 'legend' :
                                e.closest('#sitelist') ? 'site list' : e.closest('#lanes') ? 'lanes' : 'other'}))""")


def click_hook(pg, kind):
    """Click the first hook of a kind; a running demo redraws these lists, so a click on a node that went away is
    tried again on its successor."""
    sel = {"site cards": "#sitecards [data-si-target]", "legend": "#legend [data-si-target]",
           "site list": "#sitelist [data-si-target]", "lanes": "#lanes [data-si-target]"}[kind]
    el = pg.locator(sel).first
    last = None
    for _ in range(5):
        try:
            host = (el.get_attribute("aria-label", timeout=3000) or "").split(": ")[-1].lower()
            host = host[4:] if host.startswith("www.") else host  # the inspector names a site without www.
            el.evaluate("e => e.scrollIntoView({block: 'center'})")  # not under a sticky top bar
            el.click(timeout=3000)
            return host, el
        except Exception as e:  # noqa: BLE001
            last = e
            pg.wait_for_timeout(150)
    cover = covered(pg, sel)
    if cover:
        raise Covered(f"{kind}: covered by {cover}")
    raise last


class Covered(Exception):
    """The design draws something over the site element: a click lands on that, not on the site (a layout finding)."""


def covered(pg, sel):
    return pg.evaluate("""(sel) => { const e = document.querySelector(sel); if (!e) return null;
        const r = e.getBoundingClientRect(); const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return t && !e.contains(t) ? (t.tagName.toLowerCase() + (t.id ? '#' + t.id : '') +
            (t.getAttribute('class') ? '.' + t.getAttribute('class').split(' ').join('.') : '')) : null; }""", sel)


def close_all(pg):
    """Back to the page whatever state a failed step left (so one failure does not cascade)."""
    for _ in range(3):
        if not is_open(pg):
            return
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
    check("closes with Esc whatever has the focus", not is_open(pg))


def full_pass(pg, out, tag, w, host, source_label):
    """Every section on one site (open from the index)."""
    pg.click("#si-all")
    pg.wait_for_selector(f'[data-si-host="{host}"]', timeout=6000)
    n_sites = pg.locator(".si-siterow").count()
    check(f"{tag} index lists sites", n_sites >= 3, n_sites)
    shot(pg, out, f"{tag}-index")
    pg.click(f'[data-si-host="{host}"]')
    wait_open(pg, host)
    check(f"{tag} source label", source_label in (pg.text_content("#si-sub") or ""), pg.text_content("#si-sub"))
    check(f"{tag} header tiles", pg.locator(".si-tiles > div").count() == 6)
    check(f"{tag} keys table", pg.locator(".si-keys tbody tr").count() >= 1)
    pg.wait_for_selector("#si-reqbody tr[data-si-rid]", timeout=6000)
    n_all = pg.locator("#si-reqbody tr[data-si-rid]").count()
    check(f"{tag} requests listed", n_all > 0, n_all)
    shot(pg, out, f"{tag}-requests")
    for route in ("laya", "parser", "both"):
        pg.click(f'[data-si-route="{route}"]')
        pg.wait_for_function(f"() => {{ const b = document.querySelector('[data-si-route=\"{route}\"]'); return !!b && b.classList.contains('on') && !document.querySelector('#si-reqbody .si-loading'); }}")
        pg.wait_for_timeout(150)
        routes = pg.eval_on_selector_all("#si-reqbody tr[data-si-rid] .si-route", "els => els.map(e => e.className)")
        check(f"{tag} filter {route}", all(f"r-{route}" in c for c in routes), f"{len(routes)} rows")
    # a check request (both) when there is one, else the first
    rows = pg.locator("#si-reqbody tr[data-si-rid]")
    if rows.count() == 0:
        pg.click('[data-si-route=""]')
        pg.wait_for_timeout(300)
    pg.locator("#si-reqbody .si-rowbtn").first.click()
    pg.wait_for_selector("#si-detail .si-json", timeout=6000)
    det = pg.text_content("#si-detail") or ""
    for need in ("The response, exactly as returned", "Laya and the parser, field by field", "The router's decision",
                 "How the key was chosen", "The page", "Laya's options per field"):
        check(f"{tag} detail: {need}", need in det)
    check(f"{tag} detail fields", pg.locator("#si-detail .si-fields tbody tr").count() > 0)
    check(f"{tag} detail focus inside", focus_inside(pg))
    shot(pg, out, f"{tag}-request")
    if w < 1100:
        back = pg.locator("#si-detail .si-back")
        check(f"{tag} narrow: back button", back.is_visible())
        check(f"{tag} narrow: list hidden", not pg.locator(".si-list").is_visible())
        back.click()
        pg.wait_for_timeout(200)
        check(f"{tag} narrow: list back", pg.locator(".si-list").is_visible())
    # page screenshot of the request (thumb -> lightbox) when there is one
    if pg.locator("#si-detail [data-si-shot]").count():
        pg.locator("#si-detail [data-si-shot]").first.click()
        pg.wait_for_selector("#si-lightbox:not([hidden])", timeout=3000)
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
        check(f"{tag} request shot lightbox closes first", is_open(pg) and pg.locator("#si-lightbox").is_hidden())
    # parser build
    pg.click("#si-tab-build")
    pg.wait_for_selector("#si-panel .si-h3", timeout=6000)
    b = pg.text_content("#si-panel") or ""
    for need in ("The sample stack", "Writer jobs", "The parser spec", "The K ladder"):
        check(f"{tag} build: {need}", need in b)
    if pg.locator(".si-job").count():
        check(f"{tag} build: job facts", all(x in b for x in ("Provider", "Model", "Agreement", "Coverage", "Cost")))
        check(f"{tag} build: sample checks", "Sample checks" in b or "No writer job" in b)
        check(f"{tag} build: screenshot check", "The screenshot check" in b)
        check(f"{tag} build: verdict table", pg.locator(".si-verdicts tbody tr").count() > 0)
    shot(pg, out, f"{tag}-build")
    pg.evaluate("document.querySelector('#si-body').scrollTop = document.querySelector('#si-body').scrollHeight / 2")
    pg.wait_for_timeout(150)
    shot(pg, out, f"{tag}-build-mid")
    # keyboard on the tabs: ArrowRight moves to Screenshots
    pg.focus("#si-tab-build")
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(300)
    check(f"{tag} tabs: arrow key", pg.get_attribute("#si-tab-shots", "aria-selected") == "true")
    pg.wait_for_selector("#si-panel .si-thumb[data-si-shot], #si-panel .si-empty", timeout=6000)
    n_thumbs = pg.locator("#si-panel .si-thumb[data-si-shot]").count()
    check(f"{tag} screenshots", n_thumbs > 0, n_thumbs)
    shot(pg, out, f"{tag}-shots")
    if n_thumbs:
        pg.wait_for_function("() => [...document.querySelectorAll('#si-panel .si-thumb img')].slice(0, 4).every(i => i.complete && i.naturalWidth > 0)", timeout=8000)
        pg.locator("#si-panel .si-thumb[data-si-shot]").first.click()
        pg.wait_for_selector("#si-lightbox:not([hidden])", timeout=3000)
        cap1 = pg.text_content("#si-lb-cap")
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(150)
        check(f"{tag} lightbox next", n_thumbs < 2 or pg.text_content("#si-lb-cap") != cap1)
        for _ in range(6):
            pg.keyboard.press("Tab")
        check(f"{tag} lightbox traps Tab", pg.evaluate("() => !!document.activeElement.closest('#si-lightbox')"))
        shot(pg, out, f"{tag}-lightbox")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
        check(f"{tag} Esc closes the lightbox only", is_open(pg) and pg.locator("#si-lightbox").is_hidden())
    # Tab stays inside the dialog
    inside = []
    for _ in range(30):
        pg.keyboard.press("Tab")
        inside.append(focus_inside(pg))
    for _ in range(8):
        pg.keyboard.press("Shift+Tab")
        inside.append(focus_inside(pg))
    check(f"{tag} Tab stays inside", all(inside), inside.count(False))
    # it scrolls inside; the page behind does not
    y0 = pg.evaluate("() => window.scrollY")
    pg.click("#si-tab-build")
    pg.wait_for_selector("#si-panel .si-h3", timeout=6000)
    pg.mouse.move(w // 2, 300)
    pg.mouse.wheel(0, 900)
    pg.wait_for_timeout(250)
    st = pg.evaluate("() => document.querySelector('#si-body').scrollTop")
    check(f"{tag} scrolls inside", st > 0, st)
    check(f"{tag} page behind stays", pg.evaluate("() => window.scrollY") == y0)
    check(f"{tag} page locked", pg.evaluate("() => document.documentElement.classList.contains('si-lock')"))
    ov = pg.evaluate("""() => { const d = document.querySelector('.si-dialog'), b = document.querySelector('#si-body');
        return [d.scrollWidth - d.clientWidth, b.scrollWidth - b.clientWidth]; }""")
    check(f"{tag} no sideways overflow", max(ov) <= 1, ov)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    check(f"{tag} Esc closes", not is_open(pg))


def run_one(b, base, mode, design, w, theme, out, full):
    errs, fails = [], []
    ctx = b.new_context(viewport={"width": w, "height": WIDTHS[w]}, color_scheme=theme)
    ctx.add_init_script(f"""try {{ localStorage.setItem('sdo-pg.theme', '{theme}'); }} catch (e) {{}}
        window.__opened = 0; window.open = function () {{ window.__opened++; return null; }};""")
    pg = ctx.new_page()
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("requestfailed", lambda r: fails.append("failed " + r.url) if "/pg/events" not in r.url else None)
    pg.on("response", lambda r: fails.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    tag = f"{mode}-{design}-{w}-{theme}"
    print(tag, flush=True)
    # 2d, 3d: the repo's one page in that view; any other name: a UI folder (an overlay's page)
    pg.goto(f"{base}/?view={design}" if design in ("2d", "3d") else f"{base}/{design}/", wait_until="load")
    pg.wait_for_function("() => !!window.PG && !!window.SiteInspector", timeout=30000)
    pg.wait_for_timeout(1000)
    # sites appear: the in-page demo (both modes), and in live mode a URL of a site in minimal's store
    try:
        if pg.locator("#welcome-demo").is_visible():
            pg.click("#welcome-demo", timeout=5000)
        else:
            pg.click("#btn-demo", timeout=5000)
    except Exception:  # noqa: BLE001 - v3's welcome card keeps moving (never "stable"): its Demo button then
        pg.locator("#btn-demo").click(force=True)
    try:
        pg.wait_for_function("() => document.querySelectorAll('#legend [data-si-target]').length >= 3", timeout=25000)
    except Exception:  # noqa: BLE001 - a cold server (live mode loads torch on the first health call): press once more
        pg.click("#btn-demo")
        pg.wait_for_function("() => document.querySelectorAll('#legend [data-si-target]').length >= 3", timeout=40000)
    if mode == "live":
        pg.fill("#urls-in", "https://www.msi.com/Business-Productivity-PC/PRO-DP180-14th")
        pg.click("#btn-add")
        pg.wait_for_timeout(300)
    if pg.locator("#ub-toggle").count() and pg.get_attribute("#ub-toggle", "aria-expanded") == "false":
        pg.click("#ub-toggle")
        pg.wait_for_timeout(200)
    pg.wait_for_timeout(400)
    found = hooks(pg)
    kinds = sorted({h["where"] for h in found})
    want = {"2d": {"site cards", "legend", "site list"}, "3d": {"site cards", "legend", "site list"},
            "v2": {"legend", "site list", "lanes"}}.get(design, set())
    if design == "v2" and w < 640:
        want = want - {"legend"}  # v2 folds the steps' legend away on a phone: the lanes carry the sites there
    if mode == "mock":
        want = want - {"site list"}  # the list holds URLs the user added; mock mode plays the demo only
    check(f"{tag} hooks in {sorted(want)}", want <= set(kinds), kinds)
    shot(pg, out, f"{tag}-page")
    # every place a site appears opens it; Esc closes and gives the focus back
    usable = []
    for kind in kinds:
        if kind == "other":
            continue
        try:
            host, el = click_hook(pg, kind)
        except Covered as e:
            check(f"{tag} {kind} not covered by the design", False, e)
            continue
        usable.append(kind)
        try:
            wait_open(pg, host)
        except Exception as e:  # noqa: BLE001
            check(f"{tag} {kind} opens {host}", False, e)
            close_all(pg)
            continue
        check(f"{tag} {kind} opens {host}", True)
        check(f"{tag} {kind} focus inside", focus_inside(pg))
        if kind == kinds[0]:
            shot(pg, out, f"{tag}-open-{kind.replace(' ', '')}")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
        check(f"{tag} {kind} Esc closes", not is_open(pg))
        back = pg.evaluate("""() => { const a = document.activeElement; return !!a && a !== document.body && !a.closest('.si-root')
            && (a.matches('[data-si-target], [data-site]') ? a.getAttribute('aria-label') : 'other'); }""")
        check(f"{tag} {kind} focus returns to the site", isinstance(back, str) and back.endswith(host), back)
    # keyboard opening: Enter on a focused hook
    first = {"site cards": "#sitecards", "legend": "#legend", "site list": "#sitelist", "lanes": "#lanes"}.get(
        (usable or ["legend"])[0], "#legend") + " [data-si-target]"
    pg.locator(first).first.focus()
    pg.keyboard.press("Enter")
    try:
        wait_open(pg)
        check(f"{tag} Enter opens", True)
    except Exception as e:  # noqa: BLE001
        check(f"{tag} Enter opens", False, e)
        close_all(pg)
        pg.locator("[data-si-target]").first.click()
        wait_open(pg)
    # Esc still closes when the focus fell out (a redraw inside the overlay can leave it on <body>)
    pg.evaluate("() => document.activeElement && document.activeElement.blur()")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    check(f"{tag} Esc with the focus on body", not is_open(pg))
    pg.locator(first).first.focus()
    pg.keyboard.press("Enter")
    wait_open(pg)
    # the close button
    pg.click(".si-x")
    pg.wait_for_timeout(200)
    check(f"{tag} close button", not is_open(pg))
    # the browser's Back closes it and the page stays
    url0 = pg.url
    click_hook(pg, (usable or ["legend"])[0])
    wait_open(pg)
    pg.go_back()
    pg.wait_for_timeout(400)
    check(f"{tag} Back closes", not is_open(pg))
    check(f"{tag} Back keeps the page", pg.url == url0, pg.url)
    # the demo site: requests, a request with the router and the options
    if full:
        click_hook(pg, "lanes" if "lanes" in usable else (usable or ["legend"])[0])
        wait_open(pg)
        check(f"{tag} demo site source", "demo" in (pg.text_content("#si-sub") or ""))
        pg.wait_for_selector("#si-reqbody .si-rowbtn", timeout=6000)
        pg.locator("#si-reqbody .si-rowbtn").first.click()
        pg.wait_for_selector("#si-detail .si-json", timeout=6000)
        check(f"{tag} demo request: router", pg.locator("#si-detail .si-bars li").count() > 0)
        check(f"{tag} demo request: options", pg.locator("#si-detail .si-opt").count() > 0)
        shot(pg, out, f"{tag}-demo-request")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(200)
        # a stored site: every section
        click_hook(pg, "lanes" if "lanes" in usable else (usable or ["legend"])[0])
        wait_open(pg)
        full_pass(pg, out, tag, w, "msi.com", "Recorded run" if mode == "mock" else "Live")
    if mode == "mock" and full:
        # rows and tiles left out for personal data are said, next to the run as recorded
        close_all(pg)
        pg.evaluate("SiteInspector.open('langkilde-flagga.se')")
        wait_open(pg, "langkilde-flagga.se")
        lo = pg.text_content("#si-head .si-leftout") or ""
        check(f"{tag} left out: header", "6 of 180 requests not shown: they contain personal data" in lo
              and "7 screenshots not shown (personal data)" in lo and "As recorded: 180 requests, Laya 94, parser 90" in lo, lo)
        check(f"{tag} left out: tiles match the list", (pg.text_content(".si-tiles") or "").replace(" ", "").find("Requests174") >= 0)
        pg.click("#si-tab-shots")
        pg.wait_for_selector("#si-panel .si-leftout", timeout=6000)
        check(f"{tag} left out: gallery", "7 screenshots not shown" in (pg.text_content("#si-panel .si-leftout") or ""))
        pg.click("#si-all")
        pg.wait_for_selector('[data-si-host="langkilde-flagga.se"] .si-sr-lo', timeout=6000)
        check(f"{tag} left out: every site list", "6 of 180 requests not shown" in
              (pg.text_content('[data-si-host="langkilde-flagga.se"] .si-sr-lo') or ""))
        check(f"{tag} left out: not on clean sites", pg.locator('[data-si-host="msi.com"] .si-sr-lo').count() == 0)
        shot(pg, out, f"{tag}-leftout-index")
        close_all(pg)
        # the recorded multi-structure run: keyed by host on purpose, model answers replayed (and the measured step times)
        pg.evaluate("SiteInspector.open('kleinanzeigen.de')")
        wait_open(pg, "kleinanzeigen.de")
        notes = " ".join(pg.eval_on_selector_all("#si-head .si-runnote", "els => els.map(e => e.textContent)"))
        check(f"{tag} run note: pattern", "URL pattern: whole site (keyed by host on purpose, to show that structure "
              "and URL words alone separate the types)." in notes, notes[:200])
        check(f"{tag} run note: latency", "replayed from recordings" in notes and "router 1,141 ms" in notes
              and "Laya on car pages 1,684 ms" in notes and "Laya on product pages 5,563 ms" in notes
              and "parser 11.8 ms" in notes and "fingerprint 4.0 ms" in notes and "key resolution 0.3 ms" in notes
              and "on CPU" in notes, notes[-260:])
        check(f"{tag} run note: whole site by the pattern", "whole site" in (pg.text_content(".si-keys") or ""))
        pg.wait_for_selector("#si-reqbody .si-rowbtn", timeout=6000)
        check(f"{tag} run note: latency column labelled", "Latency (replay)" in (pg.text_content(".si-reqs thead") or ""))
        shot(pg, out, f"{tag}-runnotes")
        close_all(pg)
        pg.evaluate("SiteInspector.open('msi.com')")
        wait_open(pg, "msi.com")
        check(f"{tag} run notes only on that run", pg.locator("#si-head .si-runnote").count() == 0)
        close_all(pg)
    if mode == "live":
        # the site list's msi.com opens the store's data
        close_all(pg)
        el = pg.locator('#sitelist [data-si-target][aria-label$="msi.com"]')
        if el.count():
            for _ in range(5):
                try:
                    el.first.click(timeout=3000)
                    break
                except Exception:  # noqa: BLE001 - the list was redrawn under the click
                    pg.wait_for_timeout(150)
            try:
                wait_open(pg, "msi.com")
                check(f"{tag} site list opens the store", "Live" in (pg.text_content("#si-sub") or ""))
            except Exception as e:  # noqa: BLE001
                check(f"{tag} site list opens the store", False, e)
            pg.keyboard.press("Escape")
        else:
            check(f"{tag} site list has msi.com", False, kinds)
    if mode == "mock" and full:
        # a design that records its own run names it (design C): mount({pageLabel}) replaces the made-up shops' label
        close_all(pg)
        check(f"{tag} pageLabel: advertised", pg.evaluate("() => String(SiteInspector.mount).includes('pageLabel')"))
        label = "This page's recorded run: a test label"
        pg.evaluate(f"() => SiteInspector.mount({{ pageLabel: {json.dumps(label)} }})")
        click_hook(pg, "lanes" if "lanes" in usable else (usable or ["legend"])[0])
        wait_open(pg)
        check(f"{tag} pageLabel: header", (pg.text_content("#si-sub") or "").startswith(label), pg.text_content("#si-sub"))
        pg.click("#si-all")
        pg.wait_for_selector(".si-siterow", timeout=6000)
        check(f"{tag} pageLabel: index group", label in (pg.text_content("#si-body") or ""))
        check(f"{tag} pageLabel: default gone", "made-up shops, played in the browser" not in (pg.text_content("#si-body") or ""))
        close_all(pg)
    check(f"{tag} no target=_blank", pg.evaluate("() => document.querySelectorAll('[target=_blank]').length") == 0)
    check(f"{tag} no window.open", pg.evaluate("() => window.__opened") == 0)
    check(f"{tag} 0 console errors", not errs, errs[:3])
    check(f"{tag} 0 failed requests", not fails, fails[:3])
    ctx.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8810")
    ap.add_argument("--mode", default="mock", choices=("mock", "live"))
    ap.add_argument("--designs", default="2d,3d", help="2d, 3d (the page's two views) or a UI folder name")
    ap.add_argument("--widths", default="1440,1024,390")
    ap.add_argument("--themes", default="light,dark")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    with sync_playwright() as p:
        b = p.chromium.launch()
        for design in a.designs.split(","):
            for w in [int(x) for x in a.widths.split(",")]:
                for theme in a.themes.split(","):
                    try:
                        run_one(b, a.base, a.mode, design, w, theme, a.out, full=True)
                    except Exception as e:  # noqa: BLE001
                        check(f"{a.mode}-{design}-{w}-{theme} ran", False, repr(e))
                        for c in b.contexts:
                            c.close()
        b.close()
    failed = [r for r in RESULTS if not r["ok"]]
    summary = {"mode": a.mode, "checks": len(RESULTS), "failed": len(failed), "secs": round(time.time() - t0),
               "failures": failed}
    with open(os.path.join(a.out, f"results-{a.mode}.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "results": RESULTS}, f, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}), flush=True)
    for r in failed[:40]:
        print(" -", r["name"], r["detail"][:160])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
