"""Browser check of the public demo (server.py --public) with Playwright: the login page, a wrong and a right password,
the page in 2D and 3D, light and dark (the product name, no settings, the examples, no console error and no CSP
violation, no new tab), a run (live: URLs of one site, until its parser serves, then more of its pages through the
parser; a list page), the site inspector, a second visitor who sees none of it, the security headers, robots.txt and,
last (it locks this machine's address out of the login for a while), the lockout after wrong passwords.

  python playground/tests/public_check.py --base https://<pod>-8080.proxy.runpod.net --out <folder outside the repo> \
      --password-file <file> [--urls U1 U2 U3] [--more U4 U5] [--list-url U] [--mock] [--lockout]

The password is read from the file and never printed. Exit code 1 when a check fails; screenshots and report.json
go to --out.
"""
import argparse
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

FAILS, CHECKS = [], []
INIT = """window.__csp = []; document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));
window.__open = 0; const _o = window.open; window.open = function () { window.__open++; return null; };"""


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    if not ok:
        FAILS.append(name)
    print(("ok   " if ok else "FAIL ") + name + (f": {detail}" if detail and not ok else ""), flush=True)


def new_page(br, w=1440, h=900, scheme="light"):
    ctx = br.new_context(viewport={"width": w, "height": h}, color_scheme=scheme, device_scale_factor=1)
    ctx.add_init_script(INIT)
    pg = ctx.new_page()
    pg._errs = []
    pg.on("console", lambda m: pg._errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: pg._errs.append(str(e)))
    return ctx, pg


def login(pg, base, pw, shot=None):
    pg.goto(base + "/", wait_until="domcontentloaded")
    check("an unsigned visitor lands on /login", pg.url.rstrip("/").endswith("/login"), pg.url)
    if shot:
        pg.screenshot(path=shot)
    pg.fill("#pw", pw)
    pg.click("button[type=submit]")
    pg.wait_for_selector("html.pg-ready", timeout=60000)


def page_checks(pg, label):
    t = pg.title()
    check(f"{label}: title names extractAI", "extractAI" in t, t)
    check(f"{label}: header shows the extractAI lockup", pg.evaluate(
        "Array.from(document.querySelectorAll('.top-brand .xai-lockup')).some(i => i.offsetWidth > 0 && i.alt === 'extractAI' && i.complete && i.naturalWidth > 0)"))
    check(f"{label}: no Settings button", not pg.is_visible("#btn-settings"))
    check(f"{label}: no Reset button", not pg.is_visible("#btn-reset"))
    check(f"{label}: examples row", pg.is_visible("#pub-examples"))
    check(f"{label}: no target=_blank", pg.evaluate("document.querySelectorAll('[target=_blank]').length") == 0)
    check(f"{label}: no CSP violation", not pg.evaluate("window.__csp"), pg.evaluate("window.__csp"))
    check(f"{label}: no console error", not pg._errs, pg._errs[:3])
    check(f"{label}: no sideways overflow", pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))


def wait_for(pg, js, secs, poll=2.0):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            if pg.evaluate(js):
                return True
        except Exception:
            pass
        time.sleep(poll)
    return False


def run_urls(pg, urls):
    pg.fill("#urls-in", "\n".join(urls))
    pg.click("#btn-add")
    pg.click("#btn-run")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--password-file", required=True)
    ap.add_argument("--urls", nargs="*", default=[])
    ap.add_argument("--more", nargs="*", default=[], help="later pages of the same site: they should go through the parser")
    ap.add_argument("--list-url")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--lockout", action="store_true")
    ap.add_argument("--parser-wait", type=float, default=900)
    a = ap.parse_args()
    base = a.base.rstrip("/")
    os.makedirs(a.out, exist_ok=True)
    shot = lambda n: os.path.join(a.out, n + ".png")  # noqa: E731
    with open(a.password_file, encoding="utf-8") as f:
        pw = f.readline().strip()
    report = {"base": base, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    with sync_playwright() as p:
        br = p.chromium.launch()
        # ---- visitor A
        ctx, pg = new_page(br)
        resp = pg.goto(base + "/login", wait_until="domcontentloaded")
        h = resp.headers
        check("login page: noindex header", "noindex" in (h.get("x-robots-tag") or ""), h.get("x-robots-tag"))
        check("login page: CSP frame-ancestors none", "frame-ancestors 'none'" in h.get("content-security-policy", ""))
        check("login page: HSTS", (h.get("strict-transport-security") or "").startswith("max-age="))
        pg.screenshot(path=shot("01-login-light"))
        pg.fill("#pw", "not-the-password-00")
        pg.click("button[type=submit]")
        pg.wait_for_load_state("domcontentloaded")
        check("a wrong password is refused", pg.is_visible(".err") and "/login" in pg.url, pg.url)
        pg.screenshot(path=shot("02-login-wrong"))
        pg.fill("#pw", pw)
        pg.click("button[type=submit]")
        pg.wait_for_selector("html.pg-ready", timeout=60000)
        pg._errs.clear()  # the wrong password's page answered 401 (by design): not the page's error
        ck = [c for c in ctx.cookies() if "xai_session" in c["name"]]
        check("session cookie: HttpOnly, SameSite=Lax, host-only", ck and ck[0]["httpOnly"] and ck[0]["sameSite"] == "Lax"
              and not ck[0]["domain"].startswith("."), ck and {k: ck[0][k] for k in ("name", "httpOnly", "secure", "sameSite", "domain")})
        if base.startswith("https://"):
            check("session cookie: Secure, __Host- prefix", ck and ck[0]["secure"] and ck[0]["name"].startswith("__Host-"))
        time.sleep(1.5)
        page_checks(pg, "A 3D light")
        pg.screenshot(path=shot("03-page-3d-light"))
        doc = pg.request.get(base + "/")
        dh = doc.headers
        for k in ("strict-transport-security", "content-security-policy", "x-content-type-options", "referrer-policy",
                  "x-robots-tag", "x-frame-options"):
            check(f"page header {k}", bool(dh.get(k)), dh.get(k))
        check("page: CSP allows only own assets", "default-src 'self'" in dh.get("content-security-policy", "")
              and "http" not in dh.get("content-security-policy", ""))
        rb = pg.request.get(base + "/robots.txt")
        check("robots.txt disallows everything", rb.text().strip() == "User-agent: *\nDisallow: /")
        for view in ("2d", "3d"):
            for theme in ("light", "dark"):
                pg.goto(f"{base}/?view={view}&theme={theme}", wait_until="domcontentloaded")
                pg.wait_for_selector("html.pg-ready", timeout=60000)
                time.sleep(1.0)
                page_checks(pg, f"A {view} {theme}")
                pg.screenshot(path=shot(f"04-page-{view}-{theme}"))
        pg.goto(f"{base}/?view=3d&theme=light", wait_until="domcontentloaded")
        pg.wait_for_selector("html.pg-ready", timeout=60000)
        # ---- a run
        if a.mock:
            run_urls(pg, ["https://www.example.org/p/1"]) if not a.urls else run_urls(pg, a.urls)
            ok = wait_for(pg, "document.querySelectorAll('#sitecards .srow').length > 0", 60, 1)
            check("mock run: a site shows", ok)
            time.sleep(4)
            pg.screenshot(path=shot("05-run-mid"), full_page=False)
        elif a.urls:
            t0 = time.time()
            run_urls(pg, a.urls)
            ok = wait_for(pg, "document.querySelectorAll('#sitecards .srow').length > 0", 300)
            check("live run: the site shows", ok)
            pg.screenshot(path=shot("05-run-first"))
            ok = wait_for(pg, f"(window.PG && window.PG.S.counters.requests >= {len(a.urls)}) || "
                              f"document.querySelectorAll('#logl li').length > {len(a.urls) * 3}", 600)
            pg.screenshot(path=shot("06-run-laya"))
            served = wait_for(pg, "Array.from(document.querySelectorAll('#sitecards .state')).some(e => /Parser serves/.test(e.textContent))",
                              a.parser_wait, 5)
            report["writer_secs"] = round(time.time() - t0, 1)
            check("the writer built the site's parser (Parser serves)", served, f"after {report['writer_secs']} s")
            pg.screenshot(path=shot("07-parser-serves"))
            if a.more:
                pg.fill("#urls-in", "")
                run_urls(pg, a.more)
                ok = wait_for(pg, "Array.from(document.querySelectorAll('#logl li .ms')).some(e => /answered by Parser/.test(e.textContent))", 300, 3)
                check("later pages go through the parser", ok)
                pg.screenshot(path=shot("08-through-parser"))
            report["log_tail"] = pg.evaluate("Array.from(document.querySelectorAll('#logl li')).slice(-40).map(li => li.innerText.replace(/\\s+/g, ' '))")
        if a.list_url:
            pg.fill("#urls-in", "")
            run_urls(pg, [a.list_url])
            ok = wait_for(pg, "Array.from(document.querySelectorAll('#res-meta .route')).some(e => /List engine/.test(e.textContent))", 400, 3)
            check("a list page is read by the list engine", ok)
            pg.screenshot(path=shot("09-list-page"))
        # the site inspector on A's own site
        hosts = pg.evaluate("Array.from(new Set((window.PG ? Object.values(window.PG.S.sites) : []).map(s => s.host)))")
        report["hosts_a"] = hosts
        if hosts:
            r = pg.request.get(f"{base}/pg/sites/{hosts[0]}")
            check("A sees its own site in the inspector API", r.status == 200, r.status)
            try:
                pg.click("#sites-h ~ button, button:has-text('All sites')", timeout=5000)
                time.sleep(2)
                pg.screenshot(path=shot("10-inspector"))
                pg.keyboard.press("Escape")
            except Exception as e:  # noqa: BLE001
                check("the inspector opens", False, e)
        state_a = pg.request.get(base + "/pg/state").json()
        # ---- visitor B: another browser context, its own login
        ctx2, pg2 = new_page(br, scheme="dark")
        login(pg2, base, pw)
        time.sleep(2)
        sb = pg2.request.get(base + "/pg/state").json()
        check("B sees none of A's sites", not sb.get("sites"), [s.get("host") for s in sb.get("sites") or []])
        eb = pg2.request.get(base + "/pg/events/recent?n=1000").text()
        check("B's events hold none of A's hosts", not any(h in eb for h in hosts), [h for h in hosts if h in eb])
        for hst in hosts[:2]:
            r = pg2.request.get(f"{base}/pg/sites/{hst}")
            check(f"B cannot open A's site {hst}", r.status == 404, r.status)
        dyn = pg2.evaluate("['#sitecards', '#legend', '#logl', '#res-body', '#res-meta', '#sitelist', '#viz']"
                           ".map(s => (document.querySelector(s) || {}).textContent || '').join(' ')")
        check("B's page shows none of A's hosts (sites, legend, log, result, map)", not any(h in dyn for h in hosts),
              [h for h in hosts if h in dyn])
        pg2.screenshot(path=shot("11-visitor-b-dark"))
        report["state_a_counters"] = state_a.get("counters")
        # ---- the lockout (last: it locks this machine's address out of /login for a while)
        if a.lockout:
            ctx3, pg3 = new_page(br)
            status = None
            for i in range(12):
                r = pg3.request.post(base + "/login", form={"password": f"wrong-guess-{i}"}, headers={"Origin": base},
                                     max_redirects=0)
                status = r.status
                if status == 429:
                    break
            check("wrong passwords lock the address out (429)", status == 429, status)
            pg3.goto(base + "/login", wait_until="domcontentloaded")
            pg3.fill("#pw", "wrong-again-00")
            pg3.click("button[type=submit]")
            pg3.wait_for_load_state("domcontentloaded")
            pg3.screenshot(path=shot("12-lockout"))
        br.close()
    report["checks"], report["failures"] = CHECKS, FAILS
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print(f"{len(CHECKS)} checks, {len(FAILS)} failed; report: {os.path.join(a.out, 'report.json')}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
