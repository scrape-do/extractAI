"""bench/gold_label.visible_text, copied as it stands (27 Nov 2026): the visible text of a page from around its main
heading, as the screenshot keyers and the labeller get it. Pure regular expressions; nothing else of that file."""
import html as htmllib
import re

_DROP = re.compile(r"<(script|style|noscript|svg|template|head)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_BLOCK = re.compile(r"</?(p|div|li|ul|ol|h[1-6]|tr|td|th|table|section|article|header|footer|nav|br|dd|dt|dl|form|"
                    r"button|select)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def visible_text(html, cap=9000):
    t = _DROP.sub(" ", html or "")
    h1 = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", t, re.I | re.S)
    t = _BLOCK.sub("\n", t)
    t = htmllib.unescape(_TAG.sub(" ", t))
    lines = [re.sub(r"[ \t ]+", " ", x).strip() for x in t.split("\n")]
    t = "\n".join(x for x in lines if x)
    start = 0
    if h1:
        head = re.sub(r"\s+", " ", htmllib.unescape(_TAG.sub(" ", h1.group(1)))).strip()
        i = t.find(head[:40]) if head else -1
        start = max(0, i - 1500) if i >= 0 else 0
    return t[start:start + cap]
