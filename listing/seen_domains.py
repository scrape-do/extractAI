"""Registrable domains already present in earlier scrape-ai corpora (any page type). The listing eval set avoids them.
  python listing/seen_domains.py  ->  RUN/seeds/seen_domains.json  {domain: [sources]}
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

BASE = C.RUN_ROOT
URL_RE = re.compile(r'"(?:url|final_url|page_url)"\s*:\s*"(https?://[^"]+)"')


def scan_file(path, out, label, head=4000):
    n = 0
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            for m in URL_RE.finditer(line[:head]):
                out.setdefault(C.reg_domain(m.group(1)), set()).add(label)
                n += 1
    return n


def main():
    out = {}
    files = glob.glob(os.path.join(BASE, "data", "*.jsonl")) + glob.glob(os.path.join(BASE, "*", "*.jsonl")) + \
        glob.glob(os.path.join(BASE, "*", "*", "*.jsonl")) + glob.glob(os.path.join(BASE, "*.json"))
    files += [os.path.join(C.REPO, "corpus", "manifest.json")]
    files += glob.glob(os.path.join(BASE, "fresh", "corpus", "*.jsonl")) + glob.glob(os.path.join(BASE, "prod", "corpus", "*.jsonl"))
    for fp in sorted(set(files)):
        if os.sep + "listing" + os.sep in fp:
            continue
        try:
            if fp.endswith(".json"):
                txt = open(fp, encoding="utf-8", errors="ignore").read()
                for m in re.finditer(r"https?://[^\"'\s]+", txt):
                    out.setdefault(C.reg_domain(m.group(0)), set()).add(os.path.basename(fp))
            else:
                scan_file(fp, out, os.path.basename(fp))
        except Exception as e:  # noqa
            print("skip", fp, e)
    res = {k: sorted(v) for k, v in out.items() if k and "." in k}
    C.jdump(res, os.path.join(C.RUN, "seeds", "seen_domains.json"))
    print(len(res), "domains")


if __name__ == "__main__":
    main()
