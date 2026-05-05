#!/usr/bin/env python3
"""Phase 2 smoke test: insert a fake run + 5 jobs, watch the live worker process them."""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

from db.helpers import (
    create_report_run,
    get_run_status,
    insert_jobs,
    set_expected_jobs,
)
from models.schemas import Job, JobPlan

POLL_SECONDS = 2
TIMEOUT_SECONDS = 120

plan = JobPlan(naics_codes=["238", "562"], target_count=5)
run = create_report_run("Smoke test: commercial roofing Houston", plan)
print(f"Created run: {run.id}")

n_jobs = 5
jobs = [
    Job(
        report_run_id=run.id,
        job_type="decision_maker",
        dedupe_key=f"dm:{run.id}:{i}",
        payload={"taxpayer_number": f"SMOKE_{i}", "role_target": "owner or decision maker"},
    )
    for i in range(n_jobs)
]
insert_jobs(jobs)
set_expected_jobs(run.id, n_jobs)
print(f"Inserted {n_jobs} decision_maker jobs")
print("Polling for run completion (Ctrl-C to abort)...\n")

deadline = time.time() + TIMEOUT_SECONDS
while time.time() < deadline:
    status = get_run_status(run.id)
    if not status:
        print("Run not found — aborting")
        sys.exit(1)

    print(
        f"  status={status['status']:<12} "
        f"completed={status['completed_jobs']}  "
        f"failed={status['failed_jobs']}  "
        f"expected={status['expected_jobs']}"
    )

    if status["status"] in ("complete", "failed"):
        print(f"\nRun finished with status: {status['status']}")
        sys.exit(0 if status["status"] == "complete" else 1)

    time.sleep(POLL_SECONDS)

print(f"\nTimeout after {TIMEOUT_SECONDS}s — run did not finish")
sys.exit(1)
