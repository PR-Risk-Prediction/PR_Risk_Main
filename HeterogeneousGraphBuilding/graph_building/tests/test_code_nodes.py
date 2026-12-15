"""The code-node module: one changed file to nodes, a PR's files to stored arrays (S9 Phase 3)."""

from __future__ import annotations

import unittest

import numpy as np

import support  # noqa: F401  (sets import paths)

from ast_pipeline.diff import EditAction
from ast_pipeline.nodes import EDIT_ACTIONS, METHOD_FEATURE_ORDER
from ast_pipeline.parse import JavaParser
from code_nodes import MissingSide, assemble_code_nodes, attach_code_nodes, code_nodes_for_file, flags_from_file_node
from graph_schema import (AST_COLUMNS, CODE_EDGE_TYPES, CODE_GRAPH_VERSION, EDIT_ACTIONS as SCHEMA_ACTIONS,
                          METHOD_COLUMNS, METHOD_MEASUREMENTS, NODE_WIDTHS, graph_digest, schema_digest)

PARSER = JavaParser(strict=True)

BEFORE = b"""class A {
  int x = 1;
  int f(int n) {
    if (n > 0) { return n; }
    return 0;
  }
  String name(java.util.List<String> parts) { return parts.get(0); }
}
"""
AFTER = BEFORE.replace(b"n > 0", b"n >= 0").replace(b"return parts.get(0);", b"return parts.get(1).trim();")
FLAGS = {"is_test": False, "is_config": False, "is_source": True}


def build(before=BEFORE, after=AFTER, status="modified", path="src/A.java", **kw):
    return code_nodes_for_file(before, after, path, status, FLAGS, PARSER, **kw)


class Schema(unittest.TestCase):
    def test_columns_follow_the_pipeline(self):
        self.assertEqual(tuple(METHOD_FEATURE_ORDER), METHOD_MEASUREMENTS)
        self.assertEqual(len(METHOD_COLUMNS), NODE_WIDTHS["method"])
        self.assertEqual(tuple(a.value for a in EDIT_ACTIONS), SCHEMA_ACTIONS)
        self.assertEqual(len(AST_COLUMNS), NODE_WIDTHS["ast"])
        self.assertEqual(len(schema_digest()), 12)

    def test_flags_come_from_the_file_node(self):
        row = np.zeros(10, dtype=np.float32)
        row[2] = 1.0
        self.assertEqual(flags_from_file_node(row), {"is_test": True, "is_config": False, "is_source": False})


class OneFile(unittest.TestCase):
    def test_the_same_bytes_give_the_same_nodes(self):
        a = assemble_code_nodes([(0, build())])
        b = assemble_code_nodes([(0, build())])
        self.assertEqual(graph_digest(a), graph_digest(b))

    def test_shapes_and_columns(self):
        f = build()
        m, a = len(f.method_names), len(f.ast_tokens)
        self.assertGreater(m, 0)
        self.assertGreater(a, 0)
        self.assertEqual(f.method_x.shape, (m, 39))
        self.assertEqual(f.ast_x.shape, (a, 10))
        modified = METHOD_COLUMNS.index("change_modified")
        self.assertTrue(np.all(f.method_x[:, modified] == 1.0))
        self.assertTrue(np.all(f.ast_x[:, :5].sum(axis=1) == 1.0))
        self.assertTrue(np.all(f.ast_kind > 0))

    def test_type_tokens_are_prefixed(self):
        f = build()
        name = next(t for n, t in zip(f.method_names, f.method_tokens) if "name(" in n)
        self.assertIn("name", name)
        self.assertIn("t:string", name)
        self.assertNotIn("string", name)

    def test_a_renamed_file_reads_its_old_path(self):
        f = build(status="renamed", path="src/B.java", old_path="src/A.java")
        self.assertEqual(f.path, "src/B.java")
        self.assertTrue(f.method_names)

    def test_a_removed_file_gives_deleted_methods(self):
        f = build(after=None, status="removed")
        deleted = METHOD_COLUMNS.index("change_deleted")
        self.assertTrue(np.all(f.method_x[:, deleted] == 1.0))
        self.assertTrue(np.all(f.ast_after_span[:, 0] == -1))
        self.assertTrue(np.all(f.ast_before_span[:, 0] >= 1))

    def test_an_added_file_has_methods_but_no_ast_nodes(self):
        f = build(before=None, status="added")
        self.assertTrue(f.method_names)
        self.assertEqual(f.ast_x.shape, (0, 10))

    def test_a_missing_side_is_reported(self):
        with self.assertRaises(MissingSide):
            build(before=None, status="modified")


class Assembled(unittest.TestCase):
    def setUp(self):
        self.files = [(0, build()), (2, build(before=None, status="added", path="src/C.java"))]
        self.code = assemble_code_nodes(self.files)

    def test_every_ast_node_has_one_method(self):
        n = self.code["ast"]["num_nodes"]
        src, dst = self.code[CODE_EDGE_TYPES[2]]["edge_index"]
        self.assertEqual(sorted(src.tolist()), list(range(n)))
        self.assertTrue(np.all(dst < self.code["method"]["num_nodes"]))

    def test_each_method_is_one_tree(self):
        n = self.code["ast"]["num_nodes"]
        child, parent = self.code[CODE_EDGE_TYPES[0]]["edge_index"]
        method_of = dict(zip(*self.code[CODE_EDGE_TYPES[2]]["edge_index"].tolist()))
        has_parent = set(child.tolist())
        roots = [i for i in range(n) if i not in has_parent]
        self.assertEqual(len(roots), len({method_of[i] for i in range(n)}))
        for c, p in zip(child.tolist(), parent.tolist()):
            self.assertEqual(method_of[c], method_of[p])

    def test_reverse_edges_are_transposes(self):
        for forward, reverse in ((0, 1), (2, 3), (4, 5)):
            f = self.code[CODE_EDGE_TYPES[forward]]["edge_index"]
            r = self.code[CODE_EDGE_TYPES[reverse]]["edge_index"]
            np.testing.assert_array_equal(f[::-1], r)

    def test_methods_point_at_their_file_node(self):
        src, dst = self.code[CODE_EDGE_TYPES[4]]["edge_index"]
        np.testing.assert_array_equal(dst, self.code["method"]["file_index"])
        self.assertEqual(set(dst.tolist()), {0, 2})

    def test_tokens_are_a_table_with_ragged_indices(self):
        method = self.code["method"]
        self.assertEqual(len(method["tok_ptr"]), method["num_nodes"] + 1)
        self.assertEqual(int(method["tok_ptr"][-1]), len(method["tok_idx"]))
        self.assertTrue(np.all(method["tok_idx"] < len(self.code["tokens"])))

    def test_no_java_gives_empty_stores_of_the_right_width(self):
        code = assemble_code_nodes([])
        self.assertEqual(code["method"]["x"].shape, (0, 39))
        self.assertEqual(code["ast"]["x"].shape, (0, 10))
        for edge in CODE_EDGE_TYPES:
            self.assertEqual(code[edge]["edge_index"].shape, (2, 0))


class Attach(unittest.TestCase):
    def graph(self, filenames, commits=1):
        return {"graph_version": "5.0", "pr": {"x": np.zeros((1, 13), np.float32), "num_nodes": 1},
                "commit": {"x": np.zeros((commits, 10), np.float32), "num_nodes": commits},
                "file": {"x": np.zeros((len(filenames), 10), np.float32), "num_nodes": len(filenames),
                         "filenames": filenames},
                "author": {"x": np.array([]), "num_nodes": 0}}

    def test_attach_checks_alignment_and_raises_the_version(self):
        from ast_pipeline.source_provider import ChangedFile
        changed = [ChangedFile("src/A.java", "modified", 1, 1)]
        graph = attach_code_nodes(self.graph(["src/A.java"]), assemble_code_nodes([(0, build())]), changed,
                                  ["c" * 40], {"note": "test"})
        self.assertEqual(graph["graph_version"], CODE_GRAPH_VERSION)
        self.assertEqual(graph["author"]["x"].shape, (0, 8))
        self.assertEqual(graph["commit"]["shas"], ["c" * 40])
        with self.assertRaises(ValueError):
            attach_code_nodes(self.graph(["other.java"]), assemble_code_nodes([]), changed, ["c" * 40], {})
        with self.assertRaises(ValueError):
            attach_code_nodes(self.graph(["src/A.java"], commits=2), assemble_code_nodes([]), changed, ["c" * 40], {})


if __name__ == "__main__":
    unittest.main()
