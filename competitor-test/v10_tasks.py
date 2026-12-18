"""Tasks for bench/run.py from the saved Scrape.do copies of part B's product pages (28 Oct 2026), so a later model can
be scored on the same pages and against the same settled truth as the providers of that run.

  python competitor-test/v10_tasks.py <out.jsonl>        (run WITHOUT CT_DATA, like analyze_bc.py)

One line per product URL of part B that has a saved copy: uid, url, site_type, raw (the page as fetched) and hidden (the
same page without its structured data, by the patterns of bench/common.py HIDE). truth stays empty: scoring is done by
v10_score.py against analyze_bc's truth, not by the bench.
"""
import gzip
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_bc as A  # noqa: E402

# bench/common.py HIDE, copied so this script does not load the engine; checked against that file below.
HIDE_SRC = [
    r'<script[^>]*application/ld\+json[^>]*>.*?</script>',
    r'<meta\b(?![^>]*(?:charset|viewport))[^>]*>',
    r'\s(?:itemprop|itemscope|itemtype|itemid|property|typeof|vocab|resource)(?:="[^"]*"|=\'[^\']*\'|(?=[\s>]))',
]
HIDE = [re.compile(HIDE_SRC[0], re.I | re.S), re.compile(HIDE_SRC[1], re.I), re.compile(HIDE_SRC[2], re.I)]


def hide(html):
    for rx in HIDE:
        html = rx.sub("", html)
    return html


def main():
    out = sys.argv[1]
    src = open(os.path.join(HERE, "..", "bench", "common.py"), encoding="utf-8").read()
    for pat in HIDE_SRC:
        if pat not in src:
            sys.exit("STOP: bench/common.py HIDE no longer holds this pattern: " + pat)
    n = 0
    missing = []
    with open(out, "w", encoding="utf-8") as f:
        for it in A.testset("b"):
            if it["page_type"] != "ecommerce_product":
                continue
            p = A.page_path("b", "scrapedo", it["uid"])
            if not p:
                missing.append(it["uid"])
                continue
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
            f.write(json.dumps({"uid": it["uid"], "url": it["url"], "site_type": "ecommerce_product", "phase": it["phase"],
                                "site": it["site"], "truth": {}, "label_sources": {}, "hidden": hide(raw), "raw": raw},
                               ensure_ascii=False) + "\n")
            n += 1
    print(f"{n} product pages with a saved copy -> {out}; no copy: {missing}")


if __name__ == "__main__":
    main()
