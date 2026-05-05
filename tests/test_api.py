"""API endpoint tests — planner, dispatcher, and DB helpers are all mocked."""
from __future__ import annotations

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from models.schemas import JobPlan, ReportRun
from datetime import datetime, timezone


def _fake_run(run_id=None, status="running", expected=10, completed=0, failed=0):
    rid = run_id or uuid4()
    now = datetime.now(timezone.utc)
    return ReportRun(
        id=rid,
        prompt="Find roofers",
        job_plan=JobPlan(),
        status=status,
        expected_jobs=expected,
        completed_jobs=completed,
        failed_jobs=failed,
        created_at=now,
        updated_at=now,
    )


def _fake_status(run_id=None, status="running", expected=10, completed=5, failed=0, result_path=None):
    rid = run_id or uuid4()
    now = datetime.now(timezone.utc)
    return {
        "id": rid,
        "prompt": "Find roofers",
        "status": status,
        "expected_jobs": expected,
        "completed_jobs": completed,
        "failed_jobs": failed,
        "result_path": result_path,
        "created_at": now,
        "updated_at": now,
    }


@pytest.fixture
def client():
    from app import app
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# ---------------------------------------------------------------------------
# POST /api/reports
# ---------------------------------------------------------------------------

def test_post_reports_happy_path(client):
    run = _fake_run()
    with patch("app.generate_plan", return_value=JobPlan()) as mock_plan, \
         patch("app.create_report_run", return_value=run) as mock_create, \
         patch("app.update_run_status") as mock_status, \
         patch("app.dispatch_jobs", return_value=10) as mock_dispatch:

        resp = client.post("/api/reports", json={"prompt": "Find roofers in Houston"})

    assert resp.status_code == 201
    data = resp.get_json()
    assert data["report_run_id"] == str(run.id)
    assert data["expected_jobs"] == 10
    mock_plan.assert_called_once()
    mock_create.assert_called_once()
    mock_dispatch.assert_called_once()


def test_post_reports_missing_prompt_returns_400(client):
    resp = client.post("/api/reports", json={})
    assert resp.status_code == 400
    assert "prompt" in resp.get_json()["error"].lower()


def test_post_reports_empty_prompt_returns_400(client):
    resp = client.post("/api/reports", json={"prompt": "   "})
    assert resp.status_code == 400


def test_post_reports_no_body_returns_400(client):
    resp = client.post("/api/reports", content_type="application/json", data="")
    assert resp.status_code == 400


def test_post_reports_planner_error_returns_500(client):
    from orchestrator.planner import PlannerError
    with patch("app.generate_plan", side_effect=PlannerError("LLM unavailable")):
        resp = client.post("/api/reports", json={"prompt": "Find roofers"})
    assert resp.status_code == 500
    assert "Planning failed" in resp.get_json()["error"]


def test_post_reports_dispatch_error_fails_run(client):
    run = _fake_run()
    with patch("app.generate_plan", return_value=JobPlan()), \
         patch("app.create_report_run", return_value=run), \
         patch("app.update_run_status") as mock_status, \
         patch("app.dispatch_jobs", side_effect=RuntimeError("DB down")):

        resp = client.post("/api/reports", json={"prompt": "Find roofers"})

    assert resp.status_code == 500
    # update_run_status should have been called to mark it failed
    calls = [str(c) for c in mock_status.call_args_list]
    assert any("failed" in c for c in calls)


# ---------------------------------------------------------------------------
# GET /api/reports/<id>
# ---------------------------------------------------------------------------

def test_get_report_while_running(client):
    run_id = uuid4()
    status = _fake_status(run_id=run_id, status="running", expected=10, completed=4)
    with patch("app.get_run_status", return_value=status):
        resp = client.get(f"/api/reports/{run_id}")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["id"] == str(run_id)
    assert data["status"] == "running"
    assert data["progress"]["completed"] == 4
    assert data["progress"]["expected"] == 10
    assert data["progress"]["failed"] == 0


def test_get_report_when_complete(client):
    run_id = uuid4()
    status = _fake_status(
        run_id=run_id, status="complete", expected=10, completed=10,
        result_path="/tmp/report.xlsx",
    )
    with patch("app.get_run_status", return_value=status):
        resp = client.get(f"/api/reports/{run_id}")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "complete"
    assert "result_url" in data
    assert data["result_url"] == f"/api/reports/{run_id}/download"


def test_get_report_not_found(client):
    with patch("app.get_run_status", return_value={}):
        resp = client.get(f"/api/reports/{uuid4()}")
    assert resp.status_code == 404


def test_get_report_invalid_uuid(client):
    resp = client.get("/api/reports/not-a-uuid")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/reports/<id>/preview
# ---------------------------------------------------------------------------

def test_preview_returns_rows(client):
    run_id = uuid4()
    fake_rows = [
        {
            "company_name": "ABC Roofing",
            "naics_code": "238160",
            "address": "123 Main St HOUSTON TX 77001",
            "dm_name": "John Smith",
            "dm_title": "Owner",
            "dm_linkedin": None,
            "dm_email": "john@abc.com",
            "dm_email_confidence": 0.9,
            "article_title": "Roofing Trends 2026",
            "article_url": "https://example.com",
            "outreach_blurb": None,
        }
    ]
    status = _fake_status(run_id=run_id)
    with patch("app.get_run_status", return_value=status), \
         patch("app.get_preview_rows", return_value=fake_rows):
        resp = client.get(f"/api/reports/{run_id}/preview")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["count"] == 1
    assert data["rows"][0]["company_name"] == "ABC Roofing"


def test_preview_returns_empty_when_no_jobs_done(client):
    run_id = uuid4()
    status = _fake_status(run_id=run_id, status="running", completed=0)
    with patch("app.get_run_status", return_value=status), \
         patch("app.get_preview_rows", return_value=[]):
        resp = client.get(f"/api/reports/{run_id}/preview")

    assert resp.status_code == 200
    assert resp.get_json()["count"] == 0


def test_preview_not_found(client):
    with patch("app.get_run_status", return_value={}):
        resp = client.get(f"/api/reports/{uuid4()}/preview")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/reports/<id>/download
# ---------------------------------------------------------------------------

def test_download_returns_404_when_not_complete(client):
    run_id = uuid4()
    status = _fake_status(run_id=run_id, status="running")
    with patch("app.get_run_status", return_value=status):
        resp = client.get(f"/api/reports/{run_id}/download")
    assert resp.status_code == 404


def test_download_returns_404_when_no_result_path(client):
    run_id = uuid4()
    status = _fake_status(run_id=run_id, status="complete", result_path=None)
    with patch("app.get_run_status", return_value=status):
        resp = client.get(f"/api/reports/{run_id}/download")
    assert resp.status_code == 404


def test_download_not_found_for_unknown_run(client):
    with patch("app.get_run_status", return_value={}):
        resp = client.get(f"/api/reports/{uuid4()}/download")
    assert resp.status_code == 404


def test_download_streams_file_when_complete(client, tmp_path):
    """When run is complete with a result_path, the file is streamed."""
    import openpyxl

    # Create a minimal real xlsx file in tmp_path.
    xlsx_path = tmp_path / "report_test.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["Company Name", "Email"])
    wb.active.append(["Test Corp", "test@example.com"])
    wb.save(xlsx_path)

    run_id = uuid4()
    status = _fake_status(
        run_id=run_id,
        status="complete",
        result_path=str(xlsx_path),
    )
    with patch("app.get_run_status", return_value=status):
        resp = client.get(f"/api/reports/{run_id}/download")

    assert resp.status_code == 200
    # openpyxl xlsx files start with the PK zip magic bytes
    assert resp.data[:2] == b"PK"
