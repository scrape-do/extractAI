# Databases

Different page types have different fields, so the easiest way to store pages is one JSON column. You can still query every
field in it.

## PostgreSQL

```python
import json

import psycopg
from extractai import ExtractAI

urls = ["https://aiwebscraping.com/samples/product/"]

with psycopg.connect("postgresql://localhost/shop") as db:
    db.execute("""
        create table if not exists pages (
            url text primary key, type text, data jsonb, confidence jsonb, read_at timestamptz default now()
        )""")
    for page in ExtractAI().parse_many(urls):
        if page.error:
            continue
        db.execute("""
            insert into pages (url, type, data, confidence) values (%s, %s, %s, %s)
            on conflict (url) do update
            set type = excluded.type, data = excluded.data, confidence = excluded.confidence, read_at = now()""",
            (page.url, page.type, json.dumps(page.data), json.dumps(page.confidence)))
```

```sql
select data->>'title' as title, (data->>'price')::numeric as price
from pages
where type = 'product' and (confidence->>'price')::numeric >= 0.5;
```

## SQLite

```python
import json
import sqlite3

from extractai import ExtractAI

db = sqlite3.connect("pages.db")
db.execute("create table if not exists pages (url text primary key, type text, data text)")

page = ExtractAI().parse("https://aiwebscraping.com/samples/product/")
db.execute("insert or replace into pages values (?, ?, ?)", (page.url, page.type, json.dumps(page.data)))
db.commit()

print(db.execute("select data->>'title', data->>'price' from pages").fetchall())
```

## Files and data warehouses

`extractai parse links.txt --out pages.jsonl` writes one JSON object per line. BigQuery, Snowflake, Redshift and ClickHouse
load such files directly. DuckDB reads them without loading anything:

```bash
duckdb -c "select data.title, data.price from 'pages.jsonl'"
```
