"""Snapshot the evidence of a run: DB row counts, jobs, parsers, per-key state, and the key events.

  python tools/evidence.py --name run1 [--since <unix ts>]
Writes docs/evidence/<name>-summary.txt and docs/evidence/<name>-events.jsonl (state, K, writer, parser, repair and
low-check events only; per-request events are left out). Reads data/autoparser.db and data/events.jsonl.
"""
import argparse
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEEP = {"reset", "key.new", "state.changed", "k.changed", "writer.started", "writer.validated", "parser.activated", "writer.failed",
        "repair.triggered", "parser.broken", "demo.started", "demo.stopped", "settings.changed", "server.started"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--since", type=float, default=0)
    a = ap.parse_args()
    out = os.path.join(HERE, "docs", "evidence")
    os.makedirs(out, exist_ok=True)
    db = sqlite3.connect(os.path.join(HERE, "data", "autoparser.db"))
    lines = [f"evidence {a.name} at {time.strftime('%Y-%m-%d %H:%M:%S')}", "", "DB rows:"]
    for t in ("keys", "requests", "outputs", "parsers", "comparisons", "samples", "jobs"):
        lines.append(f"  {t:12} {db.execute(f'select count(*) from {t}').fetchone()[0]}")
    lines += ["", "requests by route (n, mean ms, median-ish p50 ms):"]
    for route, n, avg in db.execute("select route, count(*), cast(avg(total_ms) as int) from requests group by route"):
        p50 = db.execute("select total_ms from requests where route=? order by total_ms limit 1 offset ?", (route, n // 2)).fetchone()
        lines.append(f"  {str(route):7} {n:6} {avg:6} {p50[0] if p50 else '-':6}")
    lines += ["", "keys:"]
    for r in db.execute("select key, state, k, parser_version, n_requests, n_laya, n_parser, n_checks, last_overlap, jobs from keys"):
        lines.append("  " + " | ".join(str(x) for x in r))
    lines += ["", "jobs (id, key, reason, status, agreement, coverage, attempts, version, cost $, secs, tokens in/out, cache r/w):"]
    for r in db.execute("select id, key, reason, status, round(agreement,3), round(coverage,3), attempts, version, round(cost_usd,4), "
                        "round(ended_ts-started_ts,1), tokens_in, tokens_out, cache_read, cache_write from jobs order by id"):
        lines.append("  " + " | ".join(str(x) for x in r))
    lines += ["", "parsers (key, version, reason, agreement, fields):"]
    for key, v, reason, ag, spec in db.execute("select key, version, reason, agreement, spec from parsers order by key, version"):
        lines.append(f"  {key} | v{v} | {reason} | {ag:.3f} | {sorted(json.loads(spec)['fields'])}")
    n_ev = 0
    with open(os.path.join(HERE, "data", "events.jsonl"), encoding="utf-8") as f, \
            open(os.path.join(out, f"{a.name}-events.jsonl"), "w", encoding="utf-8") as g:
        for line in f:
            e = json.loads(line)
            if e["ts"] < a.since:
                continue
            if e["type"] in KEEP or (e["type"] == "check" and e.get("overlap", 1) < 0.95):
                g.write(line)
                n_ev += 1
    lines += ["", f"key events written: {n_ev} -> docs/evidence/{a.name}-events.jsonl"]
    with open(os.path.join(out, f"{a.name}-summary.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
