"""
One run over several repositories (Stage 3 CF study, config E). PR numbers repeat across repositories, so
graphs, splits, predictions and the reloaded run are all keyed by (repo, pr). The two repositories here
hold the same PR numbers on purpose.
"""

import csv
import pickle
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import support  # noqa: F401  (sets import paths)
from data_utils import PRGraphDataset
from run_files import prediction_keys, read_predictions, spans_repos
from support import code_graph_dict
from test_text_embeddings import embedded
from trained_run import TrainedRun
from training_fixture import SPLIT, TrainingFixture

import train_gnn

SETTINGS = {"use_file_file_edges": True, "code_nodes": False}


def repo_pr(repo, **settings):
    """Graphs of one repository: the seniors' inputs with embeddings, and a build record naming the repo."""
    offset = 0 if repo == "kafka" else 100

    def make(n):
        graph = embedded(code_graph_dict(seed=n + offset, n_file=1 + n % 3, methods_per_file=0, label=n % 2,
                                         pr_number=n, config_digest=f"conf-{repo}"))
        graph["repo_name"] = repo
        graph["build"]["config"] = {"repo": f"apache/{repo}", "collections": {"ml": f"ML_Features_apache_{repo}"},
                                    **SETTINGS, **settings}
        return graph
    return make


class TwoRepositories(TrainingFixture):
    def setUp(self):
        super().setUp()
        project = self.root / "splits" / "apache_camel"
        project.mkdir(parents=True)
        for name, prs in SPLIT.items():
            (project / f"{name}.csv").write_text("pr_number\n" + "\n".join(str(n) for n in prs) + "\n")

    def repo_graphs(self, repo, **settings):
        """One repository's graphs in graphs/apache_<repo>/."""
        folder = self.root / "graphs" / f"apache_{repo}"
        folder.mkdir(parents=True)
        make = repo_pr(repo, **settings)
        for prs in SPLIT.values():
            for n in prs:
                with open(folder / f"PR_{n}.pkl", "wb") as f:
                    pickle.dump(make(n), f)
        return folder

    def test_both_repositories_train_as_one_run_and_reload(self):
        kafka, camel = self.repo_graphs("kafka"), self.repo_graphs("camel")
        out, record = self.train(kafka.parent, "--drop_groups", "method,ast,identifiers")
        self.assertEqual(record["repos"], {"apache/camel": 12, "apache/kafka": 12})
        self.assertEqual((record["n_train"], record["n_val"], record["n_test"]), (16, 4, 4))
        self.assertEqual(sorted(record["test_by_repo"]), ["apache/camel", "apache/kafka"])
        self.assertEqual([record["test_by_repo"][r]["n"] for r in ("apache/camel", "apache/kafka")], [2, 2])

        with open(out / "predictions.csv", newline="") as handle:
            rows = list(csv.DictReader(handle))
        test = sorted((r["repo"], int(r["pr_number"])) for r in rows if r["split"] == "test")
        self.assertEqual(test, [("apache/camel", 11), ("apache/camel", 12), ("apache/kafka", 11), ("apache/kafka", 12)])

        run = TrainedRun(out, torch.device("cpu"))
        self.assertTrue(run.multi_repo)
        graphs = PRGraphDataset(graph_dir=str(kafka)).graphs + PRGraphDataset(graph_dir=str(camel)).graphs
        run.prepare(graphs)
        by_key = {run.key_of(g): g for g in graphs}
        self.assertEqual(len(by_key), 24)                     # (repo, pr) keeps the repeated numbers apart
        self.assertLess(run.check(by_key), 2e-6)

    def test_a_repository_built_with_other_settings_is_refused(self):
        self.repo_graphs("kafka")
        self.repo_graphs("camel", use_file_file_edges=False)
        args = self.arguments(self.root / "graphs", self.root / "run")
        with self.assertRaisesRegex(ValueError, "was not built like"):
            train_gnn.load_source_dataset(args)

    def test_a_repository_given_twice_is_refused(self):
        kafka = self.repo_graphs("kafka")
        args = self.arguments(f"{kafka},{kafka}", self.root / "run")
        with self.assertRaisesRegex(ValueError, "more than once"):
            train_gnn.load_source_dataset(args)

    def test_a_run_over_one_repository_keeps_pr_number_keys(self):
        kafka = self.repo_graphs("kafka")
        out, record = self.train(kafka, "--drop_groups", "method,ast,identifiers", name="kafka_only")
        self.assertEqual(record["repos"], {"apache/kafka": 12})
        self.assertNotIn("test_by_repo", record)
        run = TrainedRun(out, torch.device("cpu"))
        self.assertFalse(run.multi_repo)
        self.assertEqual(run.keys("test"), [11, 12])
        graphs = {int(g.pr_number): g for g in PRGraphDataset(graph_dir=str(kafka)).graphs}
        run.prepare(list(graphs.values()))
        self.assertLess(run.check(graphs), 2e-6)


class Predictions(unittest.TestCase):
    def write(self, text):
        folder = Path(tempfile.mkdtemp(prefix="predictions_"))
        path = folder / "predictions.csv"
        path.write_text(text)
        return path

    def test_a_file_from_before_the_repo_column_reads_as_before(self):
        preds = read_predictions(self.write("split,pr_number,label,prob_buggy\ntest,5,1,0.7\n"))
        self.assertNotIn("repo", preds["test"])
        self.assertFalse(spans_repos(preds))
        self.assertEqual(prediction_keys(preds["test"], False), [5])

    def test_rows_of_two_repositories_are_keyed_by_repo_and_pr(self):
        preds = read_predictions(self.write("split,pr_number,label,prob_buggy,repo\n"
                                            "test,5,1,0.7,apache/kafka\ntest,5,0,0.2,apache/camel\n"))
        self.assertTrue(spans_repos(preds))
        self.assertEqual(prediction_keys(preds["test"], True), [("apache/kafka", 5), ("apache/camel", 5)])
        np.testing.assert_allclose(preds["test"]["prob"], [0.7, 0.2])


if __name__ == "__main__":
    unittest.main()
