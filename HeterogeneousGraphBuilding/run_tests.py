"""
Run every unit-test suite of the graph pipeline, each in its own process.

    python HeterogeneousGraphBuilding/run_tests.py            # all suites
    python HeterogeneousGraphBuilding/run_tests.py training   # suites whose name contains "training"

Each suite gets a fresh interpreter because graph_building and graph_training are folders of
scripts that import each other by bare module name, and their test helpers share names.

Set RECORD_GOLDENS=1 only to record the Stage 1 golden values from unmodified code.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

# (name, start directory, top-level directory)
SUITES = [
    ("ast_pipeline", HERE / "ast_pipeline" / "tests", HERE),
    ("graph_building", HERE / "graph_building" / "tests", HERE / "graph_building" / "tests"),
    ("graph_training", HERE / "graph_training" / "tests", HERE / "graph_training" / "tests"),
    ("graph_visualization", HERE / "graph_visualization" / "tests", HERE / "graph_visualization" / "tests"),
    ("study", REPO / "study" / "tests", REPO / "study" / "tests"),
]


def main(argv) -> int:
    wanted = [a for a in argv if not a.startswith("-")]
    failed = []
    for name, start, top in SUITES:
        if wanted and not any(w in name for w in wanted):
            continue
        if not start.is_dir():
            print(f"== {name}: no tests yet")
            continue
        print(f"== {name}", flush=True)
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", str(start), "-t", str(top)]
        if "-v" in argv:
            cmd.append("-v")
        result = subprocess.run(cmd, cwd=str(top))
        if result.returncode != 0:
            failed.append(name)
    if failed:
        print("FAILED suites: " + ", ".join(failed))
        return 1
    print("All suites passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
