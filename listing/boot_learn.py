"""Paired bootstrap on the learning pages: rows from p2_dev.json -> OUT/scores/learn__<X>.json -> bootstrap.py.
  python listing/boot_learn.py P2-rules-D P2-rules  ->  OUT/scores/bootstrap_learn.json
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

rows = C.jload(os.path.join(C.OUT, "scores", "p2_dev.json"))["rows"]
names = []
for a in sys.argv[1:]:
    C.jdump({"rows": rows["learn/" + a]}, os.path.join(C.OUT, "scores", "learn__" + a + ".json"))
    names.append("learn__" + a)
subprocess.run([sys.executable, "-I", "-X", "utf8", os.path.join(os.path.dirname(os.path.abspath(__file__)), "bootstrap.py"),
                *names, "--out", "bootstrap_learn.json"], check=True)
