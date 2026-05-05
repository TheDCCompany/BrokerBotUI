"""Dispatcher: query Comptroller, build one batch job per run."""
from __future__ import annotations

import logging
from datetime import date
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from db.connection import get_database_url
from db.helpers import insert_jobs, set_expected_jobs
from models.schemas import Job, JobPlan

logger = logging.getLogger(__name__)

COMPTROLLER_TABLE = "houston_comptroller_outlets"


def dispatch(run_id: UUID, plan: JobPlan) -> int:
    """Query Comptroller, create one openclaw_batch job. Returns 1 (or 0 if no matches)."""
    companies = _query_comptroller(plan)

    if not companies:
        set_expected_jobs(run_id, 0)
        logger.info("Run %s: no companies matched, nothing to dispatch", run_id)
        return 0

    # Deduplicate companies and industries.
    seen_txn:   set[str] = set()
    seen_naics: set[str] = set()

    company_list  = []
    industry_list = []

    for c in companies:
        txn   = c["taxpayer_number"]
        naics = c.get("outlet_naics_code") or ""
        cat   = c.get("naics_category_name") or ""

        if txn not in seen_txn:
            seen_txn.add(txn)
            company_list.append({
                "id":             f"dm_{txn}",
                "taxpayer_number": txn,
                "name":           c.get("taxpayer_name", ""),
                "naics_code":     naics,
                "naics_category": cat,
                "address": " ".join(filter(None, [
                    c.get("outlet_address"),
                    c.get("outlet_city"),
                    c.get("outlet_state"),
                    c.get("outlet_zip_code"),
                ])),
            })

        if naics and naics not in seen_naics:
            seen_naics.add(naics)
            industry_list.append({
                "id":             f"art_{naics}",
                "naics_code":     naics,
                "naics_category": cat,
            })

    job = Job(
        report_run_id=run_id,
        job_type="openclaw_batch",
        dedupe_key=f"openclaw:{run_id}",
        payload={
            "companies":  company_list,
            "industries": industry_list,
        },
    )

    insert_jobs([job])
    set_expected_jobs(run_id, 1)
    logger.info(
        "Run %s: dispatched 1 batch job (%d companies, %d industries)",
        run_id, len(company_list), len(industry_list),
    )
    return 1


def _query_comptroller(plan: JobPlan) -> list[dict]:
    conditions: list[str] = []
    params: list = []

    if plan.naics_codes:
        clauses = " OR ".join("outlet_naics_code LIKE %s" for _ in plan.naics_codes)
        conditions.append(f"({clauses})")
        params.extend(f"{code}%" for code in plan.naics_codes)

    if plan.naics_keywords:
        clauses = " OR ".join(
            "(naics_category_name ILIKE %s OR naics_category_description ILIKE %s)"
            for _ in plan.naics_keywords
        )
        conditions.append(f"({clauses})")
        for kw in plan.naics_keywords:
            params.extend([f"%{kw}%", f"%{kw}%"])

    if plan.city_filter:
        conditions.append("outlet_city ILIKE %s")
        params.append(plan.city_filter)

    if plan.zip_filter:
        conditions.append("outlet_zip_code = %s")
        params.append(plan.zip_filter)

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT DISTINCT ON (taxpayer_number)
            taxpayer_number, taxpayer_name,
            outlet_naics_code, naics_category_name,
            outlet_address, outlet_city, outlet_state, outlet_zip_code
        FROM {COMPTROLLER_TABLE}
        {where}
        ORDER BY taxpayer_number
        LIMIT %s
    """
    params.append(plan.target_count)

    with psycopg.connect(get_database_url()) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()
