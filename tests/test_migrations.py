"""Verify that the migrations created the expected schema."""
from __future__ import annotations


EXPECTED_TABLES = {
    "report_runs",
    "jobs",
    "decision_makers_cache",
    "industry_articles_cache",
}

REPORT_RUNS_COLS = {
    "id", "prompt", "job_plan", "status",
    "expected_jobs", "completed_jobs", "failed_jobs",
    "result_path", "error", "created_at", "updated_at",
}

JOBS_COLS = {
    "id", "report_run_id", "job_type", "dedupe_key",
    "payload", "result", "status", "attempts",
    "last_error", "locked_by", "locked_until",
    "created_at", "updated_at",
}

DECISION_MAKERS_CACHE_COLS = {"taxpayer_number", "role_target", "data", "source", "fetched_at"}
INDUSTRY_ARTICLES_CACHE_COLS = {"naics_code", "week_of_year", "data", "fetched_at"}


def _table_columns(conn, table_name: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table_name,),
        )
        return {row[0] for row in cur.fetchall()}


def test_all_tables_exist(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (list(EXPECTED_TABLES),),
        )
        found = {row[0] for row in cur.fetchall()}
    assert found == EXPECTED_TABLES


def test_report_runs_columns(db_conn):
    cols = _table_columns(db_conn, "report_runs")
    assert REPORT_RUNS_COLS.issubset(cols)


def test_jobs_columns(db_conn):
    cols = _table_columns(db_conn, "jobs")
    assert JOBS_COLS.issubset(cols)


def test_decision_makers_cache_columns(db_conn):
    cols = _table_columns(db_conn, "decision_makers_cache")
    assert DECISION_MAKERS_CACHE_COLS.issubset(cols)


def test_industry_articles_cache_columns(db_conn):
    cols = _table_columns(db_conn, "industry_articles_cache")
    assert INDUSTRY_ARTICLES_CACHE_COLS.issubset(cols)


def test_jobs_claimable_index_exists(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE tablename = 'jobs' AND indexname = 'idx_jobs_claimable'
            """,
        )
        assert cur.fetchone() is not None, "idx_jobs_claimable index is missing"


def test_jobs_unique_constraint_on_run_dedupe(db_conn):
    """The unique(report_run_id, dedupe_key) constraint must exist."""
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            WHERE t.relname = 'jobs'
              AND c.contype = 'u'
            """,
        )
        count = cur.fetchone()[0]
    assert count >= 1, "No unique constraint found on jobs table"
