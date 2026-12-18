"""Precision at coverage: how often a returned value is right, against how many labelled fields get a value at all.
Laya fields carry a confidence in `source` ("laya:0.87"); raising the threshold returns fewer values that are right
more often. Runs without confidences (LLMs, older Laya runs) give one point: everything they returned.
  python bench/coverage.py --tasks tasks_crux_test_v3.jsonl bench/results/laya-*.jsonl
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402

THRESHOLDS = [0.0, 0.3, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95]


def confidence(src):
    """laya:0.87 -> 0.87; a value the engine did not need Laya for (single candidate, page section) -> 1.0."""
    if src is None:
        return None
    s = str(src)
    if s.startswith(("laya:", "laya-fill:")):  # laya-fill: a required field filled from Laya's best option (its probability)
        try:
            return float(s.split(":", 1)[1])
        except ValueError:
            return None  # laya:none = no answer
    return 0.0 if s.startswith("dropped") else 1.0


def title_alternatives(task):
    """The page's own visible headings and <title> text: also right answers to "the main title of this page" when the
    key holds the markup's (often SEO-edited) headline. Used only with --title-alts, for every run alike."""
    import re
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ai"))
    from candidates import Page, clean_ws
    page = Page(task["hidden"], task["url"])
    alts = [clean_ws(h.text_content()) for h in page.doc.xpath("//h1")[:3]]
    if page.title_tag:
        alts.append(re.split(r"\s[|\-–—:]\s", page.title_tag)[0])
    return [x for x in alts if len(x) >= 4]


def points(tasks, path, title_alts=False):
    """[(confidence or None, correct)] for every labelled field, plus whether the run carries confidences."""
    out, has_conf = [], False
    for l in open(path, encoding="utf-8"):
        r = json.loads(l)
        t = tasks.get(r["url"])
        if not t:
            continue
        p = r.get("pred") or {}
        fields, source = p.get("fields") or {}, p.get("source")
        has_conf |= source is not None
        for k, v in t["truth"].items():
            got = fields.get(k)
            if got is None or got == "":
                out.append((None, False))
                continue
            c = confidence(source.get(k)) if source else 1.0
            ok = same(got, v)
            if not ok and title_alts and k == "title":
                ok = any(same(got, x) for x in title_alternatives(t))
            out.append((c, ok))
    return out, has_conf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--target", type=float, default=0.95, help="precision to report the coverage at")
    ap.add_argument("--at", default="", help="extra thresholds to report, e.g. the one chosen on the dev split: 0.83")
    ap.add_argument("--title-alts", action="store_true", help="a title is also right when it is the page's h1 or <title> text")
    ap.add_argument("results", nargs="+")
    a = ap.parse_args()
    thresholds = sorted(set(THRESHOLDS) | {float(x) for x in a.at.split(",") if x})
    tasks = {t["url"]: t for t in (json.loads(l) for l in open(a.tasks, encoding="utf-8"))}
    for pat in a.results:
        for path in sorted(glob.glob(pat)):
            pts, has_conf = points(tasks, path, a.title_alts)
            n = len(pts)
            if n < 500:
                continue  # partial runs say nothing about a whole test set
            print(f"\n{os.path.basename(path)}  ({n} labelled fields{'' if has_conf else ', no confidences'})")
            print(f"  {'threshold':>9} {'coverage':>9} {'precision':>9} {'accuracy':>9}")
            best = None
            for th in (thresholds if has_conf else [0.0]):
                ret = [ok for c, ok in pts if c is not None and c >= th]
                cov, prec = len(ret) / n, (sum(ret) / len(ret) if ret else 0.0)
                print(f"  {th:>9.2f} {100 * cov:>8.1f}% {100 * prec:>8.1f}% {100 * sum(ret) / n:>8.1f}%")
            for th in ([i / 100 for i in range(100)] if has_conf else [0.0]):  # the search runs on a fine grid
                ret = [ok for c, ok in pts if c is not None and c >= th]
                cov, prec = len(ret) / n, (sum(ret) / len(ret) if ret else 0.0)
                if ret and prec >= a.target and (best is None or cov > best[1]):
                    best = (th, cov)
            if best:
                print(f"  -> {100 * a.target:.0f}% precision at threshold {best[0]:.2f}: {100 * best[1]:.1f}% of fields returned")
            else:
                print(f"  -> no threshold reaches {100 * a.target:.0f}% precision")


if __name__ == "__main__":
    main()
