"""The S9 configuration of the runner, and the rules of the S9 checks."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import pickle
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

import run_gnn  # noqa: E402
import s9_checks  # noqa: E402
from test_stage1_runner import dry_run  # noqa: E402


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


class Settings(unittest.TestCase):
    def test_every_setting_gets_the_base_options_once(self):
        lines = dry_run("S9")
        defaults = [name for name in run_gnn.SETTINGS["S9"] if not name.startswith("C_arch_")]
        self.assertEqual(len(lines), len(defaults))
        for line in lines:
            parts = line.split()
            for option in run_gnn.BASE_ARGS["S9"]:
                self.assertEqual(parts.count(option), 1, f"{option} in {line}")
            self.assertIn("<repo>/study/graphs/kafka_S9 ", line)
            self.assertIn("kafka_S9.pkl", line)

    def test_a_setting_overrides_the_base(self):
        def option(setting, name):
            args = run_gnn.run_args("S9", setting)
            return args[args.index(name) + 1]

        self.assertEqual(option("D", "--readout"), "per_type")
        self.assertEqual(option("C_pr_node", "--readout"), "pr_only")
        self.assertEqual(option("D_pr_node", "--readout"), "pr_only")
        self.assertEqual(option("D", "--relation_aggr"), "in_method=max")
        self.assertEqual(option("D_mean", "--relation_aggr"), "in_method=mean")
        self.assertEqual(option("D_no_ast", "--drop_groups"), "ast")
        self.assertEqual(option("C", "--drop_groups"), "process")
        self.assertEqual(option("C_pr_node", "--drop_groups"), "process")
        self.assertEqual(option("B", "--keep_groups"), "process,size")
        self.assertEqual(option("C_arch_ast_mean_L2", "--ast_pool"), "mean")
        self.assertEqual(option("C_arch_ast_max_L3", "--ast_pool"), "max")
        self.assertEqual(option("C_arch_ast_max_L3", "--num_layers"), "3")
        self.assertEqual(option("C_arch_no_ast_L2", "--drop_groups"), "process,ast")

    def test_c_readout_comparison_changes_only_the_readout(self):
        per_type = run_gnn.run_args("S9", "C")
        pr_only = run_gnn.run_args("S9", "C_pr_node")

        def without_readout(args):
            index = args.index("--readout")
            return args[:index] + args[index + 2:]

        self.assertEqual(without_readout(per_type), without_readout(pr_only))

    def test_stage_1_configurations_get_no_base_options(self):
        for config in ("A", "B"):
            self.assertEqual(run_gnn.run_args(config, "full"), [])

    def test_every_s9_run_is_deterministic(self):
        for setting in run_gnn.SETTINGS["S9"]:
            args = run_gnn.run_args("S9", setting)
            self.assertEqual(args.count("--deterministic"), 1, setting)
            after = args.index("--deterministic") + 1
            self.assertTrue(after == len(args) or args[after].startswith("--"), "a switch takes no value")


class ConfigE(unittest.TestCase):
    """The Stage 3 configurations: the seniors' code-embedding model without the new nodes."""

    def test_method_ast_and_identifiers_are_always_dropped(self):
        for config in ("E", "E_kafka"):
            args = run_gnn.run_args(config, "full")
            self.assertEqual(args[args.index("--drop_groups") + 1], "method,ast,identifiers")
            self.assertEqual(args[args.index("--readout") + 1], "pr_only")      # the seniors' readout
            self.assertEqual(args.count("--deterministic"), 1)

    def test_a_setting_adds_its_groups_to_the_dropped_ones(self):
        args = run_gnn.run_args("E", "drop:process")
        self.assertEqual(args.count("--drop_groups"), 1)
        self.assertEqual(args[args.index("--drop_groups") + 1], "method,ast,identifiers,process")

    def test_s9_settings_still_replace_their_groups(self):
        args = run_gnn.run_args("S9", "C")
        self.assertEqual(args[args.index("--drop_groups") + 1], "process")

    def test_the_kafka_dev_model_uses_the_frozen_split(self):
        [line] = dry_run("E_kafka")
        self.assertIn("<repo>/study/graphs/kafka_E ", line)
        self.assertIn("--pr_split_dir <repo>/study/splits ", line)
        self.assertIn("kafka_E.pkl", line)

    def test_the_whole_dataset_reads_one_folder_of_repositories(self):
        [line] = dry_run("E")
        self.assertIn("<repo>/study/graphs/prrisk_E ", line)
        self.assertIn("--pr_split_dir <repo>/study/splits_prrisk ", line)


class Stage1Evaluation(unittest.TestCase):
    def test_version_6_runs_never_enter_the_stage_1_evaluation(self):
        """They miss one test PR, and evaluate.py scores every run on the PRs all runs share."""
        import evaluate
        root = Path(tempfile.mkdtemp(prefix="evaluate_"))
        for family, model in (("gnn", "A"), ("gnn", "B"), ("gnn", "S9"), ("gnn", "E"), ("gnn", "E_kafka"),
                              ("tabular", "xgb")):
            folder = root / family / model / "full" / "seed42"
            folder.mkdir(parents=True)
            (folder / "predictions.csv").write_text("split,pr_number,label,prob_buggy\ntest,1,0,0.5\n")
        found = {(family, model) for family, model, *_ in evaluate.discover(root)}
        self.assertEqual(found, {("gnn", "A"), ("gnn", "B"), ("tabular", "xgb")})


class Unseen(unittest.TestCase):
    """Why a changed Java file has no method node."""

    CODE = b"class A {\n  // a comment\n  String f() { return \"due to x\"; }\n}\n"

    def classify(self, before, after):
        from ast_pipeline.parse import JavaParser
        return s9_checks.classify_unseen(before, after, JavaParser(strict=True).language)

    def test_each_kind(self):
        cases = {
            "same bytes": self.CODE,
            "comments or whitespace": self.CODE.replace(b"a comment", b"another comment").replace(b"  String", b"\tString"),
            "stray semicolon": self.CODE.replace(b"}\n}\n", b"}\n};\n"),
            "code changed": self.CODE.replace(b"due to x", b" due to x"),
        }
        self.assertEqual(sorted(cases), sorted(s9_checks.SEEN_AS))
        for kind, after in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(self.classify(self.CODE, after), kind)

    def test_renaming_something_is_a_code_change(self):
        self.assertEqual(self.classify(self.CODE, self.CODE.replace(b"f()", b"g()")), "code changed")


class Methods(unittest.TestCase):
    """The comparison behind `s9_checks.py methods`, which does not use the differ."""

    CODE = (b"class A {\n"
            b"  int x = 1;\n"
            b"  int f(int n) { return n; }\n"
            b"  int f(long n) { return 0; }\n"
            b"  void g() { use(new Runnable() { public void run() { go(); } }); }\n"
            b"}\n")

    def compare(self, base, head, shown_base=(), shown_head=(), scope=False):
        from ast_pipeline.parse import JavaParser
        return s9_checks.compare_methods(base, head, set(shown_base), set(shown_head), scope,
                                         JavaParser(strict=True).language)

    def span(self, source, text):
        start = source.index(text)
        return start, start + len(text)

    def test_a_changed_method_needs_a_node(self):
        head = self.CODE.replace(b"return n;", b"return n + 1;")
        old, new = self.span(self.CODE, b"int f(int n) { return n; }"), self.span(head, b"int f(int n) { return n + 1; }")
        count, misses = self.compare(self.CODE, head)
        self.assertEqual((count["changed"], count["unchanged"]), (1, 3))
        self.assertEqual(misses, [("changed", old, new)])
        self.assertEqual(self.compare(self.CODE, head, shown_head=[new])[1], [])
        self.assertEqual(self.compare(self.CODE, head, shown_base=[old])[1], [])

    def test_an_unchanged_method_with_a_node_is_counted(self):
        head = self.CODE.replace(b"return n;", b"return n + 1;")
        shown = [self.span(head, b"int f(int n) { return n + 1; }"), self.span(head, b"int f(long n) { return 0; }")]
        count, misses = self.compare(self.CODE, head, shown_head=shown)
        self.assertEqual((count["unchanged with a node"], misses), (1, []))

    def test_layout_comments_and_stray_semicolons_are_no_change(self):
        head = self.CODE.replace(b"{ return n; }", b"{\n    // why\n    return n;;\n  }")
        count, misses = self.compare(self.CODE, head)
        self.assertEqual((count["changed"], count["stray semicolons"], misses), (0, 1, []))

    def test_a_change_inside_an_anonymous_class_is_not_one_of_the_method_around_it(self):
        head = self.CODE.replace(b"go();", b"stop();")
        count, misses = self.compare(self.CODE, head)
        self.assertEqual(count["changed"], 1)
        self.assertEqual([m[2] for m in misses], [self.span(head, b"public void run() { stop(); }")])

    def test_added_and_deleted_methods_need_a_node(self):
        head = self.CODE.replace(b"  int f(long n) { return 0; }\n", b"  int h() { return 5; }\n")
        added, deleted = self.span(head, b"int h() { return 5; }"), self.span(self.CODE, b"int f(long n) { return 0; }")
        count, misses = self.compare(self.CODE, head)
        self.assertEqual(sorted(misses), [("added", None, added), ("deleted", deleted, None)])
        self.assertEqual(count["added or deleted"], 2)
        self.assertEqual(self.compare(self.CODE, head, shown_base=[deleted], shown_head=[added])[1], [])

    def test_methods_with_one_signature_are_paired_by_their_code(self):
        """Methods of two anonymous classes in one method have the same place and signature."""
        one = b"new Runnable() { public void run() { one(); } }"
        base = b"class A {\n  void g() { use(" + one + b", " + one.replace(b"one", b"two") + b"); }\n}\n"
        head = base.replace(b"two()", b"three()")
        old, new = self.span(base, b"public void run() { two(); }"), self.span(head, b"public void run() { three(); }")
        count, misses = self.compare(base, head)
        self.assertEqual((count["unchanged"], count["changed"], misses), (2, 1, [("changed", old, new)]))
        more = base.replace(b"one(); } }", b"one(); } }, new Runnable() { public void run() { four(); } }")
        count, misses = self.compare(base, more)
        self.assertEqual((count["unchanged"], sorted(m[0] for m in misses)), (2, ["added", "changed"]))

    def test_new_and_removed_files(self):
        for base, head, what in ((None, self.CODE, "added"), (self.CODE, None, "deleted")):
            count, misses = self.compare(base, head)
            self.assertEqual((count["added or deleted"], {m[0] for m in misses}), (4, {what}))

    def test_a_renamed_class_does_not_rename_its_methods(self):
        count, misses = self.compare(self.CODE, self.CODE.replace(b"class A", b"class B"), scope=True)
        self.assertEqual((count["unchanged"], misses), (4, []))

    def test_a_method_whose_place_is_renamed_is_the_same_method(self):
        head = self.CODE.replace(b"new Runnable()", b"new Task()")
        outer = self.span(head, b"void g() { use(new Task() { public void run() { go(); } }); }")
        count, misses = self.compare(self.CODE, head, shown_head=[outer])
        self.assertEqual((count["same method in another place"], misses), (2, []))

    def test_code_outside_methods_needs_the_file_scope(self):
        head = self.CODE.replace(b"x = 1", b"x = 2")
        self.assertEqual(self.compare(self.CODE, head)[1], [("file code", None, None)])
        count, misses = self.compare(self.CODE, head, scope=True)
        self.assertEqual((count["file code changed"], misses), (1, []))
        self.assertEqual(self.compare(self.CODE, self.CODE, scope=True)[0]["file code unchanged with a node"], 1)


class Provenance(unittest.TestCase):
    def test_the_commit_is_found_by_the_code_it_holds(self):
        """Also ties the digest of a commit's files to the one the builds store."""
        import subprocess

        import pr_graph
        repo = Path(tempfile.mkdtemp(prefix="provenance_"))

        def git(*args):
            return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                                   "-c", "core.autocrlf=false", *args], check=True, capture_output=True, text=True).stdout

        git("init", "-q")
        for rel in pr_graph.PIPELINE_FILES:
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_bytes(rel.encode() + b"\n")
        edited = repo / pr_graph.PIPELINE_FILES[1]
        found = []
        with mock.patch.object(pr_graph, "REPO_ROOT", repo):
            for text in (b"one\n", b"two\r\n"):
                edited.write_bytes(text)
                git("add", "-A")
                git("commit", "-q", "-m", "x")
                found.append((pr_graph.pipeline_digest(), git("rev-parse", "HEAD").strip()))
            edited.write_bytes(b"not committed\n")
            uncommitted = pr_graph.pipeline_digest()
        for digest, commit in found:
            self.assertEqual(s9_checks.commit_of_pipeline(digest, repo), commit)
        self.assertIsNone(s9_checks.commit_of_pipeline(uncommitted, repo))


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="s9_checks_"))
        patcher = mock.patch.object(s9_checks, "RESULTS", self.tmp / "checks.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self, name):
        return json.loads((self.tmp / "checks.json").read_text())[name]

    def predictions(self, setting, seed, separated):
        """Validation predictions of 20 PRs with the first `separated` buggy ones ranked on top."""
        folder = self.tmp / "gnn" / "S9" / setting / f"seed{seed}"
        folder.mkdir(parents=True)
        labels = [1] * 10 + [0] * 10
        probs = [0.9] * separated + [0.1] * (10 - separated) + [0.5] * 10
        with open(folder / "predictions.csv", "w", newline="") as f:
            f.write("split,pr_number,label,prob_buggy\n")
            f.writelines(f"val,{i},{l},{p}\n" for i, (l, p) in enumerate(zip(labels, probs)))

    def d6(self, max_good, mean_good):
        for seed in (42, 43, 44):
            self.predictions("D", seed, max_good)
            self.predictions("D_mean", seed, mean_good)
        quiet(s9_checks.d6, argparse.Namespace(gnn=self.tmp / "gnn", seeds=[42, 43, 44]))
        return self.saved("d6")["decision"]

    def test_mean_replaces_max_only_when_ahead_by_the_margin(self):
        self.assertEqual(self.d6(max_good=5, mean_good=5), "max")

    def test_mean_wins_when_clearly_better(self):
        # every extra buggy PR ranked on top adds 0.1 AUC here, well over the 0.02 the rule needs
        self.assertEqual(self.d6(max_good=5, mean_good=6), "mean")

    def test_max_stays_when_it_is_better(self):
        self.assertEqual(self.d6(max_good=6, mean_good=5), "max")

    def test_the_rebuild_sample_holds_the_largest_and_the_no_java_prs(self):
        rows = {n: {"nodes": {"pr": n}, "java_files": 0 if n % 10 == 0 else 1} for n in range(1, 101)}
        sample = s9_checks.rebuild_sample(rows, 20)
        self.assertEqual(len(sample), 20)
        self.assertTrue(set(range(96, 101)) <= set(sample))
        self.assertGreaterEqual(sum(1 for n in sample if rows[n]["java_files"] == 0), 5)
        self.assertEqual(sample, s9_checks.rebuild_sample(rows, 20))

    def test_spread_keeps_both_ends(self):
        self.assertEqual(s9_checks.spread(list(range(100)), 5), [0, 25, 50, 74, 99])
        self.assertEqual(s9_checks.spread([1, 2], 5), [1, 2])

    def test_code_commit_is_not_part_of_a_rebuild_comparison(self):
        a = {"build": {"code_commit": "a", "code_dirty": False, "pipeline_digest": "p"}, "x": 1}
        b = {"build": {"code_commit": "b", "code_dirty": True, "pipeline_digest": "p"}, "x": 1}
        self.assertEqual(s9_checks.without_code_identity(a), s9_checks.without_code_identity(b))

    def write_pair(self, n, new, old, commits):
        for folder, graph in (("new", new), ("old", old)):
            (self.tmp / folder).mkdir(exist_ok=True)
            with open(self.tmp / folder / f"PR_{n}.pkl", "wb") as f:
                pickle.dump(graph, f)
        self.commits[n] = commits

    def test_a_lost_commit_is_told_apart_from_an_unexplained_difference(self):
        self.commits = {}
        build = {"base": "b", "head": "h"}
        same, other = self.graph(), self.graph(commit={"x": np.zeros((1, 10)), "num_nodes": 1})
        self.write_pair(1, {**same, "build": build}, same, commits=1)        # equal
        self.write_pair(2, {**same, "build": build}, other, commits=2)       # differs, and has two commits
        self.write_pair(3, {**same, "build": build}, other, commits=1)       # differs, and has one
        args = argparse.Namespace(graphs=self.tmp / "new", stage1=self.tmp / "old", repo_path=self.tmp)
        by_pr = iter([self.commits[n] for n in (2, 3)])
        with mock.patch.object(s9_checks, "commits_in_change", lambda graph, repo: next(by_pr)):
            code = quiet(s9_checks.inherited, args)
        result = self.saved("inherited")
        self.assertEqual((result["single_commit_prs"], result["equal"], result["lost_commit"]), (3, 1, [2]))
        self.assertEqual(result["differences"], {"commit features": 1})
        self.assertEqual(code, 1)

    def graph(self, **changes):
        g = {"pr": {"x": np.ones((1, 13))}, "author": {"x": np.ones((1, 8)), "identifiers": ["a"]},
             "commit": {"x": np.ones((1, 10)), "num_nodes": 1},
             "file": {"x": np.arange(20).reshape(2, 10).astype(float), "filenames": ["A", "B"]},
             ("file", "modified_by", "commit"): {"edge_index": np.array([[0, 1], [0, 0]])}}
        g.update(changes)
        return g

    def test_the_inherited_part_may_reorder_files_only(self):
        g = self.graph()
        reordered = self.graph(file={"x": g["file"]["x"][::-1].copy(), "filenames": ["B", "A"]})
        self.assertEqual(s9_checks.inherited_differences(reordered, g), [])
        other = self.graph(commit={"x": np.zeros((1, 10)), "num_nodes": 1})
        self.assertEqual(s9_checks.inherited_differences(other, g), ["commit features"])
        missing = self.graph(file={"x": g["file"]["x"][:1], "filenames": ["A"]})
        self.assertEqual(s9_checks.inherited_differences(missing, g), ["file set"])


if __name__ == "__main__":
    unittest.main()
