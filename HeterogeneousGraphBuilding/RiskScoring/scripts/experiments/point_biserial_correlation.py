"""
Point-biserial correlation between true label and calibrated probability.
"""

from __future__ import annotations

import logging
import sys

import numpy as np
from scipy.stats import pointbiserialr

from common import EXPERIMENT_OUTPUTS_DIR, load_test_predictions, write_csv, write_json


OUTPUT_DIR = EXPERIMENT_OUTPUTS_DIR / "point_biserial_correlation"
LOGGER = logging.getLogger(__name__)


def scientific_p_value(correlation: float, n: int, p_value: float) -> str:
    """Format very small correlation p-values without losing them to float underflow."""
    if p_value > 0.0:
        return f"{p_value:.6e}"

    import mpmath as mp

    degrees_of_freedom = n - 2
    mp.mp.dps = 80
    correlation_mp = mp.mpf(correlation)
    t_statistic = mp.fabs(correlation_mp) * mp.sqrt(
        mp.mpf(degrees_of_freedom) / (1 - correlation_mp * correlation_mp)
    )
    z_value = mp.mpf(degrees_of_freedom) / (
        mp.mpf(degrees_of_freedom) + t_statistic * t_statistic
    )
    p_value_mp = mp.betainc(
        mp.mpf(degrees_of_freedom) / 2,
        mp.mpf("0.5"),
        0,
        z_value,
        regularized=True,
    )
    return str(mp.nstr(p_value_mp, 8, min_fixed=0, max_fixed=0))


def run() -> None:
    rows = load_test_predictions()
    labels = np.array([int(row["true_label"]) for row in rows], dtype=int)
    probabilities = np.array([float(row["scaled_probability"]) for row in rows], dtype=float)

    result = pointbiserialr(labels, probabilities)
    correlation = float(result.statistic)
    p_value = float(result.pvalue)
    output_row = {
        "n": len(rows),
        "correlation": correlation,
        "p_value": p_value,
        "p_value_scientific": scientific_p_value(correlation, len(rows), p_value),
        "label_column": "true_label",
        "probability_column": "scaled_probability",
    }

    write_csv(
        OUTPUT_DIR / "point_biserial_correlation.csv",
        [output_row],
        ["n", "correlation", "p_value", "p_value_scientific", "label_column", "probability_column"],
    )
    write_json(
        OUTPUT_DIR / "point_biserial_correlation.json",
        {
            "input": "outputs/calibrated_probabilities/test.csv",
            "test": "point-biserial correlation",
            **output_row,
        },
    )
    LOGGER.info("Wrote point-biserial correlation to %s", OUTPUT_DIR)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit("Run without arguments.")
    run()


if __name__ == "__main__":
    main()
