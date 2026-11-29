"""What the visualizer decides to draw, checked on hand-made graphs (graph_view.py)."""

from __future__ import annotations

import unittest

import numpy as np

import viz_fixtures as vf  # noqa: F401  (sets sys.path first)
import graph_view as gv
import graph_schema as gs


class ReadingTest(unittest.TestCase):
    def test_edge_stores_read_tuple_keys_and_mongo_string_keys(self):
        graph = vf.code_graph()
        as_strings = {("_".join(k) if isinstance(k, tuple) else k): v for k, v in graph.items()}
        self.assertEqual(set(gv.edge_stores(as_strings)), {k for k in graph if isinstance(k, tuple)})
        self.assertEqual(gv.edge_stores(as_strings)[("method", "rev_in_method", "ast")].shape, (2, 11))

    def test_node_count_without_num_nodes_and_with_one_flat_row(self):
        self.assertEqual(gv.node_count({"author": {"x": np.zeros(8)}}, "author"), 1)
        self.assertEqual(gv.node_count({"file": {"x": np.zeros((4, 10))}}, "file"), 4)
        self.assertEqual(gv.node_count({}, "method"), 0)

    def test_labels(self):
        graph = vf.code_graph()
        fx = gv.facts(graph)
        self.assertEqual(gv.label_of(graph, fx, "pr", 0), "PR #7")
        self.assertEqual(gv.label_of(graph, fx, "commit", 1), "bbbbbbb")
        self.assertEqual(gv.label_of(graph, fx, "file", 1), "B.java")
        self.assertEqual(gv.label_of(graph, fx, "author", 0), "alice")
        self.assertEqual(gv.label_of(graph, fx, "method", 0), "run()")
        self.assertEqual(gv.label_of(graph, fx, "method", 2), "file scope")
        legacy = vf.legacy_graph()
        self.assertEqual(gv.label_of(legacy, gv.facts(legacy), "commit", 1), "C1")

    def test_change_kinds_actions_and_tokens(self):
        graph = vf.code_graph()
        self.assertEqual([gv.change_kind(graph, m) for m in range(3)], vf.METHOD_KINDS)
        self.assertEqual(gv.ast_actions(graph), [row[3] for row in vf.AST_ROWS])
        self.assertEqual(gv.node_tokens(graph, "ast", 3), ["do", "work"])
        self.assertEqual(gv.readable_tokens(["t:int", "<string_literal>", "x"]), "int x")
        self.assertEqual(gv.method_lines(graph, 0), "old 10-18, new 10-20")
        self.assertEqual(gv.method_lines(graph, 1), "new 30-35")

    def test_kind_names_need_the_vocabulary_the_graph_was_built_with(self):
        graph = vf.code_graph()
        names, why = gv.kind_names(graph)
        self.assertEqual(why, "")
        self.assertEqual(names[vf.kind_id("if_statement")], "if_statement")
        graph["build"]["kind_vocabulary_digest"] = "something else"
        names, why = gv.kind_names(graph)
        self.assertIsNone(names)
        self.assertIn("kind vocabulary", why)
        self.assertEqual(gv.kind_of(graph, 0, None), f"kind {vf.kind_id('method_declaration')}")

    def test_legacy_column_names_match_the_encoders(self):
        from node_encoders import AuthorNodeEncoder, PRNodeEncoder

        self.assertEqual(list(gv.LEGACY_COLUMNS["pr"]), list(PRNodeEncoder.ML_FEATURES))
        self.assertEqual(list(gv.LEGACY_COLUMNS["author"]), list(AuthorNodeEncoder.ML_FEATURES) + ["commit_count_in_pr"])
        for t in ("pr", "commit", "file", "author"):
            self.assertEqual(len(gv.LEGACY_COLUMNS[t]), gs.NODE_WIDTHS[t], t)

    def test_named_features_leave_embeddings_out(self):
        graph = vf.legacy_graph()
        graph["file"]["x"] = np.zeros((4, 778), dtype=np.float32)
        self.assertEqual(len(gv.named_features(graph, "file", 0)), 10)
        self.assertTrue(gv.feature_line(graph, "file", 0).endswith("then 768 embedding values"))

    def test_wrap_label(self):
        self.assertEqual(gv.wrap_label("StoreChangelogReaderTest.java", 16, 3), "StoreChangelog\nReaderTest.java")
        self.assertEqual(gv.wrap_label("short", 16), "short")
        wrapped = gv.wrap_label("AVeryLongNameThatKeepsGoingAndGoingForever", 10, 2)
        self.assertEqual(len(wrapped.split("\n")), 2)
        self.assertTrue(wrapped.endswith("…"))


class PlaceTest(unittest.TestCase):
    def test_crowded_nodes_spread_evenly_around_their_wish(self):
        self.assertEqual(gv._place([0.0, 0.0, 0.0], [0.0, 1.0, 1.0]), [-1.0, 0.0, 1.0])

    def test_nodes_with_room_stay_where_they_want(self):
        self.assertEqual(gv._place([0.0, 5.0, 10.0], [0.0, 1.0, 1.0]), [0.0, 5.0, 10.0])

    def test_order_and_gap_are_kept(self):
        xs = gv._place([3.0, 0.0, 0.5, 7.0], [0.0, 2.0, 1.0, 1.0])
        self.assertTrue(all(b - a >= g - 1e-9 for a, b, g in zip(xs, xs[1:], [2.0, 1.0, 1.0])))


class OverviewTest(unittest.TestCase):
    def check_layout(self, ov):
        for r, row in enumerate(ov.rows):
            xs = sorted(ov.pos[k][0] for k in row)
            gap = gv.TOP_GAP if row[0][0] in ("pr", "author") else gv.GAP
            self.assertTrue(all(b - a >= gap - 1e-9 for a, b in zip(xs, xs[1:])), ov.row_names[r])
            self.assertEqual({ov.pos[k][1] for k in row}, {float(len(ov.rows) - 1 - r)})
        for e in ov.edges:
            self.assertIn(e.src, ov.nodes)
            self.assertIn(e.dst, ov.nodes)

    def test_code_graph_layers(self):
        ov = gv.overview(vf.code_graph())
        self.assertEqual(ov.row_names, ["PR and authors", "commits", "files", "methods"])
        self.assertEqual(ov.shown, {"pr": 1, "commit": 3, "file": 3, "author": 2, "method": 3})
        self.assertNotIn("ast", {k[0] for k in ov.nodes})
        self.assertEqual({e.relation for e in ov.edges}, set(gv.OVERVIEW_EDGES) - {("pr", "similar_to", "pr")})
        self.assertEqual(ov.file_file_edges, 2)
        self.assertEqual(ov.nodes[("author", 0)].border, gv.TYPE_COLOURS["pr"])      # alice opened the PR
        self.assertEqual(ov.nodes[("file", 1)].border, gv.CHANGE_COLOURS["renamed"])
        self.assertEqual(ov.nodes[("method", 1)].border, gv.CHANGE_COLOURS["added"])
        self.check_layout(ov)

    def test_long_layers_keep_the_rest_as_one_node_with_its_edges(self):
        ov = gv.overview(vf.legacy_graph(n_files=40, n_commits=2), max_row_nodes=10)
        self.assertEqual(ov.shown["file"], 10)
        rest = ov.nodes[("file", -1)]
        self.assertEqual((rest.hidden, rest.label), (30, "+30 files"))
        counts = sorted(e.count for e in ov.edges if e.src == ("file", -1))
        self.assertEqual(counts, [15, 15])
        self.assertEqual(ov.notes, ["30 of 40 files are drawn as one '+N' node per PR"])
        self.check_layout(ov)
        files = sorted(ov.rows[2], key=lambda k: ov.pos[k][0])
        self.assertEqual(files[-1], ("file", -1))                                   # it closes the layer

    def test_methods_of_a_file_not_drawn_are_not_drawn(self):
        ov = gv.overview(vf.code_graph(), max_row_nodes=1)
        self.assertIn(("file", 0), ov.nodes)                                        # the file with most methods
        self.assertIn(("method", 0), ov.nodes)                                      # its largest method
        self.assertEqual(ov.nodes[("method", -1)].hidden, 2)
        targets = {e.dst for e in ov.edges if e.src == ("method", -1)}
        self.assertEqual(targets, {("file", 0), ("file", -1)})

    def test_a_sibling_pr_gets_its_own_group(self):
        ov = gv.overview(vf.legacy_graph(sibling=True))
        for row in ov.rows:
            left = [ov.pos[k][0] for k in row if ov.nodes[k].owner == 0]
            right = [ov.pos[k][0] for k in row if ov.nodes[k].owner == 1]
            self.assertGreaterEqual(min(right) - max(left), gv.GROUP_GAP - 1e-9)
        self.assertEqual(sum(1 for e in ov.edges if e.relation == ("pr", "similar_to", "pr")), 1)
        self.check_layout(ov)

    def test_people_view(self):
        ov = gv.overview(vf.code_graph(), types=("pr", "author", "commit"))
        self.assertEqual(ov.row_names, ["PR and authors", "commits"])
        self.check_layout(ov)


class TreeTest(unittest.TestCase):
    def setUp(self):
        self.graph = vf.code_graph()
        self.trees = gv.method_trees(self.graph)

    def test_trees_follow_child_of_in_sibling_order(self):
        self.assertEqual(self.trees[0].roots, [0])
        self.assertEqual(self.trees[0].children[1], [2, 4])
        self.assertEqual(self.trees[1].children[5], [6, 7])
        self.assertEqual(self.trees[2].roots, [8, 9])                               # the file scope
        self.assertEqual(self.trees[0].preorder(), [0, 1, 2, 3, 4])

    def test_tidy_positions(self):
        pos = gv.tree_positions(self.trees[0], [0, 1, 2, 3, 4])
        self.assertEqual(pos, {3: (0.0, -3.0), 2: (0.0, -2.0), 4: (1.0, -2.0), 1: (0.5, -1.0), 0: (0.5, 0.0)})
        two = gv.tree_positions(self.trees[2], [8, 9, 10])
        self.assertEqual(two, {8: (0.0, 0.0), 10: (2.0, -1.0), 9: (2.0, 0.0)})

    def test_a_small_tree_is_drawn_whole(self):
        actions = gv.ast_actions(self.graph)
        self.assertEqual(gv.visible_tree(self.trees[0], actions, 10), ([0, 1, 2, 3, 4], {}))

    def test_unchanged_parts_fold_first(self):
        # 0 -> 1 -> (3 -> 5, 6), 4 is unchanged; 0 -> 2 -> 7 is inserted
        tree = gv.MethodTree(0, list(range(8)), {1: 0, 3: 1, 4: 1, 5: 3, 6: 3, 2: 0, 7: 2},
                             {0: [1, 2], 1: [3, 4], 3: [5, 6], 2: [7]}, [0])
        actions = ["unchanged"] * 8
        actions[2] = actions[7] = "inserted"
        self.assertEqual(gv.visible_tree(tree, actions, 4), ([0, 2, 7], {0: 5}))

    def test_then_deep_levels_are_cut(self):
        chain = gv.MethodTree(0, list(range(10)), {i: i - 1 for i in range(1, 10)},
                              {i: [i + 1] for i in range(9)}, [0])
        self.assertEqual(gv.visible_tree(chain, ["inserted"] * 10, 4), ([0, 1, 2, 3], {3: 6}))

    def test_methods_to_draw(self):
        fx = gv.facts(self.graph)
        self.assertEqual(gv.methods_to_draw(self.graph, fx, limit=2), [0, 1])          # most changed first
        self.assertEqual(gv.methods_to_draw(self.graph, fx, ["HELPER"]), [1])
        self.assertEqual(gv.methods_to_draw(self.graph, fx, ["no such"]), [])

    def test_tree_label(self):
        names, _ = gv.kind_names(self.graph)
        self.assertEqual(gv.tree_label(self.graph, 3, names), "id\ndo work")
        self.assertEqual(gv.tree_label(self.graph, 2, names), "expr stmt")


class SummaryTest(unittest.TestCase):
    def test_summary_of_a_code_graph(self):
        text = gv.summary_text(vf.code_graph(), source="PR_7.pkl")
        for expected in ("PR #7 in apache/kafka, graph version 6.0-code-nodes", "read from PR_7.pkl",
                         "real change from base 1111111 to head 2222222: 3 files, 2 Java, 0 merge commits, 1 renames",
                         "src/main/B.java  (was src/main/OldB.java)", "modified, degraded",
                         '+       identifier  "do work"', "-     if_statement",
                         "~   variable_declarator", "F0 A.java: additions=5",
                         "M0 run(): cyclomatic_after=3, change_modified=1"):
            self.assertIn(expected, text)

    def test_the_line_budget_leaves_out_trees(self):
        text = gv.summary_text(vf.code_graph(), max_tree_lines=3)
        self.assertIn("2 of 3 trees are left out", text)
        self.assertIn("M0 A.run()", text)
        self.assertNotIn("M1 B.helper(int)  [", text)

    def test_summary_of_a_legacy_graph(self):
        text = gv.summary_text(vf.legacy_graph(sibling=True))
        self.assertIn("Sibling PRs (author_overlap_recent): #5", text)
        self.assertNotIn("Methods", text)


if __name__ == "__main__":
    unittest.main()
