"""The visualizer's command: what it writes, and where it reads graphs from (visualize_graph.py)."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import os
import pickle
import tempfile
import unittest

import viz_fixtures as vf  # noqa: F401  (sets sys.path first)
import visualize_graph as vg

PNG = b"\x89PNG\r\n\x1a\n"


class VisualizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def names(paths):
        return sorted(os.path.basename(p) for p in paths)

    def test_a_code_graph_gets_every_view(self):
        written = vg.visualize(vf.code_graph(), 7, self.out)
        self.assertEqual(self.names(written), sorted([
            "graph_full_pr7.png", "graph_pca_pr7.png", "graph_files_pr7.png", "graph_method_pr7_m0.png",
            "graph_method_pr7_m1.png", "graph_method_pr7_m2.png", "graph_summary_pr7.txt"]))
        for path in written:
            if path.endswith(".png"):
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(8), PNG, path)

    def test_method_names_pick_the_trees(self):
        written = vg.visualize(vf.code_graph(), 7, self.out, methods=["HELPER"])
        self.assertEqual([n for n in self.names(written) if "_m" in n], ["graph_method_pr7_m1.png"])

    def test_a_legacy_graph_has_no_trees_and_no_sibling_report(self):
        written = vg.visualize(vf.legacy_graph(), 11, self.out)
        self.assertEqual(self.names(written), ["graph_full_pr11.png", "graph_pca_pr11.png", "graph_summary_pr11.txt"])

    def test_sibling_prs_get_their_report(self):
        written = vg.visualize(vf.legacy_graph(sibling=True), 11, self.out)
        self.assertIn("related_pr_selection_pr11.json", self.names(written))
        self.assertIn("related_pr_selection_pr11.txt", self.names(written))

    def test_a_long_layer_still_draws(self):
        written = vg.visualize(vf.legacy_graph(n_files=200, n_commits=3), 11, self.out, max_row_nodes=10)
        with open(os.path.join(self.out, "graph_summary_pr11.txt"), encoding="utf-8") as handle:
            self.assertIn("F199", handle.read())
        self.assertIn("graph_full_pr11.png", self.names(written))

    def test_main_reads_a_pickle_and_finds_the_pr_number_in_it(self):
        path = os.path.join(self.out, "graph.pkl")
        with open(path, "wb") as handle:
            pickle.dump(vf.code_graph(), handle)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = vg.main(["--from-pickle", path, "--output-dir", self.out, "--max-methods", "1"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "graph_full_pr7.png")))
        self.assertIn("PR #7 in apache/kafka", printed.getvalue())


class LoadingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "PR_7.pkl")
        with open(self.path, "wb") as handle:
            pickle.dump(vf.code_graph(), handle)
        with open(self.path, "rb") as handle:
            self.sha = hashlib.sha256(handle.read()).hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def test_an_index_row_leads_to_its_pickle(self):
        row = {"pr_number": 7, "pickle_path": self.path, "pickle_sha256": self.sha}
        self.assertTrue(vg.is_index_row(row))
        self.assertFalse(vg.is_index_row(vf.code_graph()))
        graph, source = vg.graph_from_index_row(row, "db.Hetero_Graphs_apache_kafka")
        self.assertEqual(graph["pr_number"], 7)
        self.assertIn("index row", source)

    def test_a_changed_pickle_is_refused(self):
        row = {"pr_number": 7, "pickle_path": self.path, "pickle_sha256": "0" * 64}
        with self.assertRaises(vg.LoadError):
            vg.graph_from_index_row(row, "db.coll")

    def test_a_missing_pickle_is_refused(self):
        row = {"pr_number": 7, "pickle_path": os.path.join(self.tmp.name, "gone.pkl")}
        with self.assertRaisesRegex(vg.LoadError, "not on this machine"):
            vg.graph_from_index_row(row, "db.coll")

    def test_a_fresh_build_keeps_prism_databases_read_only(self):
        def args(**changes):
            base = dict(db_name="prism_kafka_test", work_db_name=None, code_nodes=False, n_similar_prs=1,
                        similar_pr_mode="same_author_recent")
            return argparse.Namespace(**{**base, **changes})

        with self.assertRaisesRegex(vg.LoadError, "--work-db-name"):
            vg._check_read_only(args())                                  # the author index would go to prism_*
        vg._check_read_only(args(work_db_name="prrisk_study"))
        vg._check_read_only(args(db_name="prrisk_kafka"))
        vg._check_read_only(args(n_similar_prs=0))                       # no sibling PRs: no write
        vg._check_read_only(args(similar_pr_mode="author_overlap_recent"))
        vg._check_read_only(args(code_nodes=True))

    def test_building_needs_the_database_and_the_pr(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            vg.parse_args(["--pr-number", "5"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            vg.parse_args(["--from-pickle", self.path, "--from-mongo"])

    def test_the_pr_number_can_come_from_the_file_name(self):
        args = vg.parse_args(["--from-pickle", self.path])
        self.assertEqual(vg.pr_number_of(args, {}), 7)
        self.assertEqual(vg.pr_number_of(args, {"pr_number": 9}), 9)
        args = vg.parse_args(["--from-pickle", os.path.join(self.tmp.name, "graph.pkl")])
        with self.assertRaises(vg.LoadError):
            vg.pr_number_of(args, {})


if __name__ == "__main__":
    unittest.main()
