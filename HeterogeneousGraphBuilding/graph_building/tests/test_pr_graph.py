"""
One PR's version 6 graph from a git clone and stored documents, and the batch driver (S9 Phase 4).

The clone is a small throwaway repository with the hard cases of the Kafka corpus:

    main:  base (A, B, E, README) ------------- F added ----------------------------------
                \                                  \                    \
    PR 7:        c1 edit B -- c2 rename B to C, edit A -- merge main -- c3 add D, remove E
    PR 8:                                                                c8 edit README

PR 7's stored documents are shaped like the Kafka ones: the PR-level file list is the union of its
commits' rows (so it lists B and F, which the PR's real change does not), the merge commit lists F,
and the rename row has no previous_filename. PR 8 changes no Java file. PR 9 has no head ref.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import gc
import hashlib
import json
import os
import pickle
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

import support  # noqa: F401  (sets import paths)
from support import FakeClient, FakeDB
import fixtures

from build_code_graphs import read_summary, run_code_build
from graph_schema import CODE_EDGE_TYPES, CODE_GRAPH_VERSION, METHOD_COLUMNS, graph_digest
from pr_graph import build_pr_graph, make_context
from real_change import aggregate_files

OWNER, REPO_NAME = fixtures.OWNER, fixtures.REPO_NAME
FILE_COMMIT = ("file", "modified_by", "commit")
BIG_B = "class B {\n" + "".join(f"  int f{i}() {{ return {i}; }}\n" for i in range(20)) + "}\n"
# Enough shared lines for git to call a port from Scala to Java a rename, as a licence header does in Kafka.
PORT_HEADER = "".join(f"// line {i} of a licence header that both files carry\n" for i in range(30))
PEOPLE = {"alice": ("Alice", "alice@example.org"), "bob": ("Bob", "bob@example.org")}


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, "-c", "core.autocrlf=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def write(repo: str, name: str, text: str) -> None:
    with open(os.path.join(repo, name), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def row(filename, status, additions, deletions):
    return {"filename": filename, "status": status, "additions": additions, "deletions": deletions,
            "changes": additions + deletions, "patch": "@@ -1 +1 @@"}


def commit_doc(sha, who, date, message, rows):
    name, email = PEOPLE[who]
    a, d = sum(r["additions"] for r in rows), sum(r["deletions"] for r in rows)
    return {"sha": sha, "author_name": name, "author_email": email, "date": date, "message": message,
            "additions": a, "deletions": d, "total": a + d, "files": rows}


class Clone:
    """The repository of the module docstring, made once for all tests."""

    def __init__(self):
        self.path = tempfile.mkdtemp(prefix="pr_graph_test_")
        r = self.path
        git(r, "init", "-q", "-b", "main")
        git(r, "config", "user.email", "test@example.com")
        git(r, "config", "user.name", "test")
        write(r, "A.java", "class A {\n  int f() { return 1; }\n}\n")
        write(r, "B.java", BIG_B)
        write(r, "E.java", "class E {\n  String h(String s) { return s.trim(); }\n}\n")
        write(r, "README.md", "# Test\n")
        write(r, "H.scala", PORT_HEADER + "class H(message: String) extends RuntimeException(message)\n")
        self.commit("base")
        git(r, "checkout", "-q", "-b", "feature")
        write(r, "B.java", BIG_B.replace("return 3;", "return 33;"))
        self.c1 = self.commit("edit B")
        git(r, "mv", "B.java", "C.java")
        write(r, "C.java", BIG_B.replace("return 3;", "return 33;").replace("class B", "class C"))
        write(r, "A.java", "class A {\n  int f() { return 2; }\n}\n")
        self.c2 = self.commit("rename B to C, edit A")
        git(r, "checkout", "-q", "main")
        write(r, "F.java", "class F {}\n")
        self.main_tip = self.commit("trunk work")
        git(r, "checkout", "-q", "feature")
        git(r, "merge", "-q", "--no-ff", "main", "-m", "Merge main into feature")
        self.merge = git(r, "rev-parse", "HEAD")
        write(r, "D.java", "class D {\n  int g(int n) { return n * 4; }\n}\n")
        git(r, "rm", "-q", "E.java")
        self.c3 = self.commit("add D, remove E")
        git(r, "update-ref", "refs/prrisk/pr/7", "feature")
        git(r, "checkout", "-q", "-b", "docs", "main")
        write(r, "README.md", "# Test\n\nMore.\n")
        self.c8 = self.commit("edit README")
        git(r, "update-ref", "refs/prrisk/pr/8", "docs")
        git(r, "checkout", "-q", "-b", "port", "main")
        git(r, "mv", "H.scala", "H.java")
        write(r, "H.java", PORT_HEADER + "class H extends RuntimeException {\n  H(String message) { super(message); }\n}\n")
        self.c10 = self.commit("port H from Scala to Java")
        git(r, "update-ref", "refs/prrisk/pr/10", "port")

    def commit(self, message: str) -> str:
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "-m", message)
        return git(self.path, "rev-parse", "HEAD")

    def remove(self):
        gc.collect()
        shutil.rmtree(self.path, ignore_errors=True)

    def collections(self):
        commits7 = [
            commit_doc(self.c1, "alice", "2020-01-08T10:00:00Z", "edit B", [row("B.java", "modified", 1, 1)]),
            commit_doc(self.c2, "bob", "2020-01-09T10:00:00Z", "rename B to C, edit A",
                       [row("C.java", "renamed", 1, 1), row("A.java", "modified", 1, 1)]),
            commit_doc(self.merge, "alice", "2020-01-09T12:00:00Z", "Merge main into feature",
                       [row("F.java", "added", 1, 0)]),
            commit_doc(self.c3, "alice", "2020-01-10T09:00:00Z", "add D, remove E",
                       [row("D.java", "added", 3, 0), row("E.java", "removed", 0, 3)]),
        ]
        commits8 = [commit_doc(self.c8, "bob", "2020-01-11T10:00:00Z", "edit README",
                               [row("README.md", "modified", 2, 0)])]
        commits9 = [commit_doc("e" * 40, "bob", "2020-01-12T10:00:00Z", "lost", [row("X.java", "modified", 1, 1)])]
        commits10 = [commit_doc(self.c10, "alice", "2020-01-13T10:00:00Z", "port H", [row("H.java", "renamed", 3, 1)])]

        def features(n, created, buggy):
            doc = copy.deepcopy(fixtures.PR_FEATURES)
            doc.update(pr_number=n, pr_created_at=created, is_buggy=buggy)
            return doc

        def raw(n, author, created, commits):
            return {"pr_number": n, "author": author, "createdAt": created, "commits": commits,
                    "files": aggregate_files(commits)}

        def pr(n, author, created, commits):
            return {"pr_number": n, "author": author, "createdAt": created,
                    "commits": [{k: c[k] for k in ("sha", "author_name", "author_email")} for c in commits]}

        return {
            f"ML_Features_{OWNER}_{REPO_NAME}": [
                features(7, "2020-01-10T10:00:00Z", 1), features(8, "2020-01-11T11:00:00Z", 0),
                features(9, "2020-01-12T11:00:00Z", 0), features(10, "2020-01-13T11:00:00Z", 0),
                copy.deepcopy(fixtures.OLDER_FEATURES)],
            f"PRs_With_Files_{OWNER}_{REPO_NAME}": [
                raw(7, "alice", "2020-01-10T10:00:00Z", commits7), raw(8, "bob", "2020-01-11T11:00:00Z", commits8),
                raw(9, "bob", "2020-01-12T11:00:00Z", commits9), raw(10, "alice", "2020-01-13T11:00:00Z", commits10)],
            f"PRs_{OWNER}_{REPO_NAME}": [
                copy.deepcopy(fixtures.PRS[0]), pr(7, "alice", "2020-01-10T10:00:00Z", commits7),
                pr(8, "bob", "2020-01-11T11:00:00Z", commits8), pr(9, "bob", "2020-01-12T11:00:00Z", commits9),
                pr(10, "alice", "2020-01-13T11:00:00Z", commits10)],
        }

    def db(self, name="prism_test"):
        return FakeDB(self.collections(), client=FakeClient(), name=name)


CLONE: Clone = None


def setUpModule():
    global CLONE
    CLONE = Clone()


def tearDownModule():
    CLONE.remove()


class OnePR(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = make_context(CLONE.db(), CLONE.path, OWNER, REPO_NAME, allow_version_mismatch=True)
        cls.result = build_pr_graph(7, cls.ctx)
        cls.graph = cls.result.graph

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()

    def commit_index(self, sha):
        return self.graph["commit"]["shas"].index(sha)

    def file_index(self, path):
        return self.graph["file"]["filenames"].index(path)

    def file_commit_pairs(self):
        src, dst = self.graph[FILE_COMMIT]["edge_index"]
        return list(zip(src.tolist(), dst.tolist()))

    def test_it_is_built_at_version_6(self):
        self.assertEqual(self.result.status, "built", self.result.reason)
        self.assertEqual(self.graph["graph_version"], CODE_GRAPH_VERSION)
        build = self.graph["build"]
        self.assertEqual(build["pr_number"], 7)
        self.assertEqual((build["base"], build["head"]), (CLONE.main_tip, CLONE.c3))
        for key in ("schema_digest", "pipeline_digest", "config_digest", "kind_vocabulary_digest", "versions"):
            self.assertIn(key, build)

    def test_file_nodes_follow_the_real_change(self):
        file = self.graph["file"]
        self.assertEqual(sorted(file["filenames"]), ["A.java", "C.java", "D.java", "E.java"])
        self.assertEqual(file["old_paths"][self.file_index("C.java")], "B.java")
        status = dict(zip(file["filenames"], file["status"]))
        self.assertEqual(status, {"A.java": "modified", "C.java": "renamed", "D.java": "added", "E.java": "removed"})

    def test_the_merge_commit_keeps_no_file_rows(self):
        merge = self.commit_index(CLONE.merge)
        self.assertNotIn(merge, [c for _, c in self.file_commit_pairs()])
        self.assertEqual(self.graph["build"]["cleaning"]["merge_rows_dropped"], 1)
        self.assertEqual(self.graph["commit"]["num_nodes"], 4)

    def test_a_row_under_the_old_name_links_to_the_renamed_file(self):
        self.assertIn((self.file_index("C.java"), self.commit_index(CLONE.c1)), self.file_commit_pairs())
        self.assertEqual(self.graph["build"]["cleaning"]["files_without_commit"], 0)

    def test_each_commit_links_to_each_file_once(self):
        pairs = self.file_commit_pairs()
        self.assertEqual(len(pairs), len(set(pairs)))
        expected = {("C.java", CLONE.c1), ("C.java", CLONE.c2), ("A.java", CLONE.c2),
                    ("D.java", CLONE.c3), ("E.java", CLONE.c3)}
        names, shas = self.graph["file"]["filenames"], self.graph["commit"]["shas"]
        self.assertEqual({(names[f], shas[c]) for f, c in pairs}, expected)

    def test_code_nodes_come_from_the_java_files(self):
        method, ast = self.graph["method"], self.graph["ast"]
        files = set(method["file_index"].tolist())
        self.assertEqual(files, {self.file_index(p) for p in ("A.java", "C.java", "D.java", "E.java")})
        # an added file has methods but no ast nodes, a removed file's methods are all deleted
        self.assertNotIn(self.file_index("D.java"), set(ast["file_index"].tolist()))
        deleted = METHOD_COLUMNS.index("change_deleted")
        removed = method["file_index"] == self.file_index("E.java")
        self.assertTrue(np.all(method["x"][removed, deleted] == 1.0))
        src, dst = self.graph[CODE_EDGE_TYPES[4]]["edge_index"]
        np.testing.assert_array_equal(dst, method["file_index"])
        self.assertEqual(self.result.summary["java_files"], 4)
        self.assertEqual(self.result.summary["missing_sides"], 0)

    def test_building_twice_gives_the_same_graph(self):
        again = build_pr_graph(7, self.ctx)
        self.assertEqual(graph_digest(again.graph), graph_digest(self.graph))

    def test_a_pr_without_java_has_empty_code_stores(self):
        result = build_pr_graph(8, self.ctx)
        self.assertEqual(result.status, "built", result.reason)
        graph = result.graph
        self.assertEqual(graph["file"]["filenames"], ["README.md"])
        self.assertEqual(graph["method"]["x"].shape, (0, 39))
        self.assertEqual(graph["ast"]["x"].shape, (0, 10))
        for edge in CODE_EDGE_TYPES:
            self.assertEqual(graph[edge]["edge_index"].shape, (2, 0))
        self.assertEqual(graph["label"], 0)

    def test_a_file_ported_from_another_language_counts_as_added(self):
        result = build_pr_graph(10, self.ctx)
        graph = result.graph
        self.assertEqual(result.status, "built", result.reason)
        self.assertEqual(graph["file"]["filenames"], ["H.java"])
        self.assertEqual((graph["file"]["status"], graph["file"]["old_paths"]), (["renamed"], ["H.scala"]))
        added = METHOD_COLUMNS.index("change_added")
        self.assertGreater(graph["method"]["num_nodes"], 0)
        self.assertTrue(np.all(graph["method"]["x"][:, added] == 1.0))
        self.assertEqual(graph["ast"]["num_nodes"], 0)
        self.assertEqual(result.summary["missing_sides"], 0)

    def test_an_unresolved_pr_is_a_counted_skip(self):
        result = build_pr_graph(9, self.ctx)
        self.assertEqual((result.status, result.graph), ("skipped", None))
        self.assertEqual(result.reason, "no head ref in the clone")

    def test_a_pr_without_documents_is_a_counted_skip(self):
        result = build_pr_graph(99, self.ctx)
        self.assertEqual((result.status, result.reason), ("skipped", "missing document"))


def driver_args(output_dir, **changes):
    args = dict(db_name="prism_test", repo_owner=OWNER, repo_name=REPO_NAME, mongo_uri="mongodb://unused/",
                output_dir=str(output_dir), code_nodes=True, summarise=False, repo_path=CLONE.path,
                allow_version_mismatch=True, use_embeddings=False, use_imports=False,
                disable_file_code_embedding=False, n_similar_prs=0, use_file_file_edges=True,
                save_to_mongo=True, work_db_name="prrisk_work", limit=None, skip_existing=True,
                parallel=False, workers=None)
    args.update(changes)
    return argparse.Namespace(**args)


class Driver(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="pr_graph_out_")
        self.db = CLONE.db()
        self.client = self.db.client

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def run_build(self, **changes):
        return run_code_build(driver_args(self.out, **changes), [7, 8, 9], client=self.client)

    def summary_lines(self):
        with open(os.path.join(self.out, "build_summary.jsonl"), encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def test_a_build_writes_pickles_summary_rows_and_index_rows(self):
        self.assertEqual(self.run_build(), 0)
        rows = read_summary(Path(self.out))
        self.assertEqual({n: r["status"] for n, r in rows.items()}, {7: "built", 8: "built", 9: "skipped"})
        self.assertEqual(sorted(f for f in os.listdir(self.out) if f.startswith("PR_")), ["PR_7.pkl", "PR_8.pkl"])
        with open(os.path.join(self.out, "PR_7.pkl"), "rb") as handle:
            data = handle.read()
        self.assertEqual(hashlib.sha256(data).hexdigest(), rows[7]["pickle_sha256"])
        ctx = make_context(self.db, CLONE.path, OWNER, REPO_NAME, allow_version_mismatch=True)
        try:
            self.assertEqual(graph_digest(pickle.loads(data)), graph_digest(build_pr_graph(7, ctx).graph))
        finally:
            ctx.close()
        index = self.client["prrisk_work"][f"Hetero_Graphs_{OWNER}_{REPO_NAME}"]
        self.assertEqual(sorted(d["pr_number"] for d in index.docs), [7, 8])
        self.assertTrue(all("pr" not in d and d["graph_version"] == CODE_GRAPH_VERSION for d in index.docs))
        config = json.loads(Path(self.out, "build_config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["graph_version"], CODE_GRAPH_VERSION)

    def test_a_rerun_skips_the_built_prs(self):
        self.run_build()
        first = len(self.summary_lines())
        self.run_build()
        new = self.summary_lines()[first:]
        self.assertEqual([r["pr_number"] for r in new], [9])
        self.run_build(skip_existing=False)
        self.assertEqual(sorted(r["pr_number"] for r in self.summary_lines()[first + 1:]), [7, 8, 9])

    def test_a_pr_that_fails_on_rebuild_has_its_old_graph_set_aside(self):
        from unittest import mock
        import pr_graph
        self.run_build()
        real = pr_graph.build_pr_graph

        def failing(n, ctx, docs=None):
            if n == 8:
                raise RuntimeError("broken")
            return real(n, ctx, docs)

        open(os.path.join(self.out, "PR_7.pkl.tmp"), "wb").close()        # left by an interrupted build
        with mock.patch("pr_graph.build_pr_graph", failing):
            self.assertEqual(self.run_build(skip_existing=False), 1)
        files = sorted(f for f in os.listdir(self.out) if f.startswith("PR_"))
        self.assertEqual(files, ["PR_7.pkl", "PR_8.pkl.stale"])
        latest = read_summary(Path(self.out))[8]
        self.assertEqual((latest["status"], latest["stale_pickle"]), ("error", True))

    def test_graphs_built_with_another_lizard_are_rebuilt(self):
        from unittest import mock
        self.run_build()
        first = len(self.summary_lines())
        other = {"lizard": "0.0.1", "tree-sitter": "0.26.0", "tree-sitter-java": "0.23.5"}
        with mock.patch("pr_graph.check_pinned_versions", return_value=other):
            self.run_build()
        new = self.summary_lines()[first:]
        self.assertEqual(sorted(r["pr_number"] for r in new), [7, 8, 9])
        built = [r for r in new if r["status"] == "built"]
        self.assertTrue(all(r["versions_digest"] != self.summary_lines()[0]["versions_digest"] for r in built))

    def test_summarise_counts_statuses(self):
        self.run_build()
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(self.run_build(code_nodes=False, summarise=True), 0)
        self.assertIn("Version 6 build summary", printed.getvalue())
        report = json.loads(Path(self.out, "build_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(report["statuses"], {"built": 2, "skipped": 1})
        self.assertEqual((report["with_java"], report["without_java"]), (1, 1))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "build_summary.md")))

    def test_unsupported_options_are_refused(self):
        for change in ({"use_embeddings": True}, {"use_imports": True}, {"n_similar_prs": 3},
                       {"disable_file_code_embedding": True}, {"repo_path": None}):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                self.run_build(**change)

    def test_a_collection_with_inherited_graphs_is_refused(self):
        index = self.client["prrisk_work"][f"Hetero_Graphs_{OWNER}_{REPO_NAME}"]
        index.insert_one({"pr_number": 1, "pr": {"x": [[0.0] * 13]}})
        with self.assertRaises(SystemExit):
            self.run_build()

    def test_a_folder_of_inherited_pickles_is_refused(self):
        with open(os.path.join(self.out, "PR_1.pkl"), "wb") as handle:
            pickle.dump({"graph_version": "5.0", "pr": {"x": np.zeros((1, 13))}}, handle)
        with self.assertRaises(SystemExit):
            self.run_build()



class TextEmbeddings(unittest.TestCase):
    """
    The build for the Stage 3 CF study: the seniors' embedding encoders, fed each file's own PR diff, and
    no method or ast nodes. CodeBERT is replaced by a stand-in that records what it was asked to embed.
    """

    @classmethod
    def setUpClass(cls):
        from unittest import mock

        import node_encoders_with_embedding as encoders

        cls.seen = {"code": [], "pr": [], "commit": []}

        def vector(text):
            return np.full(768, (len(text) % 97) / 97.0, dtype=np.float32)

        def code(text):
            cls.seen["code"].append(text)
            return vector(text)

        def pr_text(title, description=""):
            cls.seen["pr"].append(title)
            return vector(title)

        def message(text):
            cls.seen["commit"].append(text)
            return vector(text)

        cls.patches = [mock.patch.object(encoders, "get_code_embedding", code),
                       mock.patch.object(encoders, "get_pr_text_embedding", pr_text),
                       mock.patch.object(encoders, "get_commit_message_embedding", message)]
        for p in cls.patches:
            p.start()
        cls.ctx = make_context(CLONE.db(), CLONE.path, OWNER, REPO_NAME, allow_version_mismatch=True,
                               text_embeddings=True, code_nodes=False)
        cls.result = build_pr_graph(7, cls.ctx)
        cls.graph = cls.result.graph

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()
        for p in cls.patches:
            p.stop()

    def expected_diff(self, index):
        from pr_diff import decode, embeddable, file_diff

        build, f = self.graph["build"], self.graph["file"]
        path, old, status = f["filenames"][index], f["old_paths"][index], f["status"][index]
        base = self.ctx.clone.file_at(build["base"], old or path) if status != "added" else None
        head = self.ctx.clone.file_at(build["head"], path) if status != "removed" else None
        return embeddable(file_diff(decode(base), decode(head)))

    def test_pr_commit_and_file_nodes_carry_the_embedding_columns(self):
        from graph_schema import node_widths

        self.assertEqual(self.result.status, "built")
        widths = {t: self.graph[t]["x"].shape[1] for t in ("pr", "commit", "file", "author")}
        self.assertEqual(widths, {"pr": 13 + 768, "commit": 10 + 768, "file": 10 + 768, "author": 8})
        self.assertEqual({t: w for t, w in node_widths(self.graph["build"]).items() if t in widths}, widths)

    def test_no_method_or_ast_nodes(self):
        self.assertEqual((self.graph["method"]["num_nodes"], self.graph["ast"]["num_nodes"]), (0, 0))

    def test_each_file_embeds_its_own_pr_diff(self):
        patches = self.graph["file"]["patch"]
        for i, path in enumerate(self.graph["file"]["filenames"]):
            with self.subTest(path=path):
                self.assertEqual(patches[i], self.expected_diff(i))
                self.assertIn(patches[i], self.seen["code"])

    def test_a_file_edited_in_two_commits_gets_one_diff_of_both(self):
        # c1 changed "return 3", c2 renamed B to C and changed the class line. Each stored commit row
        # holds one of the two. The PR's own diff holds both (KNOWN_ISSUES.md issue 29).
        patch = self.graph["file"]["patch"][self.graph["file"]["filenames"].index("C.java")]
        self.assertIn("+class C", patch)
        self.assertIn("return 33;", patch)
        self.assertIn("-class B", patch)

    def test_the_trunk_file_from_the_merge_commit_gets_no_node(self):
        self.assertNotIn("F.java", self.graph["file"]["filenames"])
        self.assertFalse(any("class F" in text for text in self.seen["code"]))

    def test_the_build_record_says_what_was_embedded(self):
        from pr_graph import TEXT_EMBEDDINGS

        build = self.graph["build"]
        self.assertEqual(build["text_embeddings"], TEXT_EMBEDDINGS)
        self.assertEqual(build["config"]["code_nodes"], False)
        self.assertEqual(build["missing_text"], [])
        plain = make_context(CLONE.db(), CLONE.path, OWNER, REPO_NAME, allow_version_mismatch=True)
        try:
            self.assertNotEqual(build["config_digest"], plain.identity["config_digest"])
            self.assertNotEqual(build["pipeline_digest"], plain.identity["pipeline_digest"])
            self.assertNotIn("text_embeddings", plain.identity)
            self.assertNotIn("text_embeddings", plain.identity["config"])
        finally:
            plain.close()

    def test_building_twice_gives_the_same_graph(self):
        again = build_pr_graph(7, self.ctx)
        self.assertEqual(graph_digest(again.graph), graph_digest(self.graph))

    def test_the_driver_builds_it_and_turns_off_the_weights_conversion(self):
        out = tempfile.mkdtemp(prefix="pr_graph_text_")
        saved = os.environ.pop("DISABLE_SAFETENSORS_CONVERSION", None)
        try:
            args = driver_args(out, text_embeddings=True, skip_code_nodes=True)
            self.assertEqual(run_code_build(args, [7], client=CLONE.db().client), 0)
            self.assertEqual(os.environ.get("DISABLE_SAFETENSORS_CONVERSION"), "1")
            graph = pickle.loads(Path(out, "PR_7.pkl").read_bytes())
            self.assertEqual(graph_digest(graph), graph_digest(self.graph))
            config = json.loads(Path(out, "build_config.json").read_text(encoding="utf-8"))
            self.assertEqual(config["text_embeddings"], self.graph["build"]["text_embeddings"])
            self.assertEqual(config["config"]["code_nodes"], False)
        finally:
            shutil.rmtree(out, ignore_errors=True)
            os.environ.pop("DISABLE_SAFETENSORS_CONVERSION", None)
            if saved is not None:
                os.environ["DISABLE_SAFETENSORS_CONVERSION"] = saved


if __name__ == "__main__":
    unittest.main()
