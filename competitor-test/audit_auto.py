"""Spot-check the automatic truth rules: print a random sample of auto-settled (url, field)s where at least one source
disagreed, with page facts, so a person can confirm the rule picked the right value. Usage: python audit_auto.py [n] [seed]"""
import random
import sys

import analyze
import evidence


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    table = analyze.build()
    tr = analyze.truths(table)
    pool = [(k, v) for k, v in tr.items() if v[1] in ("majority", "on-page", "ours-only-on-page", "not-on-page")
            or (v[1] == "agree" and v[2] and len(v[2]) > 1)]
    random.Random(seed).shuffle(pool)
    print(f"{len(pool)} auto-settled items with a dissent; showing {min(n, len(pool))}")
    for k, (tv, rule, cl) in pool[:n]:
        uid, f = k.split("|")
        print(f"### {k} [{rule}] truth={analyze.fmt(tv)}")
        for c in cl or []:
            print(f"   {analyze.fmt(c[0]):<50} <- {','.join(c[1])}")
        for fx in evidence.facts(analyze.ours_html(uid), f, limit=3):
            print(f"   fact {fx[:220]}")


if __name__ == "__main__":
    main()
