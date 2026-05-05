#!/usr/bin/env python3
"""Phase 3 smoke test: inject a pre-planned run and verify all API endpoints."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

from db.helpers import create_report_run, get_run_status, insert_jobs, set_expected_jobs
from models.schemas import Job, JobPlan

BASE = "http://127.0.0.1:8000"
TIMEOUT = 60


def _get(path: str) -> dict:
    resp = urllib.request.urlopen(f"{BASE}{path}", timeout=10)
    return json.loads(resp.read())


plan = JobPlan(naics_codes=["238160", "238190"], target_count=3)
run = create_report_run("Phase 3 smoke test — roofing contractors Houston", plan)
print(f"Created run: {run.id}")

jobs = [
    Job(
        report_run_id=run.id,
        job_type="decision_maker",
        dedupe_key=f"dm:SMOKE3_{i}",
        payload={
            "taxpayer_number": f"SMOKE3_{i}",
            "taxpayer_name": f"Smoke Roofing Co {i}",
            "outlet_naics_code": "238160",
            "naics_category_name": "Roofing Contractors",
            "outlet_address": f"{i}00 Westheimer Rd",
            "outlet_city": "HOUSTON",
            "outlet_state": "TX",
            "outlet_zip_code": "77001",
            "role_target": "owner or decision maker",
        },
    )
    for i in range(3)
]
insert_jobs(jobs)
set_expected_jobs(run.id, 3)
print(f"Inserted 3 jobs. Polling GET /api/reports/{run.id} ...\n")

deadline = time.time() + TIMEOUT
while time.time() < deadline:
    data = _get(f"/api/reports/{run.id}")
    prog = data["progress"]
    print(f"  status={data['status']:<12} completed={prog['completed']}  failed={prog['failed']}  expected={prog['expected']}")
    if data["status"] in ("complete", "failed"):
        break
    time.sleep(2)
else:
    print(f"\nTimeout after {TIMEOUT}s")
    sys.exit(1)

print(f"\nRun finished: {data['status']}")

# Preview endpoint
preview = _get(f"/api/reports/{run.id}/preview")
print(f"\nGET /api/reports/{run.id}/preview -> {preview['count']} row(s)")
for row in preview["rows"]:
    print(f"  company={row['company_name']}  dm_name={row['dm_name']}  dm_email={row['dm_email']}")

# Download endpoint (expect 404 until Phase 4)
try:
    urllib.request.urlopen(f"{BASE}/api/reports/{run.id}/download", timeout=5)
    print("ERROR: download should return 404 before Phase 4")
    sys.exit(1)
except urllib.error.HTTPError as exc:
    print(f"\nGET /api/reports/{run.id}/download -> {exc.code} (correct — Phase 4 wires this up)")

print("\nSmoke test passed.")
sys.exit(0 if data["status"] == "complete" else 1)
