"""S11 metric parity, cohort integrity and paired inference safeguards."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY))
import s11_evaluate as s11
from common import bootstrap, metric_set, write_predictions


class Metrics(unittest.TestCase):
    def test_vectorised_metrics_match_shared_definitions_including_ties(self):
        rng = np.random.default_rng(108)
        for n in (1, 2, 7, 31):
            for trial in range(8):
                y = rng.integers(0, 2, n)
                probs = np.round(rng.random((5, n)), 1)
                churn = rng.integers(0, 20, n).astype(float)
                prs = rng.integers(1, 15, n)  # repeated PRs are valid bootstrap observations
                thresholds = rng.random(5)
                actual = s11.bootstrap_metrics(y, probs, churn, thresholds, prs)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    expected = [[metric_set(y, p, churn, t, prs=prs)[m] for m in s11.METRICS]
                                for p, t in zip(probs, thresholds)]
                np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=1e-12, equal_nan=True)

    def test_empty_subset_is_undefined(self):
        actual = s11.bootstrap_metrics(np.array([]), np.empty((2, 0)), np.array([]),
                                       np.array([.5, .5]), np.array([]))
        self.assertTrue(np.isnan(actual).all())

    def test_seed_mean_is_not_ensemble_and_bootstrap_is_paired(self):
        test = np.arange(1, 9)
        y = np.array([0, 1, 1, 0, 0, 1, 0, 1])
        p = np.array([[.1, .9, .7, .8, .6, .4, .2, .3], [.9, .3, .2, .4, .6, .7, .1, .8]])
        table = {n: {"label": label, "total_churn": float(n), "strict_keep": 1} for n, label in zip(test, y)}
        seeds = [{"seed": seed, "threshold": .61, "best_epoch": 2,
                  "pred": {"test": {"pr": test[::-1], "label": y[::-1], "prob": row[::-1]}}}
                 for seed, row in zip((42, 43), p)]
        with contextlib.redirect_stdout(io.StringIO()):
            rows, result, paired = s11.evaluate({"A": seeds, "C": copy.deepcopy(seeds)}, table, test, reps=30)
        cell = next(r for r in result if r["arm"] == "A" and r["subset"] == "all")["metrics"]["roc_auc"]
        expected_mean = np.mean([s11.bootstrap_metrics(y, p, test.astype(float), np.array([.61, .61]), test)[:, 0]])
        self.assertAlmostEqual(cell["mean"], expected_mean)
        ensemble = metric_set(y, p.mean(axis=0), test.astype(float), .61, test)["roc_auc"]
        self.assertNotAlmostEqual(cell["mean"], ensemble)
        expected_ci = bootstrap(lambda idx: np.mean([metric_set(y[idx], row[idx], test[idx].astype(float), .61,
                                                                               test[idx])["roc_auc"] for row in p]),
                                len(test), reps=30)
        np.testing.assert_allclose(cell["ci"], expected_ci)
        delta = next(r for r in paired if r["subset"] == "all")["metrics"]["roc_auc"]
        self.assertEqual(delta, {"difference": 0., "ci": [0., 0.]})
        self.assertTrue(all(row["threshold"] == .61 for row in rows))


class Integrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.table = {n: {"split": part, "label": label, "total_churn": float(n), "strict_keep": 1}
                      for n, part, label in [(1, "train", 0), (2, "train", 1),
                                             (3, "val", 0), (4, "val", 1),
                                             (5, "test", 0), (6, "test", 1)]}
        self.addCleanup(patch.stopall)
        patch.object(s11, "SEEDS", (42,)).start()
        patch.object(s11, "REFERENCES", {"stage1_A": ("gnn/A/full", (42,))}).start()
        for arm in s11.ARMS:
            directory = self.root / "gnn/S9" / arm / "seed42"
            self.make_predictions(directory)
            drop, keep = {"A": ("", "size"), "B": ("", "process,size"), "C": ("process", ""),
                          "D_no_ast": ("ast", "")}.get(arm, ("", ""))
            meta = {"seed": 42, "n_train": 2, "n_val": 2, "n_test": 2, "graph_version": "6.0-code-nodes",
                    "build_info": {"pipeline_digest": "fixture", "config_digest": "fixture"},
                    "args": {**s11.TRAINING_OPTIONS, "seed": 42, "deterministic": True, "normalize": "train",
                             "split_strategy": "pr_csv", "readout": "pr_only" if arm == "D_pr_node" else "per_type",
                             "relation_aggr": "in_method=max", "drop_groups": drop, "keep_groups": keep}}
            (directory / "run.json").write_text(json.dumps(meta))
        directory = self.root / "gnn/A/full/seed42"
        self.make_predictions(directory)
        (directory / "run.json").write_text(json.dumps({"seed": 42}))

    def make_predictions(self, directory):
        write_predictions(directory / "predictions.csv", {"val": ([3, 4], [0, 1], [.1, .2]),
                                                         "test": ([6, 5], [1, 0], [.9, .8])})

    def change_meta(self, key, value):
        path = self.root / "gnn/S9/D/seed42/run.json"
        data = json.loads(path.read_text())
        if key in data["args"]:
            data["args"][key] = value
        else:
            data[key] = value
        path.write_text(json.dumps(data))

    def test_validation_threshold_and_id_alignment(self):
        runs, provenance, test = s11.load_runs(self.root, self.table)
        np.testing.assert_array_equal(test, [5, 6])
        self.assertEqual(runs["D"][0]["threshold"], .2)
        self.assertTrue(all(len(row["sha256"]) == 64 for row in provenance))

    def test_missing_seed_is_rejected(self):
        (self.root / "gnn/S9/D/seed42/predictions.csv").unlink()
        with self.assertRaisesRegex(ValueError, "expected seeds"):
            s11.load_runs(self.root, self.table)

    def test_truncated_cohort_shared_by_every_run_is_rejected(self):
        self.table[7] = {"split": "test", "label": 0, "total_churn": 7., "strict_keep": 1}
        with self.assertRaisesRegex(ValueError, "cohort metadata"):
            s11.load_runs(self.root, self.table)

    def test_mismatched_train_count_and_options_are_rejected(self):
        for key, value in [("n_train", 1), ("lr", .02), ("deterministic", False), ("readout", "pr_only")]:
            path = self.root / "gnn/S9/D/seed42/run.json"
            original = path.read_text()
            with self.subTest(key=key):
                self.change_meta(key, value)
                with self.assertRaisesRegex(ValueError, "inconsistent S9"):
                    s11.load_runs(self.root, self.table)
            path.write_text(original)

    def test_duplicate_wrong_label_split_and_nonfinite_probability_are_rejected(self):
        path = self.root / "gnn/S9/D/seed42/predictions.csv"
        original = path.read_text()
        cases = [original + "test,5,0,0.8\n", original.replace("test,5,0", "test,5,1"),
                 original.replace("test,5", "val,5"), original.replace("0.800000", "nan")]
        for text in cases:
            path.write_text(text)
            with self.assertRaises(ValueError):
                s11.load_runs(self.root, self.table)

    def test_build_configuration_mismatch_is_rejected(self):
        self.change_meta("build_info", {"pipeline_digest": "fixture", "config_digest": "other"})
        with self.assertRaisesRegex(ValueError, "graph build provenance"):
            s11.load_runs(self.root, self.table)


class Interpretation(unittest.TestCase):
    def assessment(self, difference, ci):
        return s11.decisions([{"model": "D", "reference": "C", "subset": "all",
                               "metrics": {"roc_auc": {"difference": difference, "ci": ci}}}])["D_minus_C"]

    def test_practical_margin_and_interval_are_both_needed(self):
        self.assertEqual(self.assessment(.02, [.001, .04]), "gain supported")
        self.assertEqual(self.assessment(.03, [-.01, .05]), "inconclusive under the 0.02 rule")
        self.assertEqual(self.assessment(.01, [.001, .019]), "inconclusive under the 0.02 rule")
        self.assertIn("not proof of equivalence", self.assessment(.01, [-.01, .03]))
        self.assertEqual(self.assessment(-.03, [-.05, -.01]), "loss supported")

    def test_undefined_and_missing_comparisons_remain_explicit(self):
        self.assertEqual(self.assessment(float("nan"), [None, None]), "undefined")
        decisions = s11.decisions([])
        self.assertEqual(decisions["C_readout"], "pending")
        self.assertEqual(decisions["readout_rule"], "pending")
        self.assertEqual(s11.json_safe({"x": float("nan"), "y": [float("inf")]}), {"x": None, "y": [None]})

    def test_combined_readout_rule_triggers_only_when_both_comparisons_match(self):
        paired = [
            {"model": "C", "reference": "C_pr_node", "subset": "all",
             "metrics": {"roc_auc": {"difference": .005, "ci": [-.008, .018]}}},
            {"model": "D", "reference": "D_pr_node", "subset": "all",
             "metrics": {"roc_auc": {"difference": .006, "ci": [-.001, .012]}}},
        ]
        result = s11.decisions(paired)
        self.assertIn("prospective rule triggered", result["readout_rule"])


if __name__ == "__main__":
    unittest.main()
