"""
Run all test-set risk-scoring validation experiments.
"""

from __future__ import annotations

import logging
import sys

import band_confidence_intervals
import chi_square_risk_bands
import point_biserial_correlation
import top_k_risk_analysis


LOGGER = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1:
        raise SystemExit("Run without arguments.")

    top_k_risk_analysis.run()
    point_biserial_correlation.run()
    chi_square_risk_bands.run()
    band_confidence_intervals.run()
    LOGGER.info("Completed all risk-scoring experiments.")


if __name__ == "__main__":
    main()
