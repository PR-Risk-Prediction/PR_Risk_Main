"""Create an analysis-ready episode JSONL without modifying the source file."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


METHODS_DIR = Path(__file__).resolve().parents[1] / "methods"
sys.path.insert(0, str(METHODS_DIR))

from common.text_cleaning import (  # noqa: E402
    ANALYSIS_TEXT_POLICY_VERSION,
    build_analysis_text,
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Add deterministic analysis_text to every episode while preserving "
            "the original Jira, PR, and model_text fields."
        )
    )
    parser.add_argument("--input", required=True, help="Source episodes.jsonl")
    parser.add_argument("--output", required=True, help="New analysis-ready episodes.jsonl")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing output file. The source file is still never overwritten.",
    )
    return parser.parse_args()


def prepare(input_path: Path, output_path: Path, *, overwrite: bool) -> dict[str, Any]:
    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Input JSONL does not exist: {source}")
    if source.suffix.lower() != ".jsonl" or destination.suffix.lower() != ".jsonl":
        raise ValueError("Both input and output must be .jsonl files")
    if source == destination:
        raise ValueError("Refusing to overwrite the source dataset; choose a new output path")
    if destination.exists() and not overwrite:
        raise FileExistsError(f"Output already exists: {destination}; add --overwrite to replace it")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    if temporary.exists():
        temporary.unlink()

    rows = 0
    characters_before = 0
    characters_after = 0
    words_before = 0
    words_after = 0
    documents_over_256_words_before = 0
    documents_over_256_words_after = 0
    aggregate_log: Counter[str] = Counter()
    text_hashes: Counter[str] = Counter()

    try:
        with source.open("r", encoding="utf-8-sig") as reader, temporary.open(
            "w", encoding="utf-8", newline="\n"
        ) as writer:
            for line_number, line in enumerate(reader, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON at {source}:{line_number}: {error}") from error
                if not isinstance(row, dict):
                    raise ValueError(f"Expected an object at {source}:{line_number}")

                result = build_analysis_text(row)
                if not result.text:
                    episode_id = row.get("episode_id", f"line {line_number}")
                    raise ValueError(f"Cleaning produced empty analysis_text for {episode_id}")

                previous_text = str(row.get("model_text") or row.get("text") or "")
                row["analysis_text"] = result.text
                row["analysis_text_policy_version"] = ANALYSIS_TEXT_POLICY_VERSION
                row["analysis_text_cleaning_log"] = result.cleaning_log
                writer.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

                rows += 1
                characters_before += len(previous_text)
                characters_after += len(result.text)
                before_words = len(previous_text.split())
                after_words = len(result.text.split())
                words_before += before_words
                words_after += after_words
                documents_over_256_words_before += int(before_words > 256)
                documents_over_256_words_after += int(after_words > 256)
                aggregate_log.update(result.cleaning_log)
                text_hashes.update(
                    [hashlib.sha256(result.text.encode("utf-8")).hexdigest()]
                )

        # Windows can reject os.replace when the destination already exists,
        # even though --overwrite was explicitly requested. The source dataset
        # is never the destination, so removing this derived output is safe.
        if destination.exists():
            destination.unlink()
        os.replace(temporary, destination)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "policy_version": ANALYSIS_TEXT_POLICY_VERSION,
        "source_path": str(source),
        "source_sha256": sha256_file(source),
        "output_path": str(destination),
        "output_sha256": sha256_file(destination),
        "episodes": rows,
        "unique_analysis_texts": len(text_hashes),
        "duplicate_analysis_text_values": sum(
            count > 1 for count in text_hashes.values()
        ),
        "episodes_in_duplicate_analysis_text_values": sum(
            count for count in text_hashes.values() if count > 1
        ),
        "model_text_characters": characters_before,
        "analysis_text_characters": characters_after,
        "character_reduction_percent": round(
            100 * (characters_before - characters_after) / characters_before, 2
        )
        if characters_before
        else None,
        "model_text_whitespace_words": words_before,
        "analysis_text_whitespace_words": words_after,
        "documents_over_256_whitespace_words_before": documents_over_256_words_before,
        "documents_over_256_whitespace_words_after": documents_over_256_words_after,
        "documents_over_256_whitespace_words_after_percent": round(
            100 * documents_over_256_words_after / rows, 2
        )
        if rows
        else None,
        "aggregate_cleaning_log": dict(sorted(aggregate_log.items())),
    }
    manifest_path = destination.with_suffix(destination.suffix + ".manifest.json")
    with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest


def main() -> None:
    args = parse_args()
    manifest = prepare(Path(args.input), Path(args.output), overwrite=args.overwrite)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
