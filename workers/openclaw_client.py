"""OpenClaw HTTP client.

Interface:
    run_task(inputs: dict, timeout: int) -> dict

The single endpoint receives the full payload dict and returns
results keyed by the IDs sent in the request.

Configure via OPENCLAW_API_URL in .env.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")


def _get_url() -> str:
    url = os.environ.get("OPENCLAW_API_URL", "").strip()
    if not url:
        raise RuntimeError("OPENCLAW_API_URL is not set in .env")
    return url.rstrip("/")


def run_task(inputs: dict, timeout: int = 90) -> dict[str, Any]:
    """POST inputs to the OpenClaw endpoint. Returns the response dict."""
    resp = requests.post(_get_url(), json=inputs, timeout=timeout)
    resp.raise_for_status()
    return resp.json()
