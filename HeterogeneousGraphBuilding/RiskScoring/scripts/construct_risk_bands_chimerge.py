"""
Construct risk bands with ChiMerge and validation-fold stability checks.

Run with:
    python HeterogeneousGraphBuilding\\RiskScoring\\scripts\\construct_risk_bands_chimerge.py

The script uses the calibrated validation/test CSVs from outputs/calibrated_probabilities.
It learns fold thresholds on validation folds, writes stability diagnostics, then
learns final frozen thresholds on the full validation set and applies them once
to the test set.
"""

from __future__ import annotations

import csv
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, pstdev
from typing import Dict, Iterable, List, Sequence

from sklearn.model_selection import StratifiedKFold


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RISK_SCORING_DIR = PROJECT_ROOT / "HeterogeneousGraphBuilding" / "RiskScoring"
CALIBRATED_OUTPUT_DIR = RISK_SCORING_DIR / "outputs" / "calibrated_probabilities"
RISK_BANDS_OUTPUT_DIR = RISK_SCORING_DIR / "outputs" / "risk_bands_chimerge"
KFOLD_DIR = RISK_BANDS_OUTPUT_DIR / "k_fold"
FINAL_RANGES_DIR = RISK_BANDS_OUTPUT_DIR / "final_ranges"
ASSIGNMENTS_DIR = RISK_BANDS_OUTPUT_DIR / "assignments"

VALIDATION_INPUT_CSV = CALIBRATED_OUTPUT_DIR / "validation.csv"
TEST_INPUT_CSV = CALIBRATED_OUTPUT_DIR / "test.csv"

FOLD_THRESHOLDS_CSV = KFOLD_DIR / "k_fold_thresholds.csv"
FOLD_BAND_METRICS_CSV = KFOLD_DIR / "k_fold_heldout_band_metrics_all.csv"
THRESHOLD_STABILITY_JSON = RISK_BANDS_OUTPUT_DIR / "threshold_stability.json"
FINAL_THRESHOLDS_JSON = RISK_BANDS_OUTPUT_DIR / "final_thresholds.json"
FINAL_VALIDATION_RANGES_CSV = FINAL_RANGES_DIR / "validation_ranges.csv"
FINAL_TEST_RANGES_CSV = FINAL_RANGES_DIR / "test_ranges.csv"
VALIDATION_ASSIGNMENTS_CSV = ASSIGNMENTS_DIR / "validation_set_bands.csv"
TEST_ASSIGNMENTS_CSV = ASSIGNMENTS_DIR / "test_set_bands.csv"

PROBABILITY_COLUMN = "scaled_probability"
LABEL_COLUMN = "true_label"
PR_COLUMN = "pr_number"

N_FOLDS = 5
RANDOM_SEED = 42
BAND_NAMES = ["Low Risk", "Moderate Risk", "High Risk", "Critical Risk"]

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PredictionRow:
    pr_number: str
    true_label: int
    model_probability: float | None
    calibrated_probability: float


@dataclass
class Interval:
    lower: float
    upper: float
    non_risky_pr: int
    risky_pr: int

    @property
    def total_pr(self) -> int:
        return self.non_risky_pr + self.risky_pr

    @property
    def risky_rate(self) -> float:
        return self.risky_pr / self.total_pr if self.total_pr else 0.0


def read_predictions(path: Path) -> List[PredictionRow]:
    """Read calibrated predictions from CSV."""
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")

    rows: List[PredictionRow] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header")

        required = {PR_COLUMN, LABEL_COLUMN, PROBABILITY_COLUMN}
        missing = sorted(required - set(reader.fieldnames))
        if missing:
            raise ValueError(f"{path} is missing required columns: {missing}")

        for line_number, row in enumerate(reader, start=2):
            try:
                label = int(row[LABEL_COLUMN])
                calibrated_probability = float(row[PROBABILITY_COLUMN])
                model_probability = (
                    float(row["model_probability"])
                    if row.get("model_probability") not in (None, "")
                    else None
                )
            except ValueError as exc:
                raise ValueError(f"Invalid value at {path}:{line_number}: {row}") from exc

            if label not in {0, 1}:
                raise ValueError(f"Label must be 0 or 1 at {path}:{line_number}")
            if not 0.0 <= calibrated_probability <= 1.0:
                raise ValueError(
                    f"Calibrated probability must be in [0, 1] at {path}:{line_number}"
                )

            rows.append(
                PredictionRow(
                    pr_number=row[PR_COLUMN],
                    true_label=label,
                    model_probability=model_probability,
                    calibrated_probability=calibrated_probability,
                )
            )

    if not rows:
        raise ValueError(f"{path} has no data rows")
    return rows


def initial_intervals(rows: Sequence[PredictionRow]) -> List[Interval]:
    """Create one initial interval per unique calibrated probability."""
    intervals: List[Interval] = []
    sorted_rows = sorted(rows, key=lambda row: row.calibrated_probability)

    current_probability: float | None = None
    non_risky_pr = 0
    risky_pr = 0

    def flush() -> None:
        if current_probability is None:
            return
        intervals.append(
            Interval(
                lower=current_probability,
                upper=current_probability,
                non_risky_pr=non_risky_pr,
                risky_pr=risky_pr,
            )
        )

    for row in sorted_rows:
        probability = row.calibrated_probability
        if current_probability is None:
            current_probability = probability
        elif probability != current_probability:
            flush()
            current_probability = probability
            non_risky_pr = 0
            risky_pr = 0

        if row.true_label == 1:
            risky_pr += 1
        else:
            non_risky_pr += 1

    flush()
    return intervals


def chi_squared(left: Interval, right: Interval) -> float:
    """Pearson chi-squared statistic for adjacent binary-label intervals."""
    observed = [
        [left.non_risky_pr, left.risky_pr],
        [right.non_risky_pr, right.risky_pr],
    ]
    row_totals = [left.total_pr, right.total_pr]
    column_totals = [
        left.non_risky_pr + right.non_risky_pr,
        left.risky_pr + right.risky_pr,
    ]
    total = sum(row_totals)
    if total == 0:
        return 0.0

    statistic = 0.0
    for row_index in range(2):
        for column_index in range(2):
            expected = row_totals[row_index] * column_totals[column_index] / total
            if expected > 0:
                statistic += (
                    (observed[row_index][column_index] - expected) ** 2 / expected
                )
    return statistic


def merge_intervals(left: Interval, right: Interval) -> Interval:
    """Merge two adjacent intervals."""
    return Interval(
        lower=left.lower,
        upper=right.upper,
        non_risky_pr=left.non_risky_pr + right.non_risky_pr,
        risky_pr=left.risky_pr + right.risky_pr,
    )


def learn_chimerge_intervals(rows: Sequence[PredictionRow]) -> List[Interval]:
    """Learn four ordered ChiMerge intervals."""
    target_band_count = len(BAND_NAMES)
    intervals = initial_intervals(rows)
    if len(intervals) < target_band_count:
        raise ValueError(
            f"Only {len(intervals)} unique probabilities are available; "
            f"cannot create {target_band_count} bands"
        )

    while len(intervals) > target_band_count:
        best_index = 0
        best_score = chi_squared(intervals[0], intervals[1])
        for index in range(1, len(intervals) - 1):
            score = chi_squared(intervals[index], intervals[index + 1])
            if score < best_score:
                best_index = index
                best_score = score

        intervals[best_index : best_index + 2] = [
            merge_intervals(intervals[best_index], intervals[best_index + 1])
        ]

    return intervals


def thresholds_from_intervals(intervals: Sequence[Interval]) -> List[float]:
    """Convert adjacent intervals into t1, t2, t3 cut points."""
    return [
        (left.upper + right.lower) / 2.0
        for left, right in zip(intervals, intervals[1:])
    ]


def learn_thresholds(rows: Sequence[PredictionRow]) -> List[float]:
    """Learn t1, t2, t3 using ChiMerge."""
    return thresholds_from_intervals(learn_chimerge_intervals(rows))


def band_index(probability: float, thresholds: Sequence[float]) -> int:
    """Return the ordered band index for a calibrated probability."""
    if probability < thresholds[0]:
        return 0
    if probability < thresholds[1]:
        return 1
    if probability < thresholds[2]:
        return 2
    return 3


def probability_range_for_band(index: int, thresholds: Sequence[float]) -> tuple[float, float]:
    """Return the closed-open display range for a band."""
    lower = 0.0 if index == 0 else thresholds[index - 1]
    upper = 1.0 if index == len(BAND_NAMES) - 1 else thresholds[index]
    return lower, upper


def summarize_bands(
    rows: Sequence[PredictionRow],
    thresholds: Sequence[float],
) -> List[Dict[str, float | int | str]]:
    """Summarize total, risky, non-risky, and risky rate per band."""
    summary: List[Dict[str, float | int | str]] = []
    for index, band_name in enumerate(BAND_NAMES):
        lower, upper = probability_range_for_band(index, thresholds)
        band_rows = [
            row for row in rows if band_index(row.calibrated_probability, thresholds) == index
        ]
        total_pr = len(band_rows)
        risky_pr = sum(row.true_label for row in band_rows)
        non_risky_pr = total_pr - risky_pr
        risky_rate = risky_pr / total_pr if total_pr else 0.0
        summary.append(
            {
                "band_order": index + 1,
                "risk_band": band_name,
                "lower_bound": lower,
                "upper_bound": upper,
                "range": f"[{lower:.10f}, {upper:.10f}{']' if index == len(BAND_NAMES) - 1 else ')'}",
                "total_pr": total_pr,
                "risky_pr": risky_pr,
                "non_risky_pr": non_risky_pr,
                "risky_rate": risky_rate,
                "risk_percent": risky_rate * 100.0,
            }
        )
    return summary


def rates_are_strictly_increasing(summary: Sequence[Dict[str, float | int | str]]) -> bool:
    """Check Low < Moderate < High < Critical for observed risky rate."""
    rates = [float(item["risky_rate"]) for item in summary]
    return all(left < right for left, right in zip(rates, rates[1:]))


def rates_are_non_decreasing(summary: Sequence[Dict[str, float | int | str]]) -> bool:
    """Check Low <= Moderate <= High <= Critical for observed risky rate."""
    rates = [float(item["risky_rate"]) for item in summary]
    return all(left <= right for left, right in zip(rates, rates[1:]))


def threshold_stats(fold_thresholds: Sequence[Sequence[float]]) -> List[Dict[str, float | str]]:
    """Compute stability stats for t1/t2/t3 across folds."""
    stats: List[Dict[str, float | str]] = []
    for index, name in enumerate(["t1", "t2", "t3"]):
        values = [thresholds[index] for thresholds in fold_thresholds]
        avg = mean(values)
        std = pstdev(values) if len(values) > 1 else 0.0
        stats.append(
            {
                "threshold": name,
                "mean": avg,
                "std": std,
                "min": min(values),
                "max": max(values),
                "range": max(values) - min(values),
                "coefficient_of_variation": std / avg if avg else 0.0,
            }
        )
    return stats


def write_fold_thresholds(path: Path, rows: Sequence[Dict[str, object]]) -> None:
    """Write threshold values learned for each validation fold."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "fold",
                "train_pr",
                "heldout_pr",
                "t1",
                "t2",
                "t3",
                "strictly_increasing_risky_rate",
                "non_decreasing_risky_rate",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def band_metric_fieldnames(include_fold: bool = False) -> List[str]:
    """Return standard band metric CSV columns."""
    fieldnames = [
        "band_order",
        "risk_band",
        "lower_bound",
        "upper_bound",
        "range",
        "total_pr",
        "risky_pr",
        "non_risky_pr",
        "risky_rate",
        "risk_percent",
    ]
    if include_fold:
        return ["fold", *fieldnames]
    return fieldnames


def write_band_metrics_csv(
    path: Path,
    rows: Sequence[Dict[str, object]],
    include_fold: bool = False,
) -> None:
    """Write band range/count/risk metrics."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=band_metric_fieldnames(include_fold=include_fold),
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)


def write_per_fold_band_metrics(
    output_dir: Path,
    rows: Sequence[Dict[str, object]],
) -> None:
    """Write one held-out band metric CSV per fold."""
    output_dir.mkdir(parents=True, exist_ok=True)
    folds = sorted({int(row["fold"]) for row in rows})
    for fold in folds:
        fold_rows = [row for row in rows if int(row["fold"]) == fold]
        write_band_metrics_csv(
            output_dir / f"fold_{fold}_heldout_band_metrics.csv",
            fold_rows,
            include_fold=True,
        )


def write_assignments(
    path: Path,
    rows: Sequence[PredictionRow],
    thresholds: Sequence[float],
) -> None:
    """Write final row-level band assignments."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sorted_rows = sorted(rows, key=lambda row: row.calibrated_probability)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "pr_number",
                "true_label",
                "risk_band",
                "calibrated_probability",
                "model_probability",
            ],
        )
        writer.writeheader()
        for row in sorted_rows:
            index = band_index(row.calibrated_probability, thresholds)
            writer.writerow(
                {
                    "pr_number": row.pr_number,
                    "true_label": row.true_label,
                    "risk_band": BAND_NAMES[index],
                    "calibrated_probability": f"{row.calibrated_probability:.10f}",
                    "model_probability": (
                        "" if row.model_probability is None else f"{row.model_probability:.10f}"
                    ),
                }
            )


def write_json(path: Path, payload: Dict[str, object]) -> None:
    """Write JSON with a stable indentation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_cross_validation(rows: Sequence[PredictionRow]) -> tuple[List[Dict[str, object]], List[Dict[str, object]], List[List[float]]]:
    """Run 5-fold validation stability checks."""
    labels = [row.true_label for row in rows]
    splitter = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=RANDOM_SEED)

    fold_threshold_rows: List[Dict[str, object]] = []
    fold_metric_rows: List[Dict[str, object]] = []
    fold_thresholds: List[List[float]] = []

    for fold_index, (train_indices, heldout_indices) in enumerate(
        splitter.split(rows, labels),
        start=1,
    ):
        training_rows = [rows[index] for index in train_indices]
        heldout_rows = [rows[index] for index in heldout_indices]
        thresholds = learn_thresholds(training_rows)
        metrics = summarize_bands(heldout_rows, thresholds)

        fold_thresholds.append(thresholds)
        fold_threshold_rows.append(
            {
                "fold": fold_index,
                "train_pr": len(training_rows),
                "heldout_pr": len(heldout_rows),
                "t1": thresholds[0],
                "t2": thresholds[1],
                "t3": thresholds[2],
                "strictly_increasing_risky_rate": rates_are_strictly_increasing(metrics),
                "non_decreasing_risky_rate": rates_are_non_decreasing(metrics),
            }
        )

        for item in metrics:
            row = dict(item)
            row["fold"] = fold_index
            fold_metric_rows.append(row)

        LOGGER.info(
            "Fold %s thresholds: t1=%.6f, t2=%.6f, t3=%.6f | strict=%s",
            fold_index,
            thresholds[0],
            thresholds[1],
            thresholds[2],
            rates_are_strictly_increasing(metrics),
        )

    return fold_threshold_rows, fold_metric_rows, fold_thresholds


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit(
            "This script uses fixed defaults. Run it without arguments:\n"
            "python HeterogeneousGraphBuilding\\RiskScoring\\scripts\\construct_risk_bands_chimerge.py"
        )

    validation_rows = read_predictions(VALIDATION_INPUT_CSV)
    test_rows = read_predictions(TEST_INPUT_CSV)
    LOGGER.info("Loaded validation rows: %s", len(validation_rows))
    LOGGER.info("Loaded test rows: %s", len(test_rows))

    fold_threshold_rows, fold_metric_rows, fold_thresholds = run_cross_validation(validation_rows)
    write_fold_thresholds(FOLD_THRESHOLDS_CSV, fold_threshold_rows)
    write_band_metrics_csv(FOLD_BAND_METRICS_CSV, fold_metric_rows, include_fold=True)
    write_per_fold_band_metrics(KFOLD_DIR, fold_metric_rows)

    stability_stats = threshold_stats(fold_thresholds)
    strict_passes = sum(
        bool(row["strictly_increasing_risky_rate"]) for row in fold_threshold_rows
    )
    non_decreasing_passes = sum(
        bool(row["non_decreasing_risky_rate"]) for row in fold_threshold_rows
    )

    final_thresholds = learn_thresholds(validation_rows)
    validation_metrics = summarize_bands(validation_rows, final_thresholds)
    test_metrics = summarize_bands(test_rows, final_thresholds)

    write_band_metrics_csv(FINAL_VALIDATION_RANGES_CSV, validation_metrics)
    write_band_metrics_csv(FINAL_TEST_RANGES_CSV, test_metrics)
    write_assignments(VALIDATION_ASSIGNMENTS_CSV, validation_rows, final_thresholds)
    write_assignments(TEST_ASSIGNMENTS_CSV, test_rows, final_thresholds)

    stability_payload: Dict[str, object] = {
        "method": "ChiMerge with 5-fold validation stability check",
        "validation_input_csv": str(VALIDATION_INPUT_CSV),
        "folds": N_FOLDS,
        "band_names": BAND_NAMES,
        "threshold_stats": stability_stats,
        "strictly_increasing_risky_rate_folds": strict_passes,
        "non_decreasing_risky_rate_folds": non_decreasing_passes,
        "fold_thresholds_csv": str(FOLD_THRESHOLDS_CSV),
        "fold_band_metrics_csv": str(FOLD_BAND_METRICS_CSV),
        "per_fold_heldout_band_metric_csvs": [
            str(KFOLD_DIR / f"fold_{index}_heldout_band_metrics.csv")
            for index in range(1, N_FOLDS + 1)
        ],
    }
    write_json(THRESHOLD_STABILITY_JSON, stability_payload)

    final_payload: Dict[str, object] = {
        "method": "ChiMerge trained on full validation set after fold stability check",
        "validation_input_csv": str(VALIDATION_INPUT_CSV),
        "test_input_csv": str(TEST_INPUT_CSV),
        "band_names": BAND_NAMES,
        "thresholds": {
            "t1": final_thresholds[0],
            "t2": final_thresholds[1],
            "t3": final_thresholds[2],
        },
        "validation_band_metrics": validation_metrics,
        "test_band_metrics": test_metrics,
        "final_validation_ranges_csv": str(FINAL_VALIDATION_RANGES_CSV),
        "final_test_ranges_csv": str(FINAL_TEST_RANGES_CSV),
        "validation_assignments_csv": str(VALIDATION_ASSIGNMENTS_CSV),
        "test_assignments_csv": str(TEST_ASSIGNMENTS_CSV),
        "stability_summary_json": str(THRESHOLD_STABILITY_JSON),
    }
    write_json(FINAL_THRESHOLDS_JSON, final_payload)

    LOGGER.info("Wrote fold thresholds: %s", FOLD_THRESHOLDS_CSV)
    LOGGER.info("Wrote fold band metrics: %s", FOLD_BAND_METRICS_CSV)
    LOGGER.info("Wrote per-fold held-out band metrics under: %s", KFOLD_DIR)
    LOGGER.info("Wrote threshold stability summary: %s", THRESHOLD_STABILITY_JSON)
    LOGGER.info("Wrote final frozen thresholds: %s", FINAL_THRESHOLDS_JSON)
    LOGGER.info("Wrote final validation ranges: %s", FINAL_VALIDATION_RANGES_CSV)
    LOGGER.info("Wrote final test ranges: %s", FINAL_TEST_RANGES_CSV)
    LOGGER.info("Wrote validation assignments: %s", VALIDATION_ASSIGNMENTS_CSV)
    LOGGER.info("Wrote test assignments: %s", TEST_ASSIGNMENTS_CSV)


if __name__ == "__main__":
    main()
