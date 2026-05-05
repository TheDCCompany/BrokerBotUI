"""Worker process: polls the jobs table and dispatches to handlers.

Run standalone:
    python -m workers.runner

Environment:
    WORKER_CONCURRENCY  number of worker threads (default 2)
"""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from db.helpers import (
    all_jobs_done,
    claim_next_job,
    complete_job,
    fail_job,
    get_report_run,
    increment_run_counter,
    try_set_assembling,
    update_run_status,
)
from handlers import openclaw_batch

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
DEFAULT_POLL_INTERVAL = 2.0

# Lease covers the OpenClaw HTTP call + LLM interpretation for all items.
# Increase OPENCLAW_TIMEOUT in handlers/openclaw_batch.py if needed.
JOB_LEASE_SECONDS = openclaw_batch.OPENCLAW_TIMEOUT + 300

HANDLERS = {
    "openclaw_batch": openclaw_batch.handle,
}


def _trigger_assembly(run_id) -> None:
    """Attempt to win the assembly race, then build the Excel report."""
    if not try_set_assembling(run_id):
        logger.info("Run %s: assembly already claimed by another worker", run_id)
        return

    run = get_report_run(run_id)
    if run is None:
        logger.error("Run %s vanished before assembly could start", run_id)
        return

    logger.info("Run %s: starting assembly", run_id)
    try:
        from orchestrator.assembler import assemble
        assemble(run_id, run.job_plan)
    except Exception as exc:
        logger.error("Run %s: assembly failed: %s", run_id, exc)
        update_run_status(run_id, "failed", error=str(exc))


def _process_job(job, worker_id: str) -> None:
    logger.info("Worker %s: start job %s type=%s", worker_id, job.id, job.job_type)

    handler = HANDLERS.get(job.job_type)
    if handler is None:
        logger.error("Worker %s: unknown job_type %r — failing permanently", worker_id, job.job_type)
        fail_job(job.id, f"Unknown job_type: {job.job_type}", max_attempts=1)
        increment_run_counter(job.report_run_id, "failed")
        if all_jobs_done(job.report_run_id):
            _trigger_assembly(job.report_run_id)
        return

    try:
        result = handler(job.payload or {})
        complete_job(job.id, result)
        increment_run_counter(job.report_run_id, "completed")
        logger.info("Worker %s: job %s done", worker_id, job.id)

        if all_jobs_done(job.report_run_id):
            _trigger_assembly(job.report_run_id)

    except Exception as exc:
        logger.error("Worker %s: job %s failed (attempt %d): %s", worker_id, job.id, job.attempts, exc)
        fail_job(job.id, str(exc), max_attempts=MAX_ATTEMPTS)

        # Only count and check assembly when the job is permanently exhausted.
        if job.attempts >= MAX_ATTEMPTS:
            increment_run_counter(job.report_run_id, "failed")
            if all_jobs_done(job.report_run_id):
                _trigger_assembly(job.report_run_id)


def run_worker(
    worker_id: str,
    stop_event: threading.Event,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
) -> None:
    logger.info("Worker %s started", worker_id)
    while not stop_event.is_set():
        try:
            job = claim_next_job(worker_id, lease_seconds=JOB_LEASE_SECONDS)
        except Exception as exc:
            logger.error("Worker %s: error claiming job: %s", worker_id, exc)
            stop_event.wait(poll_interval)
            continue

        if job is None:
            stop_event.wait(poll_interval)
            continue

        try:
            _process_job(job, worker_id)
        except Exception as exc:
            logger.error("Worker %s: unhandled error processing job: %s", worker_id, exc)

    logger.info("Worker %s stopped", worker_id)


def run_workers(
    concurrency: int = 2,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    stop_event: Optional[threading.Event] = None,
) -> None:
    if stop_event is None:
        stop_event = threading.Event()

    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="worker") as executor:
        futures = [
            executor.submit(run_worker, f"worker-{i}", stop_event, poll_interval)
            for i in range(concurrency)
        ]
        try:
            for f in futures:
                f.result()
        except KeyboardInterrupt:
            logger.info("Shutdown requested — stopping workers")
            stop_event.set()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    concurrency = int(os.environ.get("WORKER_CONCURRENCY", "2"))
    logger.info("Starting %d worker(s)", concurrency)
    run_workers(concurrency=concurrency)
