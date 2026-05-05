#!/usr/bin/env python3
"""
Load a parquet file into a Postgres table.

Example:
  python3 load_parquet_to_postgres.py \
    --input output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.parquet \
    --table houston_comptroller_outlets
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Iterable

from comptroller_parquet import require_pyarrow
from dotenv import load_dotenv


def require_psycopg():
    try:
        import psycopg
    except ModuleNotFoundError as exc:
        raise ValueError(
            "Missing postgres dependency 'psycopg'. Install it locally first with "
            "'python3 -m pip install psycopg[binary]'."
        ) from exc
    return psycopg


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Load a parquet file into a Postgres table."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Input parquet path.",
    )
    parser.add_argument(
        "--table",
        default="houston_comptroller_outlets",
        help="Destination table name.",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="Postgres connection string. Defaults to DATABASE_URL.",
    )
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Truncate the table before inserting rows.",
    )
    return parser.parse_args()


def sql_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def build_create_table_sql(table_name: str, columns: list[str]) -> str:
    column_defs = ", ".join(f'{sql_ident(column)} text' for column in columns)
    return f"CREATE TABLE IF NOT EXISTS {sql_ident(table_name)} ({column_defs})"


def normalize_row(columns: list[str], row: dict) -> list[str | None]:
    return [None if row.get(column) is None else str(row.get(column)) for column in columns]


def chunked(rows: Iterable[list[str | None]], size: int) -> Iterable[list[list[str | None]]]:
    batch: list[list[str | None]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def main() -> int:
    load_dotenv()
    args = parse_args()

    if not args.database_url:
        print(
            "Missing database URL. Set DATABASE_URL in the environment or pass --database-url.",
            file=sys.stderr,
        )
        return 1

    input_path = args.input.resolve()
    if not input_path.exists():
        print(f"Input file not found: {input_path}", file=sys.stderr)
        return 1

    psycopg = require_psycopg()
    _, pq = require_pyarrow()
    table = pq.read_table(input_path)
    columns = list(table.column_names)
    rows = (normalize_row(columns, row) for row in table.to_pylist())

    create_sql = build_create_table_sql(args.table, columns)
    insert_sql = (
        f"INSERT INTO {sql_ident(args.table)} "
        f"({', '.join(sql_ident(column) for column in columns)}) "
        f"VALUES ({', '.join(['%s'] * len(columns))})"
    )

    with psycopg.connect(args.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(create_sql)
            if args.truncate:
                cur.execute(f"TRUNCATE TABLE {sql_ident(args.table)}")
            for batch in chunked(rows, 1000):
                cur.executemany(insert_sql, batch)
        conn.commit()

    print(f"Loaded {table.num_rows} rows into {args.table} from {input_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
