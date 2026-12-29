"""Watch a running autoparser and screenshot the UI at named moments (Playwright, real Chromium).

  C:\\Python313\\python.exe tools/screenshots.py --out docs/screens --moments learning,building,active,repairing
        [--base http://127.0.0.1:8077] [--timeout 1800] [--width 1600 --height 1000]

Moments (first time the condition holds in /v1/state):
  learning   a key is LEARNING with 3+ samples on its stack and no parser yet
  building   a writer job is running
  active     3+ keys ACTIVE and at least one K above K_START (traffic on parsers, K moved)
  repairing  a key is REPAIRING
  now        immediately
Also writes <moment>.json next to each PNG (the /v1/state totals at that moment) and collects page JS errors.
One browser, one page; it never opens other tabs. Closes the browser when done.
"""
import argparse
import json
import os
import time
import urllib.request

from playwright.sync_api import sync_playwright


def state(base):
    with urllib.request.urlopen(base + "/v1/state", timeout=10) as r:
        return json.load(r)


def holds(m, st):
    ks = st["keys"]
    if m == "now":
        return True
    if m == "learning":
        return any(k["state"] == "LEARNING" and k["stack"] >= 3 and not k["parser_version"] for k in ks)
    if m == "building":
        return st["totals"]["writer_running"] > 0
    if m == "active":
        return sum(k["state"] == "ACTIVE" for k in ks) >= 3 and any(k["k"] > st["settings"]["K_START"] for k in ks)
    if m == "repairing":
        return any(k["state"] == "REPAIRING" for k in ks)
    raise SystemExit("unknown moment " + m)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8077")
    ap.add_argument("--out", default="docs/screens")
    ap.add_argument("--moments", default="learning,building,active")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=1000)
    ap.add_argument("--full", action="store_true", help="full-page screenshot (default: the viewport, as on a projector)")
    ap.add_argument("--click", action="append", default=[], help="CSS selector to click once the page is up (in order)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    todo = [m for m in a.moments.split(",") if m]
    errors = []
    t_end = time.time() + a.timeout
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": a.width, "height": a.height})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.goto(a.base + "/", wait_until="domcontentloaded")
            page.wait_for_selector("#strip", timeout=30000)
            page.wait_for_timeout(1500)
            for sel in a.click:
                page.locator(sel).first.click(timeout=15000)
                print("clicked", sel, flush=True)
                page.wait_for_timeout(500)
            while todo and time.time() < t_end:
                try:
                    st = state(a.base)
                except Exception:
                    time.sleep(1)
                    continue
                for m in list(todo):
                    if holds(m, st):
                        page.wait_for_timeout(1500)  # let the 1 s poll and the animations catch up
                        path = os.path.join(a.out, f"{m}.png")
                        page.screenshot(path=path, full_page=a.full)
                        with open(os.path.join(a.out, f"{m}.json"), "w", encoding="utf-8") as f:
                            json.dump({"t": time.time(), "totals": st["totals"],
                                       "keys": [{x: k[x] for x in ("key", "state", "k", "stack", "parser_version", "n_laya",
                                                                    "n_parser", "last_overlap")} for k in st["keys"]]}, f, indent=1)
                        print(f"{m}: {path}", flush=True)
                        todo.remove(m)
                time.sleep(0.5)
        finally:
            browser.close()
    print("missed:", todo, "| page errors:", errors[:5], flush=True)
    return 1 if todo or errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
