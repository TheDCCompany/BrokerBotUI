from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class JobPlan(BaseModel):
    naics_codes: list[str] = Field(default_factory=list)
    naics_keywords: list[str] = Field(default_factory=list)
    city_filter: Optional[str] = None
    zip_filter: Optional[str] = None
    target_count: int = Field(default=50, ge=1, le=100)
    role_target: str = "owner or decision maker"
    article_recency_days: int = 30
    include_outreach_blurb: bool = False
    template_id: str = "basic_report"


class DecisionMakerResult(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    linkedin: Optional[str] = None
    email: Optional[str] = None
    email_confidence: Optional[float] = None
    source: Optional[str] = None


class IndustryArticleResult(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    summary: Optional[str] = None
    published_date: Optional[str] = None


class ReportRun(BaseModel):
    id: UUID
    prompt: str
    job_plan: JobPlan
    status: str
    expected_jobs: int
    completed_jobs: int
    failed_jobs: int
    result_path: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class Job(BaseModel):
    id: Optional[UUID] = None
    report_run_id: UUID
    job_type: str
    dedupe_key: str
    payload: Optional[dict[str, Any]] = None
    result: Optional[dict[str, Any]] = None
    status: str = "pending"
    attempts: int = 0
    last_error: Optional[str] = None
    locked_by: Optional[str] = None
    locked_until: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
