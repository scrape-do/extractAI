"""The approach table (markdown) from OUT/scores/<approach>.json.
  python listing/table.py A0 A A-learn D D+Alearn C-zs C B E1 E2-zyte
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def main():
    print("| Approach | Boundary exact | Item P / R / F1 | Page exact (items) | Page exact (items+types) | Type acc | Sponsored P / R | Core field F1 | All field F1 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for a in sys.argv[1:]:
        s = C.jload(os.path.join(C.OUT, "scores", a + ".json"))["summary"]
        p, r, f = s["seg_p_r_f1"]
        sp = s["sponsored_p_r_f1"]
        print(f"| {a} | {s['boundary_exact']:.2f} | {p:.2f} / {r:.2f} / {f:.2f} | {s['page_exact']:.2f} | {s['page_exact_typed']:.2f} | "
              f"{s['type_acc']:.2f} | {sp[0]:.2f} / {sp[1]:.2f} | {s['core_field_f1']:.2f} | {s['all_field_f1']:.2f} |")


if __name__ == "__main__":
    main()
