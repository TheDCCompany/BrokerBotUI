-- Phase 1: job queue + cache tables
-- Does not touch houston_comptroller_outlets.

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS report_runs (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    prompt         text        NOT NULL,
    job_plan       jsonb       NOT NULL,
    status         text        NOT NULL DEFAULT 'pending',
    expected_jobs  int         NOT NULL DEFAULT 0,
    completed_jobs int         NOT NULL DEFAULT 0,
    failed_jobs    int         NOT NULL DEFAULT 0,
    result_path    text,
    error          text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    report_run_id  uuid        NOT NULL REFERENCES report_runs(id) ON DELETE CASCADE,
    job_type       text        NOT NULL,
    dedupe_key     text        NOT NULL,
    payload        jsonb,
    result         jsonb,
    status         text        NOT NULL DEFAULT 'pending',
    attempts       int         NOT NULL DEFAULT 0,
    last_error     text,
    locked_by      text,
    locked_until   timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (report_run_id, dedupe_key)
);

-- Partial index for efficient worker polling.
CREATE INDEX IF NOT EXISTS idx_jobs_claimable
    ON jobs (created_at)
    WHERE status IN ('pending', 'running');

CREATE TABLE IF NOT EXISTS decision_makers_cache (
    taxpayer_number text        NOT NULL,
    role_target     text        NOT NULL,
    data            jsonb,
    source          text,
    fetched_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (taxpayer_number, role_target)
);

CREATE TABLE IF NOT EXISTS industry_articles_cache (
    naics_code   text        NOT NULL,
    week_of_year text        NOT NULL,
    data         jsonb,
    fetched_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (naics_code, week_of_year)
);
