#!/usr/bin/env python3
from __future__ import annotations

import uuid
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file

from db.helpers import (
    create_report_run,
    get_preview_rows,
    get_recent_runs,
    get_run_status,
    update_run_status,
)
from orchestrator.dispatcher import dispatch as dispatch_jobs
from orchestrator.planner import PlannerError
from orchestrator.planner import plan as generate_plan

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

app = Flask(__name__)


# ---------------------------------------------------------------------------
# UI pages
# ---------------------------------------------------------------------------

@app.route("/")
def dashboard() -> str:
    try:
        recent_runs = get_recent_runs(limit=10)
    except Exception:
        recent_runs = []
    return render_template("index.html", recent_runs=recent_runs)


@app.route("/reports/<run_id>")
def report_detail(run_id: str) -> str:
    try:
        uuid.UUID(run_id)
    except ValueError:
        return render_template("index.html", recent_runs=[], error="Invalid report ID."), 404
    return render_template("report_detail.html", run_id=run_id)


# ---------------------------------------------------------------------------
# Report API
# ---------------------------------------------------------------------------

@app.route("/api/reports", methods=["POST"])
def api_create_report():
    data = request.get_json(silent=True) or {}
    prompt = data.get("prompt", "").strip()
    if not prompt:
        return jsonify({"error": "prompt is required"}), 400

    try:
        plan = generate_plan(prompt)
    except PlannerError as exc:
        return jsonify({"error": f"Planning failed: {exc}"}), 500
    except Exception as exc:
        return jsonify({"error": f"Unexpected error during planning: {exc}"}), 500

    run = create_report_run(prompt, plan)
    update_run_status(run.id, "running")

    try:
        n_jobs = dispatch_jobs(run.id, plan)
    except Exception as exc:
        update_run_status(run.id, "failed", error=str(exc))
        return jsonify({"error": f"Dispatch failed: {exc}"}), 500

    return jsonify({"report_run_id": str(run.id), "expected_jobs": n_jobs}), 201


@app.route("/api/reports/<run_id>", methods=["GET"])
def api_get_report(run_id: str):
    try:
        run_uuid = uuid.UUID(run_id)
    except ValueError:
        return jsonify({"error": "invalid run id"}), 404

    status = get_run_status(run_uuid)
    if not status:
        return jsonify({"error": "not found"}), 404

    body: dict = {
        "id": str(status["id"]),
        "status": status["status"],
        "progress": {
            "completed": status["completed_jobs"],
            "expected": status["expected_jobs"],
            "failed": status["failed_jobs"],
        },
    }
    if status.get("result_path"):
        body["result_url"] = f"/api/reports/{run_id}/download"

    return jsonify(body)


@app.route("/api/reports/<run_id>/preview", methods=["GET"])
def api_preview_report(run_id: str):
    try:
        run_uuid = uuid.UUID(run_id)
    except ValueError:
        return jsonify({"error": "invalid run id"}), 404

    status = get_run_status(run_uuid)
    if not status:
        return jsonify({"error": "not found"}), 404

    rows = get_preview_rows(run_uuid)
    return jsonify({"rows": rows, "count": len(rows)})


@app.route("/api/reports/<run_id>/download", methods=["GET"])
def api_download_report(run_id: str):
    try:
        run_uuid = uuid.UUID(run_id)
    except ValueError:
        return jsonify({"error": "invalid run id"}), 404

    status = get_run_status(run_uuid)
    if not status:
        return jsonify({"error": "not found"}), 404

    result_path = status.get("result_path")
    if status["status"] != "complete" or not result_path:
        return jsonify({"error": "report not yet available"}), 404

    return send_file(result_path, as_attachment=True, download_name="report.xlsx")


if __name__ == "__main__":
    app.run(debug=True, port=8000)
