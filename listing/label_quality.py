"""Weak-label quality: run the training labeller (markup only; the eval pages have no side data) on the eval pages and
score its labels against the gold, on the pages where it produces a label.
  python listing/label_quality.py  ->  OUT/preds/WL/<pid>.json, then score.py WL; prints coverage
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import score as S  # noqa: E402
from train_labels import label_page  # noqa: E402


def main():
    od = os.path.join(C.PREDS, "WL")
    os.makedirs(od, exist_ok=True)
    n = 0
    covered = []
    for pid in S.usable_pages():
        lab = label_page(pid, "pages")
        out = {"entity": "", "lists": [], "pagination": {}}
        if lab:
            n += 1
            covered.append(pid)
            out["lists"].append({"role": "main", "items": [{"lid": it["lid"], "type": it["type"], "position": i,
                                                            "fields": {k: v for k, v in it["values"].items() if v is not None}}
                                                           for i, it in enumerate(lab["items"], 1)]})
        C.jdump(out, os.path.join(od, pid + ".json"))
    C.jdump(covered, os.path.join(C.OUT, "scores", "wl_covered.json"))
    print(f"weak labeller produced labels on {n} of {len(S.usable_pages())} eval pages")


if __name__ == "__main__":
    main()
