"""
S9 checks on real data (docs/studies/S9_BUILD_PLAN.md, section 5).

    python study/s9_checks.py s4-diff
        After `python study/s4_reproduce.py --limit 300`: compares the sample's rows in
        study/outputs/s4_dry/kafka_reproduce.csv with the same PRs' rows in the committed
        study/data/kafka_reproduce.csv. Moving the real-change code into the main pipeline must not
        change a single value.

Further subcommands are added as S9 progresses.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from common import DATA, OUTPUTS

# The scores are recomputed by the trained runs, so their last digit can move between machines and
# between CPU and GPU. Their agreement is checked through score_reproduced instead.
SCORE_COLUMNS = {"score_max_diff"}


def read_rows(path: Path):
    with open(path, encoding="utf-8", newline="") as handle:
        return {row["pr_number"]: row for row in csv.DictReader(handle)}


def s4_diff(args) -> int:
    sample = read_rows(args.sample)
    full = read_rows(args.full)
    if not sample:
        raise SystemExit(f"No rows in {args.sample}. Run python study/s4_reproduce.py --limit 300 first.")
    missing = [pr for pr in sample if pr not in full]
    columns = [c for c in next(iter(sample.values())) if c not in SCORE_COLUMNS]
    differences = []
    for pr, row in sample.items():
        if pr not in full:
            continue
        for column in columns:
            if row.get(column, "") != full[pr].get(column, ""):
                differences.append((pr, column, full[pr].get(column, ""), row.get(column, "")))
    print(f"compared {len(sample) - len(missing)} PRs and {len(columns)} columns "
          f"({', '.join(sorted(SCORE_COLUMNS))} left out)")
    if missing:
        print(f"{len(missing)} sample PRs are not in the committed file: {', '.join(missing[:10])}")
    for pr, column, was, now in differences[:40]:
        print(f"  PR {pr} {column}: committed {was!r}, now {now!r}")
    if differences:
        print(f"{len(differences)} differences")
        return 1
    print("identical")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("s4-diff", help="compare an S4 sample run with the committed S4 results")
    p.add_argument("--sample", type=Path, default=OUTPUTS / "s4_dry" / "kafka_reproduce.csv")
    p.add_argument("--full", type=Path, default=DATA / "kafka_reproduce.csv")
    p.set_defaults(func=s4_diff)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
