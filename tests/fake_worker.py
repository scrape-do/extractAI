"""Stands in for a model process: the same messages, no model. The page tells it what to do."""
import json
import os
import re
import sys
import time

model, device = sys.argv[1], "cuda" if sys.argv[2] == "cuda" else "cpu"
if "BROKEN" in model:
    sys.exit(3)
if model == os.environ.get("SLOW_TO_LOAD"):
    time.sleep(2)
print(json.dumps({"ready": True, "device": device, "seconds": 0.1}), flush=True)
for line in sys.stdin:
    ask = json.loads(line)
    html = ask["html"]
    if "CRASH" in html:
        sys.exit(9)
    if "SLOW" in html:
        time.sleep(0.4)
    if "FAIL" in html:
        print(json.dumps({"ok": False, "error": "ValueError: no such thing\nsecond line"}), flush=True)
        continue
    if ask["op"] == "route":
        kind = re.search(r'data-kind="(\w+)"', html)
        result = {"class": kind.group(1) if kind else "none", "confidence": 0.98}
    else:
        title = re.search(r"<h1>(.*?)</h1>", html)
        if model == "list-pages":
            data, sure = {"items": [{"position": 1, "title": "One", "price": 5}, {"position": 2, "title": "Two", "price": None}]}, {"items": 0.9}
        else:
            data, sure = {"title": title.group(1) if title else None, "price": 89.95, "image": None}, {"title": 0.99, "price": 0.97}
        result = {"data": data, "confidence": sure, "source": {"title": "model"}}
    print(json.dumps({"ok": True, "ms": 5, "result": result}), flush=True)
