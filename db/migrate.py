"""Run SQL migration files in order, tracking applied versions."""
from __future__ import annotations

import sys
from pathlib import Path

import psycopg

from db.connection import get_database_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def run_migrations() -> None:
    url = get_database_url()
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))

    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version    text        PRIMARY KEY,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )
            """)

            for sql_file in sql_files:
                version = sql_file.stem
                cur.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = %s",
                    (version,),
                )
                if cur.fetchone():
                    print(f"  skip  {version} (already applied)")
                    continue

                print(f"  apply {version} ...", end=" ", flush=True)
                cur.execute(sql_file.read_text())
                cur.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (version,),
                )
                print("done")

        conn.commit()
    print("Migrations complete.")


if __name__ == "__main__":
    run_migrations()
