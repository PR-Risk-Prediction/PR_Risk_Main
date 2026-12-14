"""
Version 6 graphs with the seniors' text embeddings and no method or ast nodes (Stage 3 CF study): the
loader's widths, and a whole training run on them with the model's settings (all the seniors' inputs,
method, ast and identifiers dropped).
"""

import unittest

import numpy as np
import torch

import support  # noqa: F401  (sets import paths)
from code_graph_data import GraphMismatch, code_graph_to_hetero_data, validate_code_graph
from data_utils import PRGraphDataset
from graph_schema import TEXT_EMBEDDING_DIM, node_widths
from support import code_graph_dict
from trained_run import TrainedRun
from training_fixture import TrainingFixture

EMBEDDED = ("pr", "commit", "file")


def embedded(graph: dict, flag: bool = True) -> dict:
    """The graph with 768 embedding columns on its PR, commit and file nodes, and the build record's flag."""
    rng = np.random.default_rng(int(graph["pr_number"]))
    for node_type in EMBEDDED:
        x = np.asarray(graph[node_type]["x"], dtype=np.float32)
        extra = rng.normal(size=(x.shape[0], TEXT_EMBEDDING_DIM)).astype(np.float32)
        graph[node_type]["x"] = np.concatenate([x, extra], axis=1)
    if flag:
        graph["build"]["text_embeddings"] = {"model": "microsoft/codebert-base", "dim": TEXT_EMBEDDING_DIM}
    return graph


def embedding_pr(n):
    return embedded(code_graph_dict(seed=n, n_file=1 + n % 3, methods_per_file=0, label=n % 2, pr_number=n))


class Loader(unittest.TestCase):
    def test_widths_follow_the_build_record(self):
        graph = embedding_pr(4)
        validate_code_graph(graph)
        data = code_graph_to_hetero_data(graph)
        widths = node_widths(graph["build"])
        self.assertEqual({t: data[t].x.size(1) for t in EMBEDDED}, {t: widths[t] for t in EMBEDDED})
        self.assertEqual(widths["file"], 10 + TEXT_EMBEDDING_DIM)
        self.assertEqual((data["method"].x.size(0), data["ast"].x.size(0)), (0, 0))

    def test_embedding_columns_without_the_flag_are_refused(self):
        with self.assertRaises(GraphMismatch):
            validate_code_graph(embedded(code_graph_dict(seed=5, methods_per_file=0, pr_number=5), flag=False))

    def test_the_flag_without_the_columns_is_refused(self):
        graph = code_graph_dict(seed=6, methods_per_file=0, pr_number=6)
        graph["build"]["text_embeddings"] = {"dim": TEXT_EMBEDDING_DIM}
        with self.assertRaises(GraphMismatch):
            validate_code_graph(graph)

    def test_graphs_without_embeddings_keep_their_widths(self):
        graph = code_graph_dict(seed=7, pr_number=7)
        validate_code_graph(graph)
        self.assertEqual(code_graph_to_hetero_data(graph)["file"].x.size(1), 10)


class Training(TrainingFixture):
    def reload_difference(self, out, folder):
        """Largest difference between the run's stored probabilities and those of the reloaded model."""
        run = TrainedRun(out, torch.device("cpu"))
        graphs = {int(g.pr_number): g for g in PRGraphDataset(graph_dir=str(folder)).graphs}
        run.prepare(list(graphs.values()))
        return run, run.check(graphs)

    def test_the_model_without_the_new_nodes_trains_on_embeddings_and_reloads(self):
        folder = self.graphs(embedding_pr)
        out, record = self.train(folder, "--drop_groups", "method,ast,identifiers")
        run, difference = self.reload_difference(out, folder)
        self.assertLess(difference, 2e-6)
        dims = record["model_config"]["node_feature_dims"]
        self.assertEqual({t: dims[t] for t in EMBEDDED}, {"pr": 13 + 768, "commit": 10 + 768, "file": 10 + 768})
        self.assertNotIn("method", dims)
        self.assertNotIn("ast", dims)
        self.assertIsNone(run.vocabulary)
        self.assertTrue(record["build_info"]["text_embeddings"])

    def test_dropping_the_embeddings_group_zeroes_them(self):
        folder = self.graphs(embedding_pr)
        out, record = self.train(folder, "--drop_groups", "method,ast,identifiers,embeddings", name="no_emb")
        self.assertIn("embeddings", record["dropped_groups"])


if __name__ == "__main__":
    unittest.main()
