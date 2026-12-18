"""SQLite storage: data/autoparser.db. One connection, one lock (the demo's write rate is low)."""
import json
import os
import sqlite3
import threading
import time

from . import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
  key TEXT PRIMARY KEY, host TEXT, page_type TEXT, pattern TEXT, state TEXT, k INTEGER,
  n_requests INTEGER DEFAULT 0, n_since_check INTEGER DEFAULT 0, parser_version INTEGER DEFAULT 0,
  good_streak INTEGER DEFAULT 0, bad_streak INTEGER DEFAULT 0,
  n_laya INTEGER DEFAULT 0, n_parser INTEGER DEFAULT 0, n_checks INTEGER DEFAULT 0,
  jobs INTEGER DEFAULT 0, samples_seen INTEGER DEFAULT 0, retry_at INTEGER DEFAULT 0, last_overlap REAL, note TEXT,
  created_ts REAL, updated_ts REAL,
  template INTEGER, base_key TEXT, type_source TEXT, split_from TEXT, n_guarded INTEGER, n_mismatch INTEGER,
  n_router_ok INTEGER, res_counts TEXT, self_sims TEXT, sig TEXT, url_profile TEXT);
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, key TEXT, url TEXT, route TEXT,
  fetch_ms INTEGER, laya_ms INTEGER, parser_ms INTEGER, total_ms INTEGER, status TEXT,
  fetch_source TEXT, credits INTEGER, parser_version INTEGER, k INTEGER, error TEXT,
  given_type TEXT, page_type TEXT, template INTEGER, chosen_by TEXT, type_from TEXT, similarity REAL,
  router_type TEXT, router_score REAL, router_ms INTEGER, mismatch TEXT, guard_ok INTEGER, sig_ms REAL,
  resolution TEXT);
CREATE INDEX IF NOT EXISTS requests_key ON requests(key);
CREATE TABLE IF NOT EXISTS outputs (
  request_id INTEGER, source TEXT, data TEXT, confidence TEXT, meta TEXT);
CREATE INDEX IF NOT EXISTS outputs_req ON outputs(request_id);
CREATE TABLE IF NOT EXISTS parsers (
  key TEXT, version INTEGER, spec TEXT, reason TEXT, agreement REAL, created_ts REAL,
  writer_tokens_in INTEGER, writer_tokens_out INTEGER, cost_usd REAL, active INTEGER DEFAULT 0,
  PRIMARY KEY (key, version));
CREATE TABLE IF NOT EXISTS comparisons (
  request_id INTEGER, key TEXT, overlap REAL, per_field TEXT, parser_version INTEGER, ts REAL);
CREATE INDEX IF NOT EXISTS comparisons_key ON comparisons(key);
CREATE TABLE IF NOT EXISTS samples (
  key TEXT, request_id INTEGER, url TEXT, html_path TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS samples_key ON samples(key);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, reason TEXT, status TEXT, started_ts REAL, ended_ts REAL,
  n_samples INTEGER, attempts INTEGER, agreement REAL, version INTEGER, model TEXT,
  tokens_in INTEGER, tokens_out INTEGER, cache_read INTEGER, cache_write INTEGER, cost_usd REAL, error TEXT,
  coverage REAL, attempt_log TEXT, checks TEXT, visual TEXT, backend TEXT, validated_on INTEGER);
"""
KEY_COLS = ["key", "host", "page_type", "pattern", "state", "k", "n_requests", "n_since_check", "parser_version",
            "good_streak", "bad_streak", "n_laya", "n_parser", "n_checks", "jobs", "samples_seen", "retry_at", "last_overlap", "note",
            "created_ts", "updated_ts",
            "template", "base_key", "type_source", "split_from", "n_guarded", "n_mismatch", "n_router_ok", "res_counts",
            "self_sims"]  # sig and url_profile are written by set_key_sig only (they change on Laya samples, not per request)

DB_PATH = os.path.join(settings.DATA, "autoparser.db")
_lock = threading.RLock()
_conn = None


def conn():
    global _conn
    if _conn is None:
        os.makedirs(settings.DATA, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    return _conn


def _migrate(c):
    """Add columns that a newer SCHEMA has and an older database lacks."""
    import re
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\);", SCHEMA, re.S):
        table, body = m.group(1), m.group(2)
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for col in body.split(","):
            parts = col.strip().split()
            if len(parts) >= 2 and parts[0].isidentifier() and parts[0].upper() != "PRIMARY" and parts[0] not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {parts[0]} {parts[1]}")


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def x(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        return cur.lastrowid


def dumps(v):
    return json.dumps(v, ensure_ascii=False, default=str)


def upsert_key(row):
    row = {**row, "updated_ts": time.time()}
    cols = [c for c in KEY_COLS if c in row]
    with _lock:
        conn().execute(f"INSERT INTO keys ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
                       f"ON CONFLICT(key) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols if c != 'key')}",
                       [row[c] for c in cols])


def keys():
    return q("SELECT * FROM keys ORDER BY created_ts")


def set_key_sig(key, sig, url_profile):
    """A key's template signature and URL words (JSON), written when a page joins its template."""
    x("UPDATE keys SET sig=?, url_profile=? WHERE key=?", (dumps(sig), dumps(url_profile), key))


def add_request(**r):
    cols = list(r)
    return x(f"INSERT INTO requests ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [r[c] for c in cols])


def update_request(rid, **r):
    x(f"UPDATE requests SET {','.join(f'{c}=?' for c in r)} WHERE id=?", [*r.values(), rid])


def add_output(rid, source, data, confidence=None, meta=None):
    x("INSERT INTO outputs (request_id, source, data, confidence, meta) VALUES (?,?,?,?,?)",
      (rid, source, dumps(data), dumps(confidence), dumps(meta) if meta is not None else None))


def add_comparison(rid, key, ov, per_field, version):
    x("INSERT INTO comparisons VALUES (?,?,?,?,?,?)", (rid, key, ov, dumps(per_field), version, time.time()))


def add_sample(key, rid, url, html_path):
    x("INSERT INTO samples VALUES (?,?,?,?,?)", (key, rid, url, html_path, time.time()))


def move_sample(rid, old_key, new_key):
    """A split moves a sample page to the new template key (its stored HTML path stays with it)."""
    x("UPDATE samples SET key=? WHERE request_id=? AND key=?", (new_key, rid, old_key))


def add_parser(key, version, spec, reason, agreement, tin, tout, cost):
    with _lock:
        conn().execute("UPDATE parsers SET active=0 WHERE key=?", (key,))
        conn().execute("INSERT OR REPLACE INTO parsers VALUES (?,?,?,?,?,?,?,?,?,1)",
                       (key, version, dumps(spec), reason, agreement, time.time(), tin, tout, cost))


def active_parser(key):
    r = q("SELECT * FROM parsers WHERE key=? AND active=1 ORDER BY version DESC LIMIT 1", (key,))
    if not r:
        return None
    r[0]["spec"] = json.loads(r[0]["spec"])
    return r[0]


def set_active(key, version):
    """Make one stored version the active parser (a rollback)."""
    with _lock:
        conn().execute("UPDATE parsers SET active=0 WHERE key=?", (key,))
        conn().execute("UPDATE parsers SET active=1 WHERE key=? AND version=?", (key, version))


def parser_spec(key, version):
    r = q("SELECT spec FROM parsers WHERE key=? AND version=?", (key, version))
    return json.loads(r[0]["spec"]) if r else None


def set_parser_spec(key, version, spec):
    x("UPDATE parsers SET spec=? WHERE key=? AND version=?", (dumps(spec), key, version))


def max_version(key):
    r = q("SELECT MAX(version) AS v FROM parsers WHERE key=?", (key,))
    return r[0]["v"] or 0


def start_job(key, reason, n_samples):
    return x("INSERT INTO jobs (key, reason, status, started_ts, n_samples, attempts, cost_usd) VALUES (?,?,?,?,?,0,0)",
             (key, reason, "running", time.time(), n_samples))


def end_job(jid, **r):
    r["ended_ts"] = time.time()
    x(f"UPDATE jobs SET {','.join(f'{c}=?' for c in r)} WHERE id=?", [*r.values(), jid])


def writer_spend():
    r = q("SELECT COALESCE(SUM(cost_usd),0) AS c, COUNT(*) AS n FROM jobs")
    return r[0]["c"], r[0]["n"]


def reset():
    with _lock:
        for t in ("keys", "requests", "outputs", "parsers", "comparisons", "samples", "jobs"):
            conn().execute(f"DELETE FROM {t}")


def counts():
    return {t: q(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
            for t in ("keys", "requests", "outputs", "parsers", "comparisons", "samples", "jobs")}
