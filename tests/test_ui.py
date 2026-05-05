"""Flask test-client tests for UI routes."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest

from models.schemas import JobPlan, ReportRun


def _fake_run_dict(**kwargs):
    rid = kwargs.pop("id", uuid4())
    now = datetime.now(timezone.utc)
    return {
        "id": rid,
        "prompt": kwargs.get("prompt", "Find roofers"),
        "status": kwargs.get("status", "running"),
        "expected_jobs": kwargs.get("expected_jobs", 10),
        "completed_jobs": kwargs.get("completed_jobs", 3),
        "failed_jobs": kwargs.get("failed_jobs", 0),
        "result_path": kwargs.get("result_path", None),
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
# Home page (GET /)
# ---------------------------------------------------------------------------

def test_home_page_renders(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    assert resp.status_code == 200


def test_home_page_contains_deal_sourcing_headline(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert "Find your next deal" in html


def test_home_page_contains_prompt_form(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert 'id="deal-form"' in html
    assert 'id="deal-prompt"' in html
    assert 'id="deal-btn"' in html


def test_home_page_contains_example_chips(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert "chip" in html
    assert "fillPrompt" in html


def test_home_page_does_not_contain_old_sql_ui(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert "Generated SQL" not in html
    assert "Read-only SQL" not in html
    assert "sql-block" not in html


def test_home_page_shows_recent_runs(client):
    runs = [
        _fake_run_dict(prompt="Find roofers", status="complete"),
        _fake_run_dict(prompt="Find waste mgmt", status="running"),
    ]
    with patch("app.get_recent_runs", return_value=runs):
        resp = client.get("/")
    html = resp.data.decode()
    assert "Find roofers" in html
    assert "Find waste mgmt" in html
    assert "status-complete" in html
    assert "status-running" in html


def test_home_page_hides_runs_section_when_empty(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert "runs-list" not in html


def test_home_page_run_links_point_to_detail(client):
    rid = uuid4()
    runs = [_fake_run_dict(id=rid, prompt="Test", status="complete")]
    with patch("app.get_recent_runs", return_value=runs):
        resp = client.get("/")
    html = resp.data.decode()
    assert f"/reports/{rid}" in html


def test_home_page_all_status_badge_classes_rendered(client):
    runs = [
        _fake_run_dict(status="pending"),
        _fake_run_dict(status="running"),
        _fake_run_dict(status="complete"),
        _fake_run_dict(status="failed"),
    ]
    with patch("app.get_recent_runs", return_value=runs):
        resp = client.get("/")
    html = resp.data.decode()
    for status in ("pending", "running", "complete", "failed"):
        assert f"status-{status}" in html


def test_home_page_js_posts_to_api(client):
    with patch("app.get_recent_runs", return_value=[]):
        resp = client.get("/")
    html = resp.data.decode()
    assert "/api/reports" in html
    assert "window.location.href" in html


# ---------------------------------------------------------------------------
# Report detail page (GET /reports/<id>)
# ---------------------------------------------------------------------------

def test_report_detail_renders_for_valid_uuid(client):
    run_id = str(uuid4())
    resp = client.get(f"/reports/{run_id}")
    assert resp.status_code == 200
    assert run_id in resp.data.decode()


def test_report_detail_contains_progress_bar(client):
    resp = client.get(f"/reports/{uuid4()}")
    html = resp.data.decode()
    assert "progress-bar" in html
    assert "progress-fill" in html


def test_report_detail_contains_preview_table(client):
    resp = client.get(f"/reports/{uuid4()}")
    html = resp.data.decode()
    assert "preview-table" in html
    assert "preview-body" in html


def test_report_detail_contains_download_button(client):
    resp = client.get(f"/reports/{uuid4()}")
    html = resp.data.decode()
    assert "download-btn" in html
    assert "Download Excel" in html


def test_report_detail_polls_api(client):
    resp = client.get(f"/reports/{uuid4()}")
    html = resp.data.decode()
    assert "setInterval" in html
    assert "/api/reports/" in html


def test_report_detail_has_back_link(client):
    resp = client.get(f"/reports/{uuid4()}")
    assert 'href="/"' in resp.data.decode()


def test_report_detail_invalid_uuid_returns_404(client):
    resp = client.get("/reports/not-a-uuid")
    assert resp.status_code == 404


def test_report_detail_has_status_badge(client):
    resp = client.get(f"/reports/{uuid4()}")
    assert "status-badge" in resp.data.decode()
