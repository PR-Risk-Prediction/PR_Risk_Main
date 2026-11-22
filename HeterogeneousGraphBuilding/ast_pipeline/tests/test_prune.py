"""Which methods a change is attributed to, and what structure is kept."""

from __future__ import annotations

import unittest

from ast_pipeline.diff import EditAction

from .helpers import run


class MethodIdentity(unittest.TestCase):
    """Methods are told apart by declaration, not by bare name."""

    def test_edits_to_two_overloads_give_two_methods(self):
        before = (
            "class A {\n"
            "  int bar(int x) { return x; }\n"
            "  int bar(String s) { if (s == null) { return 0; } return s.length(); }\n"
            "}\n"
        )
        after = before.replace("return x;", "return x + 1;").replace("return 0;", "return 1;")
        methods = run(before, after).pruned.methods
        self.assertEqual([m.name for m in methods], ["A.bar(int)", "A.bar(String)"])
        self.assertEqual([m.span.start_line for m in methods], [2, 3])

    def test_a_new_overload_is_added_not_modified(self):
        before = "class A {\n  int bar(int x) { return x; }\n}\n"
        after = (
            "class A {\n"
            "  int bar(int x) { return x; }\n"
            "  int bar(String s) { return s.length(); }\n"
            "}\n"
        )
        methods = run(before, after).pruned.methods
        self.assertEqual([(m.name, m.change_kind) for m in methods], [("A.bar(String)", "added")])

    def test_constructors_are_separate(self):
        before = "class A {\n  A() { x = 1; }\n  A(int v) { x = v; }\n}\n"
        after = "class A {\n  A() { x = 2; }\n  A(int v) { x = v + 1; }\n}\n"
        names = [m.name for m in run(before, after).pruned.methods]
        self.assertEqual(names, ["A.A()", "A.A(int)"])

    def test_rename_plus_deletion_is_one_renamed_method(self):
        before = "class A {\n  int foo(int n) {\n    g(1);\n    g(2);\n    return n;\n  }\n}\n"
        after = "class A {\n  int baz(int n) {\n    g(1);\n    return n;\n  }\n}\n"
        methods = run(before, after).pruned.methods
        self.assertEqual([(m.name, m.change_kind) for m in methods], [("A.baz(int)", "renamed")])


class DeletedStructure(unittest.TestCase):
    def test_a_deleted_statement_keeps_its_block_and_method_above_it(self):
        before = "class A {\n  int f(int n) {\n    g(1);\n    g(2);\n    return n;\n  }\n}\n"
        after = "class A {\n  int f(int n) {\n    g(1);\n    return n;\n  }\n}\n"
        (method,) = run(before, after).pruned.methods
        kinds = [n.kind for n in method.nodes]
        self.assertIn("method_declaration", kinds)
        self.assertIn("block", kinds)

        orphans = [n.kind for n in method.nodes if n.parent < 0]
        self.assertEqual(orphans, ["method_declaration"])

        deleted_root = next(
            n for n in method.nodes
            if n.kind == "expression_statement" and n.action is EditAction.DELETED
        )
        self.assertEqual(method.nodes[deleted_root.parent].kind, "block")


if __name__ == "__main__":
    unittest.main()
