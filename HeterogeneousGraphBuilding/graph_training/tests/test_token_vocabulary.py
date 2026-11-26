"""The token vocabulary: fitted on the training split, applied to every graph before batching (D4)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict

from code_graph_data import CodeTokens, code_graph_to_hetero_data
from token_vocabulary import PAD, UNK, TokenVocabulary


def tokens_graph(method_tokens, ast_tokens):
    """A minimal object with a `.code_tokens` attribute, for tests that only need that."""
    table = sorted({t for toks in method_tokens + ast_tokens for t in toks})
    lookup = {t: i for i, t in enumerate(table)}

    def ragged(rows):
        ptr, idx = [0], []
        for toks in rows:
            idx.extend(lookup[t] for t in toks)
            ptr.append(len(idx))
        return np.array(ptr, dtype=np.int64), np.array(idx, dtype=np.int64)

    m_ptr, m_idx = ragged(method_tokens)
    a_ptr, a_idx = ragged(ast_tokens)
    tokens = CodeTokens(table=table, ptr={"method": m_ptr, "ast": a_ptr}, idx={"method": m_idx, "ast": a_idx})
    return type("G", (), {"code_tokens": tokens})()


class Fit(unittest.TestCase):
    def test_ids_are_ranked_by_count_then_alphabetically(self):
        g = tokens_graph([["a"], ["a", "b"]], [["c"], ["c"], ["c"]])
        vocab = TokenVocabulary.fit([g], size=10)
        self.assertEqual(vocab.index["c"], 2)     # 3 occurrences: most common
        # a and b tie at 2 occurrences; a comes first alphabetically
        self.assertEqual(vocab.index["a"], 3)
        self.assertEqual(vocab.index["b"], 4)
        self.assertEqual(vocab.size, 2 + 3)

    def test_size_caps_the_vocabulary(self):
        g = tokens_graph([["a"], ["b"], ["c"]], [])
        vocab = TokenVocabulary.fit([g], size=2)
        self.assertEqual(len(vocab.index), 2)

    def test_k_is_the_99th_percentile_rounded_up(self):
        # 100 nodes with 1 token and one with 50: the single outlier does not pull the 99th
        # percentile off 1.
        one = tokens_graph([["a"]] * 100 + [["b"] * 50], [["x"]] * 5)
        self.assertEqual(TokenVocabulary.fit([one], size=10).k["method"], 1)
        # 90 nodes with 2 tokens, 9 with 5, 1 with 50: the percentile lands between 5 and 50, so
        # truncation still keeps most nodes whole while losing only the rare outlier's tail.
        mixed = tokens_graph([["a"] * 2] * 90 + [["a"] * 5] * 9 + [["a"] * 50], [["x"]] * 5)
        self.assertEqual(TokenVocabulary.fit([mixed], size=10).k["method"], 6)

    def test_k_can_be_fixed(self):
        g = tokens_graph([["a"]], [["b"]])
        vocab = TokenVocabulary.fit([g], size=10, k={"method": 3, "ast": 7})
        self.assertEqual(vocab.k, {"method": 3, "ast": 7})

    def test_an_empty_corpus_still_gives_k_at_least_1(self):
        vocab = TokenVocabulary.fit([tokens_graph([], [])], size=10)
        self.assertEqual(vocab.k, {"method": 1, "ast": 1})


class Apply(unittest.TestCase):
    def vocab(self, **k):
        return TokenVocabulary(index={"a": 2, "b": 3, "c": 4}, k=k or {"method": 2, "ast": 2})

    def test_pads_and_truncates_to_k(self):
        g = tokens_graph([["a"], ["a", "b", "c"]], [["c"]])
        data = type("D", (), {"code_tokens": g.code_tokens})()
        import torch_geometric
        from torch_geometric.data import HeteroData
        hd = HeteroData()
        hd["method"].x = torch.zeros((2, 1))
        hd["ast"].x = torch.zeros((1, 1))
        hd.code_tokens = g.code_tokens
        vocab = self.vocab(method=2, ast=2)
        vocab.apply(hd)
        self.assertEqual(hd["method"].tok.tolist(), [[2, PAD], [2, 3]])   # "a b c" truncated to 2
        self.assertEqual(hd["ast"].tok.tolist(), [[4, PAD]])

    def test_an_unseen_token_becomes_unk(self):
        g = tokens_graph([["zzz"]], [[]])
        from torch_geometric.data import HeteroData
        hd = HeteroData()
        hd["method"].x = torch.zeros((1, 1))
        hd["ast"].x = torch.zeros((1, 1))
        hd.code_tokens = g.code_tokens
        self.vocab(method=2, ast=2).apply(hd)
        self.assertEqual(hd["method"].tok.tolist(), [[UNK, PAD]])
        self.assertEqual(hd["ast"].tok.tolist(), [[PAD, PAD]])

    def test_applying_twice_gives_the_same_result(self):
        g = tokens_graph([["a", "b"]], [["c"]])
        from torch_geometric.data import HeteroData
        hd = HeteroData()
        hd["method"].x = torch.zeros((1, 1))
        hd["ast"].x = torch.zeros((1, 1))
        hd.code_tokens = g.code_tokens
        vocab = self.vocab(method=2, ast=2)
        vocab.apply(hd)
        first = hd["method"].tok.clone()
        vocab.apply(hd)
        self.assertTrue(torch.equal(first, hd["method"].tok))

    def test_a_different_vocabulary_overwrites(self):
        g = tokens_graph([["a"]], [["b"]])
        from torch_geometric.data import HeteroData
        hd = HeteroData()
        hd["method"].x = torch.zeros((1, 1))
        hd["ast"].x = torch.zeros((1, 1))
        hd.code_tokens = g.code_tokens
        TokenVocabulary(index={"a": 2}, k={"method": 1, "ast": 1}).apply(hd)
        self.assertEqual(hd["method"].tok.tolist(), [[2]])
        TokenVocabulary(index={"a": 5, "b": 6}, k={"method": 2, "ast": 2}).apply(hd)
        self.assertEqual(hd["method"].tok.tolist(), [[5, PAD]])


class Coverage(unittest.TestCase):
    def test_reports_unknown_and_truncation_shares(self):
        g = tokens_graph([["a"], ["a", "b", "c"]], [["zzz"]])
        vocab = TokenVocabulary(index={"a": 2, "b": 3}, k={"method": 2, "ast": 2})
        report = vocab.coverage([g])
        self.assertEqual(report["method"]["nodes"], 2)
        self.assertEqual(report["method"]["tokens"], 4)
        self.assertAlmostEqual(report["method"]["unknown_share"], 1 / 4)     # "c" is unknown
        self.assertAlmostEqual(report["method"]["truncated_nodes_share"], 1 / 2)
        self.assertEqual(report["ast"]["unknown_share"], 1.0)

    def test_an_empty_graph_reports_zero_shares(self):
        vocab = TokenVocabulary(index={}, k={"method": 1, "ast": 1})
        report = vocab.coverage([tokens_graph([], [])])
        self.assertEqual(report["method"]["unknown_share"], 0.0)


class SaveLoad(unittest.TestCase):
    def test_round_trip(self):
        vocab = TokenVocabulary(index={"a": 2, "b": 3}, k={"method": 4, "ast": 6})
        path = Path(tempfile.mkdtemp()) / "token_vocabulary.json"
        vocab.save(path)
        loaded = TokenVocabulary.load(path)
        self.assertEqual(loaded.index, vocab.index)
        self.assertEqual(loaded.k, vocab.k)
        self.assertEqual(loaded.size, vocab.size)


class OnRealGraphs(unittest.TestCase):
    """The vocabulary against graphs produced by code_graph_to_hetero_data, not only hand-built ones."""

    def test_fit_and_apply_end_to_end(self):
        graphs = [code_graph_to_hetero_data(code_graph_dict(seed=s, n_file=2, methods_per_file=2))
                  for s in range(3)]
        vocab = TokenVocabulary.fit(graphs, size=100)
        self.assertGreater(vocab.size, 2)
        for g in graphs:
            vocab.apply(g)
            self.assertEqual(g["method"].tok.shape, (g["method"].x.size(0), vocab.k["method"]))
            self.assertEqual(g["ast"].tok.shape, (g["ast"].x.size(0), vocab.k["ast"]))
        report = vocab.coverage(graphs)
        self.assertEqual(report["method"]["unknown_share"], 0.0)   # vocabulary was fit on these graphs


if __name__ == "__main__":
    unittest.main()
