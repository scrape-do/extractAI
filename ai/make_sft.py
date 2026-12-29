"""Supervised fine-tuning data for generative models, matching bench/run.py's LLM prompt exactly.
Each example: system + user (the same page text the bench sends) -> assistant (compact JSON of the confident labels).
Test-set hosts are excluded.   python ai/make_sft.py --corpus bigcorpus --exclude-tasks tasks_1500.jsonl --out sft.jsonl --limit 20000
"""
import argparse
import json
import os
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bench"))
import common  # noqa: E402
from common import Page, SITE_TYPES  # noqa: E402
from run import SYSTEM  # noqa: E402  (the bench's system prompt)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--exclude-tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=20000)
    ap.add_argument("--max-chars", type=int, default=6000)
    a = ap.parse_args()

    held = {(urlparse(json.loads(l)["url"]).hostname or "").removeprefix("www.") for l in open(a.exclude_tasks, encoding="utf-8")}
    tasks = common.load_tasks(a.corpus, int(a.limit * 1.3))
    types = ", ".join(SITE_TYPES)
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        for t in tasks:
            if (urlparse(t["url"]).hostname or "").removeprefix("www.") in held:
                continue
            page = Page(t["hidden"], t["url"])
            user = f"URL: {t['url']}\nTITLE: {page.title_tag}\npage_type options: {types}\n\nPAGE:\n{page.text(a.max_chars)}"
            target = json.dumps({"page_type": t["site_type"], "fields": t["truth"]}, ensure_ascii=False, separators=(",", ":"), default=str)
            f.write(json.dumps({"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                                             {"role": "assistant", "content": target}]}, ensure_ascii=False) + "\n")
            n += 1
            if n >= a.limit:
                break
    print(f"{n} SFT examples -> {a.out} (excluded {len(held)} test hosts)")


if __name__ == "__main__":
    main()
