"""
Wilson confidence intervals for risky rate in each test-set risk band.
"""

from __future__ import annotations

import logging
import sys

from scipy.stats import norm

from common import BAND_ORDER, EXPERIMENT_OUTPUTS_DIR, load_test_band_assignments, risky_rate, write_csv, write_json


OUTPUT_DIR = EXPERIMENT_OUTPUTS_DIR / "band_confidence_intervals"
CONFIDENCE_LEVEL = 0.95
LOGGER = logging.getLogger(__name__)


def wilson_interval(successes: int, total: int, confidence_level: float = CONFIDENCE_LEVEL) -> tuple[float, float]:
    """Wilson score confidence interval for a binomial proportion."""
    if total == 0:
        return 0.0, 0.0
    z = norm.ppf(1 - (1 - confidence_level) / 2)
    p_hat = successes / total
    denominator = 1 + z**2 / total
    center = (p_hat + z**2 / (2 * total)) / denominator
    half_width = (
        z
        * ((p_hat * (1 - p_hat) / total + z**2 / (4 * total**2)) ** 0.5)
        / denominator
    )
    return max(0.0, center - half_width), min(1.0, center + half_width)


def intervals_overlap(first_lower: float, first_upper: float, second_lower: float, second_upper: float) -> bool:
    """Return True if two intervals overlap."""
    return max(first_lower, second_lower) <= min(first_upper, second_upper)


def run() -> None:
    rows = load_test_band_assignments()
    interval_rows = []

    for band in BAND_ORDER:
        band_rows = [row for row in rows if row["risk_band"] == band]
        total_pr = len(band_rows)
        risky_pr = sum(int(row["true_label"]) for row in band_rows)
        non_risky_pr = total_pr - risky_pr
        rate = risky_rate(risky_pr, total_pr)
        lower, upper = wilson_interval(risky_pr, total_pr)
        interval_rows.append(
            {
                "risk_band": band,
                "total_pr": total_pr,
                "risky_pr": risky_pr,
                "non_risky_pr": non_risky_pr,
                "risky_rate": rate,
                "risky_percent": rate * 100.0,
                "confidence_level": CONFIDENCE_LEVEL,
                "ci_lower": lower,
                "ci_upper": upper,
                "ci_lower_percent": lower * 100.0,
                "ci_upper_percent": upper * 100.0,
            }
        )

    overlap_rows = []
    for first in interval_rows:
        for second in interval_rows:
            overlap_rows.append(
                {
                    "band_a": first["risk_band"],
                    "band_b": second["risk_band"],
                    "ci_overlap": intervals_overlap(
                        float(first["ci_lower"]),
                        float(first["ci_upper"]),
                        float(second["ci_lower"]),
                        float(second["ci_upper"]),
                    ),
                }
            )

    adjacent_rows = []
    for first, second in zip(interval_rows, interval_rows[1:]):
        adjacent_rows.append(
            {
                "lower_risk_band": first["risk_band"],
                "higher_risk_band": second["risk_band"],
                "ci_overlap": intervals_overlap(
                    float(first["ci_lower"]),
                    float(first["ci_upper"]),
                    float(second["ci_lower"]),
                    float(second["ci_upper"]),
                ),
            }
        )

    write_csv(
        OUTPUT_DIR / "band_confidence_intervals.csv",
        interval_rows,
        [
            "risk_band",
            "total_pr",
            "risky_pr",
            "non_risky_pr",
            "risky_rate",
            "risky_percent",
            "confidence_level",
            "ci_lower",
            "ci_upper",
            "ci_lower_percent",
            "ci_upper_percent",
        ],
    )
    write_csv(
        OUTPUT_DIR / "ci_overlap_matrix.csv",
        overlap_rows,
        ["band_a", "band_b", "ci_overlap"],
    )
    write_csv(
        OUTPUT_DIR / "adjacent_ci_overlap.csv",
        adjacent_rows,
        ["lower_risk_band", "higher_risk_band", "ci_overlap"],
    )
    write_json(
        OUTPUT_DIR / "confidence_interval_summary.json",
        {
            "input": "outputs/risk_bands_chimerge/assignments/test_set_bands.csv",
            "method": "Wilson score confidence interval for binomial risky rate",
            "confidence_level": CONFIDENCE_LEVEL,
            "band_confidence_intervals_csv": str(OUTPUT_DIR / "band_confidence_intervals.csv"),
            "ci_overlap_matrix_csv": str(OUTPUT_DIR / "ci_overlap_matrix.csv"),
            "adjacent_ci_overlap_csv": str(OUTPUT_DIR / "adjacent_ci_overlap.csv"),
            "adjacent_overlaps": adjacent_rows,
        },
    )
    LOGGER.info("Wrote confidence interval analysis to %s", OUTPUT_DIR)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit("Run without arguments.")
    run()


if __name__ == "__main__":
    main()
