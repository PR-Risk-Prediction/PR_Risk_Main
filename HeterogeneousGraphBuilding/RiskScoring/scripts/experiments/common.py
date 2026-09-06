"""
Shared helpers for risk-scoring experiment scripts.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, Iterable, List, Sequence


RISK_SCORING_DIR = Path(__file__).resolve().parents[2]
OUTPUTS_DIR = RISK_SCORING_DIR / "outputs"
EXPERIMENT_OUTPUTS_DIR = OUTPUTS_DIR / "experiments"

CALIBRATED_TEST_CSV = OUTPUTS_DIR / "calibrated_probabilities" / "test.csv"
TEST_BANDS_CSV = OUTPUTS_DIR / "risk_bands_chimerge" / "assignments" / "test_set_bands.csv"
TEST_RANGES_CSV = OUTPUTS_DIR / "risk_bands_chimerge" / "final_ranges" / "test_ranges.csv"

BAND_ORDER = ["Low Risk", "Moderate Risk", "High Risk", "Critical Risk"]


def read_csv(path: Path) -> List[Dict[str, str]]:
    """Read a CSV into a list of dictionaries."""
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header")
        return list(reader)


def write_csv(path: Path, rows: Sequence[Dict[str, object]], fieldnames: Sequence[str]) -> None:
    """Write rows to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload: Dict[str, object]) -> None:
    """Write JSON with consistent formatting."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_test_predictions() -> List[Dict[str, object]]:
    """Load test-set calibrated probabilities."""
    rows: List[Dict[str, object]] = []
    for row in read_csv(CALIBRATED_TEST_CSV):
        rows.append(
            {
                "pr_number": row["pr_number"],
                "true_label": int(row["true_label"]),
                "model_probability": float(row["model_probability"]),
                "scaled_probability": float(row["scaled_probability"]),
            }
        )
    return rows


def load_test_band_assignments() -> List[Dict[str, object]]:
    """Load test-set risk-band assignments."""
    rows: List[Dict[str, object]] = []
    for row in read_csv(TEST_BANDS_CSV):
        rows.append(
            {
                "pr_number": row["pr_number"],
                "true_label": int(row["true_label"]),
                "risk_band": row["risk_band"],
                "calibrated_probability": float(row["calibrated_probability"]),
                "model_probability": (
                    float(row["model_probability"]) if row.get("model_probability") else None
                ),
            }
        )
    return rows


def band_sort_key(row: Dict[str, object]) -> int:
    """Sort rows in natural risk-band order."""
    return BAND_ORDER.index(str(row["risk_band"]))


def count_labels(rows: Iterable[Dict[str, object]]) -> Dict[str, int]:
    """Count risky/non-risky labels."""
    total_pr = 0
    risky_pr = 0
    for row in rows:
        total_pr += 1
        risky_pr += int(row["true_label"])
    non_risky_pr = total_pr - risky_pr
    return {
        "total_pr": total_pr,
        "risky_pr": risky_pr,
        "non_risky_pr": non_risky_pr,
    }


def risky_rate(risky_pr: int, total_pr: int) -> float:
    """Compute risky rate with empty-set protection."""
    return risky_pr / total_pr if total_pr else 0.0
