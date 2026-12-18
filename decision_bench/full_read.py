"""The full-data round beside the candidate it may replace, question level, from the JSON that
decision_bench/report.py wrote next to its table.   python full_read.py <table.json> [reference arm]
Per field: questions, decisions right, value offered / right pick, key empty / none kept / value made up.
"""
import json
import sys

t = json.load(open(sys.argv[1], encoding="utf-8"))
ref = sys.argv[2] if len(sys.argv) > 2 else "v11-s2"
arms = [ref] + [a for a in t if a != ref]
for kind, label in (("design", "DESIGN SETS"), ("ctb_served", "COMPETITOR SHOPS, AS SERVED")):
    print(label)
    for arm in arms:
        d = t[arm][kind]
        print(f"  {arm:<34} all {d['_all']['decisions_right']}/{d['_all']['questions']} = {d['_all']['pct']}")
    fields = [f for f in t[ref][kind] if not f.startswith("_")]
    for f in fields:
        print(f"  {f}")
        for arm in arms:
            r = t[arm][kind].get(f)
            if not r:
                continue
            off = r.get("offered")
            print(f"    {arm:<32} right {r['decisions_right']:>4}/{r['questions']:<4}"
                  + (f" | offered {off:>4} right pick {r['right']:>4} said none {r['said_none']:>3} other {r['picked_other']:>3}" if off is not None else f" | asked {r.get('asked')} right {r['right']}")
                  + f" | key empty {r['key_empty']:>4} none kept {r['empty_none']:>4} made up {r['empty_invented']:>4}")
    print()
