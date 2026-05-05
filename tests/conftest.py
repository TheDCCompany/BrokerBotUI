from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")


@pytest.fixture(scope="session", autouse=True)
def stop_worker_for_test_session():
    """Kill any live worker process and abandon orphaned running jobs.

    Tests that commit real data to the shared DB must not compete with a live
    worker. Jobs left in 'running' state with expired leases are marked failed
    so they cannot be reclaimed by worker threads inside tests.
    The worker is safe to restart manually after `pytest` exits.
    """
    result = subprocess.run(
        ["pkill", "-f", "workers.runner"],
        capture_output=True,
    )
    if result.returncode == 0:
        time.sleep(1)  # let existing connections drain

    # Abandon any jobs the killed worker left in mid-flight.
    url = os.environ.get("DATABASE_URL", "")
    if url:
        try:
            import psycopg as _psycopg
            with _psycopg.connect(url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE jobs SET status='failed', last_error='abandoned: worker killed during test setup' "
                        "WHERE status='running' AND locked_until < now()"
                    )
                conn.commit()
        except Exception:
            pass  # non-fatal — tests will surface issues if any remain

    yield
    # Do NOT restart the worker automatically — user controls that.


@pytest.fixture
def db_conn():
    """Connection whose transaction is rolled back after each test.

    Helpers that receive this conn will NOT commit (caller-managed mode), so
    all writes stay in the implicit transaction and disappear on rollback.
    """
    url = os.environ["DATABASE_URL"]
    conn = psycopg.connect(url)
    conn.autocommit = False
    yield conn
    conn.rollback()
    conn.close()
