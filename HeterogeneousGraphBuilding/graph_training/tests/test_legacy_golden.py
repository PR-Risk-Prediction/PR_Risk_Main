"""
Stage 1 lock: model construction, the graph loader, feature masking and normalisation must behave
exactly as they did before S9, for graphs and runs without code nodes.

The golden values were recorded from the unmodified code (RECORD_GOLDENS=1). A change in the order
modules are created changes every initial weight, so the parameter checksums catch it.
"""

from __future__ import annotations

import unittest

import numpy as np
import torch
from torch_geometric.loader import DataLoader

import support
from support import LEGACY_DIMS, golden, hetero_to_plain, legacy_graph_dict

from data_utils import PRGraphDataset
from feature_groups import GROUPS, NUMERIC_DIMS, apply_feature_mask, apply_normalisation, fit_normalisation, groups_to_drop
from graph_schema import graph_digest
from model_definition import HeteroGNN

LOADER = PRGraphDataset.__new__(PRGraphDataset)

STAGE1_SETTINGS = {
    "A/full": ([], None),
    "A/no_author_history": (["author_history"], None),
    "A/no_size": (["size"], None),
    "A/size_only": ([], ["size"]),
    "A/author_history_only": ([], ["author_history"]),
    "A/no_process": (["process"], None),
    "A/process_only": ([], ["process"]),
    "B/no_embeddings": (["embeddings"], None),
    "B/no_siblings": (["siblings"], None),
}


def legacy_graphs(n=4):
    return [LOADER._dict_to_hetero_data(legacy_graph_dict(seed, label=seed % 2, pr_number=seed + 1,
                                                          n_commit=2 + seed % 3, n_file=1 + seed % 4,
                                                          drop_reverse=seed % 2 == 0))
            for seed in range(n)]


def model_fingerprint(readout):
    torch.manual_seed(1234)
    model = HeteroGNN(dict(LEGACY_DIMS), readout=readout)
    params = {k: [list(v.shape), round(float(v.double().sum()), 6),
                  round(float(v.flatten()[0]), 6) if v.numel() else None]
              for k, v in model.state_dict().items()}
    model.eval()
    batch = next(iter(DataLoader(legacy_graphs(4), batch_size=4, shuffle=False)))
    with torch.no_grad():
        logits = model(batch).double().numpy().round(6).tolist()
    return {"keys": list(model.state_dict().keys()), "params": params, "logits": logits}


class LegacyModelGolden(unittest.TestCase):
    def check(self, readout):
        got = model_fingerprint(readout)
        want = golden(f"legacy_model_{readout}", got)
        self.assertEqual(got["keys"], want["keys"])
        for key, (shape, total, first) in want["params"].items():
            g_shape, g_total, g_first = got["params"][key]
            self.assertEqual(g_shape, shape, key)
            self.assertAlmostEqual(g_total, total, places=5, msg=key)
            if first is not None:
                self.assertAlmostEqual(g_first, first, places=5, msg=key)
        np.testing.assert_allclose(np.array(got["logits"]), np.array(want["logits"]), atol=1e-5)

    def test_pr_only(self):
        self.check("pr_only")

    def test_per_type(self):
        self.check("per_type")


class LegacyLoaderGolden(unittest.TestCase):
    def test_converted_graphs_are_unchanged(self):
        got = {str(i): graph_digest(hetero_to_plain(g)) for i, g in enumerate(legacy_graphs(4))}
        self.assertEqual(got, golden("legacy_loader", got))

    def test_graph_with_an_empty_type_is_dropped(self):
        g = legacy_graph_dict(7)
        g["author"]["x"] = np.array([])
        g["author"]["num_nodes"] = 0
        self.assertIsNone(LOADER._dict_to_hetero_data(g))

    def test_graph_without_files_is_dropped(self):
        g = legacy_graph_dict(8)
        g["file"]["x"] = np.array([])
        g["file"]["num_nodes"] = 0
        self.assertIsNone(LOADER._dict_to_hetero_data(g))


class Stage1FeatureGroupsGolden(unittest.TestCase):
    def test_settings_drop_the_same_groups(self):
        got = {name: groups_to_drop(drop, keep) for name, (drop, keep) in STAGE1_SETTINGS.items()}
        got["NUMERIC_DIMS"] = dict(NUMERIC_DIMS)
        got["GROUPS"] = {g: {t: list(c) for t, c in cols.items()} for g, cols in GROUPS.items()}
        self.assertEqual(got, golden("stage1_groups", got))

    def test_masking_and_normalisation_are_unchanged(self):
        train = legacy_graphs(4)
        stats = fit_normalisation(train)
        got = {"stats": graph_digest({t: {k: np.array(v) for k, v in s.items()} for t, s in stats.items()})}
        for name, (drop, keep) in STAGE1_SETTINGS.items():
            graphs = legacy_graphs(4)
            for g in graphs:
                apply_normalisation(g, stats)
                apply_feature_mask(g, groups_to_drop(drop, keep))
            got[name] = graph_digest([hetero_to_plain(g) for g in graphs])
        self.assertEqual(got, golden("stage1_mask_norm", got))


if __name__ == "__main__":
    unittest.main()
