"""Assembler: pulls all completed job results for a run and writes an Excel report."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional
from uuid import UUID

import anthropic
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from db.helpers import get_preview_rows, update_run_status
from models.schemas import JobPlan

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).parent.parent
OUTPUT_DIR = Path(os.environ.get("REPORTS_OUTPUT_DIR", str(_PROJECT_ROOT / "reports")))

HEADERS = [
    "Company Name",
    "NAICS",
    "Address",
    "Decision Maker Name",
    "Title",
    "LinkedIn",
    "Email",
    "Email Confidence",
    "Industry Article Title",
    "Industry Article URL",
    "Outreach Blurb",
]

# Column widths (characters) matched 1-to-1 with HEADERS.
_COL_WIDTHS = [30, 12, 38, 22, 22, 32, 32, 16, 42, 42, 55]

_HEADER_FONT = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
_HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
_HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
_CELL_ALIGN = Alignment(vertical="top", wrap_text=True)
_ALT_FILL = PatternFill("solid", fgColor="EBF3FB")


def assemble(
    run_id: UUID,
    plan: JobPlan,
    client: Optional[anthropic.Anthropic] = None,
) -> str:
    """Build the Excel file, update run status to complete. Returns the file path."""
    rows = get_preview_rows(run_id)
    logger.info("Run %s: assembling %d data rows", run_id, len(rows))

    if plan.include_outreach_blurb:
        rows = _add_blurbs(rows, plan, client=client)

    output_path = _write_excel(run_id, rows)
    update_run_status(run_id, "complete", result_path=str(output_path))
    logger.info("Run %s: report written to %s", run_id, output_path)
    return str(output_path)


# ---------------------------------------------------------------------------
# Blurb generation
# ---------------------------------------------------------------------------

def _add_blurbs(
    rows: list[dict],
    plan: JobPlan,
    client: Optional[anthropic.Anthropic] = None,
) -> list[dict]:
    for row in rows:
        try:
            row["outreach_blurb"] = _generate_blurb(row, plan, client=client)
        except Exception as exc:
            logger.warning(
                "Blurb generation failed for %r: %s — leaving blank",
                row.get("company_name"),
                exc,
            )
            row["outreach_blurb"] = None
    return rows


def _generate_blurb(
    row: dict,
    plan: JobPlan,
    client: Optional[anthropic.Anthropic] = None,
) -> Optional[str]:
    if client is None:
        client = anthropic.Anthropic()

    company = row.get("company_name") or "your company"
    article = row.get("article_title") or "recent industry news"
    dm_name = row.get("dm_name") or "there"

    prompt = (
        f"Write a concise 2-3 sentence outreach message from a commercial real estate broker "
        f"to {dm_name} at {company}. Reference the industry article '{article}' and mention "
        f"commercial property opportunities relevant to their business. "
        f"Be professional, specific, and direct. No subject line needed."
    )

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=200,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Excel writing
# ---------------------------------------------------------------------------

def _write_excel(run_id: UUID, rows: list[dict]) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"report_{run_id}.xlsx"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Deal Sourcing Report"
    ws.row_dimensions[1].height = 30

    # Header row
    for col, header in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN

    # Data rows
    for row_idx, row in enumerate(rows, start=2):
        conf = row.get("dm_email_confidence")
        alt = row_idx % 2 == 0

        values = [
            row.get("company_name") or "",
            row.get("naics_code") or "",
            row.get("address") or "",
            row.get("dm_name") or "",
            row.get("dm_title") or "",
            row.get("dm_linkedin") or "",
            row.get("dm_email") or "",
            f"{conf:.0%}" if conf is not None else "",
            row.get("article_title") or "",
            row.get("article_url") or "",
            row.get("outreach_blurb") or "",
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col, value=value)
            cell.alignment = _CELL_ALIGN
            if alt:
                cell.fill = _ALT_FILL

    # Column widths
    for col, width in enumerate(_COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    ws.freeze_panes = "A2"
    wb.save(output_path)
    return output_path
