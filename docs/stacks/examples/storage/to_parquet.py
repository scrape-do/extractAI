"""Records (JSON lines) to Parquet with DuckDB, one column per field, ready for a lake or a warehouse load.

    python to_parquet.py results.jsonl news_article results.parquet

The field columns come from the page type's answers (data.*); confidence and review stay as JSON text. Records
with an error (no data) are left out. Needs duckdb. Writing straight to object storage works with DuckDB's httpfs
extension (s3://, gs://, az:// paths).
"""
import sys

import duckdb


def to_parquet(jsonl, page_type, out):
    con = duckdb.connect()
    target = out.replace("'", "''")
    con.execute(f"""
        COPY (
          SELECT url, page_type, model, unnest(data), to_json(confidence) AS confidence, to_json(review) AS review, ms
          FROM read_json_auto(?, union_by_name = true)
          WHERE page_type = ? AND data IS NOT NULL
        ) TO '{target}' (FORMAT PARQUET)""", [jsonl, page_type])
    return con.execute("SELECT count(*) FROM read_parquet(?)", [out]).fetchone()[0]


if __name__ == "__main__":
    print(to_parquet(*sys.argv[1:4]), "rows")
