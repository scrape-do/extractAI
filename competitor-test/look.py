"""Search one saved page for a regex: python look.py <uid> <regex> [provider] [n]. Prints visible/JSON-LD/meta contexts."""
import re
import sys

import ctlib
import evidence


def main():
    uid, rx = sys.argv[1], sys.argv[2]
    prov = sys.argv[3] if len(sys.argv) > 3 else "scrapedo"
    n = int(sys.argv[4]) if len(sys.argv) > 4 else 6
    parts = evidence.page_parts(ctlib.html_path(uid, prov))
    if parts is None:
        print("no page")
        return
    for name, text in zip(("visible", "jsonld", "meta"), parts):
        k = 0
        for m in re.finditer(rx, text, re.I):
            a, b = max(0, m.start() - 90), min(len(text), m.end() + 90)
            print(f"{name}: ...{text[a:b]}...")
            k += 1
            if k >= n:
                break


if __name__ == "__main__":
    main()
