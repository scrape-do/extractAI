"""Stress-test copies of a tasks file: the same pages with their selectors damaged, so a model's reliance on class names shows.
  scrambled  every class / id value replaced by a random token (consistent within a page): hashed CSS-in-JS
  bare       every attribute removed except href, src, alt, lang, content: an old page with no selectors at all
  python bench/perturb.py --tasks product_dev.jsonl --mode scrambled --out product_dev_scrambled.jsonl
"""
import argparse
import json
import random
import re
import string

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--mode", choices=["scrambled", "bare"], required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()

ATTR = re.compile(r'\s([a-zA-Z_:][-a-zA-Z0-9_:.]*)(\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s"\'=<>`]+))?')
TAG = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)(\s[^<>]*?)?(/?)>", re.S)
KEEP_BARE = {"href", "src", "alt", "lang", "content", "charset", "type", "name"}
SCRAMBLE = re.compile(r"^(?:class|id)$", re.I)


def token(rnd):
    return rnd.choice(string.ascii_lowercase) + "".join(rnd.choice(string.ascii_letters + string.digits) for _ in range(6))


def perturb(html, rnd):
    mapping = {}

    def fix_attrs(m):
        tag, attrs, close = m.group(1), m.group(2) or "", m.group(3)
        if tag.lower() in ("script", "style", "meta", "link", "html"):
            return m.group(0)
        out = []
        for am in ATTR.finditer(attrs):
            name, val = am.group(1), am.group(2) or ""
            if a.mode == "bare":
                if name.lower() in KEEP_BARE:
                    out.append(am.group(0))
                continue
            if SCRAMBLE.match(name) and val:
                raw = val.split("=", 1)[1].strip().strip("'\"")
                new = " ".join(mapping.setdefault(t, token(rnd)) for t in raw.split())
                out.append(f' {name}="{new}"')
            else:
                out.append(am.group(0))
        return f"<{tag}{''.join(out)}{close}>"
    return TAG.sub(fix_attrs, html)


n = 0
with open(a.out, "w", encoding="utf-8") as f:
    for line in open(a.tasks, encoding="utf-8"):
        t = json.loads(line)
        t["hidden"] = perturb(t["hidden"], random.Random(t["url"]))
        f.write(json.dumps(t, ensure_ascii=False) + "\n")
        n += 1
print(f"{n} pages -> {a.out} ({a.mode})")
