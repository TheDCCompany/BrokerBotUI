"""Unit tests for the planner module — all LLM calls mocked."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from models.schemas import JobPlan
from orchestrator.planner import PlannerError, plan


def _mock_response(data: dict) -> MagicMock:
    """Build a fake Anthropic Messages response with one tool_use block."""
    block = MagicMock()
    block.type = "tool_use"
    block.input = data
    response = MagicMock()
    response.content = [block]
    return response


def _mock_empty_response() -> MagicMock:
    """Response with no tool_use block (e.g. content-filtered)."""
    response = MagicMock()
    response.content = []
    return response


def _patched_client(return_value=None, side_effect=None) -> MagicMock:
    client = MagicMock()
    if side_effect:
        client.messages.create.side_effect = side_effect
    else:
        client.messages.create.return_value = return_value
    return client


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_plan_returns_job_plan_with_naics_codes():
    client = _patched_client(_mock_response({
        "naics_codes": ["238", "562"],
        "target_count": 30,
        "role_target": "owner",
    }))
    result = plan("Find roofers and waste mgmt companies", client=client)

    assert isinstance(result, JobPlan)
    assert "238" in result.naics_codes
    assert "562" in result.naics_codes
    assert result.target_count == 30


def test_plan_defaults_applied_for_missing_fields():
    client = _patched_client(_mock_response({"naics_codes": ["423"]}))
    result = plan("Find distributors", client=client)

    assert result.target_count == 50          # default
    assert result.include_outreach_blurb is False
    assert result.template_id == "basic_report"


def test_plan_full_plan_roundtrip():
    raw = {
        "naics_codes": ["238192"],
        "naics_keywords": ["roofing"],
        "city_filter": "HOUSTON",
        "zip_filter": "77001",
        "target_count": 75,
        "role_target": "CEO or owner",
        "article_recency_days": 14,
        "include_outreach_blurb": True,
        "template_id": "basic_report",
    }
    client = _patched_client(_mock_response(raw))
    result = plan("Find Houston roofers", client=client)

    assert result.city_filter == "HOUSTON"
    assert result.zip_filter == "77001"
    assert result.include_outreach_blurb is True
    assert result.article_recency_days == 14


# ---------------------------------------------------------------------------
# Cap enforcement
# ---------------------------------------------------------------------------

def test_plan_clamps_target_count_to_100():
    """LLM returns target_count=500 — planner must clamp it to 100."""
    client = _patched_client(_mock_response({
        "naics_codes": ["238"],
        "target_count": 500,
    }))
    result = plan("Find all roofing companies", client=client)
    assert result.target_count == 100


def test_plan_clamps_target_count_minimum_to_1():
    client = _patched_client(_mock_response({
        "naics_codes": ["238"],
        "target_count": -10,
    }))
    result = plan("Find roofing companies", client=client)
    assert result.target_count == 1


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

def test_plan_raises_planner_error_when_no_tool_use_block():
    client = _patched_client(_mock_empty_response())
    with pytest.raises(PlannerError, match="no tool_use block"):
        plan("Find roofers", client=client)


def test_plan_raises_planner_error_on_api_exception():
    client = _patched_client(side_effect=Exception("network error"))
    with pytest.raises(Exception):
        plan("Find roofers", client=client)


def test_plan_raises_planner_error_on_invalid_structure():
    """LLM returns non-dict inside tool_use — JobPlan.model_validate should fail."""
    block = MagicMock()
    block.type = "tool_use"
    block.input = "not a dict at all"
    response = MagicMock()
    response.content = [block]
    client = _patched_client(response)
    with pytest.raises((PlannerError, Exception)):
        plan("Find roofers", client=client)


def test_plan_handles_non_numeric_target_count_gracefully():
    """LLM returns target_count as a non-parseable value — should fall back to default."""
    client = _patched_client(_mock_response({
        "naics_codes": ["238"],
        "target_count": "lots",
    }))
    result = plan("Find roofing companies", client=client)
    assert result.target_count == 50  # default


# ---------------------------------------------------------------------------
# LLM call parameters
# ---------------------------------------------------------------------------

def test_plan_calls_correct_model():
    client = _patched_client(_mock_response({"naics_codes": ["238"]}))
    plan("Find roofers", client=client)

    call_kwargs = client.messages.create.call_args
    assert call_kwargs.kwargs["model"] == "claude-sonnet-4-6"


def test_plan_uses_tool_choice_forced():
    client = _patched_client(_mock_response({"naics_codes": ["238"]}))
    plan("Find roofers", client=client)

    call_kwargs = client.messages.create.call_args
    assert call_kwargs.kwargs["tool_choice"] == {"type": "tool", "name": "create_job_plan"}
