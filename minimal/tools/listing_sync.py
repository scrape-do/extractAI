"""Copy the listing engine's inference code from the research folder (scrape-ai/listing) into minimal/listing.

  python tools/listing_sync.py --repo <scrape-ai checkout>            write the copies, print one SOURCES.md row per file
  python tools/listing_sync.py --repo <scrape-ai checkout> --check    compare; exit 1 when a copy is out of date

Three kinds of copy, so that a retrained listing model's code can be carried over mechanically:
  verbatim   the whole file, byte for byte (the copy's sha256 is the source's)
  patched    the whole file with the text replacements listed below (each must apply exactly once, else STOP)
  trimmed    only the named top-level definitions, each character for character and in source order, under a new
             header (imports and a note). Training, scoring, dev-set and gold code is what gets left out.
Patched and trimmed copies are written with LF line ends (the research files have CRLF). The sha256 printed per file
is always that of the source file's own bytes, so it can be compared with any other copy of the research code.
Never copied: training (ll_run train rows, ll_model.train), scoring (score.py, ll_run.score/agg/search), label
building from gold (ll_data.py), the factory, eval pages and gold, the page store on disk, the spend ledger, secrets.
minimal/listing/lserve.py (the serving path) is written for this folder and is not touched by this tool.
"""
import argparse
import ast
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DST = os.path.join(HERE, "listing")

VERBATIM = ["dom", "groups", "assemble", "assemble2", "embedded", "ads", "lfields", "norm", "approach_d", "p2",
            "values_v2", "values_v3", "entries_v2", "values_v4",
            "values_v5"]   # 16-17 Dec 2026: the list readers behind LISTING_READER_V2/V3/V4/V5 and LISTING_ENTRIES_V2

PATCHED = {
    "ll_feat": [
        # score.py (the research scorer) is not shipped; it is only used for labels from gold, and serving has no gold
        ("import score as S  # noqa: E402\n",
         "try:  # minimal: score.py (scoring) is not shipped; only the gold/label branches use it\n"
         "    import score as S  # noqa: E402\n"
         "except ImportError:\n"
         "    S = None\n"),
        ("    D = make_D(doc)\n    gs = G.candidate_groups(doc, url)\n    title = doc.xpath(\"//title\")\n",
         "    # minimal: no gold in serving, and score.py is not shipped. The lid map is still built and held, as\n"
         "    # score.Doc held it in the research path: this code keys sets by id(element), and lxml keeps an element's\n"
         "    # Python object (and so its id) only while something refers to it\n"
         "    D = make_D(doc) if gold is not None else C.by_lid(doc)\n"
         "    gs = G.candidate_groups(doc, url)\n    title = doc.xpath(\"//title\")\n"),
    ],
}

NOTE = '''
Copied by tools/listing_sync.py from scrape-ai/listing/{name}.py: only the definitions the serving path needs, each
character for character and in source order ({kept} kept; left out: {dropped}).
"""
'''

TRIMMED = {
    "common": {
        "keep": ["page_id", "_XML_DECL", "parse_doc", "lid", "by_lid", "SKIP_TAGS", "ws", "text_of", "norm_text", "TRACKING",
                 "canon_url", "reg_domain", "brand_of", "jdump", "jload"],
        "doc": '"""Shared helpers of the listing engine: the canonical DOM (lxml tree, data-lid = preorder index on every element),\n'
               'text and URL helpers, and the page store.\n\n'
               'The page store is memory only here: lserve.py puts the request\'s page under a one-off id (MEM) and the copied\n'
               'code reads it back with load_page(), exactly as the research code reads a stored page from disk. Nothing is\n'
               'written to disk, and nothing here reads a secret.',
        "head": "import hashlib\nimport json\nimport os\nimport re\nfrom urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode\n\n"
                "from lxml import html as lhtml, etree\n\n"
                "OUT = RUN = \"\"   # the research folders: unused here (kept because p2.py builds a default path from OUT)\n"
                "MEM = {}           # page id -> (raw html, {\"url\", \"entity\"}): the request's page while it is parsed\n\n\n"
                "def load_page(pid, sub=\"pages\"):\n"
                "    \"\"\"The page of the running request (the research code loads a stored page here).\"\"\"\n"
                "    return MEM[pid]\n",
    },
    "rank": {
        "keep": ["KEYS", "vec", "load"],
        "doc": '"""The 27-weight scorecard over a candidate group\'s measurements (a linear score; rank.load reads the weights file).',
        "head": "import numpy as np\n\nimport common as C\n",
    },
    "ll_model": {
        "keep": ["encode_rows", "collate", "forward_sets", "batches", "predict", "sha16"],
        "doc": '"""Laya listing: sequences (several choices per sequence) and inference. The model, head and tokenizer are Laya\'s\n'
               '(laya.train.load_checkpoint); lserve.py loads them.',
        "head": "import os\nimport random\n",
    },
    "ll_run": {
        "keep": ["MAX_LEN", "GCAP", "VCAP", "CCAP", "W", "G_INS", "C_INS", "ROLE_TXT", "NONE_TXT", "MAXV", "ADRULE_FRONT", "UNK",
                 "HEAD_RE", "AD_TAIL", "SC_HEAD", "hide_line", "view_digest", "_mask", "net_probs", "q1_used", "group_row",
                 "card_rows", "pool_key", "DEFAULT", "SHIPLIKE", "_ads", "decode"],
        "doc": '"""Laya listing: the sequences a page is read with (blocks, then card windows) and the decode of Laya\'s answers.\n'
               'Phone numbers and e-mail addresses are masked in every sequence (_mask -> ll_feat.mask_pii), as in training.\n'
               'The page loop (research: ll_run.infer, batched over many stored pages) is lserve.py here, one page at a time.',
        "head": "import re\nfrom collections import Counter\n",
    },
    "ll_sel": {
        "keep": ["decode2"],
        "doc": '"""Laya listing: the decode\'s last step (types, type consistency). The settings come from the model folder\'s decode.json.',
        "head": "from collections import defaultdict\n\nimport ll_run as R\n",
    },
    "ll_gate": {
        "keep": ["NUM", "RANGE", "TOTAL", "SIZE_KEYS", "CHECKS", "CHECK_TEXT", "_int", "count_hints", "_own", "signals", "apply"],
        "doc": '"""Laya listing: the page confidence from yes/no checks that need no label, counted (sure / likely / flagged).\n'
               'The cut and the confidence per count come from the model folder\'s gate.json.',
        "head": "import itertools\nimport re\nfrom collections import Counter\nfrom urllib.parse import parse_qsl, urlparse\n\n"
                "import common as C\nimport ll_run as R\n",
    },
    "ll_final": {
        "keep": ["_entity", "_write", "_blocks"],
        "doc": '"""Laya listing: a decoded page (main entries with types, sponsored blocks) -> the contract output with fields.\n'
               '_write hands its result to _dump; here _dump keeps it in memory for lserve.py (the research code writes a file).',
        "head": "import threading\nimport time\n\nimport common as C\n\n_OUT = threading.local()\n\n\n"
                "def _dump(variant, setname, pid, out):\n    _OUT.value = out\n",
    },
}


def sha12(data):
    return hashlib.sha256(data).hexdigest()[:12]


def _read(path):
    """(raw bytes, text with LF line ends)"""
    with open(path, "rb") as f:
        raw = f.read()
    return raw, raw.decode("utf-8").replace("\r\n", "\n")


def _names(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.Assign):
        out = []
        for t in node.targets:  # NAME = ..., or A, B = ... (a tuple target)
            out += [e.id for e in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(e, ast.Name)]
        return out
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def trim(name, src, spec):
    tree = ast.parse(src)
    lines = src.split("\n")
    keep, parts, kept, dropped = set(spec["keep"]), [], [], []
    for node in tree.body:
        names = _names(node)
        if not names:
            continue
        if not any(n in keep for n in names):
            dropped += names
            continue
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
        while start > 0 and lines[start - 1].lstrip().startswith("#") and not lines[start - 1].startswith(" "):
            start -= 1  # the comment block right above the definition belongs to it
        parts.append((isinstance(node, (ast.FunctionDef, ast.ClassDef)), "\n".join(lines[start:node.end_lineno])))
        kept += [n for n in names if n in keep]
    missing = [n for n in spec["keep"] if n not in kept]
    if missing:
        raise SystemExit(f"STOP: {name}.py no longer defines {missing}: update TRIMMED in tools/listing_sync.py")
    out = spec["doc"] + NOTE.format(name=name, kept=len(kept), dropped=", ".join(dropped) or "nothing") + spec["head"]
    prev_def = True
    for is_def, text in parts:
        out += ("\n\n" if (is_def or prev_def) else "") + text + "\n"
        prev_def = is_def
    out += spec.get("tail", "")  # code added for serving, after the copied definitions
    return out, kept, dropped


def build(repo):
    src_dir = os.path.join(repo, "listing")
    files, rows = {}, []
    for m in VERBATIM:
        raw, _ = _read(os.path.join(src_dir, m + ".py"))
        files[m] = raw
        rows.append((m, sha12(raw), "verbatim", "none"))
    for m, reps in PATCHED.items():
        raw, s = _read(os.path.join(src_dir, m + ".py"))
        for a, b in reps:
            if s.count(a) != 1:
                raise SystemExit(f"STOP: {m}.py: a patch no longer applies exactly once: {a[:60]!r}")
            s = s.replace(a, b)
        files[m] = s.encode("utf-8")
        rows.append((m, sha12(raw), "patched", f"{len(reps)} replacements (tools/listing_sync.py PATCHED)"))
    for m, spec in TRIMMED.items():
        raw, s = _read(os.path.join(src_dir, m + ".py"))
        out, kept, dropped = trim(m, s, spec)
        files[m] = out.encode("utf-8")
        rows.append((m, sha12(raw), "trimmed", f"kept {', '.join(kept)}"))
    return files, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True, help="the scrape-ai checkout that holds listing/")
    ap.add_argument("--check", action="store_true", help="compare only; exit 1 when a copy differs")
    a = ap.parse_args()
    files, rows = build(a.repo)
    bad = []
    for m, data in files.items():
        p = os.path.join(DST, m + ".py")
        cur = None
        if os.path.exists(p):
            with open(p, "rb") as f:
                cur = f.read()
        if cur != data:
            bad.append(m)
            if not a.check:
                os.makedirs(DST, exist_ok=True)
                with open(p, "wb") as f:
                    f.write(data)
    for m, h, kind, what in rows:
        print(f"| listing/{m}.py | listing/{m}.py | `{h}` | {kind} | {what} |")
    if a.check:
        print("out of date: " + ", ".join(bad) if bad else "every copy is up to date")
        sys.exit(1 if bad else 0)
    print(f"{len(files)} files written to {DST} ({len(bad)} changed)")


if __name__ == "__main__":
    main()
