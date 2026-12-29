"""Strategy test 3: does the labelled value survive each way of presenting the page? (the recall ceiling per input)
For every visible labelled field: is the value among our finder candidates (with / without the span model), inside any
short page element (an "every element is a candidate" ranker), in trafilatura's Markdown (precision / recall modes),
in readability's main content, in a Markdown conversion of the whole body, or anywhere in the page text?
Also the size of each form (characters) and the CPU time to build it.
  python ai/recall_repr.py --tasks tasks_crux_dev_v4.jsonl [--type ecommerce_product] [--limit 0] --out res.json
"""
import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from candidates import Page, clean_ws  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same, visible  # noqa: E402
import engine  # noqa: E402
import spans  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", default="")
ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--elem-max", type=int, default=300, help="longest element text that still counts as one candidate")
ap.add_argument("--out", default="")
a = ap.parse_args()

import trafilatura  # noqa: E402
from readability import Document  # noqa: E402
from markdownify import markdownify  # noqa: E402
from lxml import html as LH  # noqa: E402

FORMS = ["cands_no_spans", "cands_spans", "elements", "md_trafilatura", "md_trafilatura_recall", "readability", "md_body", "page_text"]
hit = defaultdict(Counter)        # form -> field -> hits
n_field = Counter()
size = defaultdict(list)          # form -> chars per page
ms = defaultdict(list)            # form -> build time per page
pages = 0


def elements(page):
    out = []
    for el in page.doc.iter():
        if not isinstance(el.tag, str) or el.tag in ("script", "style", "noscript", "head", "title", "meta", "template"):
            continue
        t = clean_ws(el.text_content())
        if 0 < len(t) <= a.elem_max:
            out.append(t)
    return out


def timed(form, fn):
    t0 = time.time()
    try:
        v = fn()
    except Exception:
        v = ""
    ms[form].append((time.time() - t0) * 1000)
    return v or ""


for line in open(a.tasks, encoding="utf-8"):
    t = json.loads(line)
    if a.type and t["site_type"] != a.type:
        continue
    if not t["truth"]:
        continue
    pages += 1
    if a.limit and pages > a.limit:
        break
    raw, url = t["hidden"], t["url"]
    page = Page(raw, url)
    text = timed("page_text", lambda: page.text(10**7))
    els = timed("elements", lambda: elements(page))
    md_t = timed("md_trafilatura", lambda: trafilatura.extract(raw, url=url, output_format="markdown", include_tables=True,
                                                               include_formatting=True, include_links=False, include_comments=False))
    md_r = timed("md_trafilatura_recall", lambda: trafilatura.extract(raw, url=url, output_format="markdown", include_tables=True,
                                                                      include_formatting=True, include_links=False,
                                                                      include_comments=False, favor_recall=True))
    rd = timed("readability", lambda: LH.fromstring(Document(raw).summary()).text_content())
    body = timed("md_body", lambda: markdownify(raw, strip=["script", "style", "img", "a"]))
    for form, v in (("page_text", text), ("md_trafilatura", md_t), ("md_trafilatura_recall", md_r), ("readability", rd), ("md_body", body)):
        size[form].append(len(v))
    size["elements"].append(sum(len(x) for x in els))
    fields = FIELDS.get(t["site_type"], [])
    caches = ({}, {})
    for name, truth in t["truth"].items():
        f = next((x for x in fields if x["name"] == name), None)
        if not f or not f.get("question"):
            continue
        if not visible(truth, text):
            continue  # answer key v4 keeps only visible values; skip any that slipped through
        n_field[name] += 1
        for form, use_spans, cache in (("cands_no_spans", False, caches[0]), ("cands_spans", True, caches[1])):
            spans.ENABLED = use_spans
            t0 = time.time()
            c = engine.field_candidates(page, f, fields, cache)
            ms[form].append((time.time() - t0) * 1000)
            hit[form][name] += any(same(x["value"], truth) for x in c)
        hit["elements"][name] += any(visible(truth, e) for e in els)
        hit["md_trafilatura"][name] += visible(truth, md_t)
        hit["md_trafilatura_recall"][name] += visible(truth, md_r)
        hit["readability"][name] += visible(truth, rd)
        hit["md_body"][name] += visible(truth, body)
        hit["page_text"][name] += True

N = sum(n_field.values())
res = {"tasks": os.path.basename(a.tasks), "type": a.type or "all", "pages": min(pages, a.limit or pages), "fields": N,
       "per_field_n": dict(n_field), "forms": {}}
print(f"{res['tasks']} type={res['type']} pages={res['pages']} visible labelled fields={N}")
print(f"{'form':24}{'recall':>8}{'avg chars':>11}{'ms/page':>9}   per field")
for form in FORMS:
    r = sum(hit[form].values()) / max(N, 1)
    chars = sum(size[form]) / max(len(size[form]), 1) if size[form] else None
    per_ms = sum(ms[form]) / max(res["pages"], 1)
    res["forms"][form] = {"recall": round(100 * r, 1), "avg_chars": round(chars) if chars is not None else None,
                          "ms_per_page": round(per_ms, 1), "per_field": {k: round(100 * hit[form][k] / n_field[k], 1) for k in n_field}}
    pf = ", ".join(f"{k} {100 * hit[form][k] / n_field[k]:.0f}%" for k, _ in n_field.most_common(8))
    print(f"{form:24}{100 * r:>7.1f}%{(f'{chars:,.0f}' if chars is not None else '-'):>11}{per_ms:>9.0f}   {pf}")
if a.out:
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
