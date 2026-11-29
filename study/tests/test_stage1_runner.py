"""
Stage 1 lock: study/run_gnn.py must keep issuing exactly the same training commands for the
configurations A and B, whatever S9 adds beside them.

The golden was recorded from the unmodified runner (RECORD_GOLDENS=1). Paths are replaced by
placeholders so the check does not depend on where the repository lives.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
REPO = STUDY.parent
GOLDENS = HERE / "goldens"


def dry_run(config: str):
    # An empty output folder, so that no run counts as done already and every command is printed.
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp).resolve() / "gnn"
        cmd = [sys.executable, str(STUDY / "run_gnn.py"), "--config", config, "--seeds", "42",
               "--dry-run", "--out", str(out_dir)]
        out = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, check=True).stdout
        lines = []
        for line in out.splitlines():
            if "train_gnn.py" not in line:
                continue
            line = line.replace(sys.executable, "<python>").replace(str(Path(tmp).resolve()), "<out>")
            line = line.replace(str(REPO.resolve()), "<repo>").replace("\\", "/")
            lines.append(line)
    if not lines:
        raise AssertionError(f"run_gnn.py --dry-run printed no commands for config {config}")
    return lines


def golden(name, value):
    path = GOLDENS / f"{name}.json"
    if os.environ.get("RECORD_GOLDENS") == "1":
        GOLDENS.mkdir(exist_ok=True)
        path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
        return value
    if not path.exists():
        raise AssertionError(f"No golden recorded for {name}. Record it from unmodified code first.")
    return json.loads(path.read_text(encoding="utf-8"))


class Stage1RunnerGolden(unittest.TestCase):
    def test_config_a_commands(self):
        got = dry_run("A")
        self.assertEqual(got, golden("run_gnn_A", got))

    def test_config_b_commands(self):
        got = dry_run("B")
        self.assertEqual(got, golden("run_gnn_B", got))


if __name__ == "__main__":
    unittest.main()
