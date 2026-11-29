"""_dataset_signature: version 6 folders' caches react to the loader, legacy folders' do not."""

from __future__ import annotations

import argparse
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401  (sets import paths)
from support import legacy_graph_dict

import train_gnn
from train_gnn import _dataset_signature


class DatasetSignature(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="train_gnn_cache_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write_pickles(self, name="PR_1.pkl"):
        import pickle
        with open(self.dir / name, "wb") as f:
            pickle.dump(legacy_graph_dict(seed=1), f)

    def args(self):
        return argparse.Namespace(use_mongo=False)

    def test_a_legacy_folder_does_not_react_to_the_loader_version(self):
        self.write_pickles()
        with mock.patch.object(train_gnn, "LOADER_VERSION", 1):
            before = _dataset_signature(str(self.dir), self.args())
        with mock.patch.object(train_gnn, "LOADER_VERSION", 999):
            after = _dataset_signature(str(self.dir), self.args())
        self.assertEqual(before, after)

    def test_a_version_6_folder_reacts_to_the_loader_version(self):
        self.write_pickles()
        (self.dir / "build_config.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(train_gnn, "LOADER_VERSION", 1):
            before = _dataset_signature(str(self.dir), self.args())
        with mock.patch.object(train_gnn, "LOADER_VERSION", 999):
            after = _dataset_signature(str(self.dir), self.args())
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
