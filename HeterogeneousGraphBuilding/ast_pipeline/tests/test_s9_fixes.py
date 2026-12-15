"""
The AST pipeline fixes made before the S9 build (docs/studies/S9_BUILD_PLAN.md, Phase 1).

Each class covers one defect found while planning S9. The invariants checked on every fixture: no
node is emitted twice in a file, and each method's retained nodes form a single tree.
"""

from __future__ import annotations

import unittest

from ast_pipeline.diff import EditAction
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


class LiteralWhitespace(Invariants, unittest.TestCase):
    """
    Whitespace is layout between tokens and in comments, but part of the code inside a literal. The first
    full build showed that edits such as a space added to a log message were invisible (25 November 2026).
    """

    def changed(self, before, after):
        result = run(before, after)
        self.assert_invariants(result)
        return len(result.pruned.methods)

    def in_message(self, text):
        return 'class A {\n  String f() { return "a" + "%s"; }\n}\n' % text

    def test_a_space_inside_a_string_is_an_edit(self):
        for before, after in (("due to x", " due to x"), ("or", "or "), ("a b", "a  b"), ("x", "x ")):
            with self.subTest(before=before, after=after):
                self.assertEqual(self.changed(self.in_message(before), self.in_message(after)), 1)

    def test_an_edit_inside_a_string_updates_that_literal_only(self):
        result = run(self.in_message("due to x"), self.in_message(" due to x"))
        self.assertEqual((result.diff.n_updated, result.diff.n_inserted, result.diff.n_deleted), (1, 0, 0))

    def test_a_character_literal_that_becomes_a_space_is_an_edit(self):
        before = "class A {\n  char f() { return '.'; }\n}\n"
        self.assertEqual(self.changed(before, before.replace("'.'", "' '")), 1)

    def test_a_text_block_is_compared_as_written(self):
        before = 'class A {\n  String f() { return """\n      a\n      b""" ; }\n}\n'
        self.assertEqual(self.changed(before, before.replace("      b", "        b")), 1)
        self.assertEqual(self.changed(before, before), 0)

    def test_layout_is_still_not_an_edit(self):
        before = "class A {\n  public static final int f(int a, int b) {\n    return a + b;\n  }\n}\n"
        layouts = {
            "line break between modifiers": before.replace("public static final", "public\n  static   final"),
            "spaces around an operator": before.replace("a + b", "a  +  b"),
            "re-indented": before.replace("    return", "            return"),
            "line break in a parameter list": before.replace("int a, int b", "int a,\n      int b"),
        }
        for name, after in layouts.items():
            with self.subTest(layout=name):
                self.assertEqual(self.changed(before, after), 0)

    def test_a_re_indented_comment_is_still_not_an_edit(self):
        before = "class A {\n  int f() {\n    /* one\n     * two */\n    return 1;\n  }\n}\n"
        self.assertEqual(self.changed(before, before.replace("     * two", "           * two")), 0)


class SingleEdits(Invariants, unittest.TestCase):
    """One edit of every kind must give a changed method. (A mutation test of 4,292 edits in 130 real Kafka
    files, 25 November 2026, missed only whitespace in literals, which LiteralWhitespace covers.)"""

    CODE = """import java.util.List;
import java.util.Map;

class A {
  @Deprecated
  private static final long LIMIT = 10L;

  public int f(List<String> names, int n, boolean quiet) throws RuntimeException {
    String text = "some text";
    char c = 'x';
    if (n < 10 && !quiet) {
      text = text + n;
    }
    for (int i = 0; i < names.size(); i++) {
      use(names.get(i), n);
    }
    return n == 0 ? 1 : 2;
  }

  void use(String a, int b) { }
}
"""
    EDITS = {
        "identifier renamed": ("text + n", "text + m"),
        "operator": ("n < 10", "n <= 10"),
        "logical operator": ("&&", "||"),
        "negation removed": ("!quiet", "quiet"),
        "number": ("10L", "11L"),
        "increment": ("i++", "i--"),
        "string word": ("some text", "some words"),
        "string space": ("some text", "some  text"),
        "character": ("'x'", "'y'"),
        "type": ("List<String> names", "Map<String, String> names"),
        "primitive type": ("int n,", "long n,"),
        "visibility": ("public int f", "protected int f"),
        "modifier removed": ("private static final", "private final"),
        "statement removed": ("      text = text + n;\n", ""),
        "statement duplicated": ("      text = text + n;\n", "      text = text + n;\n      text = text + n;\n"),
        "arguments swapped": ("use(names.get(i), n)", "use(n, names.get(i))"),
        "condition swapped": ("n == 0 ? 1 : 2", "n == 0 ? 2 : 1"),
        "annotation removed": ("  @Deprecated\n", ""),
        "import removed": ("import java.util.Map;\n", ""),
        "imports swapped": ("import java.util.List;\nimport java.util.Map;\n",
                            "import java.util.Map;\nimport java.util.List;\n"),
        "exception changed": ("RuntimeException", "IllegalStateException"),
        "field value": ("= 10L", "= 10L + 1"),
        "method added": ("  void use(String a, int b) { }", "  void use(String a, int b) { }\n  void g() { }"),
    }

    def test_every_single_edit_is_seen(self):
        for name, (old, new) in self.EDITS.items():
            with self.subTest(edit=name):
                self.assertEqual(self.CODE.count(old), 1, f"{name}: {old!r} must occur once")
                result = run(self.CODE, self.CODE.replace(old, new))
                self.assert_invariants(result)
                self.assertGreater(len(result.pruned.methods), 0)


class KeywordBesideAnnotation(Invariants, unittest.TestCase):
    """
    A keyword next to an annotation belongs to a `modifiers` node that has a named child. Adding the first
    such keyword, or removing the last one, was invisible. Found by the check of every changed method in the
    corpus (25 November 2026).
    """

    def assert_only_the_modifiers_are_updated(self, before, after):
        for name, (a, b) in {"added": (before, after), "removed": (after, before)}.items():
            with self.subTest(keyword=name):
                result = run(a, b)
                self.assert_invariants(result)
                self.assertEqual(len(result.pruned.methods), 1)
                changed = [(n.kind, n.action) for n in result.pruned.methods[0].nodes
                           if n.action is not EditAction.UNCHANGED]
                self.assertEqual(changed, [("modifiers", EditAction.UPDATED)])

    def test_on_a_method(self):
        before = "class A {\n  @Override\n  void f() { go(); }\n}\n"
        self.assert_only_the_modifiers_are_updated(before, before.replace("void f", "public void f"))

    def test_on_a_field(self):
        before = "class A {\n  @Mock\n  B b;\n}\n"
        self.assert_only_the_modifiers_are_updated(before, before.replace("B b", "private B b"))

    def test_on_a_class(self):
        before = "@Deprecated\nclass A {\n  B b;\n}\n"
        self.assert_only_the_modifiers_are_updated(before, before.replace("class A", "public class A"))

    def test_a_keyword_that_replaces_an_annotation(self):
        before = "class A {\n  @Override\n  void f() { go(); }\n}\n"
        result = run(before, "class A {\n  public void f() { go(); }\n}\n")
        self.assert_invariants(result)
        actions = {n.kind: n.action for n in result.pruned.methods[0].nodes}
        self.assertEqual(actions["modifiers"], EditAction.UPDATED)
        self.assertEqual(actions["marker_annotation"], EditAction.DELETED)

    def test_delimiters_still_do_not_update_their_node(self):
        before = "class A {\n  void f() { go(); }\n}\n"
        result = run(before, before.replace("go()", "go(now)"))
        actions = {n.kind: n.action for n in result.pruned.methods[0].nodes}
        self.assertEqual(actions["argument_list"], EditAction.UNCHANGED)


class CodeThatLeaves(Invariants, unittest.TestCase):
    """
    A statement that now sits in another method is emitted there. The method it left has changed too. When
    that was its only change it was not shown: 121 of 46,079 changed Kafka methods (25 November 2026).
    """

    def methods(self, before, after):
        result = run(before, after)
        self.assert_invariants(result)
        return {m.name: m for m in result.pruned.methods}, {m.name: m for m in result.nodes.methods}

    TWO = ("class A {\n"
           "  void a() {\n    start();\n    assertFalse(task.process(one, two));\n    stop();\n  }\n"
           "  void c() { assertTrue(task.done(one)); }\n"
           "}\n")

    def test_into_a_new_method(self):
        after = ("class A {\n"
                 "  void a() {\n    start();\n    stop();\n  }\n"
                 "  void b() { assertFalse(task.process(one, two)); }\n"
                 "  void c() { assertTrue(task.done(one)); }\n"
                 "}\n")
        pruned, records = self.methods(self.TWO, after)
        self.assertEqual(sorted(pruned), ["A.a()", "A.b()"])
        self.assertEqual((pruned["A.a()"].change_kind, pruned["A.b()"].change_kind), ("modified", "added"))
        self.assertEqual(pruned["A.a()"].n_left, 1)
        self.assertEqual(pruned["A.b()"].n_left, 0)
        # it is drawn once, in the method where it arrived
        self.assertEqual(pruned["A.a()"].nodes, [])
        self.assertIn("expression_statement", {n.kind for n in pruned["A.b()"].nodes})
        measured = records["A.a()"].measurements
        self.assertEqual(measured["n_moved"], 1.0)
        self.assertGreater(measured["rel_churn"], 0.0)
        self.assertLess(measured["nloc_delta"], 0.0)

    def test_into_a_method_that_was_there(self):
        before = self.TWO.replace("void c() { ", "void c() { prepare(); ")
        after = before.replace("    assertFalse(task.process(one, two));\n", "").replace(
            "prepare(); ", "prepare(); assertFalse(task.process(one, two)); ")
        pruned, records = self.methods(before, after)
        self.assertEqual(sorted(pruned), ["A.a()", "A.c()"])
        self.assertEqual((pruned["A.a()"].n_left, pruned["A.a()"].n_moved), (1, 0))
        self.assertEqual((pruned["A.c()"].n_left, pruned["A.c()"].n_moved), (0, 1))
        self.assertEqual([records[n].measurements["n_moved"] for n in ("A.a()", "A.c()")], [1.0, 1.0])

    def test_two_statements_that_leave_count_as_two(self):
        before = self.TWO.replace("    stop();\n", "    assertEquals(first, task.get(three));\n    stop();\n")
        after = ("class A {\n"
                 "  void a() {\n    start();\n    stop();\n  }\n"
                 "  void b() { assertFalse(task.process(one, two)); assertEquals(first, task.get(three)); }\n"
                 "  void c() { assertTrue(task.done(one)); }\n"
                 "}\n")
        pruned, _ = self.methods(before, after)
        self.assertEqual(pruned["A.a()"].n_left, 2)

    def test_out_of_a_deleted_method(self):
        before = self.TWO.replace("  void c() {", "  void b() { assertNull(task.find(four, five)); }\n  void c() {")
        after = self.TWO.replace("    stop();\n", "    assertNull(task.find(four, five));\n    stop();\n")
        pruned, _ = self.methods(before, after)
        self.assertEqual(sorted(pruned), ["A.a()", "A.b()"])
        self.assertEqual(pruned["A.b()"].change_kind, "deleted")
        self.assertEqual((pruned["A.b()"].n_left, pruned["A.a()"].n_left), (1, 0))

    def test_into_a_method_of_an_anonymous_class_inside_it(self):
        before = ("class A {\n  Supplier f(S s) {\n    final T t = s.get(one, two);\n"
                  "    return new Supplier() { public T get() { return make(t); } };\n  }\n}\n")
        after = ("class A {\n  Supplier f(S s) {\n"
                 "    return new Supplier() { public T get() { final T t = s.get(one, two); return make(t); } };\n  }\n}\n")
        pruned, _ = self.methods(before, after)
        self.assertEqual(sorted(pruned), ["A.f(S)", "A.get()"])
        self.assertEqual(pruned["A.f(S)"].n_left, 1)

    def test_a_field_value_into_the_constructor(self):
        before = "class A {\n  private final B b = new B(one, two);\n  A() { start(); }\n}\n"
        after = "class A {\n  private final B b;\n  A() { start(); this.b = new B(one, two); }\n}\n"
        pruned, _ = self.methods(before, after)
        self.assertEqual(sorted(pruned), ["<file-scope>", "A.A()"])
        self.assertEqual(pruned["<file-scope>"].n_left, 1)

    def test_a_class_annotation_to_a_method(self):
        before = '@SuppressWarnings("deprecation")\nclass A {\n  void f() { go(); }\n}\n'
        after = 'class A {\n  @SuppressWarnings("deprecation")\n  void f() { go(); }\n}\n'
        pruned, _ = self.methods(before, after)
        self.assertEqual(sorted(pruned), ["<file-scope>", "A.f()"])
        self.assertEqual(pruned["<file-scope>"].n_left, 1)

    def test_a_comment_that_leaves_changes_no_method(self):
        before = "class A {\n  void a() {\n    // the long note about this\n    start();\n  }\n  void b() { stop(); }\n}\n"
        after = "class A {\n  void a() {\n    start();\n  }\n  void b() {\n    // the long note about this\n    stop(); }\n}\n"
        self.assertEqual(self.methods(before, after)[0], {})

    def test_a_method_that_moves_whole_loses_nothing(self):
        before = ("class A {\n  class B {\n    int f(int n) { return n + 1; }\n    int g() { return 2; }\n  }\n"
                  "  class C {\n    int h() { return 3; }\n  }\n}\n")
        after = ("class A {\n  class B {\n    int g() { return 2; }\n  }\n"
                 "  class C {\n    int h() { return 3; }\n    int f(int n) { return n + 1; }\n  }\n}\n")
        pruned, _ = self.methods(before, after)
        self.assertTrue(all(m.n_left == 0 for m in pruned.values()))
        self.assertNotIn("A.B.g()", pruned)


class RewrittenMethod(unittest.TestCase):
    def test_two_versions_the_differ_could_not_match_are_two_trees(self):
        """The one case with two trees: versions paired by signature alone, the old one whole and the new one whole."""
        before = "final class R {\n  public int id(long a) {\n    return reader.id(a);\n  }\n}\n"
        after = "interface R {\n  int id(long a);\n}\n"
        method = next(m for m in run(before, after).pruned.methods if not m.is_file_scope)
        roots = [n for n in method.nodes if n.parent == -1]
        self.assertEqual(method.change_kind, "modified")
        self.assertEqual([(n.kind, n.action) for n in roots],
                         [("method_declaration", EditAction.INSERTED), ("method_declaration", EditAction.DELETED)])


class LizardNumbers(unittest.TestCase):
    """
    lizard measures each method on its own text. On the whole file it lost every method annotated like
    `@Test(expected = X.class)`, and a method of an anonymous class could get the numbers of the method around
    it. The number of code lines was wrong or missing for 4 percent of the methods (25 November 2026).
    """

    COLUMNS = ("nloc_after", "cyclomatic_after", "token_count_after", "n_params_after")

    def measured(self, source, name):
        record = next(m for m in run(None, source).nodes.methods if m.name.startswith(name))
        return tuple(record.measurements[c] for c in self.COLUMNS)

    BODY = "void f(int a, List<Map<String, Integer>> b) {\n    if (a > b.size() && a < 9) {\n      go();\n    }\n  }\n"

    def test_an_annotation_changes_nothing(self):
        plain = self.measured("class A {\n  public " + self.BODY + "}\n", "A.f")
        self.assertEqual(plain[:2] + plain[3:], (5.0, 3.0, 2.0))
        for annotation in ("@Test(expected = X.class)", "@Test", "@Deprecated @Test(timeout = 10)",
                           '@SuppressWarnings({"a", "b"})'):
            with self.subTest(annotation=annotation):
                source = "class A {\n  " + annotation + "\n  public " + self.BODY + "}\n"
                self.assertEqual(self.measured(source, "A.f"), plain)

    def test_the_numbers_are_those_of_a_run_on_the_whole_file(self):
        import lizard
        source = "class A {\n  public static " + self.BODY + "  A(int x) {\n    this.x = x;\n  }\n}\n"
        whole = {f.name.split("::")[-1]: (f.nloc, f.cyclomatic_complexity, f.token_count, len(f.parameters))
                 for f in lizard.analyze_file.analyze_source_code("A.java", source).function_list}
        self.assertEqual(self.measured(source, "A.f"), whole["f"])
        self.assertEqual(self.measured(source, "A.A("), whole["A"])

    def test_a_method_of_an_anonymous_class_has_its_own_numbers(self):
        source = ("class A {\n  void outer(int n) {\n    use(new Consumer<String>() {\n      @Override\n"
                  "      public void seek(String p, long o) {\n        if (o > 0) go();\n      }\n    });\n"
                  "    a();\n    b();\n    c();\n  }\n}\n")
        outer, inner = self.measured(source, "A.outer"), self.measured(source, "A.seek")
        self.assertEqual((inner[0], inner[1], inner[3]), (3.0, 2.0, 2.0))
        self.assertGreater(outer[0], inner[0])
        self.assertEqual(outer[3], 1.0)

    def test_a_one_line_method_around_a_one_line_anonymous_method(self):
        source = "class A {\n  Runnable f(int n, int m) { return new Runnable() { public void run() { go(); } }; }\n}\n"
        self.assertEqual(self.measured(source, "A.f")[3], 2.0)
        self.assertEqual(self.measured(source, "A.run")[3], 0.0)

    def test_generic_methods_and_windows_line_ends(self):
        source = "class A {\r\n  public <T extends B> T f(T a) {\r\n    return a;\r\n  }\r\n}\r\n"
        nloc, cyclomatic, _, params = self.measured(source, "A.f")
        self.assertEqual((nloc, cyclomatic, params), (3.0, 1.0, 1.0))

    def test_a_method_without_a_body_has_none(self):
        source = "interface A {\n  int f(int n);\n  default int g() {\n    return 1;\n  }\n}\n"
        self.assertEqual(self.measured(source, "A.f"), (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(self.measured(source, "A.g")[0], 3.0)

    def test_a_made_up_function_is_not_the_method(self):
        """lizard 1.21.0 reports `replay` here, not `setup`. No numbers are better than another function's."""
        source = ("class A {\n  public void setup() {\n    d = new S(new Properties() {\n      {\n"
                  "        put(A.ID, id);\n      }\n    }), new Time(), true);\n    expect(s.p()).andReturn(p).anyTimes();\n"
                  "    replay(metadata, other);\n  }\n}\n")
        self.assertEqual(self.measured(source, "A.setup"), (0.0, 0.0, 0.0, 0.0))

    def test_lizard_failing_gives_zeros(self):
        from unittest import mock
        import ast_pipeline.nodes as nodes
        with mock.patch.object(nodes.lizard.analyze_file, "analyze_source_code", side_effect=RuntimeError("odd input")):
            self.assertEqual(self.measured("class A {\n  " + self.BODY + "}\n", "A.f"), (0.0, 0.0, 0.0, 0.0))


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
