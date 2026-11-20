"""Method and ast node records: measurements, flags and gating."""

from __future__ import annotations

import unittest

from .helpers import run

RISKY = """class A {
  int risky(int n) {
    for (int i = 0; i < n; i++) {
      if (i % 2 == 0) { try { g(i); } catch (Exception e) { throw new RuntimeException(e); } }
      while (n > 0) { n--; }
    }
    return n;
  }
}
"""

EXPECTED_COUNTS = {
    "n_if": 1.0, "n_loop": 2.0, "n_try": 1.0, "n_catch": 1.0,
    "n_throw": 1.0, "n_return": 1.0, "n_call": 1.0,
}


class KindHistogram(unittest.TestCase):
    """Counts cover the whole method, the same way for added and modified ones."""

    def counts(self, record):
        return {k: record.measurements[k] for k in EXPECTED_COUNTS}

    def test_a_method_in_an_added_file_is_counted(self):
        (method,) = run(None, RISKY).nodes.methods
        self.assertEqual(method.change_kind, "added")
        self.assertEqual(self.counts(method), EXPECTED_COUNTS)

    def test_a_modified_method_counts_the_whole_method(self):
        (method,) = run(RISKY, RISKY.replace("g(i)", "g(i + 1)")).nodes.methods
        self.assertEqual(self.counts(method), EXPECTED_COUNTS)


class LizardMatching(unittest.TestCase):
    """Complexity comes from the method's own lines, never from an overload."""

    def test_an_overload_gets_its_own_complexity(self):
        before = (
            "class A {\n"
            "  int bar(int x) {\n    return x;\n  }\n"
            "  int bar(String s) {\n"
            "    if (s == null) { return 0; }\n"
            "    if (s.isEmpty()) { return 1; }\n"
            "    return s.length();\n"
            "  }\n"
            "}\n"
        )
        (method,) = run(before, before.replace("return x;", "return x + 1;")).nodes.methods
        self.assertEqual(method.name, "A.bar(int)")
        self.assertEqual(method.measurements["cyclomatic_after"], 1.0)

    def test_a_one_line_overload_matches(self):
        before = (
            "class A {\n"
            "  int one(int x) { return x; }\n"
            "  int one(String s) { if (s == null) { return 0; } return 1; }\n"
            "}\n"
        )
        (method,) = run(before, before.replace("return x;", "return x + 1;")).nodes.methods
        self.assertEqual(method.measurements["cyclomatic_after"], 1.0)
        self.assertEqual(method.measurements["nloc_after"], 1.0)


class ParseFailure(unittest.TestCase):
    def test_over_the_error_budget_keeps_methods_and_drops_ast_nodes(self):
        good = "class A {\n  int f(int n) { return n; }\n}\n"
        broken = (
            "class A {\n  int f(int n) { return n + 1; }\n"
            + "  @@@ %%% ### !!! ??? &&& ^^^ ~~~ ;;; ))) ((( }}} {{{ \n" * 40
            + "}\n"
        )
        result = run(good, broken)
        self.assertFalse(result.pruned.parse_ok)
        self.assertEqual(result.nodes.ast_nodes, [])
        self.assertTrue(result.nodes.methods)
        self.assertTrue(all(m.measurements["parse_ok"] == 0.0 for m in result.nodes.methods))

    def test_a_clean_file_emits_ast_nodes(self):
        result = run(
            "class A {\n  int f(int n) { return n; }\n}\n",
            "class A {\n  int f(int n) { return n + 1; }\n}\n",
        )
        self.assertTrue(result.pruned.parse_ok)
        self.assertTrue(result.nodes.ast_nodes)


if __name__ == "__main__":
    unittest.main()
