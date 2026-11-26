"""Reloading a run: a Stage 1 run folder (no model_config) and a code-node one."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np
import torch
from torch_geometric.loader import DataLoader

import support  # noqa: F401  (sets import paths)
from support import LEGACY_DIMS, code_graph_dict, legacy_graph_dict

from code_graph_data import code_graph_to_hetero_data
from data_utils import PRGraphDataset
from feature_groups import apply_normalisation, fit_normalisation
from graph_schema import EDGE_TYPES, NODE_WIDTHS
from model_definition import HeteroGNN
from run_files import choose_threshold, read_predictions
from token_vocabulary import TokenVocabulary
from trained_run import TrainedRun

CPU = torch.device("cpu")
LEGACY_ARGS = {"hidden_dim": 16, "num_layers": 2, "dropout": 0.3, "conv_type": "sage", "sage_aggr": "mean",
               "readout": "pr_only"}


def legacy_graphs(seeds):
    loader = PRGraphDataset.__new__(PRGraphDataset)
    return [loader._dict_to_hetero_data(legacy_graph_dict(s, label=s % 2, pr_number=s)) for s in seeds]


def code_graphs(seeds):
    return [code_graph_to_hetero_data(code_graph_dict(seed=s, n_file=1 + s % 3, methods_per_file=s % 2,
                                                      label=s % 2, pr_number=s)) for s in seeds]


def probabilities(model, graphs):
    model.eval()
    with torch.no_grad():
        return np.concatenate([torch.softmax(model(b), dim=1)[:, 1].numpy() for b in DataLoader(graphs, batch_size=4)])


def write_run(path: Path, model, stats, graphs, args, record=None):
    """A run folder as train_gnn.main writes it, with the model's own predictions."""
    torch.save({"epoch": 1, "model_state_dict": model.state_dict()}, path / "best_model.pt")
    (path / "normalisation.json").write_text(json.dumps(stats))
    probs = probabilities(model, graphs)
    with open(path / "predictions.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["split", "pr_number", "label", "prob_buggy"])
        for g, p in zip(graphs, probs):
            for split in ("val", "test"):
                w.writerow([split, g.pr_number, int(g.y), f"{p:.6f}"])
    base = {"seed": 42, "args": args, "dropped_groups": [], "node_feature_dims": LEGACY_DIMS}
    (path / "run.json").write_text(json.dumps({**base, **(record or {})}))


class StageOneRun(unittest.TestCase):
    def test_a_run_without_model_config_is_rebuilt_from_its_arguments(self):
        graphs = legacy_graphs(range(8))
        stats = fit_normalisation(graphs)
        for g in graphs:
            apply_normalisation(g, stats)
        torch.manual_seed(1)
        model = HeteroGNN(node_feature_dims=LEGACY_DIMS, num_classes=2, **LEGACY_ARGS)
        path = Path(tempfile.mkdtemp(prefix="run_legacy_"))
        write_run(path, model, stats, graphs, LEGACY_ARGS)

        run = TrainedRun(path, CPU)
        self.assertIsNone(run.model_config)
        self.assertIsNone(run.vocabulary)
        fresh = {g.pr_number: g for g in legacy_graphs(range(8))}
        run.prepare(list(fresh.values()))
        self.assertLess(run.check(fresh), 1e-5)


class CodeNodeRun(unittest.TestCase):
    def test_a_run_with_model_config_is_rebuilt_from_it(self):
        graphs = code_graphs(range(8))
        stats = fit_normalisation(graphs)
        vocab = TokenVocabulary.fit(graphs, size=20)
        for g in graphs:
            apply_normalisation(g, stats)
            vocab.apply(g)
        torch.manual_seed(1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = HeteroGNN(node_feature_dims=dict(NODE_WIDTHS), hidden_dim=16, readout="per_type",
                              edge_types=EDGE_TYPES, hidden_dims={"ast": 8}, relation_aggr={"in_method": "max"},
                              num_kinds=150, kind_dim=4, token_vocab_size=vocab.size, token_dim=4)
        path = Path(tempfile.mkdtemp(prefix="run_code_"))
        write_run(path, model, stats, graphs, {"hidden_dim": 16}, {"model_config": model.config})
        vocab.save(path / "token_vocabulary.json")

        run = TrainedRun(path, CPU)
        self.assertEqual(run.model.config, model.config)
        fresh = {g.pr_number: g for g in code_graphs(range(8))}
        run.prepare(list(fresh.values()))
        self.assertLess(run.check(fresh), 1e-5)


class RunFiles(unittest.TestCase):
    def test_predictions_round_trip_and_threshold(self):
        path = Path(tempfile.mkdtemp()) / "predictions.csv"
        path.write_text("split,pr_number,label,prob_buggy\nval,1,0,0.100000\nval,2,1,0.900000\ntest,3,1,0.500000\n")
        preds = read_predictions(path)
        self.assertEqual(preds["val"]["pr"].tolist(), [1, 2])
        t = choose_threshold(preds["val"]["label"], preds["val"]["prob"])
        self.assertTrue(0.1 < t <= 0.9)

    def test_the_study_modules_still_offer_the_moved_names(self):
        import os
        import subprocess
        import sys
        study = support.REPO / "study"
        code = ("from common import choose_threshold, read_predictions, write_predictions; "
                "from trained import TrainedRun, device_for, find_runs, load_graphs, raw_graph, pr_author_nodes; "
                "import trained_run; assert TrainedRun is trained_run.TrainedRun")
        env = {**os.environ}
        result = subprocess.run([sys.executable, "-c", code], cwd=str(study), capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
