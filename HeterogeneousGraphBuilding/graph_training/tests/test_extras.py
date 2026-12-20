"""
Graphs that declare more than the schema (graph_schema.extras): extra PR columns, an embedding of each
method's own diff, and statement nodes with their relations. Also feature specs, which remove single inputs by
name. The model study builds such graphs and trains on them; every graph without extras is read as before.
"""

from __future__ import annotations

import ast
import pickle
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np
import torch

import support  # noqa: F401  (sets import paths)
from support import REPO, code_graph_dict
from training_fixture import TrainingFixture

import graph_schema as gs
from code_graph_data import BuildIdentity, GraphMismatch, check_one_build, code_graph_to_hetero_data
from data_utils import PRGraphDataset
from feature_groups import (CODE_TEXT, apply_column_mask, apply_feature_mask, apply_normalisation, column_mask,
                            fit_code_text, fit_normalisation, groups_to_drop, read_feature_spec)
from model_definition import HeteroGNN
from trained_run import TrainedRun

EMB = 4
RELATIONS = [["stmt", "cdg", "stmt"], ["stmt", "rev_cdg", "stmt"], ["stmt", "ddg", "stmt"],
             ["stmt", "rev_ddg", "stmt"], ["stmt", "cfg", "stmt"], ["stmt", "rev_cfg", "stmt"],
             ["stmt", "in_method", "method"], ["method", "rev_in_method", "stmt"]]
EXTRAS = {"pr_columns": ["files_changed", "change_entropy"], "method_embedding_dim": EMB,
          "node_types": {"stmt": {"columns": ["changed", "distance"], "embedding": EMB}}, "edge_types": RELATIONS}


def extended(n: int, methods: int = 2) -> dict:
    """A small version 6 graph with every kind of extra. PRs divisible by 3 change no Java, so no statements."""
    rng = np.random.default_rng(1000 + n)
    g = code_graph_dict(seed=n, n_file=1 + n % 3, methods_per_file=0 if n % 3 == 0 else methods, label=n % 2,
                        pr_number=n)
    g["build"]["extras"] = EXTRAS
    g["pr"]["x"] = np.concatenate([g["pr"]["x"], 50 + 10 * rng.normal(size=(1, 2))], axis=1).astype(np.float32)
    n_method = g["method"]["num_nodes"]
    g["method"]["x"] = np.concatenate([g["method"]["x"], rng.normal(size=(n_method, EMB))], axis=1).astype(np.float32)
    n_stmt = 3 * n_method
    numbers = np.stack([rng.integers(0, 2, n_stmt), rng.integers(0, 3, n_stmt)], axis=1) if n_stmt else \
        np.zeros((0, 2))
    g["stmt"] = {"x": np.concatenate([numbers, rng.normal(size=(n_stmt, EMB))], axis=1).astype(np.float32),
                 "num_nodes": n_stmt, "lines": np.arange(10, 10 + n_stmt),
                 "method_index": np.repeat(np.arange(n_method), 3)}
    chain = [(i, i + 1) for i in range(n_stmt) if i % 3 != 2]

    def index(pairs):
        return {"edge_index": np.array(list(zip(*pairs)), dtype=np.int64) if pairs else np.zeros((2, 0), dtype=np.int64)}

    for relation in ("cdg", "ddg", "cfg"):
        g[("stmt", relation, "stmt")] = index(chain)
        g[("stmt", f"rev_{relation}", "stmt")] = index([(b, a) for a, b in chain])
    belongs = [(i, i // 3) for i in range(n_stmt)]
    g[("stmt", "in_method", "method")] = index(belongs)
    g[("method", "rev_in_method", "stmt")] = index([(b, a) for a, b in belongs])
    return g


class Schema(unittest.TestCase):
    def test_extras_change_widths_and_types_only(self):
        build = {"extras": EXTRAS}
        widths = gs.node_widths(build)
        self.assertEqual((widths["pr"], widths["method"], widths["stmt"]), (15, 39 + EMB, 2 + EMB))
        self.assertEqual(gs.graph_node_types(build), gs.NODE_TYPES + ("stmt",))
        self.assertEqual(len(gs.graph_edge_types(build)), len(gs.EDGE_TYPES) + len(RELATIONS))
        self.assertEqual(gs.numeric_columns(build)["pr"][-2:], ("files_changed", "change_entropy"))
        self.assertEqual(gs.node_widths({}), gs.NODE_WIDTHS)
        self.assertEqual(gs.extras_digest({"text_embeddings": {"dim": 768}}), "")

    def test_wrong_declarations_are_refused(self):
        bad = [{"pr_columns": ["total_churn"]}, {"pr_columns": ["a", "a"]}, {"stmt": {}},
               {"node_types": {"file": {"columns": [], "embedding": 1}}}, {"edge_types": [["stmt", "cdg", "stmt"]]},
               {"edge_types": [["file", "modified_by", "commit"]]}]
        for declared in bad:
            with self.subTest(extras=declared), self.assertRaises(ValueError):
                gs.extras({"extras": declared})

    def test_the_column_names_are_the_encoders(self):
        """Read from the sources, because importing them needs the graph builder's packages."""
        source = (REPO / "HeterogeneousGraphBuilding" / "graph_building" / "node_encoders_with_embedding.py")
        tree = ast.parse(source.read_text(encoding="utf-8"))
        lists = [ast.literal_eval(node.value) for node in ast.walk(tree)
                 if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ML_FEATURES"]
        self.assertEqual(tuple(lists[0]), gs.PR_COLUMNS)
        tree = ast.parse((REPO / "study" / "s2_tabular.py").read_text(encoding="utf-8"))
        names = next(ast.literal_eval(node.value) for node in ast.walk(tree)
                     if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "NAMES")
        self.assertEqual({t: tuple(v) for t, v in names.items()},
                         {"pr": gs.PR_COLUMNS, "author": gs.AUTHOR_COLUMNS, "commit": gs.COMMIT_COLUMNS,
                          "file": gs.FILE_COLUMNS})


class Loading(unittest.TestCase):
    def test_declared_stores_load(self):
        data = code_graph_to_hetero_data(extended(1))
        self.assertEqual(tuple(data["stmt"].x.shape), (data["method"].x.size(0) * 3, 2 + EMB))
        self.assertEqual(data["pr"].x.size(1), 15)
        self.assertIn(("stmt", "cdg", "stmt"), data.edge_types)
        self.assertFalse(hasattr(data["stmt"], "lines"))
        kept = code_graph_to_hetero_data(extended(1), bookkeeping=True)
        self.assertEqual(kept["stmt"].lines[:2].tolist(), [10, 11])

    def test_a_pr_without_statements_still_has_the_stores(self):
        data = code_graph_to_hetero_data(extended(3))
        self.assertEqual(tuple(data["stmt"].x.shape), (0, 2 + EMB))
        self.assertEqual(data[("stmt", "in_method", "method")].edge_index.shape, (2, 0))

    def test_a_missing_declared_store_is_refused(self):
        g = extended(1)
        del g["stmt"]
        with self.assertRaisesRegex(GraphMismatch, "has no stmt store"):
            code_graph_to_hetero_data(g)

    def test_graphs_with_different_extras_never_mix(self):
        with self.assertRaisesRegex(GraphMismatch, "different builds"):
            check_one_build({"a": BuildIdentity.of(extended(1)), "b": BuildIdentity.of(code_graph_dict(seed=1))})


class Masks(unittest.TestCase):
    def setUp(self):
        self.graphs = [code_graph_to_hetero_data(extended(n)) for n in (1, 2, 4, 5)]
        self.widths = gs.numeric_widths({"extras": EXTRAS})

    def test_the_extra_pr_columns_are_normalised_and_embeddings_are_not(self):
        before = self.graphs[0]["method"].x[:, 39:].clone()
        stats = fit_normalisation(self.graphs, self.widths)
        self.assertEqual(len(stats["pr"]["mean"]), 15)
        for g in self.graphs:
            apply_normalisation(g, stats)
        extra = torch.cat([g["pr"].x[:, 13:] for g in self.graphs])
        self.assertTrue(torch.allclose(extra.mean(dim=0), torch.zeros(2), atol=1e-5))
        self.assertTrue(torch.equal(self.graphs[0]["method"].x[:, 39:], before))

    def test_code_text_is_standardised_only_when_asked(self):
        plain = fit_normalisation(self.graphs, self.widths)
        stats = fit_normalisation(self.graphs, self.widths)
        self.assertEqual(fit_code_text(self.graphs, stats, self.widths), ["method", "stmt"])   # no file embeddings here
        copies = [g.clone() for g in self.graphs]
        for g, c in zip(self.graphs, copies):
            apply_normalisation(g, stats)
            apply_normalisation(c, plain)
        for t in ("method", "stmt"):
            w = self.widths[t]
            x, before = (torch.cat([g[t].x for g in gs_]) for gs_ in (self.graphs, copies))
            torch.testing.assert_close(x[:, w:].mean(0), torch.zeros(EMB), atol=1e-5, rtol=0)
            torch.testing.assert_close(x[:, w:].std(0, unbiased=False), torch.ones(EMB), atol=1e-5, rtol=0)
            torch.testing.assert_close(x[:, :w], before[:, :w])                                # the numbers as before
        torch.testing.assert_close(self.graphs[0]["pr"].x, copies[0]["pr"].x)

    def test_code_text_keeps_every_number(self):
        g = self.graphs[0]
        wanted = {t: g[t].x[:, :self.widths[t]].clone() for t in ("method", "stmt")}
        apply_feature_mask(g, [CODE_TEXT], self.widths)
        for node_type, numbers in wanted.items():
            self.assertTrue(torch.equal(g[node_type].x[:, :self.widths[node_type]], numbers))
            self.assertEqual(g[node_type].x[:, self.widths[node_type]:].abs().sum().item(), 0.0)
        self.assertEqual(len(g.edge_types), len(gs.graph_edge_types({"extras": EXTRAS})))

    def test_embeddings_stop_after_the_extra_columns(self):
        g = self.graphs[0]
        extra = g["pr"].x[:, 13:].clone()
        apply_feature_mask(g, ["embeddings"], self.widths)
        self.assertTrue(torch.equal(g["pr"].x[:, 13:], extra))
        self.assertEqual(g["stmt"].x[:, 2:].abs().sum().item(), 0.0)

    def test_an_extra_node_type_is_a_group_of_its_own(self):
        with self.assertRaisesRegex(ValueError, "Unknown feature group"):
            groups_to_drop(["stmt"], code_nodes=True)
        self.assertEqual(groups_to_drop(["stmt"], code_nodes=True, extra_types=("stmt",)), ["stmt"])
        self.assertNotIn(CODE_TEXT, groups_to_drop(keep=["size"], code_nodes=True, extra_types=("stmt",)))
        g = self.graphs[0]
        apply_feature_mask(g, ["stmt"], self.widths)
        self.assertNotIn("stmt", g.node_types)
        self.assertFalse(any("stmt" in (e[0], e[2]) for e in g.edge_types))

    def test_a_feature_spec_removes_columns_by_name(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "spec.toml"
            path.write_text('[keep]\npr = ["total_churn"]\nauthor = []\nstmt = "all"\n[add]\npr = ["change_entropy"]\n',
                            encoding="utf-8")
            spec = read_feature_spec(path)
            removed = column_mask(gs.numeric_columns({"extras": EXTRAS}), spec["keep"])
            path.write_text('[keep]\npr = ["no_such_column"]\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no_such_column"):
                column_mask(gs.numeric_columns({"extras": EXTRAS}), read_feature_spec(path)["keep"])
        self.assertEqual(removed["pr"], [i for i in range(15) if i not in (0, 14)])
        self.assertEqual(removed["author"], list(range(8)))
        self.assertNotIn("stmt", removed)
        g = self.graphs[0]
        kept = g["pr"].x[:, [0, 14]].clone()
        apply_column_mask(g, removed)
        self.assertTrue(torch.equal(g["pr"].x[:, [0, 14]], kept))
        self.assertEqual(g["pr"].x[:, 1:14].abs().sum().item(), 0.0)
        self.assertEqual(g["author"].x.abs().sum().item(), 0.0)


class Model(unittest.TestCase):
    def test_statements_are_pooled_by_mean_and_max(self):
        dims = {"pr": 15, "commit": 10, "file": 10, "author": 8, "method": 39 + EMB, "stmt": 2 + EMB}
        edges = [e for e in gs.graph_edge_types({"extras": EXTRAS}) if e[0] in dims and e[2] in dims]
        model = HeteroGNN(node_feature_dims=dims, hidden_dim=8, readout="per_type", edge_types=edges)
        # pr main, then pr, commit, file and author by the mean, method and stmt by both, and six presence flags
        self.assertEqual(model.readout_dim, 8 + 4 * 8 + 2 * 2 * 8 + 6)
        g = code_graph_to_hetero_data(extended(1))
        apply_feature_mask(g, ["ast", "identifiers"])
        g.y = torch.tensor([1])
        loss = model(g).sum()
        loss.backward()
        self.assertGreater(model.input_projs["stmt"][0].weight.grad.abs().sum().item(), 0.0)

    def test_the_pr_readout_warns_when_statements_are_out_of_reach(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            HeteroGNN(node_feature_dims={"pr": 13, "method": 39, "stmt": 6}, num_layers=3, readout="pr_only",
                      edge_types=[("stmt", "in_method", "method")])
        self.assertIn("stmt", str(caught[0].message))


class Training(TrainingFixture):
    def spec(self, text):
        path = self.root / "spec.toml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def reload(self, out, folder):
        run = TrainedRun(out, torch.device("cpu"))
        graphs = {int(g.pr_number): g for g in PRGraphDataset(graph_dir=str(folder)).graphs}
        run.prepare(list(graphs.values()))
        return run, graphs

    def test_extras_and_a_spec_train_reload_and_score_without_code(self):
        folder = self.graphs(extended)
        spec = self.spec('[keep]\npr = ["total_churn", "src_churn"]\nauthor = []\n[add]\npr = ["change_entropy"]\n')
        out, record = self.train(folder, "--drop_groups", "ast,identifiers", "--feature_spec", spec, epochs=1)
        self.assertEqual(record["feature_spec"]["removed"]["pr"], [i for i in range(15) if i not in (0, 6, 14)])
        self.assertEqual(record["feature_spec"]["removed"]["author"], list(range(8)))
        self.assertEqual(record["model_config"]["node_feature_dims"]["stmt"], 2 + EMB)
        self.assertEqual(record["args"]["readout"], "per_type")

        run, graphs = self.reload(out, folder)
        self.assertLess(run.check(graphs), 2e-6)
        prepared = [graphs[k] for k in run.keys("test")]
        before = prepared[0]["method"].x.clone()
        zeroed = run.without_code_text(prepared)
        self.assertGreater(float(np.abs(run.score(zeroed) - run.score(prepared)).max()), 0.0)
        self.assertTrue(torch.equal(prepared[0]["method"].x, before))      # the copies only

        # A removed input cannot reach the score, whatever it holds. It is read before normalisation, so the raw
        # graphs are changed and prepared again.
        for path in folder.glob("PR_*.pkl"):
            with open(path, "rb") as f:
                g = pickle.load(f)
            g["author"]["x"] = np.full_like(g["author"]["x"], 1e6)
            g["pr"]["x"][:, 1] = -1e6
            with open(path, "wb") as f:
                pickle.dump(g, f)
        _, changed = self.reload(out, folder)
        self.assertLess(run.check(changed), 2e-6)

    def test_a_run_with_standardised_code_text_reloads_to_its_own_scores(self):
        folder = self.graphs(extended)
        out, record = self.train(folder, "--drop_groups", "ast,identifiers", "--standardize_code_text", epochs=1)
        self.assertTrue(record["args"]["standardize_code_text"])
        run, graphs = self.reload(out, folder)
        self.assertEqual(len(run.stats["stmt"]["embedding"]["mean"]), EMB)
        self.assertLess(run.check(graphs), 2e-6)

    def test_standardising_needs_embeddings(self):
        folder = self.graphs(lambda n: code_graph_dict(seed=n, n_file=2, label=n % 2, pr_number=n))
        with self.assertRaisesRegex(ValueError, "no embedding of the code"):
            self.train(folder, "--standardize_code_text", epochs=1)

    def test_a_spec_that_adds_a_column_the_graphs_lack_is_refused(self):
        folder = self.graphs(lambda n: code_graph_dict(seed=n, n_file=2, label=n % 2, pr_number=n))
        with self.assertRaisesRegex(ValueError, "pr-extras"):
            self.train(folder, "--feature_spec", self.spec('[add]\npr = ["files_changed"]\n'), epochs=1)


if __name__ == "__main__":
    unittest.main()
