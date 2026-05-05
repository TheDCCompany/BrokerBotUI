"""Unit tests for Pydantic models — no DB required."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from models.schemas import (
    DecisionMakerResult,
    IndustryArticleResult,
    Job,
    JobPlan,
    ReportRun,
)


# ---------------------------------------------------------------------------
# JobPlan
# ---------------------------------------------------------------------------

def test_job_plan_defaults():
    plan = JobPlan()
    assert plan.target_count == 50
    assert plan.include_outreach_blurb is False
    assert plan.template_id == "basic_report"
    assert plan.role_target == "owner or decision maker"
    assert plan.naics_codes == []


def test_job_plan_target_count_max_enforced():
    with pytest.raises(Exception):
        JobPlan(target_count=101)


def test_job_plan_target_count_min_enforced():
    with pytest.raises(Exception):
        JobPlan(target_count=0)


def test_job_plan_roundtrip():
    plan = JobPlan(
        naics_codes=["238", "423"],
        naics_keywords=["roofing"],
        city_filter="Houston",
        target_count=75,
        include_outreach_blurb=True,
    )
    restored = JobPlan.model_validate_json(plan.model_dump_json())
    assert restored.naics_codes == ["238", "423"]
    assert restored.target_count == 75
    assert restored.include_outreach_blurb is True
    assert restored.city_filter == "Houston"


def test_job_plan_partial_fields():
    plan = JobPlan(naics_codes=["562"])
    assert plan.city_filter is None
    assert plan.zip_filter is None


# ---------------------------------------------------------------------------
# DecisionMakerResult
# ---------------------------------------------------------------------------

def test_decision_maker_result_all_optional():
    result = DecisionMakerResult()
    assert result.name is None
    assert result.email is None
    assert result.email_confidence is None


def test_decision_maker_result_roundtrip():
    result = DecisionMakerResult(
        name="Jane Doe",
        title="CEO",
        email="jane@example.com",
        email_confidence=0.92,
        source="openclaw",
    )
    restored = DecisionMakerResult.model_validate_json(result.model_dump_json())
    assert restored.name == "Jane Doe"
    assert restored.email_confidence == 0.92
    assert restored.source == "openclaw"


# ---------------------------------------------------------------------------
# IndustryArticleResult
# ---------------------------------------------------------------------------

def test_industry_article_result_all_optional():
    article = IndustryArticleResult()
    assert article.title is None
    assert article.url is None


def test_industry_article_result_roundtrip():
    article = IndustryArticleResult(
        title="Roofing Trends 2026",
        url="https://example.com/article",
        summary="A deep dive into commercial roofing.",
        published_date="2026-04-01",
    )
    restored = IndustryArticleResult.model_validate_json(article.model_dump_json())
    assert restored.title == "Roofing Trends 2026"
    assert restored.published_date == "2026-04-01"


# ---------------------------------------------------------------------------
# ReportRun
# ---------------------------------------------------------------------------

def test_report_run_model():
    run_id = uuid4()
    now = datetime.now(timezone.utc)
    run = ReportRun(
        id=run_id,
        prompt="Find roofers in Houston",
        job_plan=JobPlan(),
        status="pending",
        expected_jobs=10,
        completed_jobs=0,
        failed_jobs=0,
        created_at=now,
        updated_at=now,
    )
    assert run.status == "pending"
    restored = ReportRun.model_validate_json(run.model_dump_json())
    assert restored.id == run_id
    assert restored.job_plan.target_count == 50


def test_report_run_optional_fields_default_none():
    run_id = uuid4()
    now = datetime.now(timezone.utc)
    run = ReportRun(
        id=run_id,
        prompt="x",
        job_plan=JobPlan(),
        status="pending",
        expected_jobs=0,
        completed_jobs=0,
        failed_jobs=0,
        created_at=now,
        updated_at=now,
    )
    assert run.result_path is None
    assert run.error is None


# ---------------------------------------------------------------------------
# Job
# ---------------------------------------------------------------------------

def test_job_defaults():
    run_id = uuid4()
    job = Job(
        report_run_id=run_id,
        job_type="decision_maker",
        dedupe_key=f"dm:{run_id}:TXN001",
    )
    assert job.status == "pending"
    assert job.attempts == 0
    assert job.id is None
    assert job.locked_by is None


def test_job_roundtrip():
    run_id = uuid4()
    job = Job(
        report_run_id=run_id,
        job_type="industry_article",
        dedupe_key="article:238192:2026-W17",
        payload={"naics_code": "238192", "week": "2026-W17"},
    )
    restored = Job.model_validate_json(job.model_dump_json())
    assert restored.dedupe_key == job.dedupe_key
    assert restored.payload["naics_code"] == "238192"


def test_job_dedupe_key_uniqueness_pattern():
    """Verify dedupe key format conventions used by the dispatcher later."""
    run_id = uuid4()
    dm_key = f"dm:{run_id}:TXN001"
    art_key = f"article:238192:2026-W17"
    assert dm_key != art_key
