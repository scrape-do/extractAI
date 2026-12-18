"""Headless check of the running demo (one browser): 3 cached fresh-eval pages and one live URL.

  .venv\\Scripts\\python.exe -I listing\\demo\\check.py [--live URL] [--port 8079]
For each cached page: screenshot, then the overlays drawn in the preview and the items table are compared with the
scored predictions (OUT\\preds_eval2\\P2-D2-R\\<pid>.json) and the page's stored score row (OUT\\scores_eval2\\P2-D2-R.json).
Also checks that clicking a link in the preview neither navigates nor opens a page. Output: <LISTING_OUT>\\demo-shots\\.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C  # noqa: E402

SHOTS = os.path.join(C.OUT, "demo-shots")
PAGES = [("ecommerce-search-ads", "eval2/skroutz.gr_5c9e7865ed"), ("real-estate", "eval2/idealista.pt_b9310d5a1a"),
         ("serp", "eval2/search.yahoo.co.jp_f428c625fe")]


def expected(pid):
    pred = C.jload(os.path.join(C.OUT, "preds_eval2", "P2-D2-R", pid + ".json"))
    marks, rows = {}, []
    for li, L in enumerate(pred["lists"]):
        for it in L["items"]:
            sp = it.get("type") == "sponsored"
            kind = "sponsored" if sp else ("main" if L["role"] == "main" else "other")
            marks[str(it["lid"])] = (kind, (f"L{li + 1}." if li else "") + str(it["position"]))
            rows.append([f"L{li + 1}", str(it["position"]), it.get("type", "organic"), (it.get("fields") or {}).get("title", "") or ""])
    row = next(r for r in C.jload(os.path.join(C.OUT, "scores_eval2", "P2-D2-R.json"))["rows"] if r["pid"] == pid)
    return marks, rows, row


def wait_done(page):
    page.wait_for_function("() => /ms$/.test(document.querySelector('#status').textContent) || "
                           "document.querySelector('#status').className === 'err'", timeout=120000)
    page.wait_for_function("() => { const d = document.querySelector('#frame').contentDocument;"
                           " return d && d.querySelectorAll('[data-demo]').length > 0; }", timeout=60000)
    page.wait_for_timeout(2500)  # images and site CSS


def overlay(page):
    return page.evaluate("""() => { const d = document.querySelector('#frame').contentDocument;
        return [...d.querySelectorAll('[data-demo]')].map(e => [e.getAttribute('data-lid'), e.getAttribute('data-demo'),
            e.getAttribute('data-demo-pos'), getComputedStyle(e).outlineColor, getComputedStyle(e).outlineStyle]); }""")


def table_rows(page):
    return page.evaluate("""() => { const hs = [...document.querySelectorAll('#right h2')].find(h => h.textContent === 'Items');
        const t = hs.nextElementSibling.querySelector('table'); return [...t.querySelectorAll('tr')].slice(1)
        .map(tr => [...tr.children].slice(0, 4).map(td => td.textContent)); }""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8079)
    ap.add_argument("--live", default="https://www.adzuna.co.uk/jobs/search?q=nurse")
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.port}/"
    os.makedirs(SHOTS, exist_ok=True)
    from playwright.sync_api import sync_playwright
    report = {"pages": [], "live": None}
    with sync_playwright() as p:
        b = p.chromium.launch()
        # site CDNs refuse the HeadlessChrome user agent (skroutz's CSS came back ERR_BLOCKED_BY_ORB): a normal desktop
        # Chrome string shows what the owner's browser shows
        ctx = b.new_context(viewport={"width": 1600, "height": 1000},
                            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                       "Chrome/130.0.0.0 Safari/537.36")
        page = ctx.new_page()
        for name, key in PAGES:
            pid = key.split("/", 1)[1]
            page.goto(base + "?key=" + key)
            wait_done(page)
            shot = os.path.join(SHOTS, f"{name}_{pid}.png")
            page.screenshot(path=shot)
            marks, rows, srow = expected(pid)
            got = overlay(page)
            gm = {lid: (kind, pos) for lid, kind, pos, _, _ in got if kind != "missing"}
            missing_marks = sum(1 for g in got if g[1] == "missing")
            colours = sorted({(k, c, s) for _, k, _, c, s in got})
            trows = table_rows(page)
            res = page.evaluate("() => document.querySelector('#right .scores').textContent")
            status = page.evaluate("() => document.querySelector('#status').textContent")
            same_run = page.evaluate("() => document.querySelector('#right').textContent.includes('same lists, items and types')")
            # a click on a link inside the preview must do nothing
            n_pages = len(ctx.pages)
            frame = page.frame_locator("#frame")
            before = page.evaluate("() => document.querySelector('#frame').contentWindow.location.href")
            try:
                frame.locator("a[data-href]").first.click(timeout=5000, force=True)
            except Exception as e:  # noqa
                pass
            page.wait_for_timeout(1500)
            after = page.evaluate("() => document.querySelector('#frame').contentWindow.location.href")
            scores_ok = (f"items {srow['tp']} matched of {srow['n_gold']} ({srow['n_pred']} predicted" in res and
                         f"ads {srow['sp_tp']} of {srow['sp_gold']} found ({srow['sp_pred']} flagged)" in res and
                         ("boundary yes" if srow["boundary"] else "boundary no") in res and
                         ("exact with types yes" if srow["exact_typed"] else "exact with types no") in res)
            report["pages"].append({
                "name": name, "key": key, "shot": shot, "status": status,
                "overlay_items": len(gm), "pred_items": len(marks),
                "overlay_matches_pred": gm == marks or {k: v for k, v in gm.items() if k in marks} == marks,
                "overlay_only": sorted(set(gm) - set(marks))[:5], "pred_not_drawn": sorted(set(marks) - set(gm))[:5],
                "gold_missing_marked": missing_marks, "gold_missing_expected": srow["n_gold"] - srow["tp"],
                "colours": colours, "table_matches_pred": trows == rows, "table_rows": len(trows),
                "scores_line_matches_stored_row": scores_ok, "scores_line": " ".join(res.split()),
                "stored_run_same": same_run, "link_click_navigated": before != after, "new_pages": len(ctx.pages) - n_pages})
            print(json.dumps(report["pages"][-1], ensure_ascii=False)[:900], flush=True)
        if a.live:
            page.goto(base)
            page.wait_for_function("() => document.querySelectorAll('#page option').length > 10")
            page.fill("#liveurl", a.live)
            page.click("#fetch")
            wait_done(page)
            shot = os.path.join(SHOTS, "live_" + C.page_id(a.live) + ".png")
            page.screenshot(path=shot)
            right = page.evaluate("() => document.querySelector('#right').innerText")
            got = overlay(page)
            report["live"] = {"url": a.live, "shot": shot, "status": page.evaluate("() => document.querySelector('#status').textContent"),
                              "overlay_items": len(got), "kinds": sorted({g[1] for g in got}),
                              "persite_panel": "Per-site parser" in right,
                              "right_head": [ln for ln in right.splitlines() if ln.strip()][:14]}
            # the per-site panel, scrolled into view
            page.evaluate("() => { const h = [...document.querySelectorAll('#right h2')].find(h => h.textContent.startsWith('Per-site'));"
                          " if (h) h.scrollIntoView(); }")
            page.wait_for_timeout(500)
            page.screenshot(path=shot.replace(".png", "_persite.png"))
            print(json.dumps(report["live"], ensure_ascii=False)[:1500], flush=True)
        b.close()
    C.jdump(report, os.path.join(SHOTS, "check.json"))


if __name__ == "__main__":
    main()
