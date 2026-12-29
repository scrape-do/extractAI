"""Failure categories per approach, from the per-page score rows.

  python listing/errors.py A-learn D C B E1  ->  OUT/scores/errors.json and a table
Categories (main list, per page):
  exact          every item right, types right
  types_only     items exact, a type wrong
  empty          nothing predicted
  wrong_list     under half of the predicted items are gold items (a menu, a strip, another block)
  extra          right list, extra items (precision < 1, recall = 1)
  missing        right list, items missing (recall < 1, precision = 1)
  extra+missing  right list, both
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

CATS = ["exact", "types_only", "empty", "wrong_list", "extra", "missing", "extra+missing"]


def cat(r):
    if r["exact_typed"]:
        return "exact"
    if r["exact_items"]:
        return "types_only"
    if r["n_pred"] == 0:
        return "empty"
    if r["tp"] < 0.5 * r["n_pred"]:
        return "wrong_list"
    ex, mi = r["n_pred"] > r["tp"], r["n_gold"] > r["tp"]
    return "extra+missing" if ex and mi else "extra" if ex else "missing"


def main():
    out = {}
    print(f"{'approach':10s} " + " ".join(f"{c:>13s}" for c in CATS))
    for a in sys.argv[1:]:
        rows = C.jload(os.path.join(C.OUT, "scores", a + ".json"))["rows"]
        c = Counter(cat(r) for r in rows)
        by = {}
        for r in rows:
            by.setdefault(cat(r), []).append(r["pid"])
        out[a] = {"counts": dict(c), "pages": by}
        print(f"{a:10s} " + " ".join(f"{c.get(k, 0):13d}" for k in CATS))
    C.jdump(out, os.path.join(C.OUT, "scores", "errors.json"))


if __name__ == "__main__":
    main()
