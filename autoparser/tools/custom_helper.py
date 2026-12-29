"""Helper for the coding agent that finds pages for a site added live (core/custom.py), when the sitemap path fell
short. Talks to the running server; fetches pages direct first, through Scrape.do when blocked (token read by the
server's fetcher from landing's .env, never printed).
  python tools/custom_helper.py pending                       sites waiting for the agent
  python tools/custom_helper.py claim <id>                    take one (status: agent_working)
  python tools/custom_helper.py links <url> [--type T]        same-site links of a page, grouped by URL pattern
  python tools/custom_helper.py check <url> [<url> ...]       the page type each page declares in its own markup
  python tools/custom_helper.py deliver <id> <file|->         URLs (one per line) -> the site joins the demo
  python tools/custom_helper.py fail <id> "<why>"
"""
import json
import os
import re
import sys
from urllib.parse import urljoin, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "..", "ai"))
BASE = os.environ.get("AP_BASE", "http://127.0.0.1:8077")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"


def api(path, body=None):
    import httpx
    r = httpx.post(BASE + path, json=body, timeout=60) if body is not None else httpx.get(BASE + path, timeout=60)
    if r.status_code >= 400:
        sys.exit(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def page(url):
    import httpx
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": UA})
        if r.status_code == 200 and len(r.text) > 2000 and not re.search(r"captcha|cf-chl|access denied", r.text[:5000], re.I):
            return r.text
    except Exception:
        pass
    from core import fetcher
    try:
        return fetcher.fetch(url, mode="live")["html"]
    except Exception as e:
        print(f"  fetch failed: {url} ({e})", file=sys.stderr)
        return None


def shape(u):
    p = [x for x in urlparse(u).path.split("/") if x]
    return f"/{p[0]}/... depth {len(p)}" if len(p) > 1 else f"/* depth {len(p)}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "pending":
        print(json.dumps(api("/v1/custom/pending")["sites"], indent=1))
    elif cmd == "claim":
        print(json.dumps(api(f"/v1/custom/{args[0]}/claim", {"who": "coding agent"}), indent=1))
    elif cmd == "links":
        url = args[0] if args[0].startswith("http") else "https://" + args[0]
        html = page(url) or ""
        host = (urlparse(url).hostname or "").removeprefix("www.")
        links = set()
        for h in re.findall(r'href=["\']([^"\'#]+)', html):
            u = urljoin(url, h).split("#")[0]
            hh = (urlparse(u).hostname or "").removeprefix("www.")
            if urlparse(u).scheme in ("http", "https") and (hh == host or hh.endswith("." + host)):
                links.add(u)
        groups = {}
        for u in links:
            groups.setdefault(shape(u), []).append(u)
        for g, us in sorted(groups.items(), key=lambda x: -len(x[1])):
            print(f"{len(us):4}  {g}  e.g. {sorted(us)[0]}")
        print(f"{len(links)} same-site links on {url}")
        if "--all" in args:
            print("\n".join(sorted(links)))
    elif cmd == "check":
        from candidates import Page
        import engine
        for u in args:
            html = page(u)
            st, why = engine.structured_type(Page(html, u), u) if html else (None, "not fetched")
            print(f"{st or '-':22} {u}  ({why})")
    elif cmd == "deliver":
        rid, src = args[0], args[1]
        text = sys.stdin.read() if src == "-" else open(src, encoding="utf-8").read()
        urls = [x.strip() for x in text.splitlines() if x.strip().startswith("http")]
        print(json.dumps(api(f"/v1/custom/{rid}/urls", {"urls": urls, "by": "agent", "note": " ".join(args[2:])}), indent=1))
    elif cmd == "fail":
        print(json.dumps(api(f"/v1/custom/{args[0]}/fail", {"why": " ".join(args[1:]) or "no pages found"}), indent=1))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
