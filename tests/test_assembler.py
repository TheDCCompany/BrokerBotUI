"""Tests for the assembler module — no real DB or LLM calls."""
from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import openpyxl
import pytest

from models.schemas import JobPlan
from orchestrator.assembler import (
    HEADERS,
    _add_blurbs,
    _generate_blurb,
    _write_excel,
    assemble,
)

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

def _row(
    company="ABC Roofing",
    naics="238160",
    address="123 Main St HOUSTON TX 77001",
    dm_name="Jane Smith",
    dm_title="Owner",
    dm_linkedin="https://linkedin.com/in/jsmith",
    dm_email="jane@abc.com",
    dm_email_confidence=0.90,
    article_title="Roofing Trends 2026",
    article_url="https://example.com/article",
    outreach_blurb=None,
) -> dict:
    return {
        "company_name": company,
        "naics_code": naics,
        "address": address,
        "dm_name": dm_name,
        "dm_title": dm_title,
        "dm_linkedin": dm_linkedin,
        "dm_email": dm_email,
        "dm_email_confidence": dm_email_confidence,
        "article_title": article_title,
        "article_url": article_url,
        "outreach_blurb": outreach_blurb,
    }


# ---------------------------------------------------------------------------
# Excel generation
# ---------------------------------------------------------------------------

def test_write_excel_produces_valid_file():
    rows = [_row()]
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), rows)
        assert path.exists()
        wb = openpyxl.load_workbook(path)
        assert wb is not None


def test_write_excel_has_correct_headers():
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [_row()])
        ws = openpyxl.load_workbook(path).active
        for col_idx, expected in enumerate(HEADERS, start=1):
            assert ws.cell(row=1, column=col_idx).value == expected


def test_write_excel_writes_data_row():
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [_row()])
        ws = openpyxl.load_workbook(path).active
        assert ws.cell(row=2, column=1).value == "ABC Roofing"
        assert ws.cell(row=2, column=2).value == "238160"
        assert ws.cell(row=2, column=7).value == "jane@abc.com"


def test_write_excel_formats_email_confidence_as_percent():
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [_row(dm_email_confidence=0.85)])
        ws = openpyxl.load_workbook(path).active
        assert ws.cell(row=2, column=8).value == "85%"


def test_write_excel_none_confidence_becomes_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [_row(dm_email_confidence=None)])
        ws = openpyxl.load_workbook(path).active
        # openpyxl stores empty strings as None; either is acceptable.
        assert not ws.cell(row=2, column=8).value


def test_write_excel_missing_dm_fields_become_empty_strings():
    """Company with no decision maker still appears with blank DM cells — no crash."""
    incomplete = _row(dm_name=None, dm_title=None, dm_email=None, dm_email_confidence=None)
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [incomplete])
        ws = openpyxl.load_workbook(path).active
        assert ws.cell(row=2, column=1).value == "ABC Roofing"          # company present
        assert not ws.cell(row=2, column=4).value                       # dm_name blank
        assert not ws.cell(row=2, column=7).value                       # dm_email blank
        assert not ws.cell(row=2, column=8).value                       # confidence blank


def test_write_excel_multiple_rows():
    rows = [_row(company=f"Company {i}") for i in range(5)]
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), rows)
        ws = openpyxl.load_workbook(path).active
        assert ws.max_row == 6  # 1 header + 5 data


def test_write_excel_empty_rows_produces_header_only():
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [])
        ws = openpyxl.load_workbook(path).active
        assert ws.max_row == 1
        assert ws.cell(row=1, column=1).value == "Company Name"


def test_write_excel_outreach_blurb_included():
    row = _row(outreach_blurb="Hi Jane, I saw your roofing business is growing…")
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)):
            path = _write_excel(uuid4(), [row])
        ws = openpyxl.load_workbook(path).active
        assert "growing" in (ws.cell(row=2, column=11).value or "")


# ---------------------------------------------------------------------------
# Blurb generation
# ---------------------------------------------------------------------------

def _mock_anthropic_client(text: str) -> MagicMock:
    client = MagicMock()
    content_block = MagicMock()
    content_block.text = text
    client.messages.create.return_value.content = [content_block]
    return client


def test_generate_blurb_returns_string():
    client = _mock_anthropic_client("Hi Jane, I noticed your roofing firm is growing.")
    result = _generate_blurb(_row(), JobPlan(), client=client)
    assert isinstance(result, str)
    assert len(result) > 0


def test_generate_blurb_within_reasonable_length():
    long_text = "A " * 100  # 200 chars
    client = _mock_anthropic_client(long_text.strip())
    result = _generate_blurb(_row(), JobPlan(), client=client)
    assert result is not None
    assert len(result) <= 1000   # sanity ceiling


def test_generate_blurb_strips_whitespace():
    client = _mock_anthropic_client("  Blurb with leading/trailing spaces.  ")
    result = _generate_blurb(_row(), JobPlan(), client=client)
    assert result == "Blurb with leading/trailing spaces."


def test_add_blurbs_fallback_on_llm_failure():
    """If LLM raises for a row, that row gets None blurb — report does not crash."""
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("API down")

    rows = [_row(), _row(company="XYZ Corp")]
    result = _add_blurbs(rows, JobPlan(), client=client)

    assert len(result) == 2
    assert result[0]["outreach_blurb"] is None
    assert result[1]["outreach_blurb"] is None


def test_add_blurbs_partial_failure_does_not_stop_others():
    """First call raises, second succeeds — both rows still present."""
    client = MagicMock()
    ok_block = MagicMock()
    ok_block.text = "Good blurb."
    client.messages.create.side_effect = [
        RuntimeError("first fails"),
        MagicMock(content=[ok_block]),
    ]

    rows = [_row(company="Fail Co"), _row(company="OK Corp")]
    result = _add_blurbs(rows, JobPlan(), client=client)

    assert result[0]["outreach_blurb"] is None
    assert result[1]["outreach_blurb"] == "Good blurb."


# ---------------------------------------------------------------------------
# assemble() integration (all DB + write mocked)
# ---------------------------------------------------------------------------

def test_assemble_calls_update_status_to_complete():
    run_id = uuid4()
    plan = JobPlan()
    fake_rows = [_row()]

    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)), \
             patch("orchestrator.assembler.get_preview_rows", return_value=fake_rows) as mock_rows, \
             patch("orchestrator.assembler.update_run_status") as mock_status:

            result_path = assemble(run_id, plan)

    mock_rows.assert_called_once_with(run_id)
    mock_status.assert_called_once()
    call_args = mock_status.call_args
    assert call_args[0][1] == "complete"
    assert "result_path" in call_args[1]


def test_assemble_with_blurbs_calls_llm_per_row():
    run_id = uuid4()
    plan = JobPlan(include_outreach_blurb=True)
    fake_rows = [_row(), _row(company="Beta Corp")]
    client = _mock_anthropic_client("Blurb text.")

    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)), \
             patch("orchestrator.assembler.get_preview_rows", return_value=fake_rows), \
             patch("orchestrator.assembler.update_run_status"):
            assemble(run_id, plan, client=client)

    assert client.messages.create.call_count == 2


def test_assemble_no_blurbs_when_flag_false():
    run_id = uuid4()
    plan = JobPlan(include_outreach_blurb=False)
    fake_rows = [_row()]
    client = _mock_anthropic_client("Should not be called.")

    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)), \
             patch("orchestrator.assembler.get_preview_rows", return_value=fake_rows), \
             patch("orchestrator.assembler.update_run_status"):
            assemble(run_id, plan, client=client)

    client.messages.create.assert_not_called()


def test_assemble_empty_run_still_produces_file():
    run_id = uuid4()
    plan = JobPlan()

    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("orchestrator.assembler.OUTPUT_DIR", Path(tmpdir)), \
             patch("orchestrator.assembler.get_preview_rows", return_value=[]), \
             patch("orchestrator.assembler.update_run_status"):
            result_path = assemble(run_id, plan)

        # Assert inside tmpdir so the file still exists.
        assert Path(result_path).exists()
        wb = openpyxl.load_workbook(result_path)
        assert wb.active.max_row == 1  # header only
