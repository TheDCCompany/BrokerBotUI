"""Integration tests for DB helper functions.

Most tests use the db_conn fixture (transactional rollback — no persistent state).
Concurrency and lease-expiry tests commit real data and clean up explicitly.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

from db.connection import get_database_url
from db.helpers import (
    all_jobs_done,
    claim_next_job,
    complete_job,
    create_report_run,
    fail_job,
    get_run_status,
    increment_run_counter,
    insert_jobs,
    set_expected_jobs,
)
from models.schemas import Job, JobPlan


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _plan(**kwargs) -> JobPlan:
    defaults: dict = {"naics_codes": ["238"], "target_count": 5}
    defaults.update(kwargs)
    return JobPlan(**defaults)


def _make_jobs(run_id, n: int = 3, job_type: str = "decision_maker") -> list[Job]:
    return [
        Job(
            report_run_id=run_id,
            job_type=job_type,
            dedupe_key=f"{job_type}:{run_id}:{i}",
            payload={"taxpayer_number": f"TXN{i}"},
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# create_report_run
# ---------------------------------------------------------------------------

def test_create_report_run_happy_path(db_conn):
    run = create_report_run("Find roofers", _plan(), conn=db_conn)
    assert run.id is not None
    assert run.status == "pending"
    assert run.prompt == "Find roofers"
    assert run.job_plan.naics_codes == ["238"]
    assert run.expected_jobs == 0
    assert run.completed_jobs == 0


def test_create_report_run_stores_full_plan(db_conn):
    plan = _plan(include_outreach_blurb=True, target_count=10)
    run = create_report_run("Waste mgmt search", plan, conn=db_conn)
    assert run.job_plan.include_outreach_blurb is True
    assert run.job_plan.target_count == 10


# ---------------------------------------------------------------------------
# insert_jobs
# ---------------------------------------------------------------------------

def test_insert_jobs_happy_path(db_conn):
    run = create_report_run("Insert test", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=3), conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM jobs WHERE report_run_id = %s", (str(run.id),))
        assert cur.fetchone()[0] == 3


def test_insert_jobs_idempotent(db_conn):
    run = create_report_run("Idempotency test", _plan(), conn=db_conn)
    jobs = _make_jobs(run.id, n=2)
    insert_jobs(jobs, conn=db_conn)
    insert_jobs(jobs, conn=db_conn)  # second call must be a no-op

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM jobs WHERE report_run_id = %s", (str(run.id),))
        assert cur.fetchone()[0] == 2


def test_insert_jobs_empty_list_is_noop(db_conn):
    insert_jobs([], conn=db_conn)  # must not raise


# ---------------------------------------------------------------------------
# claim_next_job
# ---------------------------------------------------------------------------

def test_claim_next_job_returns_oldest_job(db_conn):
    run = create_report_run("Claim test", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    job = claim_next_job("worker-1", lease_seconds=60, conn=db_conn)
    assert job is not None
    assert job.status == "running"
    assert job.locked_by == "worker-1"
    assert job.attempts == 1
    assert job.locked_until is not None


def test_claim_next_job_returns_none_when_no_jobs(db_conn):
    job = claim_next_job("worker-1", conn=db_conn)
    assert job is None


def test_claim_next_job_increments_attempts(db_conn):
    run = create_report_run("Attempts test", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    job1 = claim_next_job("worker-1", conn=db_conn)
    assert job1.attempts == 1
    # Reset to pending manually so we can claim again
    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET status='pending', locked_by=NULL, locked_until=NULL WHERE id=%s",
            (str(job1.id),),
        )
    job2 = claim_next_job("worker-2", conn=db_conn)
    assert job2.attempts == 2


# ---------------------------------------------------------------------------
# complete_job
# ---------------------------------------------------------------------------

def test_complete_job_sets_done_and_result(db_conn):
    run = create_report_run("Complete test", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    job = claim_next_job("worker-1", conn=db_conn)
    complete_job(job.id, {"name": "John Smith", "title": "Owner"}, conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT status, result FROM jobs WHERE id = %s", (str(job.id),))
        status, result = cur.fetchone()
    assert status == "done"
    assert result["name"] == "John Smith"


def test_complete_job_clears_lock(db_conn):
    run = create_report_run("Lock clear test", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    job = claim_next_job("worker-1", conn=db_conn)
    complete_job(job.id, {}, conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT locked_by, locked_until FROM jobs WHERE id = %s", (str(job.id),))
        row = cur.fetchone()
    assert row[0] is None
    assert row[1] is None


# ---------------------------------------------------------------------------
# fail_job
# ---------------------------------------------------------------------------

def test_fail_job_resets_to_pending_when_under_max(db_conn):
    run = create_report_run("Fail retry", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    job = claim_next_job("worker-1", conn=db_conn)  # attempts=1
    fail_job(job.id, "timeout", max_attempts=3, conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT status, last_error FROM jobs WHERE id = %s", (str(job.id),))
        status, last_error = cur.fetchone()
    assert status == "pending"
    assert last_error == "timeout"


def test_fail_job_permanently_fails_at_max_attempts(db_conn):
    run = create_report_run("Fail permanent", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    for _ in range(3):
        job = claim_next_job("worker-1", conn=db_conn)
        assert job is not None, "Expected to claim a pending/retried job"
        fail_job(job.id, "persistent error", max_attempts=3, conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT status, attempts FROM jobs WHERE report_run_id = %s", (str(run.id),))
        status, attempts = cur.fetchone()
    assert status == "failed"
    assert attempts == 3


# ---------------------------------------------------------------------------
# increment_run_counter
# ---------------------------------------------------------------------------

def test_increment_run_counter_completed(db_conn):
    run = create_report_run("Counter completed", _plan(), conn=db_conn)
    increment_run_counter(run.id, "completed", conn=db_conn)
    increment_run_counter(run.id, "completed", conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT completed_jobs FROM report_runs WHERE id = %s", (str(run.id),))
        assert cur.fetchone()[0] == 2


def test_increment_run_counter_failed(db_conn):
    run = create_report_run("Counter failed", _plan(), conn=db_conn)
    increment_run_counter(run.id, "failed", conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT failed_jobs FROM report_runs WHERE id = %s", (str(run.id),))
        assert cur.fetchone()[0] == 1


# ---------------------------------------------------------------------------
# all_jobs_done
# ---------------------------------------------------------------------------

def test_all_jobs_done_false_when_pending(db_conn):
    run = create_report_run("Not done", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=2), conn=db_conn)
    assert all_jobs_done(run.id, conn=db_conn) is False


def test_all_jobs_done_true_when_all_completed(db_conn):
    run = create_report_run("All done complete", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=2), conn=db_conn)

    for _ in range(2):
        job = claim_next_job("worker-1", conn=db_conn)
        complete_job(job.id, {}, conn=db_conn)

    assert all_jobs_done(run.id, conn=db_conn) is True


def test_all_jobs_done_true_when_all_failed(db_conn):
    run = create_report_run("All done failed", _plan(), conn=db_conn)
    insert_jobs(_make_jobs(run.id, n=1), conn=db_conn)

    for _ in range(3):
        job = claim_next_job("worker-1", conn=db_conn)
        fail_job(job.id, "error", max_attempts=3, conn=db_conn)

    assert all_jobs_done(run.id, conn=db_conn) is True


def test_all_jobs_done_false_when_run_has_no_jobs(db_conn):
    run = create_report_run("Empty run", _plan(), conn=db_conn)
    # No jobs inserted — total=0, so all_jobs_done should be False (not vacuously true).
    assert all_jobs_done(run.id, conn=db_conn) is False


# ---------------------------------------------------------------------------
# get_run_status
# ---------------------------------------------------------------------------

def test_get_run_status_returns_dict(db_conn):
    run = create_report_run("Status test", _plan(), conn=db_conn)
    status = get_run_status(run.id, conn=db_conn)
    assert status["status"] == "pending"
    assert status["prompt"] == "Status test"
    assert status["expected_jobs"] == 0


def test_get_run_status_not_found_returns_empty(db_conn):
    result = get_run_status(uuid4(), conn=db_conn)
    assert result == {}


# ---------------------------------------------------------------------------
# set_expected_jobs
# ---------------------------------------------------------------------------

def test_set_expected_jobs(db_conn):
    run = create_report_run("Expected jobs test", _plan(), conn=db_conn)
    set_expected_jobs(run.id, 42, conn=db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT expected_jobs FROM report_runs WHERE id = %s", (str(run.id),))
        assert cur.fetchone()[0] == 42


# ---------------------------------------------------------------------------
# Concurrency test — requires committed data and real parallel connections
# ---------------------------------------------------------------------------

def test_claim_next_job_no_duplicate_claims():
    """Two workers racing to claim never receive the same job."""
    url = get_database_url()
    plan = _plan()

    run = create_report_run("Concurrency test", plan)  # conn=None → auto-commits
    run_id = run.id
    insert_jobs(_make_jobs(run_id, n=5))  # auto-commits

    claimed_ids: list = []
    lock = threading.Lock()

    def worker(worker_id: str) -> None:
        for _ in range(10):
            job = claim_next_job(worker_id)  # each call opens+commits its own conn
            if job:
                with lock:
                    claimed_ids.append(job.id)

    threads = [threading.Thread(target=worker, args=(f"worker-{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    try:
        # Primary: no duplicate claims between our two test threads.
        assert len(set(claimed_ids)) == len(claimed_ids), "Duplicate job claims detected"
        # Secondary: all 5 jobs for this run are in a non-pending state
        # (the live worker may have taken some, which is also correct behaviour).
        with psycopg.connect(url) as c:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM jobs WHERE report_run_id = %s AND status = 'pending'",
                    (str(run_id),),
                )
                assert cur.fetchone()[0] == 0, "Some jobs were never claimed"
    finally:
        with psycopg.connect(url) as c:
            with c.cursor() as cur:
                cur.execute("DELETE FROM report_runs WHERE id = %s", (str(run_id),))
            c.commit()


# ---------------------------------------------------------------------------
# Lease expiration test — requires committed data
# ---------------------------------------------------------------------------

def test_expired_lease_job_can_be_reclaimed():
    """A running job whose lease has expired can be claimed by another worker."""
    url = get_database_url()
    plan = _plan()

    run = create_report_run("Lease test", plan)  # auto-commits
    run_id = run.id
    insert_jobs(_make_jobs(run_id, n=1))  # auto-commits

    job = claim_next_job("worker-1", lease_seconds=300)  # auto-commits
    assert job is not None

    # Backdate locked_until so the lease looks expired.
    with psycopg.connect(url) as c:
        with c.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = %s",
                (str(job.id),),
            )
        c.commit()

    reclaimed = claim_next_job("worker-2", lease_seconds=300)  # auto-commits
    try:
        assert reclaimed is not None, "Expected worker-2 to reclaim the expired job"
        assert reclaimed.id == job.id
        assert reclaimed.locked_by == "worker-2"
        assert reclaimed.attempts == 2
    finally:
        with psycopg.connect(url) as c:
            with c.cursor() as cur:
                cur.execute("DELETE FROM report_runs WHERE id = %s", (str(run_id),))
            c.commit()
