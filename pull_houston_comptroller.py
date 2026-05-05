#!/usr/bin/env python3
"""
Pull Houston business records from the Texas Comptroller Socrata dataset.

Dataset: jrea-zgmq (Active Sales Tax Permit Holders)

Examples:
  export SOCRATA_APP_TOKEN="Token"
  python3 pull_houston_comptroller.py --naics 722513

  python3 pull_houston_comptroller.py \
    --app-token "Token" \
    --naics 445110 \
    --output output/houston_grocery.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE_URL = "https://data.texas.gov/resource/jrea-zgmq.json"
DEFAULT_LIMIT = 50000
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "output"
SELECT_FIELDS = [
    "taxpayer_number",
    "taxpayer_name",
    "taxpayer_address",
    "taxpayer_city",
    "taxpayer_state",
    "taxpayer_zip_code",
    "taxpayer_county_code",
    "taxpayer_organization_type",
    "outlet_number",
    "outlet_name",
    "outlet_address",
    "outlet_city",
    "outlet_state",
    "outlet_zip_code",
    "outlet_county_code",
    "outlet_naics_code",
    "outlet_inside_outside_city_limits_indicator",
    "outlet_permit_issue_date",
    "outlet_first_sales_date",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Download Texas Comptroller active sales tax permit holders for "
            "Houston, filtered by NAICS code."
        )
    )
    parser.add_argument(
        "--app-token",
        default=os.getenv("SOCRATA_APP_TOKEN"),
        help="Socrata app token. Defaults to SOCRATA_APP_TOKEN env var.",
    )
    parser.add_argument(
        "--naics",
        nargs="+",
        required=True,
        help=(
            "One or more NAICS codes to match. Use full codes by default. "
            "Add --prefix-match to match by prefix."
        ),
    )
    parser.add_argument(
        "--prefix-match",
        action="store_true",
        help="Match NAICS values by prefix instead of exact equality.",
    )
    parser.add_argument(
        "--city",
        default="HOUSTON",
        help="City to filter on. Defaults to HOUSTON.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help="Page size per API request. Defaults to 50000.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output JSON file path. Defaults to output/houston_<naics>.json",
    )
    return parser.parse_args()


def sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_where_clause(city: str, naics_codes: Iterable[str], prefix_match: bool) -> str:
    city_clause = f"upper(outlet_city) = upper({sql_quote(city)})"
    cleaned_codes = [code.strip() for code in naics_codes if code.strip()]
    if not cleaned_codes:
        raise ValueError("At least one non-empty NAICS code is required.")

    if prefix_match:
        naics_parts = [
            f"starts_with(outlet_naics_code, {sql_quote(code)})" for code in cleaned_codes
        ]
    else:
        naics_parts = [f"outlet_naics_code = {sql_quote(code)}" for code in cleaned_codes]

    naics_clause = " OR ".join(naics_parts)
    return f"{city_clause} AND ({naics_clause})"


def build_output_path(args: argparse.Namespace) -> Path:
    if args.output:
        return args.output.resolve()

    suffix = "_".join(code.strip() for code in args.naics if code.strip())
    match_type = "prefix" if args.prefix_match else "exact"
    filename = f"{args.city.lower()}_{match_type}_{suffix}.json"
    return (DEFAULT_OUTPUT_DIR / filename).resolve()


def fetch_page(app_token: str, where_clause: str, limit: int, offset: int) -> list[dict]:
    params = {
        "$select": ",".join(SELECT_FIELDS),
        "$where": where_clause,
        "$limit": str(limit),
        "$offset": str(offset),
        "$order": "taxpayer_number,outlet_number",
    }
    url = f"{BASE_URL}?{urlencode(params)}"
    request = Request(
        url,
        headers={
            "X-App-Token": app_token,
            "Accept": "application/json",
            "User-Agent": "ComptrollerHoustonNAICSPuller/1.0",
        },
    )

    with urlopen(request) as response:
        return json.load(response)


def fetch_all_records(app_token: str, where_clause: str, limit: int) -> list[dict]:
    records: list[dict] = []
    offset = 0

    while True:
        page = fetch_page(app_token, where_clause, limit, offset)
        if not page:
            break

        records.extend(page)
        offset += len(page)

        if len(page) < limit:
            break

    return records


def main() -> int:
    args = parse_args()

    if not args.app_token:
        print(
            "Missing app token. Provide --app-token or set SOCRATA_APP_TOKEN.",
            file=sys.stderr,
        )
        return 1

    try:
        where_clause = build_where_clause(args.city, args.naics, args.prefix_match)
        output_path = build_output_path(args)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        records = fetch_all_records(args.app_token, where_clause, args.limit)
        payload = {
            "dataset_id": "jrea-zgmq",
            "dataset_name": "Active Sales Tax Permit Holders",
            "filters": {
                "city": args.city.upper(),
                "naics_codes": [code.strip() for code in args.naics if code.strip()],
                "match_type": "prefix" if args.prefix_match else "exact",
            },
            "record_count": len(records),
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
            "records": records,
        }

        with output_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)

        print(f"Wrote {len(records)} records to {output_path}")
        return 0
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP error {exc.code}: {detail}", file=sys.stderr)
        return 1
    except URLError as exc:
        print(f"Network error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
