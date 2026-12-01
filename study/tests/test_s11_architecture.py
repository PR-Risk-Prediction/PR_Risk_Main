"""The validation-only S11 architecture revisit and its fixed selection boundary."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

import s11_architecture as arch  # noqa: E402


class Decision(unittest.TestCase):
    def means(self, gain=0.019):
        out = {arch.BASELINE: 0.70, arch.BRIDGE: 0.69}
        out.update({name: 0.70 for name in arch.CANDIDATES})
        out[arch.CANDIDATES[0]] = 0.70 + gain
        return out

    def test_gain_below_the_margin_does_not_select(self):
        result = arch.choose(self.means(0.0199))
        self.assertIsNone(result["selected"])
        self.assertEqual(result["fallback"], "C")

    def test_gain_at_the_margin_selects(self):
        self.assertEqual(arch.choose(self.means(0.02))["selected"], arch.CANDIDATES[0])

    def test_exact_auc_tie_prefers_the_simpler_candidate(self):
        means = self.means()
        means["C_arch_ast_mean_L2"] = 0.73
        means["C_arch_no_ast_L2"] = 0.73
        self.assertEqual(arch.choose(means)["selected"], "C_arch_no_ast_L2")

        means = self.means()
        for name in ("C_arch_ast_mean_L3", "C_arch_ast_max_L3", "C_arch_both_L3"):
            means[name] = 0.73
        self.assertEqual(arch.choose(means)["selected"], "C_arch_ast_mean_L3")


class Inputs(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="s11_arch_"))

    def write_run(self, setting, seed, *, test_prob=0.99, drop=None, pool=None, layers=None):
        folder = self.root / setting / f"seed{seed}"
        folder.mkdir(parents=True, exist_ok=True)
        expected = arch.EXPECTED[setting]
        record = {
            "seed": seed,
            "args": {"drop_groups": drop or expected[0], "readout": expected[1],
                     "ast_pool": pool or expected[2], "num_layers": layers or expected[3],
                     "deterministic": True},
            "model_config": {"ast_pool": pool or expected[2]},
            "build_info": {"schema_digest": "a", "pipeline_digest": "b", "config_digest": "c",
                           "versions_digest": "d"},
        }
        (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")
        with (folder / "predictions.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["split", "pr_number", "label", "prob_buggy"])
            writer.writerow(["val", 1, 0, 0.1])
            writer.writerow(["val", 2, 1, 0.9])
            writer.writerow(["test", 3, 0, test_prob])

    def test_test_rows_never_affect_the_validation_auc(self):
        self.write_run("C", 42, test_prob=0.0)
        first = arch.load_run(self.root, "C", 42)
        (self.root / "C" / "seed42" / "predictions.csv").unlink()
        self.write_run("C", 42, test_prob=1.0)
        second = arch.load_run(self.root, "C", 42)
        self.assertEqual(first.auc, second.auc)

    def test_wrong_candidate_arguments_are_rejected(self):
        self.write_run("C_arch_ast_mean_L2", 42, pool="max")
        with self.assertRaisesRegex(ValueError, "architecture"):
            arch.load_run(self.root, "C_arch_ast_mean_L2", 42)

    def test_partial_grid_is_pending(self):
        self.write_run("C", 42)
        record = arch.evaluate(self.root)
        self.assertTrue(record["missing"])
        self.assertIsNone(record["decision"])


if __name__ == "__main__":
    unittest.main()
