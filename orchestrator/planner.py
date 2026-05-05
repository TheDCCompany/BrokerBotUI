"""Prompt planner: one LLM call (tool_use) → JobPlan."""
from __future__ import annotations

import logging
import os
from typing import Optional

import anthropic

from models.schemas import JobPlan

logger = logging.getLogger(__name__)

MAX_TARGET_COUNT = 100

SYSTEM_PROMPT = (
    "You are a real estate deal sourcing assistant for a Houston-focused brokerage. "
    "Given a natural language prompt, extract structured parameters for querying the "
    "Texas Comptroller database of Houston-area businesses.\n\n"
    "Relevant NAICS prefixes:\n"
    "  238xxx – Specialty trade contractors (roofing, painting, HVAC, plumbing…)\n"
    "  423xxx – Merchant wholesalers, durable goods\n"
    "  532xxx – Rental and leasing\n"
    "  562xxx – Waste management and remediation\n"
    "  237xxx – Heavy and civil engineering construction\n"
    "  481-492 – Transportation and warehousing\n"
    "  333xxx – Industrial machinery manufacturing\n"
    "  332xxx – Fabricated metal products\n\n"
    "Return only what can be inferred from the prompt. "
    "Prefer specific 3-6 digit NAICS prefixes over broad 2-digit ones."
)

_TOOL: dict = {
    "name": "create_job_plan",
    "description": "Create a structured job plan from the user's deal sourcing prompt.",
    "input_schema": {
        "type": "object",
        "properties": {
            "naics_codes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "NAICS code prefixes (2-6 digits) for relevant industries.",
            },
            "naics_keywords": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Keywords to match against NAICS category names/descriptions.",
            },
            "city_filter": {
                "type": "string",
                "description": "City name filter, e.g. 'HOUSTON'.",
            },
            "zip_filter": {
                "type": "string",
                "description": "Zip code filter.",
            },
            "target_count": {
                "type": "integer",
                "description": "Number of target companies (1–100, default 50).",
            },
            "role_target": {
                "type": "string",
                "description": "Decision-maker role to find (default: 'owner or decision maker').",
            },
            "article_recency_days": {
                "type": "integer",
                "description": "Days back to search for industry articles (default 30).",
            },
            "include_outreach_blurb": {
                "type": "boolean",
                "description": "Whether to generate a personalized outreach blurb per company.",
            },
            "template_id": {
                "type": "string",
                "description": "Report template (default: 'basic_report').",
            },
        },
        "required": [],
    },
}


class PlannerError(Exception):
    pass


def _get_client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))


def plan(prompt: str, client: Optional[anthropic.Anthropic] = None) -> JobPlan:
    if client is None:
        client = _get_client()

    logger.info("Planner: calling LLM for prompt %r", prompt[:80])
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
        tools=[_TOOL],
        tool_choice={"type": "tool", "name": "create_job_plan"},
    )

    raw: dict | None = None
    for block in response.content:
        if block.type == "tool_use":
            raw = dict(block.input)
            break

    if raw is None:
        raise PlannerError("LLM response contained no tool_use block")

    # Clamp target_count so Pydantic validation never rejects the LLM output.
    if "target_count" in raw:
        try:
            raw["target_count"] = min(max(int(raw["target_count"]), 1), MAX_TARGET_COUNT)
        except (TypeError, ValueError):
            raw.pop("target_count")  # fall back to JobPlan default (50)

    try:
        job_plan = JobPlan.model_validate(raw)
    except Exception as exc:
        raise PlannerError(f"LLM returned an invalid job plan structure: {exc}") from exc

    logger.info(
        "Planner: plan ready — naics=%s target=%d",
        job_plan.naics_codes,
        job_plan.target_count,
    )
    return job_plan
