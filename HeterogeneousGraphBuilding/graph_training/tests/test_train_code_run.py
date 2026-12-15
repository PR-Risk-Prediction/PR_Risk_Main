"""
train_gnn.main() on small version 6 graphs, for each kind of S9 setting, and the reload that scores with
the run. Also one legacy run, which must still take the inherited path.
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import unittest
import warnings
from unittest import mock

import torch

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict
from training_fixture import SPLIT, TrainingFixture, code_pr, legacy_pr

import train_gnn
from data_utils import PRGraphDataset
from graph_schema import CODE_GRAPH_VERSION
from trained_run import TrainedRun


class TrainRun(TrainingFixture):
    def reload_difference(self, out, folder):
        """Largest difference between the run's stored probabilities and those of the reloaded model."""
        run = TrainedRun(out, torch.device("cpu"))
        graphs = {int(g.pr_number): g for g in PRGraphDataset(graph_dir=str(folder)).graphs}
        run.prepare(list(graphs.values()))
        return run, run.check(graphs)

    def test_every_setting_trains_and_reloads(self):
        folder = self.graphs(code_pr)
        settings = {
            "D": (),
            "D_mean": ("--relation_aggr", "in_method=mean"),
            "D_no_ast": ("--drop_groups", "ast"),
            "no_identifiers": ("--drop_groups", "identifiers"),
            "C": ("--drop_groups", "process"),
            "A": ("--keep_groups", "size"),
            "D_pr_node": ("--readout", "pr_only"),
            "C_arch_ast_mean_L3": ("--drop_groups", "process", "--ast_pool", "mean", "--num_layers", "3"),
        }
        for name, options in settings.items():
            with self.subTest(setting=name):
                out, record = self.train(folder, *options, name=name)
                run, difference = self.reload_difference(out, folder)
                self.assertLess(difference, 2e-6)
                self.assertEqual(record["graph_version"], CODE_GRAPH_VERSION)
                self.assertEqual(record["model_config"], run.model.config)
                self.assertEqual(record["args"]["readout"], "pr_only" if name == "D_pr_node" else "per_type")
                self.assertEqual(record["model_config"]["ast_pool"],
                                 "mean" if name == "C_arch_ast_mean_L3" else "both")
                self.assertEqual(record["model_config"]["num_layers"],
                                 3 if name == "C_arch_ast_mean_L3" else 2)
                self.assertGreaterEqual(record["batches_per_epoch"], 1)
                self.assertEqual(len(record["epoch_seconds"]), 2)
                dims = record["model_config"]["node_feature_dims"]
                has = {"ast": "ast" in dims, "method": "method" in dims, "vocabulary": run.vocabulary is not None,
                       "token_bag": run.model.token_bag is not None}
                expected = {"ast": name not in ("D_no_ast", "A"), "method": name != "A",
                            "vocabulary": name not in ("no_identifiers", "A"),
                            "token_bag": name not in ("no_identifiers", "A")}
                self.assertEqual(has, expected)

    def test_the_same_seed_gives_the_same_predictions(self):
        folder = self.graphs(code_pr)
        a, _ = self.train(folder, name="first")
        b, _ = self.train(folder, name="second")
        self.assertEqual((a / "predictions.csv").read_text(), (b / "predictions.csv").read_text())

    def test_the_deterministic_switch_holds_for_the_run_only(self):
        seen = []
        before = torch.are_deterministic_algorithms_enabled()
        with mock.patch.object(train_gnn, "_train", lambda *a: seen.append(torch.are_deterministic_algorithms_enabled())):
            train_gnn.main(argparse.Namespace(deterministic=True))
            train_gnn.main(argparse.Namespace(deterministic=False))
        self.assertEqual(seen, [True, before])
        self.assertEqual(torch.are_deterministic_algorithms_enabled(), before)
        self.assertEqual(os.environ.get("CUBLAS_WORKSPACE_CONFIG"), ":4096:8")

    def test_a_deterministic_run_records_the_switch_and_trains_as_before_on_the_cpu(self):
        folder = self.graphs(code_pr)
        strict, record = self.train(folder, "--deterministic", name="strict", epochs=1)
        plain, _ = self.train(folder, name="plain", epochs=1)
        self.assertTrue(record["args"]["deterministic"])
        self.assertEqual((strict / "predictions.csv").read_text(), (plain / "predictions.csv").read_text())

    def test_the_vocabulary_is_fitted_on_the_training_split(self):
        folder = self.graphs(code_pr)
        only_in_test = code_graph_dict(seed=99, n_file=2, methods_per_file=2, pr_number=11,
                                       tokens=["foo", "onlytest", "t:int"])
        with open(folder / "PR_11.pkl", "wb") as f:
            pickle.dump(only_in_test, f)
        out, record = self.train(folder, "--token_k", "method=2,ast=2", epochs=1)
        vocab = json.loads((out / "token_vocabulary.json").read_text())
        self.assertNotIn("onlytest", vocab["index"])
        self.assertEqual(vocab["k"], {"method": 2, "ast": 2})
        self.assertGreater(record["token_coverage"]["test"]["method"]["unknown_share"], 0.0)
        self.assertEqual(record["token_coverage"]["train"]["method"]["unknown_share"], 0.0)

    def test_node_limit_one_graph_per_batch(self):
        folder = self.graphs(code_pr)
        _, record = self.train(folder, "--max_batch_nodes", "1", epochs=1)
        self.assertEqual(record["batches_per_epoch"], len(SPLIT["train"]))

    def test_the_same_graphs_cannot_be_trained_twice_in_one_process(self):
        folder = self.graphs(code_pr)
        args = self.arguments(folder, self.root / "twice", epochs=1)
        dataset = train_gnn.load_source_dataset(args)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            train_gnn.main(args, seed=42, dataset=dataset)
            with self.assertRaisesRegex(RuntimeError, "one seed per process"):
                train_gnn.main(args, seed=43, dataset=dataset)

    def test_a_stale_vocabulary_never_survives_a_new_run(self):
        folder = self.graphs(code_pr)
        out = self.root / "reused"
        out.mkdir()
        (out / "token_vocabulary.json").write_text("{}")
        self.train(folder, "--drop_groups", "identifiers", name="reused", epochs=1)
        self.assertFalse((out / "token_vocabulary.json").exists())

    def test_legacy_graphs_take_the_inherited_path(self):
        folder = self.graphs(legacy_pr)
        out, record = self.train(folder)
        for key in ("graph_version", "model_config", "token_coverage", "build_info", "batches_per_epoch"):
            self.assertNotIn(key, record)
        self.assertEqual(record["args"]["readout"], "pr_only")
        self.assertEqual(record["node_feature_dims"], {"pr": 13, "commit": 10, "file": 10, "author": 8})
        self.assertNotIn("model_config", torch.load(out / "best_model.pt", weights_only=True))
        run, difference = self.reload_difference(out, folder)
        self.assertIsNone(run.vocabulary)
        self.assertLess(difference, 2e-6)


class Options(unittest.TestCase):
    def test_relation_aggregation(self):
        self.assertEqual(train_gnn.parse_relation_aggr("in_method=max, child_of=mean"),
                         {"in_method": "max", "child_of": "mean"})
        self.assertEqual(train_gnn.parse_relation_aggr(""), {})

    def test_token_widths(self):
        self.assertIsNone(train_gnn.parse_token_k("auto"))
        self.assertEqual(train_gnn.parse_token_k("method=16,ast=6"), {"method": 16, "ast": 6})
        with self.assertRaises(ValueError):
            train_gnn.parse_token_k("method=16")


if __name__ == "__main__":
    unittest.main()
