#!/usr/bin/env python3
"""
Convert a Houston Comptroller JSON payload into Apache Parquet.

The converter flattens `naics_category` into top-level columns so the result is
better suited for filtering, analytics, and downstream reasoning.

Examples:
  python3 convert_comptroller_json_to_parquet.py \
    --input output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.json

  python3 convert_comptroller_json_to_parquet.py \
    --input output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.recategorized.json \
    --output output/houston_prefix_31_32_33_42_48_49_213_211_237_238_562_532_333_332_331_4231_4233_4238_488.recategorized.parquet
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from comptroller_parquet import write_payload_to_parquet


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a Houston Comptroller JSON payload into Apache Parquet."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Input JSON payload path.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output parquet path. Defaults to the input path with a .parquet suffix.",
    )
    return parser.parse_args()


def build_output_path(input_path: Path, output_path: Path | None) -> Path:
    if output_path:
        return output_path.resolve()
    return input_path.resolve().with_suffix(".parquet")


def load_payload(input_path: Path) -> dict:
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    records = payload.get("records")
    if not isinstance(records, list):
        raise ValueError(f"Input file does not contain a valid 'records' list: {input_path}")
    return payload


def main() -> int:
    args = parse_args()

    try:
        input_path = args.input.resolve()
        if not input_path.exists():
            raise ValueError(f"Input file not found: {input_path}")

        output_path = build_output_path(input_path, args.output)
        payload = load_payload(input_path)
        write_payload_to_parquet(payload, output_path)
        print(f"Wrote {len(payload['records'])} rows to {output_path}")
        return 0
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON input: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
