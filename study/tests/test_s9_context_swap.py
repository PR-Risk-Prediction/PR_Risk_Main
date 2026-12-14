"""S9 context swaps retain code evidence and use the complete frozen experiment."""

from __future__ import annotations

import importlib.util
import contextlib
import io
import json
import pickle
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

import s5_context_swap as swap
from trained import load_graphs
from token_vocabulary import TokenVocabulary
from trained_run import TrainedRun

# Load the shared graph fixture by file so another suite's bare `support` module cannot shadow it.
spec = importlib.util.spec_from_file_location(
    "swap_training_fixture", STUDY.parent / "HeterogeneousGraphBuilding/graph_training/tests/support.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Configuration(unittest.TestCase):
    def test_stage_1_defaults_are_unchanged_and_s9_is_separate(self):
        old, new = swap.parse_args([]), swap.parse_args(["--config", "S9"])
        self.assertEqual((old.config, old.setting, old.out.name), ("A", "full", "s5"))
        self.assertEqual((new.setting, new.out.parts[-2:]), ("D", ("s11", "context_swap")))
        self.assertEqual(new.seeds, [42, 43, 44, 45, 46])
        self.assertEqual(swap.parse_args(["--config", "S9", "--setting", "C"]).setting, "C")

    def test_missing_seed_does_not_silently_reduce_the_experiment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "S9/D/seed42"
            path.mkdir(parents=True)
            (path / "run.json").write_text("{}")
            args = swap.parse_args(["--config", "S9", "--seeds", "42,43", "--gnn-dir", tmp])
            with self.assertRaisesRegex(SystemExit, "Missing requested seeds:.*43"):
                swap.requested_runs(args)

    def test_missing_vocabulary_is_an_incomplete_s9_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "S9/D/seed42"
            path.mkdir(parents=True)
            for filename in ("run.json", "predictions.csv", "normalisation.json", "best_model.pt"):
                (path / filename).write_text("{}")
            args = swap.parse_args(["--config", "S9", "--seeds", "42", "--gnn-dir", tmp])
            with self.assertRaisesRegex(SystemExit, "missing token_vocabulary.json"):
                swap.requested_runs(args)

    def test_preparation_identity_includes_masks_and_token_ids(self):
        run = SimpleNamespace(stats={"pr": [1]}, dropped=[],
                              vocabulary=TokenVocabulary({"a": 2}, {"method": 1, "ast": 1}))
        original = swap.preparation_key(run)
        run.vocabulary.index["a"] = 3
        changed_ids = swap.preparation_key(run)
        self.assertNotEqual(original, changed_ids)
        run.dropped = ["process"]
        self.assertNotEqual(changed_ids, swap.preparation_key(run))


class CodeEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = [fixture.code_graph_dict(i, n_author=2, pr_number=i, methods_per_file=(i % 2))
                    for i in range(1, 4)]
        for graph in self.raw:
            with (self.root / f"PR_{graph['pr_number']}.pkl").open("wb") as stream:
                pickle.dump(graph, stream)
        self.graphs = load_graphs(self.root, expected_build=self.raw[0]["build"])
        self.vocab = TokenVocabulary.fit(self.graphs.values())
        # Exercise the real preparation method without constructing a model checkpoint.
        self.run = TrainedRun.__new__(TrainedRun)
        self.run.stats = {"pr": {"mean": [1.0] * 13, "std": [2.0] * 13}}
        self.run.vocabulary = self.vocab
        self.run.dropped = []
        self.run.prepare(list(self.graphs.values()))

    def test_loader_and_preparation_keep_empty_and_nonempty_code_nodes(self):
        for pr, graph in self.graphs.items():
            for node_type in ("method", "ast"):
                self.assertIn(node_type, graph.node_types)
                self.assertEqual(graph[node_type].tok.size(0), graph[node_type].x.size(0))
            self.assertEqual(graph["method"].x.size(0) > 0, pr % 2 == 1)

    def test_author_and_process_swap_leave_code_topology_and_nonprocess_inputs_alone(self):
        target, donor = self.graphs[1], self.graphs[3]
        original = target.clone()
        for change in (swap.with_author_history, swap.with_process_context):
            changed = change(target, donor)
            for node_type in ("method", "ast", "file", "commit"):
                for key, value in target[node_type].items():
                    if isinstance(value, torch.Tensor):
                        self.assertTrue(torch.equal(changed[node_type][key], value), (node_type, key))
            for et in target.edge_types:
                self.assertTrue(torch.equal(changed[et].edge_index, target[et].edge_index))
            self.assertTrue(torch.equal(changed["author"].x[1], target["author"].x[1]))
            cols = swap.AUTHOR_HISTORY_COLS if change == swap.with_author_history else swap.AUTHOR_PROCESS_COLS
            self.assertTrue(torch.equal(changed["author"].x[0, cols], donor["author"].x[0, cols]))
            keep = [i for i in range(13) if change == swap.with_author_history or i not in swap.PR_PROCESS_COLS]
            self.assertTrue(torch.equal(changed["pr"].x[:, keep], target["pr"].x[:, keep]))
        for kind in target.node_types:
            self.assertTrue(torch.equal(target[kind].x, original[kind].x), kind)

    def test_graphs_from_a_different_build_are_rejected(self):
        expected = {**self.raw[0]["build"], "pipeline_digest": "another-build"}
        with self.assertRaisesRegex(ValueError, "pipeline_digest"):
            load_graphs(self.root, expected_build=expected)

    def test_s9_outputs_include_cohorts_and_provenance_but_no_edge_occlusion(self):
        run_root = self.root / "runs/S9/D/seed42"
        run_root.mkdir(parents=True)
        record = {"seed": 42, "graph_version": "6.0-code-nodes", "git_sha": "training-sha",
                  "build_info": {k: v for k, v in self.raw[0]["build"].items() if k not in
                                 ("pr_number", "base", "head", "real_change", "cleaning", "missing_sides")}}
        (run_root / "run.json").write_text(json.dumps(record))
        for filename in ("predictions.csv", "normalisation.json", "best_model.pt", "token_vocabulary.json"):
            (run_root / filename).write_text("fixture")
        self.run.seed = 42
        self.run.threshold = 0.5
        self.run.record = record
        self.run.predictions = {"test": {"pr": np.array([3]), "prob": np.array([0.4])}}
        self.run.score = lambda graphs, batch_size=64: np.full(len(graphs), 0.4)
        table = {i: {"split": "train" if i < 3 else "test", "total_churn": i * 10,
                     "author_login": str(i), "first_time": int(i % 2 == 1), "label": 1} for i in range(1, 4)}
        out = self.root / "out"
        args = swap.parse_args(["--config", "S9", "--seeds", "42", "--graph-dir", str(self.root),
                                "--gnn-dir", str(self.root / "runs"), "--out", str(out), "--no-cuda"])
        with mock.patch.object(swap, "TrainedRun", return_value=self.run), \
                mock.patch.object(swap, "load_pr_table", return_value=table), \
                contextlib.redirect_stdout(io.StringIO()):
            swap.run_swaps(args)
        manifest = json.loads((out / "S9_D/seed42/run.json").read_text())
        self.assertEqual((manifest["train_prs"], manifest["test_prs"], manifest["flagged_prs"]), ([1, 2], [3], []))
        self.assertEqual(manifest["reload_max_abs_diff"], 0.0)
        self.assertEqual(len(manifest["prediction_sha256"]), 64)
        summary = (out / "S9_D/summary.csv").read_text()
        self.assertNotIn("occlude_", summary)
        rows = (out / "S9_D/seed42/swaps.csv").read_text()
        for kind in ("reverse", "author_any", "process_any"):
            self.assertIn(kind, rows)


class Scoring(unittest.TestCase):
    def test_cross_pr_batches_preserve_swap_groups_and_reuse_forward_scores(self):
        table = {i: {"total_churn": i, "author_login": str(i)} for i in range(1, 5)}
        graphs = {i: i for i in table}
        calls = []

        def score(items):
            values = list(items)
            calls.append(values)
            return np.array(values)

        with mock.patch.object(swap, "with_author_history", side_effect=lambda g, d: g * 10 + d), \
                mock.patch.object(swap, "with_process_context", side_effect=lambda g, d: g * 100 + d), \
                contextlib.redirect_stdout(io.StringIO()):
            cached = swap.s9_swap_scores(graphs, [3, 4], [4], [1, 2], [1], table, score)
        self.assertEqual(len(calls), 3)
        np.testing.assert_array_equal(cached[("author_any", 3)], [32, 31])
        np.testing.assert_array_equal(cached[("process_any", 4)], [402, 401])
        np.testing.assert_array_equal(cached[("reverse", 4)], [41])

    def test_node_bounded_scoring_keeps_order_and_handles_an_oversized_graph(self):
        batches = []

        def score(batch, batch_size):
            batches.append([g.num_nodes for g in batch])
            return np.array([g.pr_number for g in batch])

        run = SimpleNamespace(score=score)
        graphs = (SimpleNamespace(num_nodes=n, pr_number=i) for i, n in enumerate([4, 5, 6, 12, 1, 1, 1]))
        probs = swap.bounded_score(run, graphs, batch_size=2, max_nodes=10)
        np.testing.assert_array_equal(probs, np.arange(7))
        self.assertEqual(batches, [[4, 5], [6], [12], [1, 1], [1]])

    def test_bad_reload_scores_stop_the_swap(self):
        run = SimpleNamespace(predictions={"test": {"pr": np.array([2, 1]), "prob": np.array([0.8, 0.2])}})
        graphs = {1: 0.2, 2: 0.8}
        base, diff = swap.verified_scores(run, graphs, lambda items: np.array(list(items)))
        self.assertEqual(base, {2: 0.8, 1: 0.2})
        self.assertEqual(diff, 0.0)
        with self.assertRaisesRegex(SystemExit, "Reloaded predictions differ"):
            swap.verified_scores(run, graphs, lambda items: np.array(list(items)) + 0.01)
        with self.assertRaisesRegex(SystemExit, "Missing test graphs"):
            swap.verified_scores(run, {1: 0.2}, lambda items: np.array(list(items)))

    def test_donor_selection_is_size_matched_and_excludes_target_author(self):
        table = {1: {"total_churn": 10, "author_login": "a"},
                 2: {"total_churn": 10, "author_login": "a"},
                 3: {"total_churn": 10, "author_login": "b"},
                 4: {"total_churn": 10, "author_login": "c"},
                 5: {"total_churn": 500, "author_login": "d"}}
        self.assertEqual(swap.nearest_donors(1, [5, 4, 3, 2], table, n=2, exclude_author="a"), [3, 4])


if __name__ == "__main__":
    unittest.main()
