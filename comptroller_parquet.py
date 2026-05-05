from __future__ import annotations

import json
import sys
from pathlib import Path


VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
if VENDOR_DIR.exists():
    sys.path.insert(0, str(VENDOR_DIR))


def require_pyarrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ModuleNotFoundError as exc:
        raise ValueError(
            "Missing parquet dependency 'pyarrow'. Install it locally first with "
            "'python3 -m pip install --target vendor pyarrow'."
        ) from exc
    return pa, pq


def flatten_record(record: dict) -> dict:
    flat = dict(record)
    category = flat.pop("naics_category", {}) or {}
    flat["naics_category_name"] = category.get("category")
    flat["naics_category_description"] = category.get("description")
    return flat


def unflatten_record(record: dict) -> dict:
    nested = dict(record)
    category_name = nested.pop("naics_category_name", None)
    category_description = nested.pop("naics_category_description", None)

    if category_name is None and category_description is None:
        nested["naics_category"] = None
        return nested

    nested["naics_category"] = {
        "category": category_name,
        "description": category_description,
    }
    return nested


def write_payload_to_parquet(payload: dict, output_path: Path) -> None:
    pa, pq = require_pyarrow()
    rows = [flatten_record(record) for record in payload.get("records", [])]
    table = pa.Table.from_pylist(rows)

    metadata_payload = dict(payload)
    metadata_payload.pop("records", None)
    schema_metadata = dict(table.schema.metadata or {})
    schema_metadata[b"comptroller_payload_metadata"] = json.dumps(
        metadata_payload,
        separators=(",", ":"),
    ).encode("utf-8")
    table = table.replace_schema_metadata(schema_metadata)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, output_path, compression="zstd")


def read_payload_from_parquet(input_path: Path) -> dict:
    _, pq = require_pyarrow()
    table = pq.read_table(input_path)
    schema_metadata = table.schema.metadata or {}
    raw_metadata = schema_metadata.get(b"comptroller_payload_metadata")
    payload = json.loads(raw_metadata.decode("utf-8")) if raw_metadata else {}
    payload["records"] = [unflatten_record(record) for record in table.to_pylist()]
    return payload
