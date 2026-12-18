"""Score the product gate (60 unseen shops, 180 pages): our model beside Scrapfly and Firecrawl, read exactly as the
last section of <run folder>/gate_product_2026-12/PREREG.md fixes it ("The two providers, and how the gate is read").

  python competitor-test/gate_score.py table --ours <preds.jsonl> [--name ours] [--extra <name>=<preds.jsonl> ...]
                                             [--out-dir <score dir>]
      -> <score dir>/table.json: per page and field each source's normalised value (or null) and whether the source
         answered the page; prints, per field, the pairs settled by agreement and the pairs that go to the judges.
         --extra (repeatable): a further model of ours, read beside the three sources ("extras" below).
  python competitor-test/gate_score.py pack <pack dir> [--judges 2] [--seed N] [--table <table.json>] [--partial]
      -> <pack dir>/judge<k>/items.json, pages/Pnnn/copy-j.html + copy-j.txt, JUDGE.md    one folder per judge, every
         item in each of them (own order, own labels); the judge writes decisions.json there
         <pack dir>/_keys/                                 which source gave which value: never shown to a judge
  python competitor-test/gate_score.py score <pack dir> [--out <scores.json>] [--failed-pages skip|wrong]
      -> scores.json (+ scores.truth.json): per source pages answered, values right / values judged, per field and per
         shop, the fields where ours is more than two points under the better provider, and the gate verdict.
         With extras: their blocks after the gate verdict, and scores.truth_every_difference.json (the second truth).
  python competitor-test/gate_score.py selftest       a synthetic gate in a temp folder, asserted end to end

<score dir> defaults to <run folder>/gate_product_2026-12/score. Provider answers: data/gate/results.jsonl
(gate_run.py; the latest line per provider and page counts, and whatever lines exist are used). Ours: a bench result
file, one line per page in the order of <gate>/ours/tasks_gate.jsonl (lined up and normalised as v10_score.load_new).
No provider, model or paid API is called here. Run without CT_DATA.

How PREREG is read, and the calls it left open:
- same / empty: normalize.finish and normalize.same of the October run, unchanged (a review count of 0 is empty).
- agreement: all three sources answered the page AND (all three empty, or all three gave a value and every two of them
  are the same). Every-two is stricter than October's clusters() (same as the first value) and independent of order.
  The truth of an agreed value is the set of the three forms, so each source is right on it.
- a source that failed a page (no answer at all): the page stays in, none of its pairs can be settled by agreement, so
  all nine go to the judges. In the score the page is left out of that source's values, as analyze_bc.acc did in
  October: that is PREREG's first line and the one its pass rule uses ("Pages a provider did not answer ... The pass
  rule uses the first line"), so it is the default (`score --failed-pages skip`). The second line counts the source
  wrong on every field of that page the truth has a value for (`--failed-pages wrong`). Both numbers are saved and
  printed whichever is asked for; the verdict is computed on the one asked for, by default the first line.
- a page that has no line yet from a provider is waiting, not failed: it is left out of the table's pairs, and `pack`
  refuses while pages wait unless --partial.
- candidates: analyze_bc.clusters over the answered sources (order drawn by seed, so the form shown is not always
  ours); "EMPTY" is always a choice; each judge gets every item with its own page order, copy order and labels.
  A bare "$" (October's any-dollar currency) is shown under a named dollar code when a source gave one, and JUDGE.md
  says how to read a "$" that stands alone: the one line there that is neither PREREG's nor October's.
- page copies: our stored copy plus each provider's own (its last attempt), each written as UTF-8 (three pages of the
  set are EUC-JP) with a text extract beside it. An item carries only the rule lines of its field; JUDGE.md has all.
- two judges agree when they accept the same candidates, say the same about EMPTY, and give no or the same "other"
  value (an "other" that equals a candidate counts as that candidate). Anything else is a disagreement: the pair is
  left out for every source. A pair a judge has not decided (or answered with a label it does not have) is "not decided
  yet": left out too, and the verdict is printed as provisional.
- scoring: analyze_bc.acc and right, unchanged: an empty answer where empty is right is not judged; a source's other
  product codes (sku_alts) count for sku as in October.
- the verdict compares exact fractions (right / judged), not the rounded percentages; "more than two points under" is
  better provider's percent minus ours > 2.0. A field where ours or both providers have nothing judged is listed as
  not comparable and does not fail the gate.
- extras (not PREREG's: further models of ours read beside the pre-registered one; `table --extra name=file`, lined up
  and checked like --ours). "status", every count of the three sources, the main truth and the gate verdict never look
  at an extra. A pair the three sources settled by agreement gets extra_status "judge" when an extra that answered the
  page differs from the agreed outcome (agreed value: its value is empty or not the same, both ways, as every one of
  the three; agreed empty: it gave a value), or when an extra failed the page; else "same" ("-" where the pair goes to
  the judges anyway). `pack` makes an item of every pair with status or extra_status "judge", its candidates built
  over the three sources and the extras alike, so nothing in a judge's folder tells why a pair is there. `score` adds,
  after the unchanged main block:
  . each extra on the main truth: on an agreed pair an extra is right when its value is the same as one of the three
    agreed forms (analyze_bc.right, as for any source), whatever the judges ruled on that pair. That is looser than
    the table's test (every one of the three, both ways): CAD beside an agreed USD, "$", USD differs and is judged, yet
    is right here, since any dollar is the same as "$". The pairs where the two tests part are counted per extra;
  . how many agreements the judges overruled: pairs judged only because of an extra where their agreed verdict makes
    at least one of the three sources wrong;
  . a second truth, "every difference judged": the main truth, except that on the pairs judged only because of an
    extra the judges' agreed verdict replaces the three-way agreement (they disagree or have not decided: the pair is
    left out for every source). Every source is scored on it and the verdict rule is evaluated for ours and for each
    extra against the providers. That second reading is information: the gate verdict is the main block's.
"""
import argparse
import contextlib
import gzip
import hashlib
import io
import itertools
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.pop("CT_DATA", None)
sys.path.insert(0, HERE)
import analyze_bc as A  # noqa: E402  (clusters, right, acc, pct, ABSENT: the October scoring)
import blind_pack_bc as B  # noqa: E402  (RULES: the October judge's format rules)
import ctlib  # noqa: E402
import normalize as N  # noqa: E402
import schemas  # noqa: E402

PT = "ecommerce_product"
FIELDS = schemas.SCORED[PT]
PROVIDERS = [p for p in os.environ.get("GATE_PROVIDERS", "scrapfly,firecrawl").split(",") if p]   # GATE_PROVIDERS=scrapfly: a gate without Firecrawl (gate D, 16 Dec); default unchanged
RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(HERE), "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
GATE = os.environ.get("GATE_DIR") or os.path.join(RUN, "gate_product_2026-12")   # GATE_DIR: a later gate set, same layout
SCORE_DIR = GATE + "/score"
RESULTS = os.path.join(HERE, "data", "gate", "results.jsonl")
PROV_HTML = os.path.join(RUN, "competitor-test", "gate", "html")
TEXT_MAX = 60000
SEED = 20261215

# PREREG.md, last section, word for word (pack checks them against the file and stops when one is not there)
PREREG_RULES = [
    "the main product's own values only",
    "a rating or review count about the shop, the brand's whole store or all its products is not the product's: "
    "the right answer is \"none\" unless the page also shows the product's own",
    "a review count of 0 the page states and \"none\" are the same",
    "the price is the price of the selected or default variant as sold, not a price per piece or per unit of measure",
    "the old price only when the page shows it as this product's former or list price",
]
RULES_FOR = {"rating": [1, 2], "review_count": [1, 2, 3], "price": [1, 4], "original_price": [1, 5]}  # others: [1]
OCT_FOR = {"title": ["title, address"], "sku": ["sku"], "brand": ["brand"], "in_stock": ["in_stock"],
           "price": ["price / original_price", "numbers"], "original_price": ["price / original_price", "numbers"],
           "rating": ["numbers"], "review_count": ["numbers"]}
# not a judging rule: how the October normaliser writes a currency, so that a judge can read a "$" candidate
SHOWN_CURRENCY = ("currency: shown as an ISO 4217 code. A candidate \"$\" is a dollar sign the extractor did not resolve to "
                  "a code: it is right when the product's price is in a dollar currency.")
SET_NOTES = ["53 shop names start with n, r or s", "no shop that needs a browser", "every page carries product markup"]
BLOCK = frozenset("address article aside blockquote br dd details dialog div dl dt fieldset figcaption figure footer form "
                  "h1 h2 h3 h4 h5 h6 header hr li main nav ol option p pre section summary table tbody tfoot thead title "
                  "tr ul".split())


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_tasks(path):
    """uid, url and shop of each task line (the lines also carry the whole page: dropped at once)."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                t = json.loads(line)
                out.append({"uid": t["uid"], "url": t["url"], "site": t.get("site")})
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- table

def settle(field, vals):
    """The three sources' normalised values of one pair, each source having answered the page."""
    vals = list(vals)
    if all(v is None for v in vals):
        return "agree-empty"
    if all(v is not None for v in vals) and all(N.same(field, x, y) and N.same(field, y, x)
                                                for x, y in itertools.combinations(vals, 2)):
        return "agree"
    return "judge"


def differs(field, status, agreed, v):
    """Does an extra's value differ from what the three sources agreed on ("agree": their three values, "agree-empty")?"""
    if status == "agree-empty":
        return v is not None
    return v is None or not all(N.same(field, x, v) and N.same(field, v, x) for x in agreed)


def read_preds(path, tasks):
    """A bench result file, one line per task in the tasks' order -> {uid: {"ok", "norm"}}; norm is None where the
    model failed the page. Stops when the file does not line up with the tasks."""
    preds = read_jsonl(path)
    if len(preds) != len(tasks) or any(p.get("url") != t["url"] for p, t in zip(preds, tasks)):
        sys.exit(f"STOP: {path} does not line up with the tasks ({len(preds)} lines, {len(tasks)} tasks)")
    out = {}
    for n, (t, p) in enumerate(zip(tasks, preds)):
        pr = p.get("pred")
        if not isinstance(pr, dict):
            sys.exit(f"STOP: line {n + 1} of {path} has no pred")
        ok = not pr.get("error")
        out[t["uid"]] = {"ok": ok, "norm": N.finish(pr.get("fields") or {}, PT) if ok else None}
    return out


def build_table(gate, tasks_path, results_path, ours_path, name, extras=()):
    """extras: [(name, bench result file)], further models of ours read beside the three sources. They change no status
    and no count of the three; without extras the table has the keys it always had."""
    if name in PROVIDERS:
        sys.exit("STOP: --name must not be a provider's name")
    sources = [name] + PROVIDERS
    extras = list(extras)
    xnames = [x for x, _ in extras]
    for x in xnames:
        if not x or x in sources or xnames.count(x) > 1:
            sys.exit(f"STOP: an extra needs a name of its own: {x!r} is empty, a source's name or given twice")
    meta = {p["uid"]: p for p in read_jsonl(os.path.join(gate, "pages.jsonl"))}
    tasks = load_tasks(tasks_path)
    if sorted(t["uid"] for t in tasks) != sorted(meta) or any(t["url"] != meta[t["uid"]]["url"] for t in tasks):
        sys.exit(f"STOP: {tasks_path} and pages.jsonl do not hold the same pages")
    rows = {t["uid"]: {} for t in tasks}
    for s, path in [(name, ours_path)] + extras:  # an extra's file is read and checked exactly as ours
        for uid, r in read_preds(path, tasks).items():
            rows[uid][s] = r
    latest = {}
    if os.path.exists(results_path):
        for r in read_jsonl(results_path):
            if r.get("provider") in PROVIDERS and r.get("uid") in rows:
                latest[(r["provider"], r["uid"])] = r  # the latest line per provider and page counts
    for (prov, uid), r in latest.items():
        ok = bool(r.get("ok"))
        rows[uid][prov] = {"ok": ok, "norm": N.finish(r.get("data") or {}, PT) if ok else None}

    pages = {}
    per_source = {s: {"lines": 0, "answered": 0, "failed": 0, "no_line_yet": 0} for s in sources + xnames}
    by_field = {f: {"agree": 0, "agree-empty": 0, "judge": 0} for f in FIELDS}
    judged_on_failed_pages = 0
    x_by_field, x_by_extra, x_on_failed_pages = {f: 0 for f in FIELDS}, {x: 0 for x in xnames}, 0
    for t in tasks:
        uid, row = t["uid"], rows[t["uid"]]
        for s in sources + xnames:
            if s not in row:
                per_source[s]["no_line_yet"] += 1
            else:
                per_source[s]["lines"] += 1
                per_source[s]["answered" if row[s]["ok"] else "failed"] += 1
        m = meta[uid]
        page = {"url": t["url"], "shop": m.get("domain") or t.get("site"), "gid": m.get("gid") or uid.rsplit("-", 1)[0]}
        waiting = [s for s in sources if s not in row]
        if waiting:
            page.update({"pending": True, "waiting_for": waiting})
            pages[uid] = page
            continue
        answered = {s: row[s]["ok"] for s in sources}
        values = {f: {s: (row[s]["norm"].get(f) if answered[s] else None) for s in sources} for f in FIELDS}
        status = {}
        for f in FIELDS:
            status[f] = settle(f, [values[f][s] for s in sources]) if all(answered.values()) else "judge"
            by_field[f][status[f]] += 1
            judged_on_failed_pages += status[f] == "judge" and not all(answered.values())
        page.update({"pending": False, "answered": answered, "values": values, "status": status,
                     "sku_alts": {s: row[s]["norm"].get("_sku_alts") or [] for s in sources if answered[s]}})
        if xnames:  # the extras beside the three, after every status and count of the three is fixed
            xok = {x: row[x]["ok"] for x in xnames}
            xstatus = {}
            for f in FIELDS:
                agreed = [values[f][s] for s in sources]
                for x in xnames:
                    values[f][x] = row[x]["norm"].get(f) if xok[x] else None
                if status[f] == "judge":
                    xstatus[f] = "-"
                    continue
                why = [x for x in xnames if not xok[x] or differs(f, status[f], agreed, values[f][x])]
                xstatus[f] = "judge" if why else "same"
                x_by_field[f] += bool(why)
                x_on_failed_pages += bool(why) and not all(xok.values())
                for x in why:
                    x_by_extra[x] += 1
            answered.update(xok)
            page["sku_alts"].update({x: row[x]["norm"].get("_sku_alts") or [] for x in xnames if xok[x]})
            page["extra_status"] = xstatus
        pages[uid] = page
    done = [u for u, p in pages.items() if not p["pending"]]
    tot = {k: sum(by_field[f][k] for f in FIELDS) for k in ("agree", "agree-empty", "judge")}

    def for_judges(u):
        return "judge" in pages[u]["status"].values() or "judge" in pages[u].get("extra_status", {}).values()

    x_top = {"extras": xnames, "extra_files": {x: {"file": os.path.abspath(p), "sha256": sha256(p)} for x, p in extras},
             "pages_an_extra_failed": sum(1 for u in done if not all(pages[u]["answered"][x] for x in xnames))}
    x_counts = {"to_judge_only_for_an_extra": {"by_field": x_by_field, "all": sum(x_by_field.values()),
                                               "by_extra": x_by_extra, "on_pages_an_extra_failed": x_on_failed_pages},
                "items_for_the_judges": tot["judge"] + sum(x_by_field.values()),
                "pages_with_items": sum(1 for u in done if for_judges(u))}
    return {"made": time.strftime("%Y-%m-%d %H:%M:%S"), "ours_name": name, "sources": sources, "fields": FIELDS,
            "ours_file": os.path.abspath(ours_path), "ours_sha256": sha256(ours_path),
            "results_file": os.path.abspath(results_path),
            "results_sha256": sha256(results_path) if os.path.exists(results_path) else None,
            **(x_top if xnames else {}),
            "pages_in_set": len(tasks), "pages_complete": len(done), "pages_waiting": len(tasks) - len(done),
            "pages_a_source_failed": sum(1 for u in done if not all(pages[u]["answered"][s] for s in sources)),
            "per_source": per_source,
            "counts": {"by_field": by_field, "all": tot, "pairs": len(FIELDS) * len(done),
                       "pages_with_pairs_to_judge": sum(1 for u in done if "judge" in pages[u]["status"].values()),
                       "to_judge_on_pages_a_source_failed": judged_on_failed_pages,
                       **(x_counts if xnames else {})},
            "pages": pages}


def print_table(table):
    c = table["counts"]
    print(f"pages in the set: {table['pages_in_set']}; with an answer or a failure from all three: "
          f"{table['pages_complete']}; waiting for a source: {table['pages_waiting']}")
    w = max(14, max(len(s) for s in table["per_source"]) + 2)
    print(f"{'source':<{w}}{'lines':>7}{'answered':>10}{'failed':>8}{'no line yet':>13}")
    for s, e in table["per_source"].items():
        print(f"{s:<{w}}{e['lines']:>7}{e['answered']:>10}{e['failed']:>8}{e['no_line_yet']:>13}")
    print(f"pairs (page x field) on the {table['pages_complete']} complete pages: {c['pairs']}")
    print(f"{'field':<16}{'same value':>12}{'all empty':>11}{'to the judges':>15}")
    for f in table["fields"]:
        e = c["by_field"][f]
        print(f"{f:<16}{e['agree']:>12}{e['agree-empty']:>11}{e['judge']:>15}")
    e = c["all"]
    print(f"{'all':<16}{e['agree']:>12}{e['agree-empty']:>11}{e['judge']:>15}")
    settled = e["agree"] + e["agree-empty"]
    print(f"settled by agreement: {settled} of {c['pairs']} ({A.pct(settled, c['pairs'])}%); to the judges: {e['judge']} "
          f"on {c['pages_with_pairs_to_judge']} pages; {c['to_judge_on_pages_a_source_failed']} of them on the "
          f"{table['pages_a_source_failed']} pages a source failed (every field of such a page is judged)")
    x = c.get("to_judge_only_for_an_extra")
    if x:
        print(f"extras: {', '.join(table['extras'])} (in the list of sources above; no status and no count of pairs above "
              "looks at them)")
        print(f"to the judges only because of an extra: {x['all']} pairs settled by agreement ("
              + (", ".join(f"{f} {n}" for f, n in x["by_field"].items() if n) or "none")
              + f"); {x['on_pages_an_extra_failed']} of them on the {table['pages_an_extra_failed']} pages an extra "
              "failed (every field of such a page is judged)")
        print("  the extra that differs or failed (a pair can have two): "
              + ", ".join(f"{s} on {n}" for s, n in x["by_extra"].items()))
        print(f"items for the judges in all: {c['items_for_the_judges']} on {c['pages_with_items']} pages")
    if table["pages_waiting"]:
        print(f"NOT FINAL: {table['pages_waiting']} pages wait for a provider line and are in no count above")


def parse_extras(specs):
    """["name=preds.jsonl", ...] -> [(name, path)]"""
    out = []
    for spec in specs or []:
        name, eq, path = spec.partition("=")
        if not eq or not name.strip() or not path.strip():
            sys.exit(f"STOP: --extra takes <name>=<preds.jsonl>, not {spec!r}")
        out.append((name.strip(), path.strip()))
    return out


def cmd_table(a):
    tasks = a.tasks or os.path.join(a.gate, "ours", "tasks_gate.jsonl")
    table = build_table(a.gate, tasks, a.results, a.ours, a.name, parse_extras(a.extra))
    out = os.path.join(a.out_dir, "table.json")
    ctlib.save_json(out, table)
    print_table(table)
    print(f"-> {out}")


# ---------------------------------------------------------------- pack

def october_rules():
    """B.RULES as {its label: the whole line}, e.g. "numbers": "numbers: within 1% (area 2%, rating 0.05)."."""
    out, cur = {}, None
    for line in B.RULES.splitlines():
        if line.startswith("- "):
            cur = line[2:].split(":", 1)[0].strip()
            out[cur] = line[2:].strip()
        elif cur and line.strip():
            out[cur] += " " + line.strip()
    return out


def rules_for(field):
    oct_rules = october_rules()
    out = [f"({i}) {PREREG_RULES[i - 1]}" for i in RULES_FOR.get(field, [1])]
    out += [SHOWN_CURRENCY] if field == "currency" else []
    out += [oct_rules[k] for k in OCT_FOR.get(field, []) + ["empty"] if k in oct_rules]
    return out


def check_prereg(gate):
    p = os.path.join(gate, "PREREG.md")
    if not os.path.exists(p):
        print(f"note: no PREREG.md in {gate}: the five rules were not checked against it")
        return
    text = re.sub(r"\s+", " ", ctlib.read_text(p))
    for i, r in enumerate(PREREG_RULES):
        if f"({i + 1}) {r}" not in text:
            sys.exit(f"STOP: PREREG.md no longer holds rule ({i + 1}) in the words this script gives the judges")


def decode_page(raw, ctype=None):
    encs = ["utf-8-sig"]
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    if m:
        encs.append(m.group(1))
    m = re.search(rb"<meta[^>]{0,200}charset=[\"']?([\w-]+)", raw[:8192], re.I)
    if m:
        encs.append(m.group(1).decode("ascii", "replace"))
    for e in encs:
        try:
            return raw.decode(e)
        except (LookupError, UnicodeDecodeError):
            pass
    return raw.decode("utf-8", errors="replace")


def visible_text(html_text):
    """The text a reader sees: scripts, styles, noscript, templates and drawings dropped, one line per block."""
    from lxml import html as lhtml
    try:
        doc = lhtml.fromstring(html_text.replace("\x00", "").encode("utf-8", "replace"),
                               parser=lhtml.HTMLParser(encoding="utf-8"))
    except Exception:
        return ""
    for el in doc.xpath("//script|//style|//noscript|//template|//svg"):
        if el.getparent() is not None:
            el.drop_tree()
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag in BLOCK:
            if el.tag not in ("br", "hr"):
                el.text = "\n" + (el.text or "")
            el.tail = "\n" + (el.tail or "")
        elif el.tag in ("td", "th"):
            el.tail = " " + (el.tail or "")
    lines = (re.sub(r"[ \t\r\f\v\u00a0]+", " ", ln).strip() for ln in (doc.text_content() or "").split("\n"))
    return "\n".join(ln for ln in lines if ln)


def copy_paths(uid, gate, prov_html):
    """[(source, path)]: our stored copy of the page and each provider's copy when it returned one."""
    out = []
    p = os.path.join(gate, "html", uid + ".html.gz")
    if os.path.exists(p):
        out.append(("stored", p))
    for prov in PROVIDERS:
        for name in (uid + ".a2", uid):  # the last attempt is the one the answer came from
            q = os.path.join(prov_html, prov, name + ".html.gz")
            if os.path.exists(q):
                out.append((prov, q))
                break
    return out


def load_copy(path, ctype=None):
    """The copy as text, or "" when the file cannot be read."""
    try:
        with gzip.open(path, "rb") as f:
            return decode_page(f.read(), ctype)
    except (OSError, EOFError):
        return ""


def text_file(html_text, name):
    """The visible text under one line that says how long it is; TEXT_MAX characters at most, that line included."""
    vis = visible_text(html_text)
    whole = f"[visible text of {name}: {len(vis):,} characters, whole]\n" + vis
    if len(whole) <= TEXT_MAX:
        return whole
    return (f"[visible text of {name}: {len(vis):,} characters, cut at {TEXT_MAX:,}]\n" + vis)[:TEXT_MAX]


JUDGE_MD = """# Judging {n_items} disputed values on {n_pages} product pages

Each item in items.json is one field of one product page, with the values different extractors returned for it
(V1, V2, ...) in random order. Which extractor gave which value is hidden on purpose. Decide from the page itself.
Items of one page follow each other, so a page can be read once for all its items.

## Evidence

Every item lists its page copies: the same address saved by different services, so the copies can differ (country,
rendering, a block page). Each copy is two files:
- copy-k.txt: the visible text of the copy, {text_max:,} characters at most. Read this first.
- copy-k.html: the whole page as saved (UTF-8). Search it (grep, Python) for what the text does not settle: JSON-LD,
  meta tags, scripts.
A copy that is a block page, an error page or a different page is not evidence for this item. The address in "url" is
a label only: do not fetch it and do not use the web.

## The five rules (fixed before any extractor was run; they win over any line below that seems to say otherwise)

{five}

"none" in these rules is the choice EMPTY.

## Format rules (the October run's, unchanged; address and area do not occur here, every page is a product page)

{october}

## How the candidates are shown

Every candidate is in one normal form: numbers as plain numbers, in_stock as true or false.
{shown_currency}

## How to answer

- More than one value can be right: name every candidate that is an acceptable answer.
- "None of these" and "the page does not show it" are valid answers. When the page does not show the value for this
  product, or shows it only in a way the rules exclude, the answer is EMPTY. When the page shows a right value that
  no candidate has, give it in "other".
- EMPTY is always among the choices, also when every extractor returned a value. It can stand beside a value only
  when leaving the field empty is as acceptable as that value.

Write decisions.json next to items.json: one JSON object with one entry per item id and exactly these keys:

{{
 "Q0001": {{"right": ["V2"], "other": null, "copy_used": "copy-1", "note": "JSON-LD offers.price 49.90"}},
 "Q0002": {{"right": ["V1", "V3"], "other": null, "copy_used": "copy-2", "note": "both codes are printed under the title"}},
 "Q0003": {{"right": ["EMPTY"], "other": null, "copy_used": "copy-1", "note": "only a shop badge, no rating of the product"}},
 "Q0004": {{"right": [], "other": "129.00", "copy_used": "copy-1", "note": "the page shows 129.00, no candidate has it"}}
}}

- right: every acceptable label of the item's candidates (V1..Vn, EMPTY); several, one, or none ([]).
- other: the right value as the page shows it, only when the page shows one and no candidate has it; else null.
- copy_used: the copy the decision rests on.
- note: the evidence in under 20 words; no names of people.
- "right": [] with "other": null means the same as ["EMPTY"].
Decide every item. Do not open any file outside this folder.
"""


def judge_md(n_items, n_pages):
    five = "\n".join(f"{i + 1}. {r}." for i, r in enumerate(PREREG_RULES))
    return JUDGE_MD.format(n_items=n_items, n_pages=n_pages, text_max=TEXT_MAX, five=five, october=B.RULES,
                           shown_currency=SHOWN_CURRENCY)


def make_pack(table, pack, judges, seed, gate, prov_html, partial=False):
    if os.path.exists(pack):
        sys.exit(f"STOP: {pack} exists: pick a new pack folder")
    waiting = [u for u, p in table["pages"].items() if p["pending"]]
    if waiting and not partial:
        sys.exit(f"STOP: {len(waiting)} pages still wait for a provider line: run table again when the provider run is "
                 f"done (or --partial for a trial pack)")
    check_prereg(gate)
    lost = sorted(({k for ks in OCT_FOR.values() for k in ks} | {"empty"}) - set(october_rules()))
    if lost:
        sys.exit(f"STOP: blind_pack_bc.RULES no longer has the lines {lost}")
    if judges < 2:
        print("note: PREREG asks for two judges per pair; this pack has fewer")
    extras = table.get("extras") or []
    sources = table["sources"] + extras  # the three and the extras alike: no judge's file says why a pair is there
    ctypes = {p["uid"]: p.get("ctype") for p in read_jsonl(os.path.join(gate, "pages.jsonl"))}
    # the candidates of every pair, once for all judges
    rnd = random.Random(f"gate-{seed}-pairs")
    pairs, by_page, only_for_an_extra = {}, {}, 0
    for uid, p in table["pages"].items():
        if p["pending"]:
            continue
        for f in table["fields"]:
            for_extra = p["status"][f] != "judge" and p.get("extra_status", {}).get(f) == "judge"
            if p["status"][f] != "judge" and not for_extra:
                continue
            only_for_an_extra += for_extra
            gave = [s for s in sources if p["answered"][s] and p["values"][f][s] is not None]
            rnd.shuffle(gave)  # the form shown for a group of same values is not always one source's
            if f == "currency":  # a bare "$" (any dollar) goes last: it joins a named dollar, it does not hide one
                gave.sort(key=lambda s: p["values"][f][s] == "$")
            # the three first, the extras after them (both in the order drawn): the three's groups and the form shown
            # for each are then what a pack without extras could have drawn, so an extra never lends its wording to a
            # group one of the three is in, and never regroups them
            gave.sort(key=lambda s: s in extras)
            cl = A.clusters(f, {s: p["values"][f][s] for s in gave})
            pairs[A.key(uid, f)] = {
                "clusters": {f"c{i + 1}": {"value": c[0], "sources": sorted(c[1])} for i, c in enumerate(cl)},
                "empty": [s for s in sources if p["answered"][s] and p["values"][f][s] is None],
                "failed": [s for s in sources if not p["answered"][s]]}
            by_page.setdefault(uid, []).append(f)
    if not pairs:
        sys.exit("nothing to judge")
    copies = {uid: copy_paths(uid, gate, prov_html) for uid in by_page}
    missing = [u for u, c in copies.items() if not c]
    if missing:
        sys.exit(f"STOP: no saved copy of {len(missing)} pages (first: {missing[0]})")

    # each judge's own order of pages, copies, fields and labels
    plans = []
    for j in range(1, judges + 1):
        rj = random.Random(f"gate-{seed}-judge{j}")
        uids = sorted(by_page)
        rj.shuffle(uids)
        plan = {"dir": os.path.join(pack, f"judge{j}"), "page_id": {u: f"P{i + 1:03}" for i, u in enumerate(uids)},
                "copy_order": {}, "files": {}, "items": [], "key": {}, "bytes": 0, "uids": uids, "todo": []}
        for u in uids:
            order = list(range(len(copies[u])))
            rj.shuffle(order)
            plan["copy_order"][u] = order
            fs = list(by_page[u])
            rj.shuffle(fs)
            for f in fs:
                cids = list(pairs[A.key(u, f)]["clusters"])
                rj.shuffle(cids)
                plan["todo"].append((u, f, cids))
        plans.append(plan)

    os.makedirs(os.path.join(pack, "_keys"))
    n_copies = 0
    for uid in sorted(by_page):
        texts = {}
        for src, path in copies[uid]:
            text = load_copy(path, ctypes.get(uid) if src == "stored" else None)
            if text.strip():
                texts[src] = text
        if not texts:
            sys.exit(f"STOP: every saved copy of {uid} is blank or unreadable")
        n_copies += len(texts)
        for plan in plans:
            os.makedirs(os.path.join(plan["dir"], "pages", plan["page_id"][uid]))
            plan["files"][uid] = []
            srcs = [copies[uid][i][0] for i in plan["copy_order"][uid] if copies[uid][i][0] in texts]
            for k, src in enumerate(srcs, 1):
                text = texts[src]
                rel = f"pages/{plan['page_id'][uid]}/copy-{k}"
                txt = text_file(text, f"copy-{k}.html")
                with open(os.path.join(plan["dir"], rel + ".html"), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                with open(os.path.join(plan["dir"], rel + ".txt"), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(txt)
                hb = os.path.getsize(os.path.join(plan["dir"], rel + ".html"))
                plan["bytes"] += hb + os.path.getsize(os.path.join(plan["dir"], rel + ".txt"))
                plan["files"][uid].append(({"html": rel + ".html", "text": rel + ".txt", "html_bytes": hb,
                                            "text_characters": len(txt)}, src))
    out = {"made": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": seed, "judges": judges, "items_per_judge": len(pairs),
           "pages_per_judge": len(by_page), "copies_per_judge": n_copies, "partial": bool(waiting),
           "by_field": {f: sum(1 for k in pairs if k.split("|")[1] == f) for f in table["fields"]}, "bytes": {}}
    if extras:
        out.update({"extras": extras, "items_only_for_an_extra": only_for_an_extra})
    for j, plan in enumerate(plans, 1):
        for n, (uid, f, cids) in enumerate(plan["todo"]):
            iid = f"Q{n + 1:04}"
            pr = pairs[A.key(uid, f)]
            cands = [{"label": f"V{i + 1}", "value": pr["clusters"][c]["value"]} for i, c in enumerate(cids)]
            cands.append({"label": "EMPTY", "value": None})
            plan["items"].append({"id": iid, "page_type": PT, "field": f, "definition": schemas.PROPS[PT][f]["description"],
                                  "url": table["pages"][uid]["url"], "candidates": cands, "rules": rules_for(f),
                                  "page_copies": [c for c, _ in plan["files"][uid]]})
            plan["key"][iid] = {"key": A.key(uid, f),
                                "labels": {f"V{i + 1}": {"cluster": c, **pr["clusters"][c]} for i, c in enumerate(cids)},
                                "empty": pr["empty"], "failed": pr["failed"],
                                "copies": {c["html"]: src for c, src in plan["files"][uid]}}
        ctlib.save_json(os.path.join(plan["dir"], "items.json"), plan["items"])
        with open(os.path.join(plan["dir"], "JUDGE.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(judge_md(len(plan["items"]), len(plan["uids"])))
        ctlib.save_json(os.path.join(pack, "_keys", f"judge{j}.key.json"), plan["key"])
        out["bytes"][f"judge{j}"] = plan["bytes"] + os.path.getsize(os.path.join(plan["dir"], "items.json"))
    ctlib.save_json(os.path.join(pack, "_keys", "pairs.json"), pairs)
    ctlib.save_json(os.path.join(pack, "_keys", "table.json"), table)
    ctlib.save_json(os.path.join(pack, "_keys", "pack.json"), out)
    return out


def cmd_pack(a):
    table = ctlib.load_json(a.table)
    if table is None:
        sys.exit(f"STOP: no table at {a.table}: run table first")
    out = make_pack(table, a.pack, a.judges, a.seed, a.gate, a.provider_html, a.partial)
    print(f"{out['items_per_judge']} items on {out['pages_per_judge']} pages ({out['copies_per_judge']} page copies) for "
          f"each of {out['judges']} judges -> {a.pack}")
    print("by field: " + ", ".join(f"{f} {n}" for f, n in out["by_field"].items()))
    if "items_only_for_an_extra" in out:
        print(f"of the items, {out['items_only_for_an_extra']} are there only because of an extra "
              f"({', '.join(out['extras'])}); no file of a judge says which")
    for j, b in out["bytes"].items():
        print(f"  {j}: {b / 1e6:.1f} MB")
    print(f"keys (never for a judge): {os.path.join(a.pack, '_keys')}")
    if out["partial"]:
        print("TRIAL PACK: pages were still waiting for a provider line when the table was made")


# ---------------------------------------------------------------- score

def read_decision(dec, labels, field, clusters):
    """One judge's entry -> (accepted candidate groups, other value or None, is empty right) or None when the entry
    names a label the item does not have."""
    right = dec.get("right") or []
    if isinstance(right, str):
        right = [right]
    by_label = {k.upper(): v for k, v in labels.items()}
    cids, absent = set(), dec.get("empty_ok") is True  # empty_ok: the October form of EMPTY, read too
    for lab in right:
        lab = str(lab).strip().upper()
        if lab in ("EMPTY", "NONE"):
            absent = True
        elif lab in by_label:
            cids.add(by_label[lab]["cluster"])
        else:
            return None
    other = None
    if dec.get("other") not in (None, ""):
        o = N.normalize(field, dec["other"])
        if o is not None:
            hit = [c for c, d in clusters.items() if N.same(field, d["value"], o)]
            if hit:
                cids.update(hit)  # the judge wrote out a value that is one of the candidates
            else:
                other = o
    if not cids and other is None:
        absent = True
    return frozenset(cids), other, absent


def same_verdict(field, a, b):
    if a[0] != b[0] or a[2] != b[2]:
        return False
    if a[1] is None or b[1] is None:
        return a[1] is None and b[1] is None
    return N.same(field, a[1], b[1])


def distinct(vals):
    out = []
    for v in vals:
        if not any(type(x) is type(v) and x == v for x in out):
            out.append(v)
    return out


def ruling(field, vs, clusters):
    """Every judge's verdict on one pair (None: not decided) -> ((truth or None, how, None), kind of disagreement)."""
    if any(v is None for v in vs):
        return (None, "not-decided", None), None
    if all(same_verdict(field, vs[0], v) for v in vs[1:]):
        cids, other, absent = vs[0]
        vals = [clusters[c]["value"] for c in sorted(cids)] + ([other] if other is not None else [])
        return ((vals + ([A.ABSENT] if absent else [])) if vals else A.ABSENT, "judges", None), None
    only_empty = all(v[0] == vs[0][0] and same_verdict(field, (v[0], v[1], True), (vs[0][0], vs[0][1], True))
                     for v in vs[1:])
    return (None, "judges-disagree", None), ("only whether empty is also right" if only_empty
                                               else "candidates or other value")


def truths(pack):
    """-> (table, {"uid|field": (truth or None, how, None)}, counts, second). how: agree, agree-empty, judges,
    judges-disagree, not-decided. second is None without extras; with extras it holds the second truth, "every
    difference judged": the main truth, except that a pair judged only because of an extra takes the judges' verdict
    in place of the three-way agreement."""
    kd = os.path.join(pack, "_keys")
    table, pairs, meta = (ctlib.load_json(os.path.join(kd, n)) for n in ("table.json", "pairs.json", "pack.json"))
    if table is None or pairs is None or meta is None:
        sys.exit(f"STOP: {kd} is not the key folder of a pack")
    verdicts = {k: {} for k in pairs}
    info = {"decisions_read": {}, "decisions_missing": {}, "decisions_with_an_unknown_label": {}}
    for j in range(1, meta["judges"] + 1):
        key = ctlib.load_json(os.path.join(kd, f"judge{j}.key.json"))
        dp = os.path.join(pack, f"judge{j}", "decisions.json")
        try:
            dec = ctlib.load_json(dp, {})
        except ValueError as e:
            sys.exit(f"STOP: {dp} is not valid JSON ({e})")
        if isinstance(dec, list):
            dec = {d.get("id"): d for d in dec if isinstance(d, dict)}
        if not isinstance(dec, dict):
            sys.exit(f"STOP: {dp} must be one JSON object, item id -> decision")
        n = miss = bad = 0
        for iid, kk in key.items():
            d = dec.get(iid)
            if not isinstance(d, dict):
                miss += 1
                continue
            v = read_decision(d, kk["labels"], kk["key"].split("|")[1], pairs[kk["key"]]["clusters"])
            if v is None:
                bad += 1
                continue
            verdicts[kk["key"]][j] = v
            n += 1
        info["decisions_read"][f"judge{j}"] = n
        info["decisions_missing"][f"judge{j}"] = miss
        info["decisions_with_an_unknown_label"][f"judge{j}"] = bad
    extras, judges = table.get("extras") or [], range(1, meta["judges"] + 1)
    tr, how_n = {}, {}
    disagree = {"candidates or other value": 0, "only whether empty is also right": 0}
    # with extras: the second truth, what became of each agreement the judges ruled on, and the counts of those pairs
    tr2, how2, agreed = {}, {}, {}
    x = {"pairs": 0, "by_field": {f: 0 for f in table["fields"]},
         "how": {"judges": 0, "judges-disagree": 0, "not-decided": 0}, "disagreements": dict.fromkeys(disagree, 0),
         "agreements_the_judges_overruled": {"all": 0, "by_field": {f: 0 for f in table["fields"]}, "of_them_in_part": 0}}
    for uid, p in table["pages"].items():
        if p["pending"]:
            continue
        for f in table["fields"]:
            k = A.key(uid, f)
            st = p["status"][f]
            if st == "agree":
                tr[k] = (distinct(p["values"][f][s] for s in table["sources"]), "agree", None)
            elif st == "agree-empty":
                tr[k] = (A.ABSENT, "agree-empty", None)
            else:
                tr[k], kind = ruling(f, [verdicts[k].get(j) for j in judges], pairs[k]["clusters"])
                if kind:
                    disagree[kind] += 1
            how_n[tr[k][1]] = how_n.get(tr[k][1], 0) + 1
            if not extras:
                continue
            tr2[k] = tr[k]
            if p["extra_status"][f] == "judge":  # settled by the three, judged only because of an extra
                tr2[k], kind = ruling(f, [verdicts[k].get(j) for j in judges], pairs[k]["clusters"])
                x["pairs"] += 1
                x["by_field"][f] += 1
                x["how"][tr2[k][1]] += 1
                if kind:
                    x["disagreements"][kind] += 1
                stands = None
                if tr2[k][0] is not None:  # overruled: the verdict makes at least one of the three wrong on this pair
                    n = sum(A.right(f, tr2[k][0], p["values"][f][s], p["sku_alts"].get(s)) for s in table["sources"])
                    stands = n == len(table["sources"])
                    o = x["agreements_the_judges_overruled"]
                    o["all"] += not stands
                    o["by_field"][f] += not stands
                    o["of_them_in_part"] += 0 < n < len(table["sources"])
                agreed[k] = {"agreed": st, "agreement": tr[k][0], "agreement_stands": stands}
            how2[tr2[k][1]] = how2.get(tr2[k][1], 0) + 1
    info.update({"pairs": len(tr), "how": how_n, "disagreements": disagree,
                 "left_out_by_field": {f: sum(1 for k, v in tr.items() if v[0] is None and k.split("|")[1] == f)
                                       for f in table["fields"]}})
    second = None
    if extras:
        info["judged_only_for_an_extra"] = x
        second = {"truth": tr2, "agreed": agreed,
                  "info": {"pairs": len(tr2), "how": how2,
                           "disagreements": {k: n + x["disagreements"][k] for k, n in disagree.items()},
                           "left_out_by_field": {f: sum(1 for k, v in tr2.items() if v[0] is None and k.split("|")[1] == f)
                                                 for f in table["fields"]}}}
    return table, tr, info, second


def october_shape(table, failed):
    """The table as analyze_bc.acc reads it, the extras beside the three sources. failed="skip": a page a source failed
    is left out of that source's score; failed="wrong": the source stands as an answer with every field empty (wrong
    wherever the truth has a value)."""
    out = {}
    for uid, p in table["pages"].items():
        if p["pending"]:
            continue
        row = {}
        for s in table["sources"] + (table.get("extras") or []):
            if p["answered"][s]:
                row[s] = {"ok": True, "norm": {**{f: p["values"][f][s] for f in table["fields"]},
                                               "_sku_alts": p["sku_alts"].get(s) or []}}
            elif failed == "wrong":
                row[s] = {"ok": True, "norm": {**{f: None for f in table["fields"]}, "_sku_alts": []}}
            else:
                row[s] = {"ok": False, "norm": None}
        out[uid] = {"item": {"page_type": PT, "url": p["url"]}, "row": row}
    return out


def rjp(c, j, un=None):
    e = {"right": c, "judged": j, "pct": A.pct(c, j)}
    if un is not None:
        e["left_out"] = un
    return e


def gate_verdict(scores, ours, provs, fields):
    """PREREG: values right of values judged, all fields together, at or above both providers; and no field more than
    two points under the better provider. Exact fractions, not rounded percentages."""
    def fr(e):
        return Fraction(e["right"], e["judged"]) if e["judged"] else None

    def p2(x):
        return None if x is None else round(float(100 * x), 2)

    o = fr(scores[ours]["all"])
    pv = {p: fr(scores[p]["all"]) for p in provs}
    readable = o is not None and all(v is not None for v in pv.values())
    overall = bool(readable and all(o >= v for v in pv.values()))
    under, not_comparable = [], []
    for f in fields:
        of = fr(scores[ours]["by_field"][f])
        pf = {p: fr(scores[p]["by_field"][f]) for p in provs}
        pf = {p: v for p, v in pf.items() if v is not None}
        if of is None or not pf:
            not_comparable.append(f)
            continue
        best = max(pf, key=lambda p: pf[p])
        gap = 100 * (pf[best] - of)
        if gap > 2:
            under.append({"field": f, "ours_pct": p2(of), "better_provider": best, "better_pct": p2(pf[best]),
                          "points_under": round(float(gap), 2)})
    return {"rule": "values right of values judged, all fields together, at or above both providers; and no field "
                    "more than two points under the better provider",
            "overall_pct": {ours: p2(o), **{p: p2(v) for p, v in pv.items()}},
            "at_or_above_both_providers": overall if readable else None,
            "fields_more_than_two_points_under": under, "fields_not_comparable": not_comparable,
            "passes": bool(readable and overall and not under) if readable else None}


MAIN_TRUTH_FOR_AN_EXTRA = ("the truth of the main block. On a pair the three sources agreed on, an extra is right when "
                           "its value is the same as one of the three agreed forms (agreed empty: when it is empty "
                           "too). What the judges ruled on such a pair is not used here: the second reading uses it.")
SECOND_READING = ("information: the gate verdict is the main block's. The main truth, except that on the pairs judged "
                  "only because of an extra the judges' agreed verdict replaces the three-way agreement (judges disagree "
                  "or not decided: the pair is left out for every source).")


def score_pack(pack, failed="skip"):
    """-> (scores, the main truth, the second truth or None without extras). failed: how a page a source failed counts,
    "skip" (left out of that source's values: the pass rule's reading) or "wrong"; the other one is saved beside it."""
    table, tr, info, second = truths(pack)
    sources, fields, ours = table["sources"], table["fields"], table["ours_name"]
    extras, provs = table.get("extras") or [], [s for s in sources if s != ours]
    done = [u for u, p in table["pages"].items() if not p["pending"]]
    shops = {}
    for u in done:
        shops.setdefault(table["pages"][u]["shop"], set()).add(u)
    tbl = october_shape(table, failed)
    other = october_shape(table, "skip" if failed == "wrong" else "wrong")
    alt = "all_failed_pages_left_out" if failed == "wrong" else "all_failed_pages_wrong"

    def entry(s, truth, by_shop=False):
        e = {"pages_answered": sum(1 for u in done if table["pages"][u]["answered"][s]),
             "pages_failed": sum(1 for u in done if not table["pages"][u]["answered"][s]),
             "all": rjp(*A.acc(tbl, truth, s, PT)),
             alt: rjp(*A.acc(other, truth, s, PT)),
             "by_field": {f: rjp(*A.acc(tbl, truth, s, PT, None, [f])[:2]) for f in fields}}
        if by_shop:
            e["by_shop"] = {}
            for shop, us in sorted(shops.items()):
                e["by_shop"][shop] = {"pages": len(us),
                                      "pages_answered": sum(1 for u in us if table["pages"][u]["answered"][s]),
                                      **rjp(*A.acc(tbl, truth, s, PT, us)[:2])}
        return e

    def waiting_for(how):
        why = []
        if how.get("not-decided"):
            why.append(f"{how['not-decided']} pairs not decided by every judge")
        if table["pages_waiting"]:
            why.append(f"{table['pages_waiting']} pages without a provider line")
        return why

    out = {"made": time.strftime("%Y-%m-%d %H:%M:%S"), "pack": os.path.abspath(pack), "ours": ours,
           "failed_pages": failed, "pages": len(done), "pages_waiting": table["pages_waiting"],
           "set_notes": SET_NOTES, "truth": info, "sources": {s: entry(s, tr, True) for s in sources}}
    out["gate"] = gate_verdict(out["sources"], ours, provs, fields)
    out["gate"]["provisional_because"] = waiting_for(info["how"])
    truth_out = {k: {"how": how, "truth": tv} for k, (tv, how, _) in tr.items()}
    if not extras:
        return out, truth_out, None
    # the extras: nothing above this line looks at them, nothing below changes it
    tr2 = second["truth"]

    def one_form_only(s):
        """Agreed pairs where the table says this extra differs (not the same, both ways, as every one of the three) and
        the main truth still has it right (the same as one agreed form, or by one of its other product codes)."""
        n = 0
        for u in done:
            p = table["pages"][u]
            for f in fields:
                v, agreed = p["values"][f][s], [p["values"][f][m] for m in sources]
                if p["status"][f] == "agree" and v is not None and differs(f, "agree", agreed, v):
                    n += A.right(f, tr[A.key(u, f)][0], v, p["sku_alts"].get(s))
        return n

    out["extras"] = extras
    out["extras_on_the_main_truth"] = {"read_as": MAIN_TRUTH_FOR_AN_EXTRA, "sources": {s: entry(s, tr) for s in extras},
                                       "right_though_the_table_says_it_differs": {s: one_form_only(s) for s in extras}}
    srcs2 = {s: entry(s, tr2) for s in sources + extras}
    out["every_difference_judged"] = {"read_as": SECOND_READING, "truth": second["info"], "sources": srcs2, "gate": {}}
    for s in [ours] + extras:  # the same rule, for ours and for each extra against the providers
        out["every_difference_judged"]["gate"][s] = {**gate_verdict(srcs2, s, provs, fields),
                                                     "provisional_because": waiting_for(second["info"]["how"])}
    truth2_out = {k: {"how": how, "truth": tv, **second["agreed"].get(k, {})} for k, (tv, how, _) in tr2.items()}
    return out, truth_out, truth2_out


def print_scores(out):
    t, ours = out["truth"], out["ours"]
    h = t["how"]
    print(f"{out['pages']} pages, {t['pairs']} pairs: same value {h.get('agree', 0)}, all empty {h.get('agree-empty', 0)}, "
          f"judges agree {h.get('judges', 0)}, judges disagree (left out for every source) {h.get('judges-disagree', 0)}, "
          f"not decided yet {h.get('not-decided', 0)}")
    print(f"  disagreements: {t['disagreements']}; left out by field: "
          + ", ".join(f"{f} {n}" for f, n in t["left_out_by_field"].items() if n))
    print(f"  decisions read {t['decisions_read']}, missing {t['decisions_missing']}, with an unknown label "
          f"{t['decisions_with_an_unknown_label']}")
    alt = "all_failed_pages_left_out" if out["failed_pages"] == "wrong" else "all_failed_pages_wrong"
    names = list(out["sources"])
    w = max(14, max(len(s) for s in names) + 2)
    cw = max(22, w)
    print(f"a failed page counts as: {out['failed_pages']}")
    print(f"{'source':<{w}}{'answered':>10}{'right/judged':>15}{'pct':>7}   {alt.replace('all_', '').replace('_', ' ')}")
    for s, e in out["sources"].items():
        a, b = e["all"], e[alt]
        print(f"{s:<{w}}{e['pages_answered']:>5}/{out['pages']:<4}{a['right']:>8}/{a['judged']:<6}{str(a['pct']):>7}   "
              f"{b['right']}/{b['judged']} {b['pct']}")

    def cell(c):
        return f"{str(c['pct']) + ' ' + str(c['right']) + '/' + str(c['judged']):>{cw}}"

    print(f"{'by field':<16}" + "".join(f"{s:>{cw}}" for s in names))
    for f in next(iter(out["sources"].values()))["by_field"]:
        print(f"{f:<16}" + "".join(cell(out["sources"][s]["by_field"][f]) for s in names))
    print(f"{'by shop':<34}{'pages':>6}" + "".join(f"{s:>{cw}}" for s in names))
    for shop in out["sources"][ours]["by_shop"]:
        cells = [out["sources"][s]["by_shop"][shop] for s in names]
        print(f"{str(shop)[:33]:<34}{cells[0]['pages']:>6}" + "".join(cell(c) for c in cells))
    g = out["gate"]
    print("gate: " + g["rule"])
    print("  all fields together: " + ", ".join(f"{s} {p}%" for s, p in g["overall_pct"].items())
          + f" -> at or above both providers: {g['at_or_above_both_providers']}")
    if g["fields_more_than_two_points_under"]:
        for u in g["fields_more_than_two_points_under"]:
            print(f"  {u['field']}: {ours} {u['ours_pct']}% is {u['points_under']} points under {u['better_provider']} "
                  f"{u['better_pct']}%")
    else:
        print("  no field more than two points under the better provider")
    if g["fields_not_comparable"]:
        print("  not comparable (nothing judged for ours or for both providers): " + ", ".join(g["fields_not_comparable"]))
    word = {True: "PASSES", False: "DOES NOT PASS", None: "CANNOT BE READ (a source has nothing judged)"}[g["passes"]]
    if g["provisional_because"]:
        print(f"  => NOT FINAL ({'; '.join(g['provisional_because'])}); on what is settled so far: {ours} {word}")
    else:
        print(f"  => {ours} {word}")
    print("  known skews of this set: " + "; ".join(out["set_notes"]))
    if out.get("extras"):
        print_extras(out)


def print_sources(srcs, pages, failed):
    """The all-fields lines and the by-field lines of {source: its scores}, laid out as in the main block."""
    alt = "all_failed_pages_left_out" if failed == "wrong" else "all_failed_pages_wrong"
    names = list(srcs)
    w = max(14, max(len(s) for s in names) + 2)
    cw = max(22, w)
    print(f"{'source':<{w}}{'answered':>10}{'right/judged':>15}{'pct':>7}   {alt.replace('all_', '').replace('_', ' ')}")
    for s, e in srcs.items():
        a, b = e["all"], e[alt]
        print(f"{s:<{w}}{e['pages_answered']:>5}/{pages:<4}{a['right']:>8}/{a['judged']:<6}{str(a['pct']):>7}   "
              f"{b['right']}/{b['judged']} {b['pct']}")
    print(f"{'by field':<16}" + "".join(f"{s:>{cw}}" for s in names))
    for f in next(iter(srcs.values()))["by_field"]:
        cells = [srcs[s]["by_field"][f] for s in names]
        print(f"{f:<16}" + "".join(f"{str(c['pct']) + ' ' + str(c['right']) + '/' + str(c['judged']):>{cw}}"
                                   for c in cells))


def print_extras(out):
    """After the main block: the extras on the main truth, the agreements the judges ruled on, the second reading."""
    def some(by_field):
        return ", ".join(f"{f} {n}" for f, n in by_field.items() if n) or "none"

    print(f"==== extras ({', '.join(out['extras'])}): information, the gate verdict is the one above ====")
    m = out["extras_on_the_main_truth"]
    print("EXTRAS ON THE MAIN TRUTH: " + m["read_as"])
    print_sources(m["sources"], out["pages"], out["failed_pages"])
    print("  right here although the table says the extra differs (the same as one agreed form, not as every one of the "
          "three): " + ", ".join(f"{s} {n}" for s, n in m["right_though_the_table_says_it_differs"].items()))
    x = out["truth"]["judged_only_for_an_extra"]
    h, o = x["how"], x["agreements_the_judges_overruled"]
    print(f"PAIRS JUDGED ONLY BECAUSE OF AN EXTRA: {x['pairs']} ({some(x['by_field'])}): judges agree {h['judges']}, "
          f"judges disagree {h['judges-disagree']}, not decided yet {h['not-decided']}")
    print(f"  agreements the judges overruled (their verdict makes at least one of the three sources wrong): {o['all']} of "
          f"the {h['judges']} they agree on ({some(o['by_field'])}); {o['of_them_in_part']} of them only in part")
    r = out["every_difference_judged"]
    t, h = r["truth"], r["truth"]["how"]
    print("SECOND READING, EVERY DIFFERENCE JUDGED: " + r["read_as"])
    print(f"  {t['pairs']} pairs: same value {h.get('agree', 0)}, all empty {h.get('agree-empty', 0)}, judges agree "
          f"{h.get('judges', 0)}, judges disagree (left out for every source) {h.get('judges-disagree', 0)}, not decided "
          f"yet {h.get('not-decided', 0)}; left out by field: {some(t['left_out_by_field'])}")
    print_sources(r["sources"], out["pages"], out["failed_pages"])
    print("  the rule on the second reading, for ours and for each extra against the providers:")
    for s, g in r["gate"].items():
        print(f"  {s}: all fields together " + ", ".join(f"{n} {p}%" for n, p in g["overall_pct"].items())
              + f" -> at or above both providers: {g['at_or_above_both_providers']}")
        for u in g["fields_more_than_two_points_under"]:
            print(f"    {u['field']}: {s} {u['ours_pct']}% is {u['points_under']} points under {u['better_provider']} "
                  f"{u['better_pct']}%")
        if not g["fields_more_than_two_points_under"]:
            print("    no field more than two points under the better provider")
        if g["fields_not_comparable"]:
            print(f"    not comparable (nothing judged for {s} or for both providers): "
                  + ", ".join(g["fields_not_comparable"]))
        word = {True: "PASSES", False: "DOES NOT PASS", None: "CANNOT BE READ (a source has nothing judged)"}[g["passes"]]
        if g["provisional_because"]:
            print(f"    => NOT FINAL ({'; '.join(g['provisional_because'])}); on the second reading, so far: {s} {word}")
        else:
            print(f"    => on the second reading: {s} {word}")


def cmd_score(a):
    out, truth_out, truth2_out = score_pack(a.pack, a.failed_pages)
    path = a.out or os.path.join(os.path.dirname(os.path.abspath(a.pack)), "scores.json")
    ctlib.save_json(path, out)
    ctlib.save_json(re.sub(r"\.json$", "", path) + ".truth.json", truth_out)
    if truth2_out is not None:  # with extras: the second truth, every pair, in a file of its own
        ctlib.save_json(re.sub(r"\.json$", "", path) + ".truth_every_difference.json", truth2_out)
    print_scores(out)
    # PREREG's "left out" is about pages a PROVIDER did not answer. A page one of OUR models failed must not vanish
    # from its score: say so loudly; the "failed pages wrong" figures are then the ones to read for that model.
    mine = {out["ours"]: out["sources"][out["ours"]].get("pages_failed", 0)}
    for block in ("extras_on_the_main_truth",):
        for n, e in ((out.get(block) or {}).get("sources") or {}).items():
            mine[n] = e.get("pages_failed", 0)
    lost = {n: k for n, k in mine.items() if k}
    if lost and a.failed_pages == "skip":
        print(f"WARNING: pages OUR OWN model failed are left out under this reading: {lost}. For these models read the "
              f"'failed pages wrong' figures (or run score --failed-pages wrong).")
    print(f"-> {path}")


# ---------------------------------------------------------------- selftest

def selftest():
    root = tempfile.mkdtemp(prefix="gate_score_selftest_")
    try:
        _selftest(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _selftest(root):
    gate, prov_html = os.path.join(root, "gate"), os.path.join(root, "prov_html")
    os.makedirs(os.path.join(gate, "html"))
    os.makedirs(os.path.join(gate, "ours"))
    os.makedirs(os.path.join(prov_html, "scrapfly"))
    with open(os.path.join(gate, "PREREG.md"), "w", encoding="utf-8") as f:
        f.write("Rules fixed now: " + "; ".join(f"({i + 1}) {r}" for i, r in enumerate(PREREG_RULES)) + ".\n")
    jp = "\u6728\u306e\u68da"  # a title that is not Latin, on a page stored in EUC-JP
    html = {
        "s01-1": "<html><head><title>Blue Kettle</title><script>var x = 'SECRET_IN_SCRIPT';</script></head><body>"
                 "<h1>Blue Kettle 1.7L</h1><p>49,90 &euro;</p><table><tr><td>Code</td><td>ABC-123</td></tr></table></body></html>",
        "s01-2": "<html><body><h1>Garden Hose 20 m</h1><div>20.00</div></body></html>",
        "s01-3": "<html><body><h1>Steel Pan 28 cm</h1>" + "<p>long page filler text</p>" * 4000 + "</body></html>",
        "s02-1": f"<html><head><meta charset='euc-jp'></head><body><h1>{jp} Oak Shelf</h1></body></html>",
        "s02-2": "<html><body><h1>Pine Table</h1></body></html>",
    }
    shop = {"s01": "alpha.example", "s02": "beta.example"}
    pages = []
    for uid, h in html.items():
        enc = "euc-jp" if uid == "s02-1" else "utf-8"
        with gzip.open(os.path.join(gate, "html", uid + ".html.gz"), "wb") as f:
            f.write(h.encode(enc))
        pages.append({"uid": uid, "url": f"https://{shop[uid[:3]]}/p/{uid}", "domain": shop[uid[:3]], "gid": uid[:3],
                      "ctype": f"text/html; charset={enc}"})
    with gzip.open(os.path.join(prov_html, "scrapfly", "s01-1.html.gz"), "wb") as f:
        f.write(b"<html><body><h1>Blue Kettle 1.7L</h1><p>provider copy</p></body></html>")
    with open(os.path.join(gate, "pages.jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(p) + "\n" for p in pages))
    tasks = os.path.join(gate, "ours", "tasks_gate.jsonl")
    with open(tasks, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps({"uid": p["uid"], "url": p["url"], "site": p["domain"], "raw": "x", "truth": {}}) + "\n"
                        for p in pages))

    def rec(title=None, price=None, currency=None, original_price=None, in_stock=None, brand=None, sku=None, rating=None,
            review_count=None, **more):
        return {"title": title, "price": price, "currency": currency, "original_price": original_price,
                "in_stock": in_stock, "brand": brand, "sku": sku, "rating": rating, "review_count": review_count, **more}

    ours = {
        "s01-1": rec("Blue Kettle 1.7L", 49.9, "EUR", None, True, "Acme", "ABC-123", None, 0),
        "s01-2": rec("Garden Hose 20 m", 20, "USD", None, True, None, None, 4.5, 12),
        "s01-3": rec("Steel Pan 28 cm", 35, "$", None, True, "Acme"),
        "s02-1": rec("Oak Shelf", 80, "EUR", None, False, rating=3.0),
        "s02-2": rec("Pine Table", 120, "EUR", None, True),
    }
    scrapfly = {
        "s01-1": rec("blue kettle 1.7l", "49,90", "\u20ac", None, "InStock", "ACME", "9991234567890", None, None,
                     sku_alts=["9991234567890"]),
        "s01-2": rec("Garden Hose 20 m", 20.0, "$", None, "in stock", None, None, 4.5, 15),
        "s01-3": rec("Steel Pan 28 cm", 35, "USD", None, "InStock"),
        "s02-1": rec("Oak Shelf", 80, "EUR", None, "OutOfStock", rating=4.0),
        "s02-2": rec("Pine Table", 120, "EUR", None, "InStock"),
    }
    firecrawl = {
        "s01-1": rec("Blue Kettle 1.7L | Alpha Shop", 49.9, "EUR", 0, True, "Acme", "ZZZ-9", 0, "0"),
        "s01-2": rec("Garden Hose 20 m", 25, "USD", 30, True, "", None, 4.8, None),
        "s02-1": rec("Oak Shelf", 80, "EUR", None, False, rating=4),
        "s02-2": rec("Pine Table", 120, "EUR", None, True),
    }
    preds = os.path.join(root, "ours_preds.jsonl")
    with open(preds, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps({"url": p["url"], "pred": {"fields": ours[p["uid"]], "ms": 10}}) + "\n" for p in pages))
    results = os.path.join(root, "results.jsonl")

    def line(prov, uid, data, ok=True, http=200):
        return json.dumps({"provider": prov, "uid": uid, "ok": ok, "http": http, "data": data or {}}) + "\n"

    with open(results, "w", encoding="utf-8") as f:
        for uid, d in scrapfly.items():
            f.write(line("scrapfly", uid, d))
        f.write(line("firecrawl", "s01-1", firecrawl["s01-1"]))
        f.write(line("firecrawl", "s01-2", firecrawl["s01-2"]))
        f.write(line("firecrawl", "s01-3", None, ok=False, http=500))  # a provider that failed a page
        f.write(line("firecrawl", "s02-1", firecrawl["s02-1"]))

    # run 1: one page has no Firecrawl line yet -> it waits, and pack refuses
    t1 = build_table(gate, tasks, results, preds, "ours")
    assert (t1["pages_complete"], t1["pages_waiting"]) == (4, 1), t1["pages_waiting"]
    assert t1["pages"]["s02-2"]["pending"] and t1["pages"]["s02-2"]["waiting_for"] == ["firecrawl"]
    assert t1["per_source"]["firecrawl"] == {"lines": 4, "answered": 3, "failed": 1, "no_line_yet": 1}
    try:
        make_pack(t1, os.path.join(root, "pack0"), 2, 1, gate, prov_html)
        raise AssertionError("pack must refuse while a page waits")
    except SystemExit as e:
        assert "wait" in str(e)
    # run 2: the line arrives after a failed first try (the latest line counts)
    with open(results, "a", encoding="utf-8") as f:
        f.write(line("firecrawl", "s02-2", None, ok=False, http=500))
        f.write(line("firecrawl", "s02-2", firecrawl["s02-2"]))
    table = build_table(gate, tasks, results, preds, "ours")
    st = {u: p["status"] for u, p in table["pages"].items()}
    assert table["pages_waiting"] == 0 and table["pages"]["s02-2"]["answered"]["firecrawl"] is True
    assert table["counts"]["all"] == {"agree": 16, "agree-empty": 14, "judge": 15}, table["counts"]["all"]
    assert st["s01-1"]["original_price"] == "agree-empty" and st["s01-1"]["rating"] == "agree-empty"  # agreement on empty
    assert st["s01-1"]["review_count"] == "agree-empty"       # 0, nothing and "0": a review count of 0 is empty
    assert table["pages"]["s01-1"]["values"]["review_count"] == {"ours": None, "scrapfly": None, "firecrawl": None}
    assert st["s01-1"]["title"] == st["s01-1"]["price"] == st["s01-1"]["currency"] == st["s01-1"]["in_stock"] == "agree"
    assert st["s01-1"]["sku"] == "judge" and st["s01-2"]["currency"] == "agree" and st["s02-1"]["in_stock"] == "agree"
    assert set(st["s01-3"].values()) == {"judge"}             # a failed page: every field goes to the judges
    assert table["pages"]["s01-3"]["answered"] == {"ours": True, "scrapfly": True, "firecrawl": False}
    assert table["counts"]["to_judge_on_pages_a_source_failed"] == 9 and table["pages_a_source_failed"] == 1
    assert [f for f, s in st["s01-2"].items() if s == "judge"] == ["price", "original_price", "rating", "review_count"]

    pack = os.path.join(root, "pack")
    meta = make_pack(table, pack, 2, 7, gate, prov_html)
    assert (meta["items_per_judge"], meta["pages_per_judge"], meta["copies_per_judge"]) == (15, 4, 5), meta
    keys = {j: ctlib.load_json(os.path.join(pack, "_keys", f"judge{j}.key.json")) for j in (1, 2)}
    assert sorted(v["key"] for v in keys[1].values()) == sorted(v["key"] for v in keys[2].values())  # every item, each judge
    for j in (1, 2):
        jd = os.path.join(pack, f"judge{j}")
        assert sorted(os.listdir(jd)) == ["JUDGE.md", "items.json", "pages"]
        raw = ctlib.read_text(os.path.join(jd, "items.json")) + ctlib.read_text(os.path.join(jd, "JUDGE.md"))
        assert not re.search(r"scrapfly|firecrawl|\bours\b|stored", raw, re.I), "a source name in a judge's folder"
        items = json.loads(ctlib.read_text(os.path.join(jd, "items.json")))
        for it in items:
            assert it["candidates"][-1] == {"label": "EMPTY", "value": None} and it["rules"][0].startswith("(1) ")
            assert [c["label"] for c in it["candidates"][:-1]] == [f"V{i + 1}" for i in range(len(it["candidates"]) - 1)]
            for c in it["page_copies"]:
                txt = ctlib.read_text(os.path.join(jd, c["text"]))
                assert len(txt) <= TEXT_MAX and os.path.exists(os.path.join(jd, c["html"]))
        by = {keys[j][it["id"]]["key"]: it for it in items}
        assert len(by["s01-1|sku"]["candidates"]) == 4 and len(by["s01-1|sku"]["page_copies"]) == 2
        assert len(by["s01-3|rating"]["candidates"]) == 1     # nobody gave a value: EMPTY is still a choice
        assert [c["value"] for c in by["s01-3|currency"]["candidates"]] == ["USD", None]  # "$" and USD: one group, shown as USD
        assert SHOWN_CURRENCY in by["s01-3|currency"]["rules"] and SHOWN_CURRENCY not in by["s01-3|title"]["rules"]
        assert any("review count of 0" in r for r in by["s01-2|review_count"]["rules"])
        assert any("selected or default variant" in r for r in by["s01-2|price"]["rules"])
        kettle = [ctlib.read_text(os.path.join(jd, c["text"])) for c in by["s01-1|sku"]["page_copies"]]
        assert any("Blue Kettle 1.7L\n49,90 \u20ac\nCode ABC-123" in t for t in kettle) and "SECRET_IN_SCRIPT" not in "".join(kettle)
        long_txt = ctlib.read_text(os.path.join(jd, by["s01-3|title"]["page_copies"][0]["text"]))
        assert len(long_txt) == TEXT_MAX and "cut at 60,000" in long_txt.split("\n")[0]
        shelf = by["s02-1|rating"]["page_copies"][0]
        assert jp in ctlib.read_text(os.path.join(jd, shelf["text"])) and jp in ctlib.read_text(os.path.join(jd, shelf["html"]))
        md = ctlib.read_text(os.path.join(jd, "JUDGE.md"))
        assert all(f"{i + 1}. {r}." in md for i, r in enumerate(PREREG_RULES)) and B.RULES in md

    dec = {1: {}, 2: {}}

    def decide(j, k, accept=(), empty=False, other=None):
        iid = next(i for i, v in keys[j].items() if v["key"] == k)
        right = [lab for lab, d in keys[j][iid]["labels"].items() if set(d["sources"]) & set(accept)]
        dec[j][iid] = {"right": right + (["EMPTY"] if empty else []), "other": other, "copy_used": "copy-1", "note": "selftest"}

    for j in (1, 2):
        decide(j, "s01-1|sku", accept=("ours", "scrapfly"))            # two accepted values
        decide(j, "s01-2|original_price", empty=True)
        decide(j, "s01-2|review_count", other=14 if j == 1 else "14")  # a right value no source gave
        for f in ("title", "price", "currency", "in_stock"):
            decide(j, f"s01-3|{f}", accept=("ours",))
        decide(j, "s01-3|brand", accept=("ours",), empty=True)
        for f in ("original_price", "sku", "rating", "review_count"):
            decide(j, f"s01-3|{f}", empty=(f != "sku"))                # sku: right [] and other null means EMPTY too
        decide(j, "s02-1|rating", accept=("scrapfly",))
    decide(1, "s01-2|price", accept=("ours",))                         # the judges disagree on this pair
    decide(2, "s01-2|price", accept=("firecrawl",))
    decide(1, "s01-2|rating", accept=("ours",))
    decide(2, "s01-2|rating", other="4.52")                            # written out, but it is the candidate 4.5
    for j in (1, 2):
        ctlib.save_json(os.path.join(pack, f"judge{j}", "decisions.json"), dec[j])

    out, tr, _ = score_pack(pack, "wrong")                              # the second line: a failed page counts wrong
    assert out["truth"]["how"] == {"agree": 16, "agree-empty": 14, "judges": 14, "judges-disagree": 1}, out["truth"]["how"]
    assert tr["s01-2|price"] == {"how": "judges-disagree", "truth": None} and out["truth"]["left_out_by_field"]["price"] == 1
    assert sorted(tr["s01-1|sku"]["truth"]) == ["9991234567890", "ABC-123"]
    assert tr["s01-2|rating"]["truth"] == [4.5] and tr["s01-2|review_count"]["truth"] == [14.0]
    assert tr["s01-2|original_price"]["truth"] == A.ABSENT and tr["s01-3|sku"]["truth"] == A.ABSENT
    assert tr["s01-3|brand"]["truth"] == ["Acme", A.ABSENT] and tr["s01-1|review_count"]["truth"] == A.ABSENT
    assert sorted(tr["s01-2|currency"]["truth"]) == ["$", "USD"] and tr["s02-1|in_stock"]["truth"] == [False]
    assert tr["s01-3|currency"]["truth"] == ["USD"]            # ours gave "$" there: right, as any dollar is in October's same()
    assert settle("currency", ["USD", "$", "CAD"]) == "judge"  # every two must be the same: "$" does not bridge USD and CAD
    s = out["sources"]
    got = {n: (s[n]["all"]["right"], s[n]["all"]["judged"], s[n]["all"]["left_out"]) for n in s}
    assert got == {"ours": (23, 25, 1), "scrapfly": (23, 24, 1), "firecrawl": (17, 25, 1)}, got
    assert (s["firecrawl"]["pages_answered"], s["firecrawl"]["pages_failed"]) == (4, 1)
    assert s["firecrawl"]["all_failed_pages_left_out"] == {"right": 17, "judged": 21, "pct": 81.0, "left_out": 1}
    assert s["ours"]["all_failed_pages_left_out"]["judged"] == 25
    bf = {n: {f: (e["right"], e["judged"]) for f, e in s[n]["by_field"].items()} for n in s}
    assert bf["ours"] == {"title": (5, 5), "price": (4, 4), "currency": (5, 5), "original_price": (0, 0), "in_stock": (5, 5),
                          "brand": (2, 2), "sku": (1, 1), "rating": (1, 2), "review_count": (0, 1)}, bf["ours"]
    assert bf["scrapfly"] == {"title": (5, 5), "price": (4, 4), "currency": (5, 5), "original_price": (0, 0),
                              "in_stock": (5, 5), "brand": (1, 1), "sku": (1, 1), "rating": (2, 2), "review_count": (0, 1)}
    assert bf["firecrawl"] == {"title": (4, 5), "price": (3, 4), "currency": (4, 5), "original_price": (0, 1),
                               "in_stock": (4, 5), "brand": (1, 1), "sku": (0, 1), "rating": (1, 2), "review_count": (0, 1)}
    assert s["ours"]["by_shop"]["alpha.example"] == {"pages": 3, "pages_answered": 3, "right": 15, "judged": 16, "pct": 93.8}
    assert s["firecrawl"]["by_shop"]["alpha.example"]["pages_answered"] == 2
    assert s["ours"]["by_shop"]["beta.example"] == {"pages": 2, "pages_answered": 2, "right": 8, "judged": 9, "pct": 88.9}
    g = out["gate"]
    assert g["at_or_above_both_providers"] is False and g["passes"] is False and g["provisional_because"] == []
    assert [u["field"] for u in g["fields_more_than_two_points_under"]] == ["rating"]
    assert g["fields_more_than_two_points_under"][0]["points_under"] == 50.0 and g["fields_not_comparable"] == ["original_price"]
    skip, _, _ = score_pack(pack, "skip")                               # October's reading of a failed page
    assert skip["sources"]["firecrawl"]["all"] == {"right": 17, "judged": 21, "pct": 81.0, "left_out": 1}
    assert skip["sources"]["firecrawl"]["all_failed_pages_wrong"]["judged"] == 25
    dflt, _, second = score_pack(pack)                                  # the default: the reading the pass rule uses
    assert dflt["failed_pages"] == "skip" and parser().parse_args(["score", "p"]).failed_pages == "skip"
    assert {k: v for k, v in dflt.items() if k != "made"} == {k: v for k, v in skip.items() if k != "made"}
    assert skip["gate"]["overall_pct"] == {"ours": 92.0, "scrapfly": 95.83, "firecrawl": 80.95} and skip["gate"]["passes"] is False
    assert out["gate"]["overall_pct"] == {"ours": 92.0, "scrapfly": 95.83, "firecrawl": 68.0}  # the failed page counted wrong
    assert {f: (e["right"], e["judged"]) for f, e in skip["sources"]["firecrawl"]["by_field"].items()} == {
        "title": (4, 4), "price": (3, 3), "currency": (4, 4), "original_price": (0, 1), "in_stock": (4, 4), "brand": (1, 1),
        "sku": (0, 1), "rating": (1, 2), "review_count": (0, 1)}                # the failed page is in no field's count
    assert [u["field"] for u in skip["gate"]["fields_more_than_two_points_under"]] == ["rating"]
    assert skip["gate"]["fields_not_comparable"] == ["original_price"] and skip["sources"]["ours"]["all"] == out["sources"]["ours"]["all"]
    # without an extra: the keys the outputs always had, and no line about extras
    assert second is None and not {"extras", "extras_on_the_main_truth", "every_difference_judged"} & set(out)
    assert "extras" not in table and "extra_status" not in table["pages"]["s01-1"] and "judged_only_for_an_extra" not in out["truth"]
    assert "to_judge_only_for_an_extra" not in table["counts"] and "items_only_for_an_extra" not in meta

    def shown(fn, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fn(*args)
        return buf.getvalue()

    plain = shown(print_table, table) + shown(print_scores, skip)
    assert "extra" not in plain.lower() and "a failed page counts as: skip\n" in plain and "  => ours DOES NOT PASS\n" in plain

    # the judges differ only on whether empty is also right; a decision is missing; a label that does not exist
    d2 = dict(dec[2])
    brand = next(i for i, v in keys[2].items() if v["key"] == "s01-3|brand")
    d2[brand] = {**d2[brand], "right": [x for x in d2[brand]["right"] if x != "EMPTY"]}
    del d2[next(i for i, v in keys[2].items() if v["key"] == "s02-1|rating")]
    d2[next(i for i, v in keys[2].items() if v["key"] == "s01-1|sku")] = {"right": ["V9"], "other": None}
    ctlib.save_json(os.path.join(pack, "judge2", "decisions.json"), d2)
    out2, tr2, _ = score_pack(pack, "wrong")
    assert out2["truth"]["how"] == {"agree": 16, "agree-empty": 14, "judges": 11, "judges-disagree": 2, "not-decided": 2}
    assert out2["truth"]["disagreements"] == {"candidates or other value": 1, "only whether empty is also right": 1}
    assert out2["truth"]["decisions_missing"]["judge2"] == 1 and out2["truth"]["decisions_with_an_unknown_label"]["judge2"] == 1
    assert tr2["s01-3|brand"]["truth"] is None and out2["gate"]["provisional_because"] == ["2 pairs not decided by every judge"]
    assert out2["sources"]["ours"]["all"] == {"right": 21, "judged": 22, "pct": 95.5, "left_out": 4}

    # the verdict rule on its own: a tie passes, exactly two points under passes, more than two does not
    def src(r, j, **fields):
        return {"all": {"right": r, "judged": j}, "by_field": {f: {"right": a, "judged": b} for f, (a, b) in fields.items()}}
    ok = gate_verdict({"ours": src(180, 200, title=(98, 100), price=(82, 100)), "scrapfly": src(180, 200, title=(100, 100), price=(80, 100)),
                       "firecrawl": src(170, 200, title=(90, 100), price=(80, 100))}, "ours", PROVIDERS, ["title", "price"])
    assert ok["passes"] is True and ok["at_or_above_both_providers"] is True and not ok["fields_more_than_two_points_under"]
    no = gate_verdict({"ours": src(181, 200, title=(979, 1000), price=(83, 100)), "scrapfly": src(180, 200, title=(1000, 1000), price=(80, 100)),
                       "firecrawl": src(170, 200, title=(900, 1000), price=(80, 100))}, "ours", PROVIDERS, ["title", "price"])
    assert no["passes"] is False and no["at_or_above_both_providers"] is True
    assert [(u["field"], u["points_under"], u["better_provider"]) for u in no["fields_more_than_two_points_under"]] == [("title", 2.1, "scrapfly")]
    low = gate_verdict({"ours": src(179, 200, title=(100, 100)), "scrapfly": src(180, 200, title=(100, 100)),
                        "firecrawl": src(170, 200, title=(90, 100))}, "ours", PROVIDERS, ["title"])
    assert low["passes"] is False and low["at_or_above_both_providers"] is False
    none = gate_verdict({"ours": src(10, 10, title=(10, 10)), "scrapfly": src(0, 0, title=(0, 0)),
                         "firecrawl": src(9, 10, title=(9, 10))}, "ours", PROVIDERS, ["title"])
    assert none["passes"] is None

    # ---- extras: two further models of ours beside the three sources, through the commands (every path given)
    def preds_file(fname, answers):
        path = os.path.join(root, fname)
        with open(path, "w", encoding="utf-8") as f:
            for p in pages:
                a = answers[p["uid"]]
                f.write(json.dumps({"url": p["url"], "pred": {"error": "timeout"} if a is None else {"fields": a, "ms": 10}}) + "\n")
        return path

    modelx = {
        "s01-1": rec("Blue Kettle 1.7L", 49.9, "EUR", None, True, None, "KET-17"),    # (a) agreed values, no brand; (d) own code
        "s01-2": rec("Garden Hose 20 m", 20, "$", None, True, None, None, 4.5, 12),    # (a) "$" beside an agreed USD, "$", USD
        "s01-3": rec("Steel Pan 28 cm", 35, "USD", None, True, "Acme"),
        "s02-1": rec("Oak Shelf", 85, "EUR", None, True, "Oakline", None, 4.0),        # (b) price, (c) in_stock, (g) brand
        "s02-2": None,                                                                # (e) it failed this page
    }
    modely = {                                                                        # (f) a second extra at once
        "s01-1": rec("Blue Kettle 1.7L", 49.9, "EUR", None, True, "Acme", "zzz9", sku_alts=["ABC-123"]),  # (a) all agreed
        "s01-2": rec("Garden Hose 20 m", 20, "CAD", None, None, None, None, 4.5),      # CAD is "$" but not USD; no in_stock
        "s01-3": rec("Steel Pan 28 cm", 35, "USD", None, True),
        "s02-1": rec("Walnut Bookcase", 80, "EUR", None, True, None, "OS-80", 3.0, 7),
        "s02-2": rec("Pine Table", 120, "EUR", None, True),
    }
    xp, yp = preds_file("modelx_preds.jsonl", modelx), preds_file("modely_preds.jsonl", modely)
    assert parse_extras([f"modelx={xp}", f" modely = {yp}"]) == [("modelx", xp), ("modely", yp)]
    assert parser().parse_args(["table", "--ours", "o", "--extra", "a=b", "--extra", "c=d"]).extra == ["a=b", "c=d"]
    with open(os.path.join(root, "short_preds.jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(ctlib.read_text(xp).splitlines(keepends=True)[:4]))
    for bad, why in (([("scrapfly", xp)], "name of its own"), ([("ours", xp)], "name of its own"), ([("", xp)], "name of its own"),
                     ([("modelx", xp), ("modelx", yp)], "name of its own"),
                     ([("modelx", os.path.join(root, "short_preds.jsonl"))], "does not line up")):
        try:
            build_table(gate, tasks, results, preds, "ours", bad)
            raise AssertionError("an extra is checked like ours and needs a name of its own")
        except SystemExit as e:
            assert why in str(e), e
    try:
        parse_extras(["modelx"])
        raise AssertionError("--extra takes name=file")
    except SystemExit as e:
        assert "<name>=<preds.jsonl>" in str(e)

    xdir = os.path.join(root, "x")
    said = shown(cmd_table, argparse.Namespace(ours=preds, name="ours", extra=[f"modelx={xp}", f"modely={yp}"], gate=gate,
                                               tasks=None, results=results, out_dir=xdir))
    xt = ctlib.load_json(os.path.join(xdir, "table.json"))
    assert xt["extras"] == ["modelx", "modely"] and xt["sources"] == table["sources"] and xt["counts"]["all"] == table["counts"]["all"]
    assert xt["counts"]["by_field"] == table["counts"]["by_field"] and {u: p["status"] for u, p in xt["pages"].items()} == st
    assert (xt["pages_a_source_failed"], xt["pages_an_extra_failed"], xt["counts"]["pages_with_pairs_to_judge"]) == (1, 1, 4)
    xs = {u: p["extra_status"] for u, p in xt["pages"].items()}
    assert set(xs["s01-3"].values()) == {"-"} and xs["s02-1"]["rating"] == "-"   # going to the judges anyway
    assert xs["s01-1"] == {"title": "same", "price": "same", "currency": "same", "original_price": "same", "in_stock": "same",
                           "brand": "judge", "sku": "-", "rating": "same", "review_count": "same"}  # (a); an empty beside "Acme"
    agreed_usd = [xt["pages"]["s01-2"]["values"]["currency"][s] for s in table["sources"]]
    assert agreed_usd == ["USD", "$", "USD"] and not differs("currency", "agree", agreed_usd, "$")  # (a) modelx's "$"
    assert differs("currency", "agree", agreed_usd, "CAD") and differs("currency", "agree", agreed_usd, None)  # not every one
    assert [f for f, s in xs["s01-2"].items() if s == "judge"] == ["currency", "in_stock"]  # CAD; an empty beside a value
    assert xs["s02-1"] == {"title": "judge", "price": "judge", "currency": "same", "original_price": "same", "in_stock": "judge",
                           "brand": "judge", "sku": "judge", "rating": "-", "review_count": "judge"}
    assert set(xs["s02-2"].values()) == {"judge"}                 # (e) an extra failed the page: all nine agreed pairs
    xc = xt["counts"]["to_judge_only_for_an_extra"]
    assert xc == {"by_field": {"title": 2, "price": 2, "currency": 2, "original_price": 1, "in_stock": 3, "brand": 3, "sku": 2,
                               "rating": 1, "review_count": 2},
                  "all": 18, "by_extra": {"modelx": 13, "modely": 6}, "on_pages_an_extra_failed": 9}, xc
    assert (xt["counts"]["items_for_the_judges"], xt["counts"]["pages_with_items"]) == (33, 5)
    assert xt["pages"]["s02-2"]["answered"] == {"ours": True, "scrapfly": True, "firecrawl": True, "modelx": False, "modely": True}
    assert xt["pages"]["s02-1"]["values"]["price"] == {"ours": 80.0, "scrapfly": 80.0, "firecrawl": 80.0, "modelx": 85.0, "modely": 80.0}
    assert xt["pages"]["s02-2"]["values"]["title"]["modelx"] is None and list(xt["pages"]["s02-2"]["sku_alts"]) == \
        ["ours", "scrapfly", "firecrawl", "modely"]
    assert xt["pages"]["s01-1"]["sku_alts"] == {"ours": [], "scrapfly": ["9991234567890"], "firecrawl": [], "modelx": [],
                                                "modely": ["ABC-123"]}
    assert xt["per_source"]["modelx"] == {"lines": 5, "answered": 4, "failed": 1, "no_line_yet": 0}
    assert xt["per_source"]["firecrawl"] == table["per_source"]["firecrawl"] and list(xt["extra_files"]) == ["modelx", "modely"]
    assert "to the judges only because of an extra: 18 pairs" in said and "items for the judges in all: 33 on 5 pages" in said
    assert all(ln in said.splitlines() for ln in shown(print_table, table).splitlines())  # the three sources' lines: unmoved

    xpack = os.path.join(xdir, "pack")
    said = shown(cmd_pack, argparse.Namespace(pack=xpack, judges=2, seed=7, table=os.path.join(xdir, "table.json"), gate=gate,
                                              provider_html=prov_html, partial=False))
    xmeta = ctlib.load_json(os.path.join(xpack, "_keys", "pack.json"))
    assert (xmeta["items_per_judge"], xmeta["pages_per_judge"], xmeta["copies_per_judge"]) == (33, 5, 6), xmeta
    assert xmeta["items_only_for_an_extra"] == 18 and "33 items on 5 pages" in said and "18 are there only because of an extra" in said
    xpairs = ctlib.load_json(os.path.join(xpack, "_keys", "pairs.json"))
    xkeys = {j: ctlib.load_json(os.path.join(xpack, "_keys", f"judge{j}.key.json")) for j in (1, 2)}
    assert sorted(xpairs) == sorted(A.key(u, f) for u, p in xt["pages"].items() for f in FIELDS
                                    if "judge" in (p["status"][f], p["extra_status"][f]))
    assert not {"s01-1|title", "s01-2|title", "s02-1|currency", "s02-1|original_price"} & set(xpairs)  # (a) no new item
    assert sorted(c["value"] for c in xpairs["s01-2|currency"]["clusters"].values()) == ["CAD", "USD"]  # "$" joins a named one
    assert xpairs["s02-2|title"]["failed"] == ["modelx"] and xpairs["s01-3|title"]["failed"] == ["firecrawl"]
    assert xpairs["s02-1|sku"]["empty"] == ["ours", "scrapfly", "firecrawl", "modelx"]
    assert xpairs["s01-1|brand"]["empty"] == ["modelx"] and len(xpairs["s01-1|brand"]["clusters"]) == 1
    assert sorted(c["sources"] for c in xpairs["s02-1|in_stock"]["clusters"].values()) == \
        [["firecrawl", "ours", "scrapfly"], ["modelx", "modely"]]
    assert sorted(c["sources"] for c in xpairs["s01-1|sku"]["clusters"].values()) == \
        [["firecrawl", "modely"], ["modelx"], ["ours"], ["scrapfly"]]  # (d) a candidate of its own on a pair judged anyway
    drawn = set()  # the form shown for a group one of the three is in is never an extra's (the three come first)
    for seed in range(1, 9):
        make_pack(xt, os.path.join(root, f"draw{seed}"), 2, seed, gate, prov_html)
        cl = ctlib.load_json(os.path.join(root, f"draw{seed}", "_keys", "pairs.json"))["s01-1|sku"]["clusters"]
        drawn |= {c["value"] for c in cl.values() if "firecrawl" in c["sources"]}
    assert drawn == {"ZZZ-9"}, drawn  # firecrawl's form; "zzz9" is the extra's
    for j in (1, 2):
        jd = os.path.join(xpack, f"judge{j}")
        assert sorted(os.listdir(jd)) == ["JUDGE.md", "items.json", "pages"]
        raw = ctlib.read_text(os.path.join(jd, "items.json")) + ctlib.read_text(os.path.join(jd, "JUDGE.md"))
        assert not re.search(r"scrapfly|firecrawl|\bours\b|stored|modelx|modely|\bextras?\b", raw, re.I), "a name in a judge's folder"
        items = json.loads(ctlib.read_text(os.path.join(jd, "items.json")))
        assert len(items) == 33 and [it["id"] for it in items] == [f"Q{n + 1:04}" for n in range(33)]
        assert {tuple(it) for it in items} == {("id", "page_type", "field", "definition", "url", "candidates", "rules",
                                                "page_copies")}        # an item that is there for an extra looks like any item
        by = {xkeys[j][it["id"]]["key"]: it for it in items}
        assert len(by["s01-1|sku"]["candidates"]) == 5 and len(by["s02-1|brand"]["candidates"]) == 2
        assert len(by["s02-2|rating"]["candidates"]) == 1 and len(by["s02-1|in_stock"]["candidates"]) == 3
        assert all(it["candidates"][-1] == {"label": "EMPTY", "value": None} for it in items)
        shelf = [xkeys[j][it["id"]]["key"].split("|")[1] for it in items if it["url"].endswith("/s02-1")]
        assert len(shelf) == 7 and shelf != [f for f in FIELDS if f in shelf]  # one shuffle for both kinds of item

    xdec = {1: {}, 2: {}}

    def xdecide(j, k, accept=(), empty=False, other=None):
        iid = next(i for i, v in xkeys[j].items() if v["key"] == k)
        right = [lab for lab, d in xkeys[j][iid]["labels"].items() if set(d["sources"]) & set(accept)]
        xdec[j][iid] = {"right": right + (["EMPTY"] if empty else []), "other": other, "copy_used": "copy-1", "note": "selftest"}

    for j in (1, 2):
        for iid, d in dec[j].items():      # the 15 pairs judged anyway: each judge rules as in the pack without extras
            k = keys[j][iid]["key"]
            accept = {s for lab in d["right"] if lab != "EMPTY" for s in keys[j][iid]["labels"][lab]["sources"]}
            xdecide(j, k, accept | ({"modelx"} if k == "s01-1|sku" else set()), "EMPTY" in d["right"], d["other"])  # (d)
        xdecide(j, "s02-1|title", accept=("ours",))        # (b) modely differs, the judges uphold the agreement
        xdecide(j, "s02-1|price", accept=("ours",))        # (b) modelx differs, upheld
        xdecide(j, "s02-1|in_stock", accept=("modelx",))   # (c) the judges rule for the extras
        xdecide(j, "s02-1|brand", accept=("modelx",))      # (g) an agreed empty, overruled by the extra's value
        xdecide(j, "s02-1|sku", empty=True)                # an agreed empty, upheld against modely's value
        xdecide(j, "s01-2|in_stock", accept=("ours",))     # modely gave nothing: the agreed value upheld
        xdecide(j, "s01-2|currency", accept=("ours",))     # USD upheld against modely's CAD
        xdecide(j, "s01-1|brand", empty=True)              # modelx gave nothing: the judges rule that empty is right
        for f in ("title", "price", "currency", "in_stock"):
            xdecide(j, f"s02-2|{f}", accept=("ours",))     # (e) the page modelx failed: every agreement upheld
        for f in ("original_price", "brand", "sku", "rating", "review_count"):
            xdecide(j, f"s02-2|{f}", empty=True)
    xdecide(1, "s02-1|review_count", accept=("modely",))   # the judges disagree on a pair judged only for an extra
    xdecide(2, "s02-1|review_count", empty=True)
    for j in (1, 2):
        ctlib.save_json(os.path.join(xpack, f"judge{j}", "decisions.json"), xdec[j])

    said = shown(cmd_score, parser().parse_args(["score", xpack]))     # the command's own defaults
    xo, xtr, xtr2 = (ctlib.load_json(os.path.join(xdir, n)) for n in
                     ("scores.json", "scores.truth.json", "scores.truth_every_difference.json"))
    xw, _, _ = score_pack(xpack, "wrong")
    three = ["ours", "scrapfly", "firecrawl"]
    # the main block and the gate verdict: what they are without the extras, in both readings
    assert xo["failed_pages"] == "skip" and list(xo["sources"]) == three and xo["sources"] == skip["sources"]
    assert xo["gate"] == skip["gate"] and xw["sources"] == out["sources"] and xw["gate"] == out["gate"]
    assert xo["truth"]["how"] == out["truth"]["how"] and xo["truth"]["left_out_by_field"] == out["truth"]["left_out_by_field"]
    assert xo["truth"]["disagreements"] == out["truth"]["disagreements"] and xo["truth"]["decisions_read"] == {"judge1": 33, "judge2": 33}
    assert {k: v for k, v in xtr.items() if k != "s01-1|sku"} == {k: v for k, v in tr.items() if k != "s01-1|sku"}
    assert sorted(xtr["s01-1|sku"]["truth"]) == ["9991234567890", "ABC-123", "KET-17"]  # (d) the extra's code, accepted

    def is_right(truth, k, s):
        p, f = xt["pages"][k.split("|")[0]], k.split("|")[1]
        return A.right(f, truth[k]["truth"], p["values"][f][s], p["sku_alts"].get(s))

    assert is_right(xtr, "s01-1|sku", "modelx") and not is_right(xtr, "s01-1|sku", "firecrawl")
    assert is_right(xtr, "s01-1|sku", "modely")  # firecrawl's code, not accepted: right by its other code, as in October
    # (b) the judges uphold the agreement: the extra wrong in both truths, the three right in both
    assert xtr2["s02-1|price"] == {"how": "judges", "truth": [80.0], "agreed": "agree", "agreement": [80.0], "agreement_stands": True}
    assert not is_right(xtr, "s02-1|price", "modelx") and not is_right(xtr2, "s02-1|price", "modelx")
    assert all(is_right(t, "s02-1|price", s) for t in (xtr, xtr2) for s in three + ["modely"])
    assert xtr2["s02-1|title"]["truth"] == ["Oak Shelf"] and xtr2["s02-1|title"]["agreement_stands"] is True
    assert not is_right(xtr, "s02-1|title", "modely") and not is_right(xtr2, "s02-1|title", "modely")
    # (c) the judges rule for the extra: the main truth keeps the agreement, the second truth takes the verdict
    assert xtr["s02-1|in_stock"] == {"how": "agree", "truth": [False]}
    assert xtr2["s02-1|in_stock"] == {"how": "judges", "truth": [True], "agreed": "agree", "agreement": [False], "agreement_stands": False}
    assert all(is_right(xtr, "s02-1|in_stock", s) for s in three) and not is_right(xtr, "s02-1|in_stock", "modelx")
    assert not any(is_right(xtr2, "s02-1|in_stock", s) for s in three) and is_right(xtr2, "s02-1|in_stock", "modelx")
    # (g) an agreed empty overruled by an extra's value; and one upheld
    assert xtr["s02-1|brand"] == {"how": "agree-empty", "truth": A.ABSENT}
    assert xtr2["s02-1|brand"] == {"how": "judges", "truth": ["Oakline"], "agreed": "agree-empty", "agreement": A.ABSENT,
                                   "agreement_stands": False}
    assert not any(is_right(xtr2, "s02-1|brand", s) for s in three) and is_right(xtr2, "s02-1|brand", "modelx")
    assert all(is_right(xtr, "s02-1|brand", s) for s in three) and not is_right(xtr, "s02-1|brand", "modelx")
    assert xtr2["s02-1|sku"] == {"how": "judges", "truth": A.ABSENT, "agreed": "agree-empty", "agreement": A.ABSENT,
                                 "agreement_stands": True}
    # an extra that gave nothing beside an agreed value: upheld (the extra wrong in both), and overruled by "empty is right"
    assert xtr2["s01-2|in_stock"] == {"how": "judges", "truth": [True], "agreed": "agree", "agreement": [True], "agreement_stands": True}
    assert not is_right(xtr, "s01-2|in_stock", "modely") and not is_right(xtr2, "s01-2|in_stock", "modely")
    assert xtr["s01-1|brand"] == {"how": "agree", "truth": ["Acme", "ACME"]} and not is_right(xtr, "s01-1|brand", "modelx")
    assert xtr2["s01-1|brand"] == {"how": "judges", "truth": A.ABSENT, "agreed": "agree", "agreement": ["Acme", "ACME"],
                                   "agreement_stands": False}
    assert not any(is_right(xtr2, "s01-1|brand", s) for s in three + ["modely"]) and is_right(xtr2, "s01-1|brand", "modelx")
    # CAD beside an agreed USD, "$", USD: it differs (judged, USD upheld), yet the main truth holds the form "$" and any
    # dollar is the same as "$": right on the main truth, wrong on the second. The scores count such pairs.
    assert xtr["s01-2|currency"] == {"how": "agree", "truth": ["USD", "$"]} and is_right(xtr, "s01-2|currency", "modely")
    assert xtr2["s01-2|currency"] == {"how": "judges", "truth": ["USD"], "agreed": "agree", "agreement": ["USD", "$"],
                                      "agreement_stands": True}
    assert not is_right(xtr2, "s01-2|currency", "modely") and all(is_right(xtr2, "s01-2|currency", s) for s in three + ["modelx"])
    assert xo["extras_on_the_main_truth"]["right_though_the_table_says_it_differs"] == {"modelx": 0, "modely": 1}
    # the judges disagree on a pair judged only for an extra: out of the second truth, still an agreement in the main one
    assert xtr2["s02-1|review_count"] == {"how": "judges-disagree", "truth": None, "agreed": "agree-empty",
                                          "agreement": A.ABSENT, "agreement_stands": None}
    assert xtr["s02-1|review_count"] == {"how": "agree-empty", "truth": A.ABSENT}
    assert all(xtr2[f"s02-2|{f}"]["agreement_stands"] is True for f in FIELDS)      # (e) upheld on the page the extra failed
    assert sum("agreed" in v for v in xtr2.values()) == 18 and len(xtr2) == 45
    assert all(v == xtr[k] for k, v in xtr2.items() if "agreed" not in v)           # every other pair: the main truth
    xi = xo["truth"]["judged_only_for_an_extra"]
    assert xi["pairs"] == 18 and xi["by_field"] == xc["by_field"] and xi["how"] == {"judges": 17, "judges-disagree": 1, "not-decided": 0}
    assert xi["disagreements"] == {"candidates or other value": 1, "only whether empty is also right": 0}
    assert xi["agreements_the_judges_overruled"] == {"all": 3, "by_field": {**{f: 0 for f in FIELDS}, "in_stock": 1, "brand": 2},
                                                     "of_them_in_part": 0}, xi   # (c) in_stock; (g) and the empty: brand

    def by_field(srcs):
        return {n: {f: (e["right"], e["judged"]) for f, e in srcs[n]["by_field"].items()} for n in srcs}

    # each extra on the main truth, the failed page left out and counted wrong
    xm = xo["extras_on_the_main_truth"]
    assert list(xm["sources"]) == xo["extras"] == ["modelx", "modely"] and "agreed forms" in xm["read_as"]
    assert xm["sources"]["modelx"]["all"] == {"right": 17, "judged": 22, "pct": 77.3, "left_out": 1}
    assert xm["sources"]["modelx"]["all_failed_pages_wrong"] == {"right": 17, "judged": 26, "pct": 65.4, "left_out": 1}
    assert (xm["sources"]["modelx"]["pages_answered"], xm["sources"]["modelx"]["pages_failed"]) == (4, 1)
    assert xm["sources"]["modely"]["all"] == xm["sources"]["modely"]["all_failed_pages_wrong"] == \
        {"right": 19, "judged": 26, "pct": 73.1, "left_out": 1}
    assert by_field(xm["sources"]) == {
        "modelx": {"title": (4, 4), "price": (2, 3), "currency": (4, 4), "original_price": (0, 0), "in_stock": (3, 4),
                   "brand": (1, 3), "sku": (1, 1), "rating": (2, 2), "review_count": (0, 1)},
        "modely": {"title": (4, 5), "price": (4, 4), "currency": (5, 5), "original_price": (0, 0), "in_stock": (3, 5),
                   "brand": (1, 1), "sku": (1, 2), "rating": (1, 2), "review_count": (0, 2)}}, by_field(xm["sources"])
    assert xw["extras_on_the_main_truth"]["sources"]["modelx"]["all"] == {"right": 17, "judged": 26, "pct": 65.4, "left_out": 1}
    # the second reading: every source on the second truth, and the rule for ours and for each extra
    xr = xo["every_difference_judged"]
    assert xr["truth"] == {"pairs": 45, "how": {"agree": 6, "agree-empty": 6, "judges": 31, "judges-disagree": 2},
                           "disagreements": {"candidates or other value": 2, "only whether empty is also right": 0},
                           "left_out_by_field": {**{f: 0 for f in FIELDS}, "price": 1, "review_count": 1}}, xr["truth"]
    got = {n: (e["all"]["right"], e["all"]["judged"], e["all"]["left_out"]) for n, e in xr["sources"].items()}
    assert got == {"ours": (21, 26, 2), "scrapfly": (21, 25, 2), "firecrawl": (15, 22, 2), "modelx": (19, 21, 2),
                   "modely": (18, 26, 2)}, got   # modelx's empty brand where empty is right is not judged (October's rule)
    assert xr["sources"]["firecrawl"]["all_failed_pages_wrong"] == {"right": 15, "judged": 26, "pct": 57.7, "left_out": 2}
    assert xr["sources"]["modelx"]["all_failed_pages_wrong"] == {"right": 19, "judged": 25, "pct": 76.0, "left_out": 2}
    assert by_field(xr["sources"]) == {
        "ours": {"title": (5, 5), "price": (4, 4), "currency": (5, 5), "original_price": (0, 0), "in_stock": (4, 5),
                 "brand": (1, 3), "sku": (1, 1), "rating": (1, 2), "review_count": (0, 1)},
        "scrapfly": {"title": (5, 5), "price": (4, 4), "currency": (5, 5), "original_price": (0, 0), "in_stock": (4, 5),
                     "brand": (0, 2), "sku": (1, 1), "rating": (2, 2), "review_count": (0, 1)},
        "firecrawl": {"title": (4, 4), "price": (3, 3), "currency": (4, 4), "original_price": (0, 1), "in_stock": (3, 4),
                      "brand": (0, 2), "sku": (0, 1), "rating": (1, 2), "review_count": (0, 1)},
        "modelx": {"title": (4, 4), "price": (2, 3), "currency": (4, 4), "original_price": (0, 0), "in_stock": (4, 4),
                   "brand": (2, 2), "sku": (1, 1), "rating": (2, 2), "review_count": (0, 1)},
        "modely": {"title": (4, 5), "price": (4, 4), "currency": (4, 5), "original_price": (0, 0), "in_stock": (4, 5),
                   "brand": (0, 2), "sku": (1, 2), "rating": (1, 2), "review_count": (0, 1)}}, by_field(xr["sources"])
    assert not any("by_shop" in e for e in list(xr["sources"].values()) + list(xm["sources"].values()))
    g2 = xr["gate"]
    assert list(g2) == ["ours", "modelx", "modely"] and all(g["provisional_because"] == [] for g in g2.values())
    assert g2["ours"]["overall_pct"] == {"ours": 80.77, "scrapfly": 84.0, "firecrawl": 68.18} and g2["ours"]["passes"] is False
    assert [u["field"] for u in g2["ours"]["fields_more_than_two_points_under"]] == ["rating"]
    assert g2["modelx"]["overall_pct"] == {"modelx": 90.48, "scrapfly": 84.0, "firecrawl": 68.18}
    assert g2["modelx"]["at_or_above_both_providers"] is True and g2["modelx"]["passes"] is False  # above both, price is under
    assert [(u["field"], u["better_provider"], u["points_under"]) for u in g2["modelx"]["fields_more_than_two_points_under"]] == \
        [("price", "scrapfly", 33.33)]
    assert g2["modely"]["at_or_above_both_providers"] is False and g2["modely"]["fields_not_comparable"] == ["original_price"]
    assert [u["field"] for u in g2["modely"]["fields_more_than_two_points_under"]] == ["title", "currency", "sku", "rating"]
    # what is printed: the main block as without extras, then the extras' blocks, each under its title
    def main_block(text):
        return text[text.index("a failed page counts as"):text.index("known skews of this set")]

    assert main_block(said) == main_block(shown(print_scores, skip)) and "  => ours DOES NOT PASS\n" in main_block(said)
    assert said.index("known skews of this set") < said.index("==== extras (modelx, modely)") < \
        said.index("EXTRAS ON THE MAIN TRUTH") < said.index("PAIRS JUDGED ONLY BECAUSE OF AN EXTRA: 18") < \
        said.index("SECOND READING, EVERY DIFFERENCE JUDGED")
    assert "3 of the 17 they agree on (in_stock 1, brand 2)" in said and "    => on the second reading: modelx DOES NOT PASS\n" in said
    assert "not as every one of the three): modelx 0, modely 1\n" in said
    assert said.count("the gate verdict is") == 2 and "NOT FINAL" not in said

    # a decision missing on a pair judged only for an extra: the gate verdict stays final, the second reading does not
    d2 = dict(xdec[2])
    del d2[next(i for i, v in xkeys[2].items() if v["key"] == "s02-1|price")]
    ctlib.save_json(os.path.join(xpack, "judge2", "decisions.json"), d2)
    xo2, _, x2 = score_pack(xpack)
    assert xo2["gate"] == skip["gate"] and xo2["sources"] == skip["sources"] and xo2["truth"]["how"] == out["truth"]["how"]
    assert xo2["truth"]["judged_only_for_an_extra"]["how"] == {"judges": 16, "judges-disagree": 1, "not-decided": 1}
    assert x2["s02-1|price"] == {"how": "not-decided", "truth": None, "agreed": "agree", "agreement": [80.0], "agreement_stands": None}
    assert all(g["provisional_because"] == ["1 pairs not decided by every judge"] for g in xo2["every_difference_judged"]["gate"].values())
    assert xo2["every_difference_judged"]["sources"]["modelx"]["all"] == {"right": 19, "judged": 20, "pct": 95.0, "left_out": 3}
    late = shown(print_scores, xo2)
    assert "NOT FINAL" not in late.split("==== extras")[0] and "    => NOT FINAL (1 pairs not decided by every judge)" in late
    print("selftest: all assertions passed (agreement on a value and on empty, review count 0 as empty, a pair with two "
          "accepted values, an 'other' value, judges who disagree, a missing and a mislabelled decision, a provider that "
          "failed a page in both readings, a page still waiting, the latest line, page copies and text extracts, the verdict "
          "rule; two extras: same as an agreement, an agreement upheld and overruled, an agreed empty overruled, a value "
          "accepted on a pair judged anyway, a failed page, both truths and both score blocks, no name in a judge's folder)")


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("table")
    p.add_argument("--ours", required=True, help="our model's bench result file, one line per task")
    p.add_argument("--name", default="ours")
    p.add_argument("--extra", action="append", default=[], metavar="NAME=PREDS",
                   help="a further model of ours, read beside the three sources: its name and its bench result file, "
                        "one line per task like --ours (repeatable)")
    p.add_argument("--gate", default=GATE)
    p.add_argument("--tasks", default=None, help="default <gate>/ours/tasks_gate.jsonl")
    p.add_argument("--results", default=RESULTS)
    p.add_argument("--out-dir", default=SCORE_DIR)
    p = sub.add_parser("pack")
    p.add_argument("pack")
    p.add_argument("--judges", type=int, default=2)
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--table", default=SCORE_DIR + "/table.json")
    p.add_argument("--gate", default=GATE)
    p.add_argument("--provider-html", default=PROV_HTML)
    p.add_argument("--partial", action="store_true", help="a trial pack while pages still wait for a provider line")
    p = sub.add_parser("score")
    p.add_argument("pack")
    p.add_argument("--out", default=None, help="default scores.json beside the pack folder")
    p.add_argument("--failed-pages", choices=["skip", "wrong"], default="skip",
                   help="a page a source failed: left out of that source's values (skip: the pass rule's reading) or "
                        "counted wrong; the other number is saved and printed beside it")
    sub.add_parser("selftest")
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    if a.cmd == "selftest":
        selftest()
    else:
        {"table": cmd_table, "pack": cmd_pack, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
