from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Iterable


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "houston_naics_config.json"


def load_config(config_path: Path) -> dict:
    resolved = config_path.resolve()
    if not resolved.exists():
        raise ValueError(f"Config file not found: {resolved}")

    try:
        return json.loads(resolved.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in config file {resolved}: {exc}") from exc


def normalize_codes(codes: Iterable[str]) -> list[str]:
    cleaned = []
    seen: set[str] = set()
    for code in codes:
        value = str(code).strip()
        if value and value not in seen:
            cleaned.append(value)
            seen.add(value)
    return cleaned


def build_category_rules(config: dict) -> list[dict]:
    categories = config.get("categories", [])
    rules: list[dict] = []
    seen_codes: dict[str, str] = {}

    for entry in categories:
        category = str(entry.get("category", "")).strip()
        description = str(entry.get("description", "")).strip()
        codes = normalize_codes(entry.get("codes", []))

        if not category:
            raise ValueError("Each category entry must include a non-empty 'category' value.")
        if not description:
            raise ValueError(f"Category '{category}' is missing a description.")
        if not codes:
            raise ValueError(f"Category '{category}' must include at least one code.")

        for code in codes:
            prior = seen_codes.get(code)
            if prior:
                raise ValueError(
                    f"NAICS code '{code}' is assigned to multiple categories: '{prior}' and '{category}'."
                )
            seen_codes[code] = category

        rules.append(
            {
                "codes": codes,
                "category": category,
                "description": description,
            }
        )

    return rules


def can_filter_reach_code(filter_code: str, category_code: str, prefix_match: bool) -> bool:
    if prefix_match:
        return category_code.startswith(filter_code)
    return filter_code == category_code


def validate_category_coverage(
    filter_codes: Iterable[str],
    category_rules: list[dict],
    prefix_match: bool,
) -> None:
    cleaned_filter_codes = normalize_codes(filter_codes)
    unreachable: list[str] = []

    for rule in category_rules:
        for category_code in rule["codes"]:
            if any(
                can_filter_reach_code(filter_code, category_code, prefix_match)
                for filter_code in cleaned_filter_codes
            ):
                continue
            unreachable.append(f"{category_code} ({rule['category']})")

    if unreachable:
        match_type = "prefix" if prefix_match else "exact"
        codes = ", ".join(unreachable)
        raise ValueError(
            "Category codes are not reachable from the active "
            f"{match_type} filters: {codes}"
        )


def categorize_record(record: dict, category_rules: list[dict]) -> dict | None:
    naics_code = str(record.get("outlet_naics_code", "")).strip()
    if not naics_code:
        return {
            "category": "unknown",
            "description": "NAICS code is missing or blank.",
        }

    for rule in category_rules:
        if any(naics_code.startswith(code) for code in rule["codes"]):
            return {
                "category": rule["category"],
                "description": rule["description"],
            }

    return {
        "category": "uncategorized",
        "description": "NAICS code did not match any configured industrial brokerage category.",
    }


def categorize_records(records: list[dict], category_rules: list[dict]) -> tuple[list[dict], list[dict]]:
    category_counts: Counter[str] = Counter()
    category_details: dict[str, dict] = {}
    categorized_records: list[dict] = []

    for record in records:
        categorized = dict(record)
        category_match = categorize_record(categorized, category_rules)
        categorized["naics_category"] = category_match
        categorized_records.append(categorized)

        category = category_match["category"]
        if category in {"unknown", "uncategorized"}:
            continue

        category_counts[category] += 1
        category_details.setdefault(
            category,
            {
                "category": category,
                "description": category_match["description"],
                "record_count": 0,
            },
        )

    for category, count in category_counts.items():
        category_details[category]["record_count"] = count

    summaries = sorted(category_details.values(), key=lambda item: item["category"])
    return categorized_records, summaries
