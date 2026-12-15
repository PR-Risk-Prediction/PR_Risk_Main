"""Load the same risk-taxonomy episode documents for every method.

This module deliberately uses only the Python standard library. Each method
can therefore validate and sample the input before loading large dependencies.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .text_cleaning import (
    ANALYSIS_TEXT_POLICY_VERSION,
    build_analysis_text,
    split_analysis_text,
)


ALLOWED_SPLITS = {"discovery", "development", "held_out_evaluation"}
PROVISIONAL_STATUSES = {"pending", "mixed", "unreviewed", "candidate"}


@dataclass(frozen=True)
class EpisodeDocument:
    episode_id: str
    text: str
    split: str
    project: str
    jira_key: str
    review_status: str
    text_source: str
    problem_text: str
    repair_text: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_jsonl(input_path: str | Path) -> Path:
    """Resolve a direct JSONL/CSV path or an extracted dataset directory.

    The historical function name is retained so existing runners and scripts
    remain compatible.
    """
    path = Path(input_path).expanduser().resolve()
    if path.is_file():
        if path.suffix.lower() not in {".jsonl", ".csv"}:
            raise ValueError(f"Expected a .jsonl or .csv file, received: {path}")
        return path
    if not path.is_dir():
        raise FileNotFoundError(f"Dataset input does not exist: {path}")

    preferred_names = (
        "episodes.jsonl",
        "episodes.csv",
        "documents.accepted.jsonl",
        "documents.pending_review.jsonl",
    )
    for name in preferred_names:
        direct = path / name
        if direct.is_file():
            return direct

    matches: list[Path] = []
    for name in preferred_names:
        matches.extend(path.rglob(name))
    unique = sorted(set(item.resolve() for item in matches))
    if not unique:
        raise FileNotFoundError(
            "No episodes.jsonl, episodes.csv, or documents.*.jsonl was found below "
            + str(path)
        )
    if len(unique) > 1:
        options = "\n  - ".join(str(item) for item in unique)
        raise ValueError(
            "More than one candidate dataset was found. Pass the exact JSONL file:\n  - "
            + options
        )
    return unique[0]


def _first_text(row: dict[str, Any], *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def load_documents(
    input_path: str | Path,
    *,
    split: str,
    allow_pending_review: bool = False,
) -> tuple[list[EpisodeDocument], dict[str, Any]]:
    """Load one split and enforce the review gate.

    Rejected rows are always excluded. Pending/mixed rows require an explicit
    flag so a provisional engineering run cannot be mistaken for a final run.
    """
    if split not in ALLOWED_SPLITS:
        raise ValueError(f"Unknown split {split!r}; choose one of {sorted(ALLOWED_SPLITS)}")

    source = resolve_jsonl(input_path)
    source_is_pending = "pending_review" in source.name.lower()
    rows_seen = 0
    rejected = 0
    provisional = 0
    duplicate_ids: set[str] = set()
    seen_ids: set[str] = set()
    documents: list[EpisodeDocument] = []

    if source.suffix.lower() == ".csv":
        try:
            csv.field_size_limit(sys.maxsize)
        except OverflowError:
            csv.field_size_limit(2**31 - 1)
        source_handle = source.open("r", encoding="utf-8-sig", newline="")
        row_iterator: Iterable[tuple[int, dict[str, Any]]] = (
            (row_number, row)
            for row_number, row in enumerate(csv.DictReader(source_handle), start=2)
        )
    else:
        source_handle = source.open("r", encoding="utf-8-sig")

        def jsonl_rows() -> Iterable[tuple[int, dict[str, Any]]]:
            for line_number, line in enumerate(source_handle, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSON at {source}:{line_number}: {error}"
                    ) from error
                yield line_number, row

        row_iterator = jsonl_rows()

    with source_handle:
        for line_number, row in row_iterator:
            rows_seen += 1
            if not isinstance(row, dict):
                raise ValueError(f"Expected an object/row at {source}:{line_number}")

            row_split = _first_text(row, "split", "provisional_split")
            if row_split != split:
                continue
            episode_id = _first_text(row, "episode_id", "id")
            text = _first_text(row, "analysis_text", "analyzed_text")
            text_source = "analysis_text"
            structured_result = None
            if text:
                problem_text, repair_text = split_analysis_text(text)
            elif any(
                row.get(name)
                for name in ("jira_title", "jira_description", "fixing_prs")
            ):
                structured_result = build_analysis_text(row)
                text = structured_result.text
                text_source = "analysis_text_derived_at_load"
                problem_text = structured_result.problem_text
                repair_text = structured_result.repair_text
            if not text:
                text = _first_text(row, "model_text", "text")
                text_source = "legacy_model_text"
                problem_text, repair_text = split_analysis_text(text)
            if not episode_id:
                raise ValueError(f"Missing episode_id/id at {source}:{line_number}")
            if not text:
                raise ValueError(
                    f"Empty analysis/model text for {episode_id} at line {line_number}"
                )
            if episode_id in seen_ids:
                duplicate_ids.add(episode_id)
                continue
            seen_ids.add(episode_id)

            status = _first_text(
                row, "link_review_status", "review_status", "review_decision"
            ).lower()
            if status == "rejected":
                rejected += 1
                continue
            is_provisional = source_is_pending or status in PROVISIONAL_STATUSES
            if is_provisional:
                provisional += 1
                if not allow_pending_review:
                    continue

            documents.append(
                EpisodeDocument(
                    episode_id=episode_id,
                    text=text,
                    split=row_split,
                    project=_first_text(row, "project", "repository", "repo") or "unknown",
                    jira_key=_first_text(row, "jira_key", "issue_key"),
                    review_status=status or ("pending" if source_is_pending else "not_recorded"),
                    text_source=text_source,
                    problem_text=problem_text,
                    repair_text=repair_text,
                )
            )

    if duplicate_ids:
        sample = ", ".join(sorted(duplicate_ids)[:5])
        raise ValueError(f"Duplicate episode IDs found ({len(duplicate_ids)}), e.g. {sample}")
    if provisional and not allow_pending_review:
        raise ValueError(
            f"The selected split contains {provisional} pending/mixed rows. "
            "Use the accepted/frozen dataset for research results, or add "
            "--allow-pending-review for a clearly provisional engineering test."
        )
    if not documents:
        raise ValueError(f"No usable documents were found for split={split!r} in {source}")

    metadata = {
        "source_path": str(source),
        "source_sha256": sha256_file(source),
        "rows_seen": rows_seen,
        "selected_split": split,
        "selected_documents": len(documents),
        "provisional_documents": provisional,
        "rejected_rows_excluded": rejected,
        "allow_pending_review": allow_pending_review,
        "projects": dict(sorted(Counter(item.project for item in documents).items())),
        "text_sources": dict(
            sorted(Counter(item.text_source for item in documents).items())
        ),
        "analysis_text_policy_version": ANALYSIS_TEXT_POLICY_VERSION,
    }
    return documents, metadata


def sample_documents(
    documents: Iterable[EpisodeDocument],
    *,
    maximum: int,
    seed: int,
    project_aware: bool = True,
) -> list[EpisodeDocument]:
    """Return a reproducible sample; maximum=0 means use every document."""
    items = list(documents)
    if maximum <= 0 or maximum >= len(items):
        return items
    rng = random.Random(seed)
    if not project_aware:
        return rng.sample(items, maximum)

    groups: dict[str, list[EpisodeDocument]] = defaultdict(list)
    for item in items:
        groups[item.project].append(item)
    for group in groups.values():
        rng.shuffle(group)

    result: list[EpisodeDocument] = []
    ordered_projects = sorted(groups)
    while len(result) < maximum:
        added = False
        for project in ordered_projects:
            if groups[project] and len(result) < maximum:
                result.append(groups[project].pop())
                added = True
        if not added:
            break
    rng.shuffle(result)
    return result


def create_run_directory(base: str | Path, run_name: str) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_name = "".join(char if char.isalnum() or char in "-_" else "_" for char in run_name)
    path = Path(base).expanduser().resolve() / f"{timestamp}_{safe_name}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")


def write_input_manifest(path: Path, documents: Iterable[EpisodeDocument]) -> None:
    """Save IDs and audit metadata, but do not duplicate the full text corpus."""
    rows = []
    for item in documents:
        row = asdict(item)
        row.pop("text")
        row.pop("problem_text")
        row.pop("repair_text")
        row["text_sha256"] = hashlib.sha256(item.text.encode("utf-8")).hexdigest()
        row["text_characters"] = len(item.text)
        rows.append(row)
    write_json(path, rows)
