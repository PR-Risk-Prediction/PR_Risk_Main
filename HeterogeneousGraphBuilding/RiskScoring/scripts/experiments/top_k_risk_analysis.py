"""
Risky PR rate in Top K% analysis on the test set.

This checks whether calibrated probabilities rank risky PRs near the top.
"""

from __future__ import annotations

import logging
import math
import sys

from common import EXPERIMENT_OUTPUTS_DIR, load_test_predictions, risky_rate, write_csv, write_json


OUTPUT_DIR = EXPERIMENT_OUTPUTS_DIR / "top_k_risk_rate"
TOP_K_PERCENTS = [1, 2, 5, 10, 20, 30, 40, 50]

LOGGER = logging.getLogger(__name__)


def run() -> None:
    rows = sorted(
        load_test_predictions(),
        key=lambda row: float(row["scaled_probability"]),
        reverse=True,
    )
    total_pr = len(rows)
    total_risky_pr = sum(int(row["true_label"]) for row in rows)
    baseline_rate = risky_rate(total_risky_pr, total_pr)

    output_rows = []
    for percent in TOP_K_PERCENTS:
        top_n = max(1, math.ceil(total_pr * percent / 100.0))
        top_rows = rows[:top_n]
        risky_pr = sum(int(row["true_label"]) for row in top_rows)
        non_risky_pr = top_n - risky_pr
        rate = risky_rate(risky_pr, top_n)
        output_rows.append(
            {
                "top_k_percent": percent,
                "top_n_pr": top_n,
                "risky_pr": risky_pr,
                "non_risky_pr": non_risky_pr,
                "total_pr": top_n,
                "risky_rate": rate,
                "risky_percent": rate * 100.0,
                "baseline_risky_rate": baseline_rate,
                "lift_over_baseline": rate / baseline_rate if baseline_rate else 0.0,
            }
        )

    write_csv(
        OUTPUT_DIR / "top_k_risk_rate.csv",
        output_rows,
        [
            "top_k_percent",
            "top_n_pr",
            "risky_pr",
            "non_risky_pr",
            "total_pr",
            "risky_rate",
            "risky_percent",
            "baseline_risky_rate",
            "lift_over_baseline",
        ],
    )
    write_json(
        OUTPUT_DIR / "top_k_risk_rate_summary.json",
        {
            "input": "outputs/calibrated_probabilities/test.csv",
            "probability_column": "scaled_probability",
            "total_pr": total_pr,
            "total_risky_pr": total_risky_pr,
            "baseline_risky_rate": baseline_rate,
            "top_k_percents": TOP_K_PERCENTS,
            "output_csv": str(OUTPUT_DIR / "top_k_risk_rate.csv"),
        },
    )
    LOGGER.info("Wrote Top K risk analysis to %s", OUTPUT_DIR)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit("Run without arguments.")
    run()


if __name__ == "__main__":
    main()
