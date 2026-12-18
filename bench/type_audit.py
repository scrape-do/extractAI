"""Evidence for checking re-typed pages by eye: the page's own heading next to the names its markup declares.
  python bench/type_audit.py --diff type_diff_crux.jsonl --corpus /workspace/bigcorpus2 --move ecommerce_listing:ecommerce_product --n 25
"""
import argparse
import gzip
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ai"))
from candidates import Page, clean_ws, ld_type  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--diff", required=True)
ap.add_argument("--corpus", required=True)
ap.add_argument("--move", required=True, help="old:new")
ap.add_argument("--n", type=int, default=25)
a = ap.parse_args()
old, new = a.move.split(":")
rows = [r for r in (json.loads(l) for l in open(a.diff, encoding="utf-8")) if r["old"] == old and str(r["new"]) == new]
random.Random(7).shuffle(rows)
files = {}
for l in open(os.path.join(a.corpus, "manifest.jsonl"), encoding="utf-8"):
    m = json.loads(l)
    if m.get("ok"):
        files[m["url"]] = os.path.join(a.corpus, "html", m["file"])
print(f"{len(rows)} pages moved {old} -> {new}; showing {min(a.n, len(rows))}")
for r in rows[: a.n]:
    path = files.get(r["url"])
    if not path:
        continue
    raw = (gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.endswith(".gz") else open(path, encoding="utf-8", errors="replace")).read()
    p = Page(raw, r["url"])
    h1 = clean_ws(p.doc.xpath("//h1")[0].text_content())[:80] if p.doc.xpath("//h1") else ""
    names = [f"{ld_type(n)}:{str(n.get('name') or n.get('headline') or '')[:50]}" for n in p.ld if isinstance(n, dict) and ld_type(n) not in ("BreadcrumbList", "WebSite", "Organization", "WebPage")]
    print(f"- {r['url'][:100]}\n    why={r['why']}  h1={h1!r}\n    declared={names[:5]}{' +%d more' % (len(names) - 5) if len(names) > 5 else ''}")
