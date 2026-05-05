"""Batch handler: one HTTP call to OpenClaw, then Claude normalizes each result.

Payload shape (set by dispatcher):
    {
        "companies":  [{"id": "dm_<txn>",  "name": ..., "naics_code": ..., "naics_category": ...}, ...],
        "industries": [{"id": "art_<naics>", "naics_code": ..., "naics_category": ...}, ...]
    }

OpenClaw response expected:
    { "<id>": { ...raw, varying format... }, ... }

Returned result (stored in jobs.result):
    {
        "decision_makers": { "<taxpayer_number>": {"name":…, "title":…, "email":…, …} },
        "articles":         { "<naics_code>":      {"title":…, "url":…, "summary":…, …} }
    }
"""
from __future__ import annotations

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional

import anthropic
from dotenv import load_dotenv

from workers import openclaw_client

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

logger = logging.getLogger(__name__)

OPENCLAW_TIMEOUT = 90  # seconds for the OpenClaw HTTP call


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def handle(payload: dict) -> dict[str, Any]:
    companies  = payload.get("companies", [])
    industries = payload.get("industries", [])

    logger.info(
        "openclaw_batch: %d companies, %d industries",
        len(companies), len(industries),
    )

    raw_results = openclaw_client.run_task(
        {"companies": companies, "industries": industries},
        timeout=OPENCLAW_TIMEOUT,
    )

    client = anthropic.Anthropic()

    dm_results: dict[str, dict] = {}
    article_results: dict[str, dict] = {}

    # Build interpretation tasks — run them in parallel (max 8 threads).
    tasks: list[tuple[str, str, dict, str]] = []  # (kind, key, raw, label)

    for company in companies:
        cid  = company["id"]
        raw  = raw_results.get(cid, {})
        txn  = cid.removeprefix("dm_")
        tasks.append(("dm", txn, raw, company.get("name", txn)))

    for industry in industries:
        iid  = industry["id"]
        raw  = raw_results.get(iid, {})
        naics = iid.removeprefix("art_")
        tasks.append(("article", naics, raw, industry.get("naics_category", naics)))

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(_interpret, kind, raw, label, client): (kind, key)
            for kind, key, raw, label in tasks
        }
        for future in as_completed(futures):
            kind, key = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                logger.warning("Interpretation failed for %s %s: %s", kind, key, exc)
                result = {}

            if kind == "dm":
                dm_results[key] = result
            else:
                article_results[key] = result

    return {
        "decision_makers": dm_results,
        "articles": article_results,
    }


# ---------------------------------------------------------------------------
# LLM interpretation — one Claude call per result
# ---------------------------------------------------------------------------

_DM_TOOL = {
    "name": "save_decision_maker",
    "description": "Save structured decision maker data extracted from raw research output.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name":             {"type": "string", "description": "Full name"},
            "title":            {"type": "string", "description": "Job title or role"},
            "linkedin":         {"type": "string", "description": "LinkedIn profile URL"},
            "email":            {"type": "string", "description": "Email address"},
            "email_confidence": {"type": "number", "description": "How confident you are the email is correct (0.0–1.0)"},
        },
        "required": [],
    },
}

_ARTICLE_TOOL = {
    "name": "save_article",
    "description": "Save structured industry article data extracted from raw research output.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title":          {"type": "string", "description": "Article headline"},
            "url":            {"type": "string", "description": "Full URL"},
            "summary":        {"type": "string", "description": "One or two sentence summary"},
            "published_date": {"type": "string", "description": "Publication date (YYYY-MM-DD)"},
        },
        "required": [],
    },
}


def _interpret(
    kind: str,
    raw: dict,
    label: str,
    client: anthropic.Anthropic,
) -> dict:
    """Ask Claude to normalize one raw OpenClaw result into our schema."""
    if not raw:
        return {}

    if kind == "dm":
        system = (
            "Extract decision maker contact information from the raw research data. "
            "Only include fields you can clearly identify. "
            "email_confidence should reflect how certain you are the email is accurate."
        )
        user_content = f"Company: {label}\n\nRaw research data:\n{json.dumps(raw, indent=2)}"
        tool = _DM_TOOL
    else:
        system = (
            "Extract the most relevant industry news article from the raw research data. "
            "Only include fields you can clearly identify."
        )
        user_content = f"Industry: {label}\n\nRaw research data:\n{json.dumps(raw, indent=2)}"
        tool = _ARTICLE_TOOL

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=256,
        system=system,
        messages=[{"role": "user", "content": user_content}],
        tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
    )

    for block in response.content:
        if block.type == "tool_use":
            return dict(block.input)

    return {}
