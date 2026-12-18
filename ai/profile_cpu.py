"""CPU time of the parser on the corpus with the model stubbed out (where do the milliseconds go?).
  python ai/profile_cpu.py [host]   -> per-page timings + cProfile of the slowest (or given) page"""
import cProfile
import io
import json
import os
import pstats
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import engine  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
engine.ask = lambda state, questions, model=None, max_len=None: {}
man = [m for m in json.load(open(os.path.join(ROOT, "corpus", "manifest.json"), encoding="utf-8")) if m["ok"]]
rows = []
for m in man:
    raw = open(os.path.join(ROOT, "corpus", m["industry"], m["host"], m["file"]), encoding="utf-8", errors="replace").read()
    t = time.time()
    engine.parse(raw, m["url"])
    rows.append(((time.time() - t) * 1000, m, raw))
rows.sort(key=lambda r: -r[0])
ms = sorted(r[0] for r in rows)
print(f"CPU-only parse over {len(ms)} pages: p50 {ms[len(ms) // 2]:.0f} ms  p95 {ms[int(len(ms) * .95)]:.0f} ms  max {ms[-1]:.0f} ms")
for t, m, raw in rows[:8]:
    print(f"  {t:7.0f} ms  {m['host']} {m['kind']} {len(raw) // 1000} KB")
pick = [r for r in rows if len(sys.argv) > 1 and r[1]["host"] == sys.argv[1]] or rows
t, m, raw = pick[0]
pr = cProfile.Profile()
pr.enable()
engine.parse(raw, m["url"])
pr.disable()
s = io.StringIO()
pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(25)
print(f"\nprofile of {m['host']} {m['kind']}:")
print("\n".join(l for l in s.getvalue().splitlines() if "candidates.py" in l or "engine.py" in l or "cumtime" in l))
