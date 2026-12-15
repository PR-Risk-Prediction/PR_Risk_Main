"""Convert an episode JSONL dataset to a lossless top-level CSV view.

Scalar fields become ordinary CSV cells. Lists and objects are encoded as
compact JSON inside quoted cells, so no Jira, PR, or evidence structure is
discarded. The converter streams the large dataset and never loads every
episode into memory at once.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert episode JSONL to UTF-8 CSV without losing nested fields."
    )
    parser.add_argument("--input", required=True, help="Source episodes.jsonl")
    parser.add_argument("--output", required=True, help="Destination episodes.csv")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing derived CSV; the JSONL source is never changed.",
    )
    return parser.parse_args()


def _read_object(line: str, source: Path, line_number: int) -> dict[str, Any]:
    try:
        value = json.loads(line)
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON at {source}:{line_number}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object at {source}:{line_number}")
    return value


def _field_order(source: Path) -> tuple[list[str], int, set[str]]:
    fields: list[str] = []
    seen: set[str] = set()
    nested_fields: set[str] = set()
    rows = 0
    with source.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            row = _read_object(line, source, line_number)
            rows += 1
            for name, value in row.items():
                if name not in seen:
                    fields.append(name)
                    seen.add(name)
                if isinstance(value, (dict, list)):
                    nested_fields.add(name)
    return fields, rows, nested_fields


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def convert(input_path: Path, output_path: Path, *, overwrite: bool) -> dict[str, Any]:
    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if not source.is_file() or source.suffix.lower() != ".jsonl":
        raise ValueError(f"Input must be an existing .jsonl file: {source}")
    if destination.suffix.lower() != ".csv":
        raise ValueError(f"Output must use the .csv extension: {destination}")
    if destination.exists() and not overwrite:
        raise FileExistsError(f"Output exists: {destination}; add --overwrite")

    fields, expected_rows, nested_fields = _field_order(source)
    if not fields:
        raise ValueError(f"No JSON objects were found in {source}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    if temporary.exists():
        temporary.unlink()

    rows_written = 0
    try:
        with source.open("r", encoding="utf-8-sig") as reader, temporary.open(
            "w", encoding="utf-8-sig", newline=""
        ) as writer_handle:
            writer = csv.DictWriter(
                writer_handle,
                fieldnames=fields,
                extrasaction="raise",
                quoting=csv.QUOTE_MINIMAL,
                lineterminator="\n",
            )
            writer.writeheader()
            for line_number, line in enumerate(reader, start=1):
                if not line.strip():
                    continue
                row = _read_object(line, source, line_number)
                writer.writerow({name: _csv_value(row.get(name)) for name in fields})
                rows_written += 1

        if rows_written != expected_rows:
            raise RuntimeError(
                f"Row-count mismatch: expected {expected_rows}, wrote {rows_written}"
            )
        if destination.exists():
            destination.unlink()
        os.replace(temporary, destination)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "format": "CSV",
        "encoding": "UTF-8 with BOM",
        "nested_value_encoding": "compact JSON in quoted CSV cells",
        "source_path": str(source),
        "source_sha256": sha256_file(source),
        "output_path": str(destination),
        "output_sha256": sha256_file(destination),
        "rows": rows_written,
        "columns": len(fields),
        "column_names": fields,
        "nested_json_columns": sorted(nested_fields),
    }
    manifest_path = destination.with_suffix(destination.suffix + ".manifest.json")
    with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest


def main() -> None:
    args = parse_args()
    manifest = convert(Path(args.input), Path(args.output), overwrite=args.overwrite)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
