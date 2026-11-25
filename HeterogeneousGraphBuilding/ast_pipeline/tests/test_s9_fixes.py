"""
The AST pipeline fixes made before the S9 build (docs/studies/S9_BUILD_PLAN.md, Phase 1).

Each class covers one defect found while planning S9. The invariants checked on every fixture: no
node is emitted twice in a file, and each method's retained nodes form a single tree.
"""

from __future__ import annotations

import unittest

from ast_pipeline.nodes import HISTOGRAM_KINDS
from ast_pipeline.parse import JavaParser, VocabularyMismatch, check_vocabulary, load_default_vocabulary
from ast_pipeline.versions import VersionMismatch, check_pinned_versions

from .helpers import PARSER, run

LIZARD_COLUMNS = ("cyclomatic_before", "cyclomatic_after", "nloc_before", "nloc_after",
                  "token_count_before", "token_count_after", "n_params_before", "n_params_after")


def node_key(node):
    return ("after", node.after_index) if node.after_index is not None else ("before", node.before_index)


class Invariants:
    def assert_invariants(self, result):
        seen = set()
        for method in result.pruned.methods:
            roots = 0
            for node in method.nodes:
                key = node_key(node)
                self.assertNotIn(key, seen, f"{key} emitted twice ({method.name})")
                seen.add(key)
                if node.parent == -1:
                    roots += 1
                else:
                    self.assertTrue(0 <= node.parent < len(method.nodes))
            if method.nodes:
                self.assertEqual(roots, 1, f"{method.name} is not one tree")
        self.assertEqual(sum(len(m.nodes) for m in result.pruned.methods), len(result.nodes.ast_nodes))


ONE_CLASS = "class A {\n  int f() { return 1; }\n}\n"
TWO_CLASSES = ONE_CLASS + (
    "class B {\n"
    "  int g(int x) { return x + 1; }\n"
    "  void h() { g(2); }\n"
    "}\n"
)


class NoDuplicateNodes(Invariants, unittest.TestCase):
    def test_an_inserted_class_gives_each_method_its_own_nodes(self):
        result = run(ONE_CLASS, TWO_CLASSES)
        self.assert_invariants(result)
        names = sorted(m.name for m in result.pruned.methods)
        self.assertEqual(names, ["<file-scope>", "B.g(int)", "B.h()"])
        scope = next(m for m in result.pruned.methods if m.is_file_scope)
        self.assertNotIn("method_declaration", {n.kind for n in scope.nodes})

    def test_a_deleted_class_gives_each_method_its_own_nodes(self):
        result = run(TWO_CLASSES, ONE_CLASS)
        self.assert_invariants(result)
        self.assertEqual(sum(1 for m in result.pruned.methods if not m.is_file_scope), 2)

    def test_an_unchanged_anonymous_class_is_absorbed(self):
        before = ("class A {\n  void f() {\n"
                  "    Runnable r = new Runnable() { public void run() { go(); } };\n"
                  "    int x = 1;\n  }\n}\n")
        after = ("class A {\n  void f() {\n    int x = 1;\n"
                 "    Runnable r = new Runnable() { public void run() { go(); } };\n  }\n}\n")
        result = run(before, after)
        self.assert_invariants(result)
        self.assertFalse(any(m.name.endswith("run()") for m in result.pruned.methods))

    def test_an_edited_anonymous_class_is_its_own_method(self):
        before = ("class A {\n  void f() {\n    int x = 1;\n"
                  "    Runnable r = new Runnable() { public void run() { go(); } };\n  }\n}\n")
        after = before.replace("go()", "stop()").replace("int x = 1", "int x = 2")
        result = run(before, after)
        self.assert_invariants(result)
        names = sorted(m.name for m in result.pruned.methods)
        self.assertEqual(len(names), 2)
        self.assertTrue(any(n.endswith("run()") for n in names))


FIELD_AND_METHOD = (
    "class A {\n"
    "  int x = 1;\n"
    "  int big(int n) {\n"
    "    if (n > 0) { for (int i = 0; i < n; i++) { n--; } }\n"
    "    return n;\n"
    "  }\n"
    "}\n"
)


class FileScopeMeasurements(Invariants, unittest.TestCase):
    def scope(self, before, after):
        result = run(before, after)
        self.assert_invariants(result)
        return next(m for m in result.nodes.methods if m.is_file_scope)

    def test_the_file_scope_gets_no_lizard_numbers(self):
        scope = self.scope(FIELD_AND_METHOD, FIELD_AND_METHOD.replace("x = 1", "x = 2"))
        for column in LIZARD_COLUMNS:
            self.assertEqual(scope.measurements[column], 0.0, column)
        self.assertEqual(scope.measurements["is_file_scope"], 1.0)

    def test_nesting_inside_methods_does_not_move_the_file_scope_depth(self):
        flat = self.scope(FIELD_AND_METHOD, FIELD_AND_METHOD.replace("x = 1", "x = 2"))
        nested_source = FIELD_AND_METHOD.replace("{ n--; }", "{ if (n > 1) { if (n > 2) { n--; } } }")
        nested = self.scope(nested_source, nested_source.replace("x = 1", "x = 2"))
        self.assertEqual(flat.measurements["max_depth_after"], nested.measurements["max_depth_after"])


class RelativeChurn(unittest.TestCase):
    def test_an_added_method_is_one(self):
        before = "class A {\n  int f() { return 1; }\n}\n"
        after = "class A {\n  int f() { return 1; }\n  int g(int y) { return y * 2; }\n}\n"
        (method,) = run(before, after).nodes.methods
        self.assertEqual(method.change_kind, "added")
        self.assertEqual(method.measurements["rel_churn"], 1.0)

    def test_a_deleted_method_is_one(self):
        before = "class A {\n  int f() { return 1; }\n  int g(int y) { return y * 2; }\n}\n"
        after = "class A {\n  int f() { return 1; }\n}\n"
        (method,) = run(before, after).nodes.methods
        self.assertEqual(method.change_kind, "deleted")
        self.assertEqual(method.measurements["rel_churn"], 1.0)

    def test_a_one_token_edit_is_small(self):
        (method,) = run(FIELD_AND_METHOD, FIELD_AND_METHOD.replace("n > 0", "n >= 0")).nodes.methods
        self.assertGreater(method.measurements["rel_churn"], 0.0)
        self.assertLess(method.measurements["rel_churn"], 0.2)


class LeafFlag(unittest.TestCase):
    def test_a_leaf_has_no_named_children(self):
        result = run(FIELD_AND_METHOD, FIELD_AND_METHOD.replace("return n;", "return;"))
        nodes = [n for m in result.pruned.methods for n in m.nodes]
        self.assertTrue(nodes)
        for node in nodes:
            self.assertEqual(node.is_leaf, node.n_children == 0, node.kind)


class HistogramAndTokens(unittest.TestCase):
    def test_every_histogram_kind_is_a_grammar_kind(self):
        kinds = set(PARSER.vocabulary.kinds)
        for slot, names in HISTOGRAM_KINDS.items():
            for name in names:
                self.assertIn(name, kinds, f"{slot}: {name}")

    def test_a_switch_statement_is_counted(self):
        source = ("class A {\n  int f(int k) {\n"
                  "    switch (k) { case 1: return 1; default: return 0; }\n  }\n}\n")
        (method,) = run(None, source).nodes.methods
        self.assertEqual(method.measurements["n_switch"], 1.0)

    def test_varargs_types_are_tokenised(self):
        source = "class A {\n  void log(String format, Object... args) { }\n}\n"
        (method,) = run(None, source).nodes.methods
        self.assertEqual(method.name_tokens, ["log"])
        self.assertEqual(method.type_tokens, ["string", "object"])
        self.assertEqual(method.identity_tokens, ["log", "string", "object"])


class ParseFailureZeroes(unittest.TestCase):
    def test_measurements_are_zero_except_the_flags(self):
        good = "class A {\n  int f(int n) { return n; }\n}\n"
        broken = ("class A {\n  int f(int n) { return n + 1; }\n"
                  + "  @@@ %%% ### !!! ??? &&& ^^^ ~~~ ;;; ))) ((( }}} {{{ \n" * 40 + "}\n")
        result = run(good, broken)
        self.assertTrue(result.nodes.methods)
        for record in result.nodes.methods:
            for name, value in record.measurements.items():
                if name == "is_file_scope":
                    continue
                self.assertEqual(value, 0.0, name)


class Comments(unittest.TestCase):
    def test_a_comment_only_edit_changes_no_method(self):
        before = "class A {\n  int f() {\n    // first\n    return 1;\n  }\n}\n"
        result = run(before, before.replace("first", "second"))
        self.assertEqual(result.pruned.methods, [])

    def test_a_javadoc_only_edit_changes_nothing(self):
        before = "/** Old. */\nclass A {\n  int f() { return 1; }\n}\n"
        result = run(before, before.replace("Old.", "New."))
        self.assertEqual(result.pruned.methods, [])


class RenamedClass(unittest.TestCase):
    def test_a_class_rename_does_not_rename_its_methods(self):
        before = "class A {\n  int f() { return 1; }\n}\n"
        after = "class B {\n  int f() { return 2; }\n}\n"
        methods = [m for m in run(before, after).pruned.methods if not m.is_file_scope]
        self.assertEqual([m.change_kind for m in methods], ["modified"])


class Versions(unittest.TestCase):
    def test_a_mismatch_raises_in_strict_mode(self):
        with self.assertRaises(VersionMismatch):
            check_pinned_versions(["lizard"], strict=True, pins={"lizard": "0.0.1"})

    def test_versions_are_reported_without_strict(self):
        found = check_pinned_versions(["lizard"], strict=False, pins={"lizard": "0.0.1"})
        self.assertIn("lizard", found)


class _OtherAbi:
    """The installed grammar, reporting a different ABI version."""

    def __init__(self, language):
        self._language = language
        self.abi_version = language.abi_version + 1

    def __getattr__(self, name):
        return getattr(self._language, name)


class StrictVocabulary(unittest.TestCase):
    def test_the_committed_vocabulary_matches_the_grammar(self):
        self.assertEqual(check_vocabulary(PARSER.vocabulary, PARSER.language), [])
        JavaParser(strict=True)

    def test_a_different_abi_is_reported_and_raises_in_strict_mode(self):
        other = _OtherAbi(PARSER.language)
        self.assertTrue(check_vocabulary(PARSER.vocabulary, other))
        with self.assertRaises(VocabularyMismatch):
            load_default_vocabulary(other, strict=True)


if __name__ == "__main__":
    unittest.main()
