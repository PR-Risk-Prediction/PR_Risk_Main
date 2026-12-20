"""score_pr.py on a built graph: the run's own probability, and the refusals."""

from __future__ import annotations

import contextlib
import io
import json
import pickle
import unittest

import support  # noqa: F401  (sets import paths)
from training_fixture import TrainingFixture, code_pr, legacy_pr

import score_pr
from run_files import read_predictions

RUN_INFO = {"graph_version": "6.0-code-nodes", "schema_digest": "s", "kind_vocabulary_digest": "k",
            "kind_vocabulary_size": 143, "pipeline_digest": "p1", "config_digest": "c", "git_version": "g",
            "versions": {"lizard": "1.21.0"}, "config": {"ast_nodes_for_added_files": False}}


class ScorePR(TrainingFixture):
    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = score_pr.main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def test_a_test_pr_gets_the_probability_the_run_wrote(self):
        folder = self.graphs(code_pr)
        run, _ = self.train(folder)
        result_file = self.root / "result.json"
        code, text, _ = self.call("--run-dir", run, "--graph-file", folder / "PR_12.pkl", "--pr", "12",
                                  "--out", result_file, "--save-graph", self.root / "graph.pkl", "--no-cuda")
        self.assertEqual(code, 0)
        result = json.loads(result_file.read_text())
        stored = read_predictions(run / "predictions.csv")["test"]
        self.assertAlmostEqual(result["probability"], stored["prob"][list(stored["pr"]).index(12)], places=5)
        self.assertEqual(result["reproduction"]["split"], "test")
        self.assertLess(result["reproduction"]["difference"], 2e-6)
        self.assertEqual(result["flagged"], result["probability"] >= result["threshold"])
        self.assertEqual(result["recorded_label"], 12 % 2)
        self.assertIn("reference only", text)
        self.assertTrue((self.root / "graph.pkl").is_file())

    def test_a_training_pr_has_no_stored_probability(self):
        folder = self.graphs(code_pr)
        run, _ = self.train(folder, epochs=1)
        code, text, _ = self.call("--run-dir", run, "--graph-file", folder / "PR_1.pkl", "--no-cuda")
        self.assertEqual(code, 0)
        self.assertIn("not in the run's validation or test split", text)

    def test_a_graph_of_another_build_is_refused(self):
        folder = self.graphs(code_pr)
        run, _ = self.train(folder, epochs=1)
        graph = code_pr(12)
        graph["build"]["kind_vocabulary_digest"] = "another"
        path = self.root / "other.pkl"
        path.write_bytes(pickle.dumps(graph))
        code, _, err = self.call("--run-dir", run, "--graph-file", path, "--no-cuda")
        self.assertEqual(code, 1)
        self.assertIn("kind_vocabulary_digest", err)

    def test_the_wrong_pr_number_is_refused(self):
        folder = self.graphs(code_pr)
        run, _ = self.train(folder, epochs=1)
        code, _, err = self.call("--run-dir", run, "--graph-file", folder / "PR_12.pkl", "--pr", "11", "--no-cuda")
        self.assertEqual(code, 1)
        self.assertIn("holds PR 12", err)

    def test_a_pr_without_files_cannot_be_scored(self):
        folder = self.graphs(code_pr)
        run, _ = self.train(folder, epochs=1)
        path = self.root / "empty.pkl"
        path.write_bytes(pickle.dumps(support.code_graph_dict(seed=3, n_file=0, pr_number=3)))
        code, text, _ = self.call("--run-dir", run, "--graph-file", path, "--no-cuda")
        self.assertEqual(code, 2)
        self.assertIn("not scored", text)

    def test_a_stage_1_run_is_refused(self):
        run, _ = self.train(self.graphs(legacy_pr), epochs=1)
        code, _, err = self.call("--run-dir", run, "--graph-file", self.root / "graphs" / "PR_12.pkl", "--no-cuda")
        self.assertEqual(code, 1)
        self.assertIn("not trained on version 6", err)

    def test_building_needs_the_source_options(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            score_pr.main(["--run-dir", str(self.root), "--pr", "1"])


class CompareBuilds(unittest.TestCase):
    def test_the_same_build_passes_without_warnings(self):
        self.assertEqual(score_pr.compare_builds(RUN_INFO, dict(RUN_INFO)), [])

    def test_a_moved_pipeline_is_only_a_warning(self):
        warnings = score_pr.compare_builds(RUN_INFO, {**RUN_INFO, "pipeline_digest": "p2"})
        self.assertEqual(len(warnings), 1)
        self.assertIn("pipeline_digest", warnings[0])

    def test_another_repository_built_the_same_way_passes(self):
        other = {**RUN_INFO, "config_digest": "c2",
                 "config": {**RUN_INFO["config"], "repo": "apache/camel", "collections": {"ml": "ML_Features_apache_camel"}}}
        self.assertEqual(score_pr.compare_builds(RUN_INFO, other), [])

    def test_other_build_settings_are_a_warning(self):
        other = {**RUN_INFO, "config": {**RUN_INFO["config"], "use_file_file_edges": False}}
        warnings = score_pr.compare_builds(RUN_INFO, other)
        self.assertEqual(len(warnings), 1)
        self.assertIn("configuration", warnings[0])

    def test_what_changes_the_features_is_refused(self):
        changes = ({"schema_digest": "x"}, {"graph_version": "7"}, {"versions": {"lizard": "1.24.0"}},
                   {"config": {"ast_nodes_for_added_files": True}}, {"kind_vocabulary_digest": "x"},
                   {"extras": {"pr_columns": ["files_changed"]}}, {"extras": {"method_embedding_dim": 768}})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(score_pr.Mismatch):
                score_pr.compare_builds(RUN_INFO, {**RUN_INFO, **change})


if __name__ == "__main__":
    unittest.main()
