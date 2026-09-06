"""
Chi-square test between risk bands and true labels on the test set.
"""

from __future__ import annotations

import logging
import sys

import numpy as np
from scipy.stats import chi2_contingency

from common import BAND_ORDER, EXPERIMENT_OUTPUTS_DIR, load_test_band_assignments, write_csv, write_json


OUTPUT_DIR = EXPERIMENT_OUTPUTS_DIR / "chi_square_risk_bands"
LOGGER = logging.getLogger(__name__)


def scientific_p_value(chi_square_statistic: float, degrees_of_freedom: int, p_value: float) -> str:
    """Format very small chi-square p-values without losing them to float underflow."""
    if p_value > 0.0:
        return f"{p_value:.6e}"

    import mpmath as mp

    mp.mp.dps = 80
    p_value_mp = mp.gammainc(
        mp.mpf(degrees_of_freedom) / 2,
        mp.mpf(chi_square_statistic) / 2,
        mp.inf,
        regularized=True,
    )
    return str(mp.nstr(p_value_mp, 8, min_fixed=0, max_fixed=0))


def run() -> None:
    rows = load_test_band_assignments()
    contingency = []
    table_rows = []

    for band in BAND_ORDER:
        band_rows = [row for row in rows if row["risk_band"] == band]
        risky_pr = sum(int(row["true_label"]) for row in band_rows)
        non_risky_pr = len(band_rows) - risky_pr
        contingency.append([non_risky_pr, risky_pr])
        table_rows.append(
            {
                "risk_band": band,
                "non_risky_pr": non_risky_pr,
                "risky_pr": risky_pr,
                "total_pr": len(band_rows),
            }
        )

    chi2, p_value, dof, expected = chi2_contingency(np.array(contingency))
    expected_rows = []
    for band, expected_counts in zip(BAND_ORDER, expected):
        expected_rows.append(
            {
                "risk_band": band,
                "expected_non_risky_pr": float(expected_counts[0]),
                "expected_risky_pr": float(expected_counts[1]),
            }
        )

    write_csv(
        OUTPUT_DIR / "contingency_table.csv",
        table_rows,
        ["risk_band", "non_risky_pr", "risky_pr", "total_pr"],
    )
    write_csv(
        OUTPUT_DIR / "expected_counts.csv",
        expected_rows,
        ["risk_band", "expected_non_risky_pr", "expected_risky_pr"],
    )
    write_json(
        OUTPUT_DIR / "chi_square_test.json",
        {
            "input": "outputs/risk_bands_chimerge/assignments/test_set_bands.csv",
            "test": "chi-square test of independence",
            "chi_square_statistic": float(chi2),
            "p_value": float(p_value),
            "p_value_scientific": scientific_p_value(float(chi2), int(dof), float(p_value)),
            "degrees_of_freedom": int(dof),
            "rows": BAND_ORDER,
            "columns": ["non_risky_pr", "risky_pr"],
            "contingency_table_csv": str(OUTPUT_DIR / "contingency_table.csv"),
            "expected_counts_csv": str(OUTPUT_DIR / "expected_counts.csv"),
        },
    )
    LOGGER.info("Wrote chi-square risk-band test to %s", OUTPUT_DIR)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit("Run without arguments.")
    run()


if __name__ == "__main__":
    main()
