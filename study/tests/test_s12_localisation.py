import sys
import unittest
from pathlib import Path

import numpy as np
import torch

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

from s12_localisation import (  # noqa: E402
    AST_COLUMNS,
    METHOD_COLUMNS,
    baseline_scores,
    damage_by_pr,
    gnn_scores,
    location_universe,
    make_explainer,
    rank_locations,
    ranking_metrics,
    result_rows,
    summarise,
)
from s12_replay import DamageLine  # noqa: E402


def graph_fixture():
    method_x = np.zeros((2, len(METHOD_COLUMNS)), dtype=np.float32)
    method_x[0, METHOD_COLUMNS.index("n_inserted")] = 2
    method_x[0, METHOD_COLUMNS.index("n_updated")] = 1
    ast_x = np.zeros((3, len(AST_COLUMNS)), dtype=np.float32)
    ast_x[0, AST_COLUMNS.index("action_inserted")] = 1
    ast_x[1, AST_COLUMNS.index("action_updated")] = 1
    ast_x[2, AST_COLUMNS.index("action_unchanged")] = 1
    return {
        "file": {"filenames": ["src/A.java"]},
        "method": {
            "x": method_x,
            "num_nodes": 2,
            "span": np.array([[2, 5, 10, 50], [7, 9, 60, 90]], dtype=np.int32),
            "file_index": np.array([0, 0]),
            "names": ["A.changed()", "A.old()"],
        },
        "ast": {
            "x": ast_x,
            "num_nodes": 3,
            "after_span": np.array([[3, 3, 20, 25], [4, 5, 26, 49], [8, 8, 70, 80]], dtype=np.int32),
            "file_index": np.array([0, 0, 0]),
        },
        ("ast", "in_method", "method"): {
            "edge_index": np.array([[0, 1, 2], [0, 0, 1]], dtype=np.int64),
        },
    }


class LocalisationUniverseTests(unittest.TestCase):
    def test_universe_keeps_changed_methods_and_changed_after_lines(self):
        targets = {("src/A.java", 3), ("src/A.java", 8), ("src/B.java", 1)}
        universe = location_universe(graph_fixture(), targets)
        self.assertEqual(len(universe.methods), 1)
        method_id = next(iter(universe.methods))
        self.assertIn(method_id, universe.method_targets)
        self.assertEqual(len(universe.all_method_targets), 2)
        self.assertEqual(set(universe.lines), {"src/A.java:2", "src/A.java:3", "src/A.java:4", "src/A.java:5"})
        self.assertEqual(universe.line_targets, {"src/A.java:3"})
        self.assertEqual(len(universe.all_line_targets), 3)

    def test_file_scope_is_line_only(self):
        graph = graph_fixture()
        graph["method"]["x"][1, METHOD_COLUMNS.index("n_inserted")] = 1
        graph["method"]["x"][1, METHOD_COLUMNS.index("is_file_scope")] = 1
        graph["ast"]["x"][2] = 0
        graph["ast"]["x"][2, AST_COLUMNS.index("action_inserted")] = 1
        universe = location_universe(graph, {("src/A.java", 8)})
        self.assertEqual(len(universe.methods), 1)
        self.assertEqual(universe.method_targets, set())
        self.assertEqual(universe.line_targets, {"src/A.java:8"})

    def test_empty_code_universe_is_valid_and_keeps_total_line_targets(self):
        graph = graph_fixture()
        graph["method"].update({
            "x": np.empty((0, len(METHOD_COLUMNS)), dtype=np.float32),
            "num_nodes": 0,
            "span": np.empty((0, 4), dtype=np.int32),
            "file_index": np.empty(0, dtype=np.int64),
            "names": [],
        })
        graph["ast"].update({
            "x": np.empty((0, len(AST_COLUMNS)), dtype=np.float32),
            "num_nodes": 0,
            "after_span": np.empty((0, 4), dtype=np.int32),
            "file_index": np.empty(0, dtype=np.int64),
        })
        graph[("ast", "in_method", "method")]["edge_index"] = np.empty((2, 0), dtype=np.int64)
        universe = location_universe(graph, {("src/A.java", 3)})
        self.assertEqual(universe.methods, {})
        self.assertEqual(universe.lines, {})
        self.assertEqual(universe.all_line_targets, {"src/A.java:3"})

    def test_damage_rows_are_deduplicated_across_fixes(self):
        def row(fix):
            return DamageLine(7, "test", "b", fix, "KAFKA-1", "src/A.java", 3,
                              "src/A.java", 3, 3, "hash")
        self.assertEqual(damage_by_pr([row("f1"), row("f2")]), {7: {("src/A.java", 3)}})

    def test_largest_scores_use_changed_counts_then_span(self):
        universe = location_universe(graph_fixture(), {("src/A.java", 3)})
        method_scores = baseline_scores(universe, "largest", 7, 42, "method")
        self.assertEqual(next(iter(method_scores.values())), (3, 4))
        line_scores = baseline_scores(universe, "largest", 7, 42, "line")
        self.assertEqual(line_scores["src/A.java:3"], (1, 3))

    def test_gnn_line_score_uses_max_covering_ast_mask(self):
        universe = location_universe(graph_fixture(), {("src/A.java", 3)})

        class Explanation:
            node_mask_dict = {
                "method": torch.tensor([[0.4], [0.9]]),
                "ast": torch.tensor([[0.2], [0.7], [0.8]]),
            }

        scores = gnn_scores(universe, Explanation())
        self.assertAlmostEqual(next(iter(scores["method"].values())), 0.4)
        self.assertAlmostEqual(scores["line"]["src/A.java:3"], 0.2)
        self.assertAlmostEqual(scores["line"]["src/A.java:4"], 0.7)


class LocalisationRankingTests(unittest.TestCase):
    def test_explainer_uses_a_separate_eval_mode_model(self):
        class Model(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.weight = torch.nn.Parameter(torch.ones(1))

        original = Model().eval()
        run = type("Run", (), {"model": original})()
        explainer = make_explainer(run, epochs=2, device=torch.device("cpu"))
        self.assertIsNot(explainer.model.model, original)
        self.assertFalse(explainer.model.training)
        self.assertFalse(explainer.model.model.training)
        self.assertFalse(original.training)
        with torch.no_grad():
            explainer.model.model.weight.zero_()
        self.assertEqual(float(original.weight.item()), 1.0)

    def test_ties_are_stable_and_not_source_order(self):
        first = rank_locations({"b": 1.0, "a": 1.0, "c": 1.0}, "largest", 9, 42, "line")
        second = rank_locations({"c": 1.0, "b": 1.0, "a": 1.0}, "largest", 9, 42, "line")
        self.assertEqual(first, second)
        self.assertEqual(set(first), {"a", "b", "c"})

    def test_metrics_use_first_target_and_zero_for_no_answer(self):
        self.assertEqual(ranking_metrics(["a", "b", "c"], {"b"}), (0, 1, 0.5))
        self.assertEqual(ranking_metrics([], {"b"}), (0, 0, 0.0))

    def test_uncovered_result_stays_in_denominator(self):
        universe = location_universe(graph_fixture(), {("src/A.java", 3)})
        rows = result_rows(7, 42, "gnnexplainer", universe, {"method": {}, "line": {}},
                           0.8, 0.5, 0, 1.2, "protocol", "failed")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["coverage"] == 0 and row["mrr"] == 0 for row in rows))
        self.assertEqual(rows[0]["error"], "failed")

    def test_summary_averages_seed_rows_within_pr(self):
        rows = []
        for pr, seed, value in ((1, 42, 1.0), (1, 43, 0.0), (2, 42, 1.0)):
            for level in ("method", "line"):
                rows.append({"pr_number": pr, "seed": seed, "ranker": "largest", "level": level,
                             "coverage": 1, "hit1": value, "hit3": value, "mrr": value,
                             "target_universe_coverage": 1})
        cohort = [{"pr_number": 1, "seed": 42, "status": "eligible", "reason": ""},
                  {"pr_number": 1, "seed": 43, "status": "eligible", "reason": ""},
                  {"pr_number": 2, "seed": 42, "status": "eligible", "reason": ""}]
        summary = summarise(rows, cohort, dry_run=True, epochs=2)
        self.assertAlmostEqual(summary["rankers"]["largest"]["method"]["mean_mrr"], 0.75)


if __name__ == "__main__":
    unittest.main()
