"""Playwright E2E tests for the deal sourcing webapp.

Requires the Flask dev server running at http://127.0.0.1:8000.
All API calls are intercepted and mocked — no real DB or LLM calls.
Tests are skipped automatically when the server is not reachable.
"""
from __future__ import annotations

import json
import urllib.request
import urllib.error
from uuid import uuid4

import pytest

# ---------------------------------------------------------------------------
# Session fixture — skip if server not up
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def base_url():
    try:
        urllib.request.urlopen("http://127.0.0.1:8000/", timeout=2)
        return "http://127.0.0.1:8000"
    except Exception:
        pytest.skip("Flask server not running at port 8000 — skipping E2E tests")


FAKE_RUN_ID = str(uuid4())

RUNNING_STATUS = {
    "id": FAKE_RUN_ID,
    "status": "running",
    "progress": {"completed": 2, "expected": 5, "failed": 0},
}

COMPLETE_STATUS = {
    "id": FAKE_RUN_ID,
    "status": "complete",
    "progress": {"completed": 5, "expected": 5, "failed": 0},
    "result_url": f"/api/reports/{FAKE_RUN_ID}/download",
}

PREVIEW_ROWS = {
    "count": 2,
    "rows": [
        {
            "company_name": "ABC Roofing",
            "naics_code": "238160",
            "address": "123 Main St HOUSTON TX",
            "dm_name": "Jane Smith",
            "dm_title": "Owner",
            "dm_linkedin": None,
            "dm_email": "jane@abc.com",
            "dm_email_confidence": 0.9,
            "article_title": "Roofing Trends 2026",
            "article_url": "https://example.com/article",
            "outreach_blurb": None,
        },
        {
            "company_name": "XYZ Contractors",
            "naics_code": "238190",
            "address": "456 Oak Ave HOUSTON TX",
            "dm_name": "Bob Jones",
            "dm_title": "CEO",
            "dm_linkedin": None,
            "dm_email": "bob@xyz.com",
            "dm_email_confidence": 0.75,
            "article_title": None,
            "article_url": None,
            "outreach_blurb": None,
        },
    ],
}


# ---------------------------------------------------------------------------
# Home page tests
# ---------------------------------------------------------------------------

def test_home_page_loads(page, base_url):
    page.goto(base_url)
    assert "Deal Sourcing" in page.content()


def test_home_page_has_deal_form(page, base_url):
    page.goto(base_url)
    assert page.locator("#deal-form").is_visible()
    assert page.locator("#deal-prompt").is_visible()
    assert page.locator("#deal-btn").is_visible()


def test_submit_prompt_redirects_to_detail(page, base_url):
    # Mock POST /api/reports to return a fake run_id immediately.
    page.route(
        "**/api/reports",
        lambda route: route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({"report_run_id": FAKE_RUN_ID, "expected_jobs": 5}),
        )
        if route.request.method == "POST"
        else route.continue_(),
    )
    # Mock GET /api/reports/<id> and preview so the detail page doesn't error.
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(RUNNING_STATUS),
        ),
    )
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"count": 0, "rows": []}),
        ),
    )

    page.goto(base_url)
    page.fill("#deal-prompt", "Find roofing contractors in Houston")
    page.click("#deal-btn")
    page.wait_for_url(f"**/reports/{FAKE_RUN_ID}", timeout=5000)
    assert FAKE_RUN_ID in page.url


# ---------------------------------------------------------------------------
# Report detail page tests
# ---------------------------------------------------------------------------

def test_detail_page_shows_status_badge(page, base_url):
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(RUNNING_STATUS),
        ),
    )
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"count": 0, "rows": []}),
        ),
    )

    page.goto(f"{base_url}/reports/{FAKE_RUN_ID}")
    page.wait_for_selector(".status-badge", timeout=3000)
    badge = page.locator("#status-badge")
    assert badge.is_visible()


def test_detail_page_shows_progress_bar(page, base_url):
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(RUNNING_STATUS),
        ),
    )
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"count": 0, "rows": []}),
        ),
    )

    page.goto(f"{base_url}/reports/{FAKE_RUN_ID}")
    page.wait_for_selector(".progress-bar", timeout=3000)
    assert page.locator(".progress-bar").is_visible()


def test_detail_page_shows_preview_rows(page, base_url):
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(RUNNING_STATUS),
        ),
    )
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(PREVIEW_ROWS),
        ),
    )

    page.goto(f"{base_url}/reports/{FAKE_RUN_ID}")
    page.wait_for_selector("#preview-body tr:not(:first-child)", timeout=4000)
    content = page.locator("#preview-table").inner_text()
    assert "ABC Roofing" in content
    assert "Jane Smith" in content


def test_detail_page_download_button_hidden_while_running(page, base_url):
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(RUNNING_STATUS),
        ),
    )
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"count": 0, "rows": []}),
        ),
    )

    page.goto(f"{base_url}/reports/{FAKE_RUN_ID}")
    page.wait_for_selector(".status-badge", timeout=3000)
    assert not page.locator("#download-btn").is_visible()


def test_detail_page_download_button_appears_when_complete(page, base_url):
    call_count = {"n": 0}

    def status_handler(route):
        # First call returns running, subsequent return complete.
        call_count["n"] += 1
        payload = RUNNING_STATUS if call_count["n"] <= 1 else COMPLETE_STATUS
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(payload),
        )

    page.route(f"**/api/reports/{FAKE_RUN_ID}", status_handler)
    page.route(
        f"**/api/reports/{FAKE_RUN_ID}/preview",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(PREVIEW_ROWS),
        ),
    )

    page.goto(f"{base_url}/reports/{FAKE_RUN_ID}")
    # Wait for the download button to become visible (triggered by "complete" status).
    page.wait_for_selector("#download-btn:visible", timeout=8000)
    assert page.locator("#download-btn").is_visible()
