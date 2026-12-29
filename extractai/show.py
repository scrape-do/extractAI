"""Answers for people (a table on the screen) and for programs (JSON, JSON lines, CSV)."""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, Iterable, List, Optional

from .page_types import BY_NAME
from .tui import cut, paint, width

ROWS = {"items": "item", "reviews": "review"}       # the fields that hold a list of records
COLUMNS = {"item": ("title", "price", "rating", "review_count", "date", "author", "company", "location"),
           "review": ("author", "rating", "date", "text")}                      # the first four that are filled in are shown
EMPTY = (None, "", [])
LAST = ("unsure", "note", "error")                  # the last columns of a CSV, after the page's own fields


def _plain(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return " > ".join(_plain(v) for v in value) if all(not isinstance(v, (dict, list)) for v in value) else json.dumps(value)
    if isinstance(value, dict):
        if set(value) == {"value", "unit"}:         # a mileage, a floor area
            return "%s %s" % (value["value"], value["unit"] or "")
        return json.dumps(value, ensure_ascii=False)
    return " ".join(str(value).split())


def _percent(confidence: Any) -> str:
    return "%3d%%" % round(confidence * 100) if isinstance(confidence, (int, float)) else ""


def _kind(data: Dict[str, Any]) -> Optional[str]:
    """"items" or "reviews" for a page of many records, else None."""
    return next((k for k in ROWS if isinstance(data.get(k), list)), None)


def screen(answer: Dict[str, Any], indent: int = 0, waited: Optional[float] = None) -> str:
    """One page as a small table. `indent`: how far the caller moves it to the right. `waited`: seconds, with loading the models."""
    lines: List[str] = []
    meta, room = answer.get("meta") or {}, width() - indent
    if answer.get("error"):
        e = answer["error"]
        return "%s %s\n  %s%s" % (paint("Failed", "red", "bold"), answer.get("url") or "", e["message"],
                                  "\n  " + e["hint"] if e.get("hint") else "")
    kind = answer.get("type")
    title = BY_NAME[kind].title if kind in BY_NAME else "Not a page type extractAI reads"
    sure = meta.get("type_confidence")
    lines.append("%s%s" % (paint(title, "bold"), paint("  detected, %d%% sure" % round(sure * 100), "dim") if sure else ""))
    if answer.get("url") and "unknown.invalid" not in answer["url"]:
        lines.append(paint(cut(answer["url"], room), "dim"))
    data, source = answer.get("data") or {}, answer.get("source") or {}
    records = _kind(data)
    if records:
        lines += ["", *_records(data[records], ROWS[records], room)]
    elif data:
        lines.append("")
        size = max(len(k) for k in data)
        space = room - size - 11 - (max(len(v) for v in source.values()) + 2 if source else 0)
        for name, value in data.items():
            if value in EMPTY:
                continue
            sure = _percent((answer.get("confidence") or {}).get(name))
            last = "%4s  %s" % (sure, source[name]) if name in source else sure
            lines.append("  %-*s  %-*s  %s" % (size, name, space, cut(_plain(value), space), paint(last, "dim")))
        empty = [k for k, v in data.items() if v in EMPTY]
        if empty:
            lines.append(paint("  not on the page: " + ", ".join(empty), "dim"))
    took = (meta.get("fetch_ms") or 0) + (meta.get("detect_ms") or 0) + (meta.get("read_ms") or 0)
    took /= 1000
    loading = (waited or 0) - took
    foot = ["%.1f seconds" % took + (", plus %.0f to load the models" % loading if loading >= 1 else "")]
    if meta.get("fetched_with") == "scrape.do":
        foot.append("opened with Scrape.do (%s credit%s)" % (meta.get("credits", 0), "" if meta.get("credits") == 1 else "s"))
    elif meta.get("fetched_with"):
        foot.append("opened from this computer")
    lines += ["", paint(", ".join(foot), "dim")]
    for note in ("warning", "note"):
        if meta.get(note):
            lines.append(paint(meta[note], "yellow"))
    return "\n".join(lines)


def _records(rows: List[Dict[str, Any]], one: str, room: int, most: int = 20) -> List[str]:
    if not rows:
        return ["  no %ss found" % one]
    wanted = [c for c in COLUMNS[one] if any(r.get(c) for r in rows)][:4]
    cells = [wanted] + [[_plain(r.get(c) or "") for c in wanted] for r in rows[:most]]
    if not wanted:
        return ["  %d %ss" % (len(rows), one)]
    size = [max(len(row[i]) for row in cells) for i in range(len(wanted))]
    long = [i for i, c in enumerate(wanted) if c in ("title", "text")]
    size = [n if i in long else min(n, 24) for i, n in enumerate(size)]
    free = room - 1 - 2 * len(wanted) - sum(n for i, n in enumerate(size) if i not in long)
    for left, i in zip(range(len(long), 0, -1), sorted(long, key=lambda i: size[i])):       # what a short column leaves, a long one gets
        size[i] = min(size[i], max(12, free // left))
        free -= size[i]
    out = ["".join("  %-*s" % (n, cut(text, n)) for n, text in zip(size, row)).rstrip() for row in cells]
    out[0] = paint(out[0], "dim")
    if len(rows) > most:
        out.append(paint("  ... and %d more. Add --out %ss.csv for all of them." % (len(rows) - most, one), "dim"))
    return out


def as_csv(answers: Iterable[Dict[str, Any]]) -> str:
    """One row per page; a list page or a page of reviews gives one row per item. The page's address is in `url`, or in
    `page_url` when there are items, which have an address of their own. `unsure` names the values that need a look."""
    answers = list(answers)
    page = "page_url" if any(_kind(a.get("data") or {}) for a in answers) else "url"
    rows: List[Dict[str, Any]] = []
    for a in answers:
        base, data, meta = {page: a.get("url"), "type": a.get("type")}, a.get("data") or {}, a.get("meta") or {}
        records, sure = _kind(data), a.get("confidence") or {}
        note = meta.get("warning") or meta.get("note")
        last = {"note": note} if note else {}
        if a.get("error"):
            rows.append({**base, "error": a["error"]["message"]})
        elif records:
            rows += [{**base, **r, **last} for r in data[records]] or [{**base, "note": "no %ss found" % ROWS[records], **last}]
        else:
            rows.append({**base, **data, "unsure": ", ".join(k for k, v in data.items() if v not in EMPTY and sure.get(k, 1) < 0.5), **last})
    columns: List[str] = []
    for r in rows:
        columns += [c for c in r if c not in columns]
    columns.sort(key=lambda c: LAST.index(c) if c in LAST else -1)
    out = io.StringIO()
    w = csv.DictWriter(out, columns, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in r.items()})
    return out.getvalue()
