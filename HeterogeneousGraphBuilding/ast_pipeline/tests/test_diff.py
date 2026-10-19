"""What the differ can and cannot see."""

from __future__ import annotations

import unittest
from unittest import mock

from ast_pipeline import diff as diff_module

from .helpers import in_method, run


class OneTokenEdits(unittest.TestCase):
    """
    Edits that live entirely in an anonymous token.

    tree-sitter does not make operators or keywords into named nodes, so these
    were invisible: the subtree hashed the same, matched as unchanged, and the
    PR produced no method node at all. Found in real Kafka PRs as well as here.
    """

    CASES = [
        ("less than to less or equal",
         in_method("    for (int i = 0; i < n; i++) { g(i); }"),
         in_method("    for (int i = 0; i <= n; i++) { g(i); }")),
        ("equals to not equals",
         in_method("    if (o == null) { g(0); }"),
         in_method("    if (o != null) { g(0); }")),
        ("increment to decrement",
         in_method("    for (int i = 0; i < n; i++) { g(i); }"),
         in_method("    for (int i = 0; i < n; i--) { g(i); }")),
        ("and to or",
         in_method("    if (n > 0 && o != null) { g(0); }"),
         in_method("    if (n > 0 || o != null) { g(0); }")),
        ("private to public",
         "class A {\n  private int f() { return 0; }\n}\n",
         "class A {\n  public int f() { return 0; }\n}\n"),
        ("int to long",
         "class A {\n  void f() { int x = 0; g(x); }\n}\n",
         "class A {\n  void f() { long x = 0; g(x); }\n}\n"),
    ]

    def test_each_edit_is_one_update_and_flags_the_method(self):
        for label, before, after in self.CASES:
            with self.subTest(label):
                result = run(before, after)
                self.assertEqual(result.diff.n_updated, 1)
                self.assertEqual(result.diff.n_inserted + result.diff.n_deleted, 0)
                self.assertEqual([m.name for m in result.pruned.methods], ["A.f()"]
                                 if "f()" in before else ["A.f(int, Object)"])


class NoFalseChanges(unittest.TestCase):
    def test_identical_code(self):
        result = run(in_method("    g(1);"), in_method("    g(1);"))
        self.assertEqual(result.diff.n_changed, 0)
        self.assertEqual(result.pruned.methods, [])

    def test_whitespace_only(self):
        result = run(in_method("    g(1);"), in_method("        g(1)  ;"))
        self.assertEqual(result.diff.n_changed, 0)

    def test_adding_an_argument_does_not_update_the_argument_list(self):
        # Delimiters such as ',' are left out of hashes and labels on purpose.
        result = run(in_method("    g(1);"), in_method("    g(1, 2);"))
        self.assertEqual(result.diff.n_inserted, 1)
        self.assertEqual(result.diff.n_updated, 0)


class StatementOrder(unittest.TestCase):
    def test_swapping_two_statements_is_a_move(self):
        result = run(
            in_method("    Object x = o.toString();\n    if (o == null) { return -1; }"),
            in_method("    if (o == null) { return -1; }\n    Object x = o.toString();"),
        )
        self.assertEqual(result.diff.n_moved, 1)
        self.assertEqual(len(result.pruned.methods), 1)

    def test_wrapping_in_a_new_if_leaves_the_wrapped_statements_unchanged(self):
        # Deliberate: the inserted `if` is the change, and the statements are
        # its context. Calling them moved would misdescribe the edit.
        result = run(
            in_method("    g(1);\n    g(2);"),
            in_method("    if (n > 0) {\n    g(1);\n    g(2);\n    }"),
        )
        self.assertEqual(result.diff.n_moved, 0)
        self.assertGreater(result.diff.n_inserted, 0)
        self.assertEqual(len(result.pruned.methods), 1)


class LargeFiles(unittest.TestCase):
    def test_skipping_bottom_up_is_flagged_and_carried(self):
        before = "class A {\n  int f(int n) { return n * 3; }\n  int g() { return 1; }\n}\n"
        after = before.replace("n * 3", "n * 4")
        with mock.patch.object(diff_module, "MAX_NODES_FOR_BOTTOM_UP", 5):
            result = run(before, after)
        self.assertTrue(result.diff.degraded)
        self.assertTrue(result.pruned.degraded)
        self.assertTrue(all(m.diff_degraded for m in result.nodes.methods))

    def test_small_files_are_not_flagged(self):
        result = run(in_method("    g(1);"), in_method("    g(2);"))
        self.assertFalse(result.diff.degraded)


if __name__ == "__main__":
    unittest.main()
