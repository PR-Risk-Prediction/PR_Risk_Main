"""A small training set on disk and a helper that trains on it, shared by the run and score tests."""

from __future__ import annotations

import json
import pickle
import shutil
import tempfile
import unittest
import warnings
from pathlib import Path

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict, legacy_graph_dict

import train_gnn

SPLIT = {"train": range(1, 9), "val": range(9, 11), "test": range(11, 13)}


def code_pr(n):
    # every third PR changes no Java file
    return code_graph_dict(seed=n, n_file=1 + n % 3, methods_per_file=0 if n % 3 == 0 else 2, label=n % 2, pr_number=n)


def legacy_pr(n):
    return legacy_graph_dict(n, label=n % 2, pr_number=n)


class TrainingFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="train_run_"))
        project = self.root / "splits" / "apache_kafka"
        project.mkdir(parents=True)
        for name, prs in SPLIT.items():
            (project / f"{name}.csv").write_text("pr_number\n" + "\n".join(str(n) for n in prs) + "\n")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def graphs(self, make):
        folder = self.root / "graphs"
        folder.mkdir()
        for prs in SPLIT.values():
            for n in prs:
                with open(folder / f"PR_{n}.pkl", "wb") as f:
                    pickle.dump(make(n), f)
        return folder

    def arguments(self, folder, out, *options, epochs=2):
        args = train_gnn.make_parser().parse_args([
            "--graph_dir", str(folder), "--split_strategy", "pr_csv", "--pr_split_dir", str(self.root / "splits"),
            "--checkpoint_dir", str(out), "--epochs", str(epochs), "--no_cuda", "--num_workers", "0",
            "--normalize", "train", "--seed", "42", "--hidden_dim", "16", *options])
        train_gnn.resolve_loss_args(args)
        return args

    def train(self, folder, *options, name="run", epochs=2):
        out = self.root / name
        args = self.arguments(folder, out, *options, epochs=epochs)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            train_gnn.main(args, seed=42, dataset=train_gnn.load_source_dataset(args))
        return out, json.loads((out / "run.json").read_text())
