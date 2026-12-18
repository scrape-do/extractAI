"""Run fetch_bulk.py with the Scrape.do token from the environment or this repo's .env (never printed, never written).
  python corpus_tools/run_fetch.py --urls urls.jsonl --out corpus_dir --max-credits 80000 [--concurrency 40]
"""
import os
import pathlib
import re
import subprocess
import sys

ENV = pathlib.Path(__file__).resolve().parents[1] / ".env"
m = None if os.environ.get("SCRAPE_DO_TOKEN") or not ENV.exists() else re.search(
    r"^SCRAPE_DO_TOKEN=(.*)$", ENV.read_text(encoding="utf-8"), re.M)
tok = os.environ.get("SCRAPE_DO_TOKEN") or (m.group(1).strip().strip("'\"") if m else "")
if not tok:
    sys.exit("SCRAPE_DO_TOKEN not found (the environment, or this repo's .env)")
env = dict(os.environ, SCRAPE_DO_TOKEN=tok)
here = pathlib.Path(__file__).resolve().parent
sys.exit(subprocess.call([sys.executable, "-u", str(here / "fetch_bulk.py"), *sys.argv[1:]], env=env))
