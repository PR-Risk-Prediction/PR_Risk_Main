"""Feature groups and normalisation on version 6 graphs. Stage 1's own lists are locked by the goldens."""

from __future__ import annotations

import unittest

import torch
from torch_geometric.data import Batch

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict

from code_graph_data import code_graph_to_hetero_data
from feature_groups import (ALL_GROUPS, CODE_GROUPS, SIGNED_LOG_COLUMNS, apply_feature_mask, apply_normalisation,
                            fit_normalisation, groups_to_drop, signed_log)
from graph_schema import AST_COLUMNS, AST_FLAG_COLUMNS, EDGE_TYPES, METHOD_COLUMNS, METHOD_FLAG_COLUMNS
from token_vocabulary import TokenVocabulary


def graphs(n=4):
    out = [code_graph_to_hetero_data(code_graph_dict(seed=s, n_file=2, methods_per_file=2)) for s in range(n)]
    vocab = TokenVocabulary.fit(out, size=20)
    for g in out:
        vocab.apply(g)
    return out


class Columns(unittest.TestCase):
    def test_the_signed_log_covers_counts_and_no_flags(self):
        method = [METHOD_COLUMNS[i] for i in SIGNED_LOG_COLUMNS["method"]]
        for flag in METHOD_FLAG_COLUMNS:
            self.assertNotIn(METHOD_COLUMNS[flag], method)
        self.assertNotIn("rel_churn", method)
        for column in ("nloc_after", "token_count_delta", "n_inserted", "n_call", "max_depth_before"):
            self.assertIn(column, method)
        self.assertEqual(len(method), 39 - len(METHOD_FLAG_COLUMNS) - 1)
        ast = [AST_COLUMNS[i] for i in SIGNED_LOG_COLUMNS["ast"]]
        self.assertEqual(ast, ["depth", "n_children", "sibling_index", "subtree_size"])
        self.assertFalse(set(SIGNED_LOG_COLUMNS["ast"]) & set(AST_FLAG_COLUMNS))

    def test_signed_log_keeps_the_sign(self):
        x = torch.tensor([[-1000.0, 0.0, 1000.0]])
        out = signed_log(x, [0, 2])
        self.assertAlmostEqual(out[0, 0].item(), -out[0, 2].item(), places=5)
        self.assertEqual(out[0, 1].item(), 0.0)
        self.assertLess(out[0, 2].item(), 7.0)
        self.assertTrue(torch.equal(x, torch.tensor([[-1000.0, 0.0, 1000.0]])))      # the input is not changed


class Normalise(unittest.TestCase):
    def test_code_columns_are_standardised_after_the_signed_log(self):
        data = graphs()
        stats = fit_normalisation(data)
        self.assertEqual(stats["method"]["signed_log1p"], SIGNED_LOG_COLUMNS["method"])
        self.assertEqual(stats["ast"]["signed_log1p"], SIGNED_LOG_COLUMNS["ast"])
        self.assertNotIn("signed_log1p", stats["pr"])
        for g in data:
            apply_normalisation(g, stats)
        for node_type in ("method", "ast"):
            x = torch.cat([g[node_type].x for g in data])
            self.assertLess(x.mean(dim=0).abs().max().item(), 1e-4)
            self.assertLess((x.std(dim=0, unbiased=False) - 1).abs().max().item(), 1e-3)

    def test_it_is_applied_once(self):
        data = graphs()
        stats = fit_normalisation(data)
        apply_normalisation(data[0], stats)
        once = data[0]["ast"].x.clone()
        apply_normalisation(data[0], stats)
        self.assertTrue(torch.equal(once, data[0]["ast"].x))

    def test_pr_without_code_nodes_is_left_alone(self):
        data = graphs()
        stats = fit_normalisation(data)
        g = code_graph_to_hetero_data(code_graph_dict(seed=9, n_file=1, methods_per_file=0))
        apply_normalisation(g, stats)
        self.assertEqual(g["method"].x.shape, (0, 39))


class Settings(unittest.TestCase):
    """The S9 settings (study/run_gnn.py), resolved and applied."""

    def drop(self, drop=(), keep=None):
        return groups_to_drop(drop, keep, code_nodes=True)

    def test_code_groups_exist_only_for_code_graphs(self):
        with self.assertRaisesRegex(ValueError, "Unknown feature group"):
            groups_to_drop(["ast"])
        self.assertEqual(self.drop(["ast"]), ["ast"])

    def test_keeping_only_size_removes_the_code_nodes_too(self):
        dropped = self.drop(keep=["size"])
        self.assertEqual(set(dropped), set(ALL_GROUPS + CODE_GROUPS) - {"size"})

    def test_dropping_process_keeps_the_code(self):
        self.assertFalse(set(self.drop(["process"])) & set(CODE_GROUPS))

    def test_dropping_ast_removes_its_nodes_and_edges_only(self):
        g = graphs(1)[0]
        apply_feature_mask(g, ["ast"])
        apply_feature_mask(g, ["ast"])                       # removing twice is harmless
        self.assertNotIn("ast", g.node_types)
        self.assertFalse(any("ast" in (e[0], e[2]) for e in g.edge_types))
        self.assertIn("method", g.node_types)
        self.assertEqual(len(g.edge_types), sum(1 for e in EDGE_TYPES if "ast" not in (e[0], e[2])))
        self.assertTrue(hasattr(g["method"], "tok"))

    def test_dropping_identifiers_removes_the_tokens_only(self):
        g = graphs(1)[0]
        n = g["ast"].x.size(0)
        apply_feature_mask(g, ["identifiers"])
        apply_feature_mask(g, ["identifiers"])
        self.assertFalse(hasattr(g["ast"], "tok"))
        self.assertFalse(hasattr(g, "code_tokens"))
        self.assertEqual(g["ast"].x.size(0), n)
        self.assertEqual(g["ast"].kind.size(0), n)

    def test_masked_graphs_still_batch(self):
        data = graphs(3)
        for g in data:
            apply_feature_mask(g, ["method", "ast", "identifiers"])
        batch = Batch.from_data_list(data)
        self.assertEqual(batch.num_graphs, 3)
        self.assertEqual(set(batch.node_types), {"pr", "commit", "file", "author"})


if __name__ == "__main__":
    unittest.main()
