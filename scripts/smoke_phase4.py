#!/usr/bin/env python3
"""Phase 4 smoke test: full end-to-end with real Excel download + openpyxl verification."""
from __future__ import annotations

import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

from db.helpers import create_report_run, insert_jobs, set_expected_jobs
from models.schemas import Job, JobPlan

BASE = "http://127.0.0.1:8000"
TIMEOUT = 90

import json


def _get(path):
    resp = urllib.request.urlopen(f"{BASE}{path}", timeout=10)
    return json.loads(resp.read())


plan = JobPlan(naics_codes=["238160", "238190", "562111"], target_count=4)
run = create_report_run("Phase 4 smoke: roofing + waste mgmt Houston", plan)
print(f"Run ID: {run.id}")

jobs = [
    Job(
        report_run_id=run.id,
        job_type="decision_maker",
        dedupe_key=f"dm:SMOKE4_{i}",
        payload={
            "taxpayer_number": f"SMOKE4_{i}",
            "taxpayer_name": f"Smoke Test Company {i}",
            "outlet_naics_code": ["238160", "238190", "562111", "238160"][i],
            "naics_category_name": "Specialty Trade Contractors",
            "outlet_address": f"{i}00 Westheimer Rd",
            "outlet_city": "HOUSTON",
            "outlet_state": "TX",
            "outlet_zip_code": "77001",
            "role_target": "owner or decision maker",
        },
    )
    for i in range(4)
]
jobs += [
    Job(
        report_run_id=run.id,
        job_type="industry_article",
        dedupe_key=f"article:238160:SMOKE4",
        payload={"naics_code": "238160", "week_of_year": "2026-W17"},
    )
]
insert_jobs(jobs)
set_expected_jobs(run.id, len(jobs))
print(f"Inserted {len(jobs)} jobs (4 DM + 1 article)")
print("Polling for completion...\n")

deadline = time.time() + TIMEOUT
while time.time() < deadline:
    data = _get(f"/api/reports/{run.id}")
    prog = data["progress"]
    print(f"  {data['status']:<12} completed={prog['completed']} failed={prog['failed']} expected={prog['expected']}")
    if data["status"] in ("complete", "failed"):
        break
    time.sleep(2)
else:
    print("Timeout!")
    sys.exit(1)

if data["status"] != "complete":
    print(f"Run ended in unexpected state: {data['status']}")
    sys.exit(1)

print(f"\nRun complete. Downloading Excel...")

try:
    resp = urllib.request.urlopen(f"{BASE}/api/reports/{run.id}/download", timeout=15)
    raw = resp.read()
except urllib.error.HTTPError as e:
    print(f"Download failed: {e.code} {e.reason}")
    sys.exit(1)

print(f"Downloaded {len(raw):,} bytes")
assert raw[:2] == b"PK", "Response is not a valid xlsx (missing PK magic)"

# Write to disk and verify with openpyxl
out = Path("reports") / f"smoke4_{run.id}.xlsx"
out.write_bytes(raw)
print(f"Saved to: {out}")

import openpyxl
wb = openpyxl.load_workbook(out)
ws = wb.active
print(f"\nExcel summary:")
print(f"  Sheet name : {ws.title}")
print(f"  Rows       : {ws.max_row} (including header)")
print(f"  Columns    : {ws.max_column}")
print(f"\n  Headers:")
for col in range(1, ws.max_column + 1):
    print(f"    col {col:02d}: {ws.cell(row=1, column=col).value}")

print(f"\n  Data rows:")
for row_idx in range(2, ws.max_row + 1):
    company = ws.cell(row=row_idx, column=1).value
    dm = ws.cell(row=row_idx, column=4).value
    email = ws.cell(row=row_idx, column=7).value
    article = ws.cell(row=row_idx, column=9).value
    print(f"    [{row_idx-1}] {company} | dm={dm} | email={email} | article={article!r:.40s}")

print("\nSmoke test passed.")
