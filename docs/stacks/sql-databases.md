# PostgreSQL and MySQL: one row per page, the values as JSON

> **Tested here:** [examples/storage/sql_store.py](examples/storage/sql_store.py) on SQLite: the table, an upsert of
> three parsed records and one error record, a second upsert replacing two rows, and a JSON query on the titles.
> **Not run here:** PostgreSQL and MySQL (no servers here): their statements come from the same function and were
> printed, not executed; the PostgreSQL view below was not run either.

One table for every page type: the key is the page's address and its page type, the fields live in a JSON column.
A new field or a new page type needs no schema change; views or generated columns give typed columns where you want
them.

## What this setup looks like

```
 scrapers / batch jobs / queue consumers ── record(answer, url) ──► upsert ──► scraped_pages
                                                                       (url, page_type) primary key
                                                                       data JSONB · confidence · sources · review · error
 analysts ──► SELECT data->>'title', data->>'price' ... WHERE page_type = 'ecommerce_product'
```

## Prerequisites

| Need | Detail |
|---|---|
| A database | PostgreSQL 9.5 or newer (JSONB, `ON CONFLICT`), MySQL 5.7 or newer (JSON), or SQLite 3.24 or newer |
| A driver | `psycopg`, `pymysql` or the standard library's `sqlite3` |
| Records | from [scrape_ai_client.py](examples/scrape_ai_client.py)'s `record()`, or the JSON lines of a batch |

## Steps

1. Create the table once: `create(db, "postgres")` (or `"mysql"`, `"sqlite"`).
2. After each page or batch: `upsert(db, "postgres", rows)`.
3. Query the fields with the database's JSON operators; add views per page type for typed columns.
4. Route rows with a non-empty `review` or an `error` to your checks before they reach reports.

## Glue code

[examples/storage/sql_store.py](examples/storage/sql_store.py), the PostgreSQL table:

```python
    "postgres": """CREATE TABLE IF NOT EXISTS scraped_pages (
        url TEXT NOT NULL, page_type TEXT NOT NULL, model TEXT, data JSONB, confidence JSONB, sources JSONB,
        review JSONB, error TEXT, ms INTEGER, parsed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (url, page_type))""",
```

and the upsert it builds for each dialect:

```python
def upsert_sql(dialect):
    vals = ", ".join([_ph[dialect]] * len(COLS))
    sets = ", ".join(_set[dialect].format(c=c) for c in COLS[2:])
    if dialect == "mysql":
        return f"INSERT INTO scraped_pages ({', '.join(COLS)}) VALUES ({vals}) ON DUPLICATE KEY UPDATE {sets}"
    return (f"INSERT INTO scraped_pages ({', '.join(COLS)}) VALUES ({vals}) "
            f"ON CONFLICT (url, page_type) DO UPDATE SET {sets}")
```

Typed columns for one page type in PostgreSQL:

```sql
CREATE VIEW products AS
SELECT url, data->>'title' AS title, (data->>'price')::numeric AS price, data->>'currency' AS currency,
       (data->>'in_stock')::boolean AS in_stock, (confidence->>'price')::float AS price_confidence, parsed_at
FROM scraped_pages WHERE page_type = 'ecommerce_product' AND error IS NULL;
```

## Configuration

| Setting | What |
|---|---|
| The connection | your driver's usual DSN; keep the password in the environment or a secret store |
| The primary key | `(url, page_type)`: one row per page and type, replaced on a re-parse |
| `SCRAPE_AI_MIN_CONF` | 0.8: which fields `record()` lists in `review` |

## Scaling and cost

| Point | Detail |
|---|---|
| Batch the writes | `upsert()` takes a list: one round trip per batch, not per page |
| Indexes | `CREATE INDEX ON scraped_pages USING gin (data)` (PostgreSQL) for queries on many fields; expression indexes for one hot field |
| The database is not the bottleneck | the model is: a few pages a second per CPU process ([sizing](README.md#sizing)) |

## Failure handling

| Case | What happens |
|---|---|
| A page failed | its error record is stored with `error` set and `data` empty; re-parse later and the upsert replaces it |
| A re-parse with a newer model | the same key: the row is replaced and `model` says which model wrote it |
| `review` not empty | `WHERE review <> '[]'::jsonb` (PostgreSQL) finds the rows to check |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

After a batch, `SELECT count(*) FROM scraped_pages` equals the pages sent, and
`SELECT data->>'title' FROM scraped_pages WHERE page_type = 'news_article'` lists the titles.
