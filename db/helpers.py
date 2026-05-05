from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Generator, Literal, Optional
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from db.connection import get_connection
from models.schemas import Job, JobPlan, ReportRun


@contextmanager
def _conn_ctx(conn: Optional[psycopg.Connection]) -> Generator[psycopg.Connection, None, None]:
    """Yield the caller-supplied connection, or open+commit+close our own."""
    if conn is not None:
        yield conn
    else:
        own = get_connection()
        try:
            yield own
            own.commit()
        except Exception:
            own.rollback()
            raise
        finally:
            own.close()


# ---------------------------------------------------------------------------
# Row mappers
# ---------------------------------------------------------------------------

def _row_to_report_run(row: dict) -> ReportRun:
    return ReportRun(
        id=row["id"],
        prompt=row["prompt"],
        job_plan=JobPlan.model_validate(row["job_plan"]),
        status=row["status"],
        expected_jobs=row["expected_jobs"],
        completed_jobs=row["completed_jobs"],
        failed_jobs=row["failed_jobs"],
        result_path=row["result_path"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_job(row: dict) -> Job:
    return Job(
        id=row["id"],
        report_run_id=row["report_run_id"],
        job_type=row["job_type"],
        dedupe_key=row["dedupe_key"],
        payload=row["payload"],
        result=row["result"],
        status=row["status"],
        attempts=row["attempts"],
        last_error=row["last_error"],
        locked_by=row["locked_by"],
        locked_until=row["locked_until"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


# ---------------------------------------------------------------------------
# Report run helpers
# ---------------------------------------------------------------------------

def get_report_run(
    run_id: UUID,
    conn: Optional[psycopg.Connection] = None,
) -> Optional[Any]:
    """Return a ReportRun model for run_id, or None if not found."""
    sql = """
        SELECT id, prompt, job_plan, status, expected_jobs, completed_jobs,
               failed_jobs, result_path, error, created_at, updated_at
        FROM report_runs WHERE id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (str(run_id),))
            row = cur.fetchone()
    return _row_to_report_run(row) if row else None


def try_set_assembling(
    run_id: UUID,
    conn: Optional[psycopg.Connection] = None,
) -> bool:
    """Atomically set run status to 'assembling' if it isn't already terminal.

    Returns True if we won the race (status was updated), False otherwise.
    """
    sql = """
        UPDATE report_runs
        SET status = 'assembling', updated_at = now()
        WHERE id = %s
          AND status NOT IN ('assembling', 'complete', 'failed')
        RETURNING id
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (str(run_id),))
            return cur.fetchone() is not None


def create_report_run(
    prompt: str,
    plan: JobPlan,
    conn: Optional[psycopg.Connection] = None,
) -> ReportRun:
    sql = """
        INSERT INTO report_runs (prompt, job_plan, status)
        VALUES (%s, %s, 'pending')
        RETURNING id, prompt, job_plan, status, expected_jobs, completed_jobs,
                  failed_jobs, result_path, error, created_at, updated_at
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (prompt, plan.model_dump_json()))
            return _row_to_report_run(cur.fetchone())


def get_run_status(
    run_id: UUID,
    conn: Optional[psycopg.Connection] = None,
) -> dict:
    sql = """
        SELECT id, prompt, status, expected_jobs, completed_jobs, failed_jobs,
               result_path, error, created_at, updated_at
        FROM report_runs
        WHERE id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (str(run_id),))
            row = cur.fetchone()
    return dict(row) if row else {}


def update_run_status(
    run_id: UUID,
    status: str,
    conn: Optional[psycopg.Connection] = None,
    *,
    result_path: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    sql = """
        UPDATE report_runs
        SET status = %s, result_path = %s, error = %s, updated_at = now()
        WHERE id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (status, result_path, error, str(run_id)))


def set_expected_jobs(
    run_id: UUID,
    count: int,
    conn: Optional[psycopg.Connection] = None,
) -> None:
    sql = "UPDATE report_runs SET expected_jobs = %s, updated_at = now() WHERE id = %s"
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (count, str(run_id)))


def increment_run_counter(
    run_id: UUID,
    kind: Literal["completed", "failed"],
    conn: Optional[psycopg.Connection] = None,
) -> None:
    col = "completed_jobs" if kind == "completed" else "failed_jobs"
    sql = f"UPDATE report_runs SET {col} = {col} + 1, updated_at = now() WHERE id = %s"
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (str(run_id),))


# ---------------------------------------------------------------------------
# Job helpers
# ---------------------------------------------------------------------------

def insert_jobs(
    jobs: list[Job],
    conn: Optional[psycopg.Connection] = None,
) -> None:
    if not jobs:
        return
    sql = """
        INSERT INTO jobs (report_run_id, job_type, dedupe_key, payload, status)
        VALUES (%s, %s, %s, %s, 'pending')
        ON CONFLICT (report_run_id, dedupe_key) DO NOTHING
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            for job in jobs:
                cur.execute(sql, (
                    str(job.report_run_id),
                    job.job_type,
                    job.dedupe_key,
                    json.dumps(job.payload) if job.payload is not None else None,
                ))


def claim_next_job(
    worker_id: str,
    lease_seconds: int = 300,
    conn: Optional[psycopg.Connection] = None,
) -> Optional[Job]:
    """Atomically claim the oldest claimable job. Returns None if none available.

    Claimable = pending, OR running with an expired lease (enables worker recovery).
    """
    sql = """
        UPDATE jobs
        SET status       = 'running',
            locked_by    = %s,
            locked_until = now() + (%s || ' seconds')::interval,
            attempts     = attempts + 1,
            updated_at   = now()
        WHERE id = (
            SELECT id FROM jobs
            WHERE status = 'pending'
               OR (status = 'running' AND locked_until < now())
            ORDER BY created_at
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING id, report_run_id, job_type, dedupe_key, payload, result,
                  status, attempts, last_error, locked_by, locked_until,
                  created_at, updated_at
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (worker_id, str(lease_seconds)))
            row = cur.fetchone()
    return _row_to_job(row) if row else None


def complete_job(
    job_id: UUID,
    result: dict[str, Any],
    conn: Optional[psycopg.Connection] = None,
) -> None:
    sql = """
        UPDATE jobs
        SET status       = 'done',
            result       = %s,
            locked_by    = NULL,
            locked_until = NULL,
            updated_at   = now()
        WHERE id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (json.dumps(result), str(job_id)))


def fail_job(
    job_id: UUID,
    error: str,
    max_attempts: int = 3,
    conn: Optional[psycopg.Connection] = None,
) -> None:
    """Mark job failed or reset to pending for retry, depending on attempt count."""
    sql = """
        UPDATE jobs
        SET status       = CASE WHEN attempts >= %s THEN 'failed' ELSE 'pending' END,
            last_error   = %s,
            locked_by    = NULL,
            locked_until = NULL,
            updated_at   = now()
        WHERE id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (max_attempts, error, str(job_id)))


def all_jobs_done(
    run_id: UUID,
    conn: Optional[psycopg.Connection] = None,
) -> bool:
    """True when every job for a run is in a terminal state (done or failed)."""
    sql = """
        SELECT
            COUNT(*) FILTER (WHERE status NOT IN ('done', 'failed')) AS active,
            COUNT(*) AS total
        FROM jobs
        WHERE report_run_id = %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor() as cur:
            cur.execute(sql, (str(run_id),))
            active, total = cur.fetchone()
    return total > 0 and active == 0


def get_recent_runs(
    limit: int = 10,
    conn: Optional[psycopg.Connection] = None,
) -> list[dict]:
    """Return the most recently created report_runs, newest first."""
    sql = """
        SELECT id, prompt, status, expected_jobs, completed_jobs, failed_jobs,
               result_path, created_at, updated_at
        FROM report_runs
        ORDER BY created_at DESC
        LIMIT %s
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (limit,))
            return [dict(r) for r in cur.fetchall()]


def get_preview_rows(
    run_id: UUID,
    conn: Optional[psycopg.Connection] = None,
) -> list[dict]:
    """Return assembled preview rows from the openclaw_batch job result."""
    sql = """
        SELECT payload, result
        FROM jobs
        WHERE report_run_id = %s
          AND job_type      = 'openclaw_batch'
          AND status        = 'done'
        LIMIT 1
    """
    with _conn_ctx(conn) as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (str(run_id),))
            row = cur.fetchone()

    if not row or not row["result"]:
        return []

    companies      = (row["payload"] or {}).get("companies", [])
    dm_results     = (row["result"] or {}).get("decision_makers", {})
    article_results = (row["result"] or {}).get("articles", {})

    rows = []
    for company in companies:
        txn   = company.get("taxpayer_number") or company.get("id", "").removeprefix("dm_")
        naics = company.get("naics_code", "")
        dm    = dm_results.get(txn) or {}
        art   = article_results.get(naics) or {}
        rows.append({
            "company_name":       company.get("name", ""),
            "naics_code":         naics,
            "address":            company.get("address", ""),
            "dm_name":            dm.get("name"),
            "dm_title":           dm.get("title"),
            "dm_linkedin":        dm.get("linkedin"),
            "dm_email":           dm.get("email"),
            "dm_email_confidence": dm.get("email_confidence"),
            "article_title":      art.get("title"),
            "article_url":        art.get("url"),
            "outreach_blurb":     None,
        })
    return rows
