#!/usr/bin/env python3
"""
Re-run NAICS categorization on an existing Houston Comptroller JSON file.

Examples:
  # Re-categorize in place using the default config.
  python3 categorize_houston_comptroller.py \
    --input output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.json

  # Write a new categorized copy.
  python3 categorize_houston_comptroller.py \
    --input output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.json \
    --output output/houston_prefix_recategorized.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from comptroller_naics import (
    DEFAULT_CONFIG_PATH,
    build_category_rules,
    categorize_records,
    load_config,
    normalize_codes,
    validate_category_coverage,
)
from comptroller_parquet import read_payload_from_parquet, write_payload_to_parquet


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Re-run NAICS categorization on an existing Houston Comptroller output file."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Existing Comptroller JSON file to re-categorize.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to the NAICS config JSON file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output file path. Defaults to overwriting the input file.",
    )
    return parser.parse_args()


def infer_filter_codes(payload: dict, config: dict) -> list[str]:
    filters = payload.get("filters", {})
    payload_codes = normalize_codes(filters.get("naics_codes", []))
    if payload_codes:
        return payload_codes
    return normalize_codes(config.get("include_prefixes", []))


def infer_prefix_match(payload: dict) -> bool:
    filters = payload.get("filters", {})
    return filters.get("match_type", "prefix") == "prefix"


def load_payload(input_path: Path) -> dict:
    if input_path.suffix.lower() == ".parquet":
        return read_payload_from_parquet(input_path)
    return json.loads(input_path.read_text(encoding="utf-8"))


def write_payload(payload: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.suffix.lower() == ".parquet":
        write_payload_to_parquet(payload, output_path)
        return
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()

    try:
        input_path = args.input.resolve()
        output_path = args.output.resolve() if args.output else input_path

        if not input_path.exists():
            raise ValueError(f"Input file not found: {input_path}")

        payload = load_payload(input_path)
        records = payload.get("records")
        if not isinstance(records, list):
            raise ValueError(f"Input file does not contain a valid 'records' list: {input_path}")

        config = load_config(args.config)
        category_rules = build_category_rules(config)
        filter_codes = infer_filter_codes(payload, config)
        prefix_match = infer_prefix_match(payload)
        validate_category_coverage(filter_codes, category_rules, prefix_match)

        categorized_records, category_summary = categorize_records(records, category_rules)
        payload["records"] = categorized_records
        payload["record_count"] = len(categorized_records)
        payload["categorized_record_count"] = sum(item["record_count"] for item in category_summary)
        payload["uncategorized_record_count"] = len(categorized_records) - payload["categorized_record_count"]
        payload["category_summary"] = category_summary
        payload["categorized_at_utc"] = datetime.now(timezone.utc).isoformat()

        filters = payload.setdefault("filters", {})
        filters["config_path"] = str(args.config.resolve())

        write_payload(payload, output_path)

        print(f"Wrote recategorized payload with {len(categorized_records)} records to {output_path}")
        return 0
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON input: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
