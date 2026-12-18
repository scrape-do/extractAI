"""Records into a SQL table: one row per page and page type, upserted, values as JSON.

    import sqlite3; db = sqlite3.connect("pages.db"); create(db, "sqlite"); upsert(db, "sqlite", rows)
    import psycopg; db = psycopg.connect(dsn);         create(db, "postgres"); upsert(db, "postgres", rows)
    import pymysql; db = pymysql.connect(...);         create(db, "mysql");    upsert(db, "mysql", rows)

rows are scrape_ai_client.record() dicts (or error records). Query the values with the database's JSON operators,
for example Postgres: SELECT data->>'title' FROM scraped_pages WHERE page_type = 'news_article'.
"""
import json

TABLE = {
    "postgres": """CREATE TABLE IF NOT EXISTS scraped_pages (
        url TEXT NOT NULL, page_type TEXT NOT NULL, model TEXT, data JSONB, confidence JSONB, sources JSONB,
        review JSONB, error TEXT, ms INTEGER, parsed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (url, page_type))""",
    "mysql": """CREATE TABLE IF NOT EXISTS scraped_pages (
        url VARCHAR(2048) NOT NULL, page_type VARCHAR(64) NOT NULL, model VARCHAR(128), data JSON, confidence JSON,
        sources JSON, review JSON, error TEXT, ms INT, parsed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (url(700), page_type))""",
    "sqlite": """CREATE TABLE IF NOT EXISTS scraped_pages (
        url TEXT NOT NULL, page_type TEXT NOT NULL, model TEXT, data TEXT, confidence TEXT, sources TEXT,
        review TEXT, error TEXT, ms INTEGER, parsed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (url, page_type))""",
}
COLS = ["url", "page_type", "model", "data", "confidence", "sources", "review", "error", "ms"]
_ph = {"postgres": "%s", "mysql": "%s", "sqlite": "?"}
_set = {"postgres": "{c} = EXCLUDED.{c}", "sqlite": "{c} = excluded.{c}", "mysql": "{c} = VALUES({c})"}


def upsert_sql(dialect):
    vals = ", ".join([_ph[dialect]] * len(COLS))
    sets = ", ".join(_set[dialect].format(c=c) for c in COLS[2:])
    if dialect == "mysql":
        return f"INSERT INTO scraped_pages ({', '.join(COLS)}) VALUES ({vals}) ON DUPLICATE KEY UPDATE {sets}"
    return (f"INSERT INTO scraped_pages ({', '.join(COLS)}) VALUES ({vals}) "
            f"ON CONFLICT (url, page_type) DO UPDATE SET {sets}")


def create(db, dialect):
    cur = db.cursor()
    cur.execute(TABLE[dialect])
    db.commit()


def upsert(db, dialect, rows):
    as_json = lambda v: None if v is None else json.dumps(v, ensure_ascii=False)   # noqa: E731
    params = [(r.get("url"), r.get("page_type"), r.get("model"), as_json(r.get("data")), as_json(r.get("confidence")),
               as_json(r.get("sources")), as_json(r.get("review")), r.get("error"), r.get("ms")) for r in rows]
    cur = db.cursor()
    cur.executemany(upsert_sql(dialect), params)
    db.commit()
    return len(params)
