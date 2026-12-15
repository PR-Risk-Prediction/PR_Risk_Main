"""PRClone: a PR's real change from its own commits, on a small throwaway repository."""

from __future__ import annotations

import gc
import shutil
import tempfile
import unittest

from ast_pipeline.source_provider import ChangedFile, PRClone, RealChange, Unresolved

from .test_source_provider import git, write

BIG_B = "class B {\n" + "".join(f"  int f{i}() {{ return {i}; }}\n" for i in range(20)) + "}\n"


class PRCloneRepo(unittest.TestCase):
    """
    main:     base (A, B, E) ---------- F added ---------------------------------
                  \\                       \\
    PR 7:          c1 edit B -- c2 rename B to C, edit A -- merge main -- c3 add D, remove E
    """

    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="pr_clone_test_")
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "test")
        write(self.repo, "A.java", "class A {\n  int f() { return 1; }\n}\n")
        write(self.repo, "B.java", BIG_B)
        write(self.repo, "E.java", "class E {}\n")
        self.base0 = self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        write(self.repo, "B.java", BIG_B.replace("return 3;", "return 33;"))
        self.c1 = self.commit("edit B")
        git(self.repo, "mv", "B.java", "C.java")
        write(self.repo, "C.java", BIG_B.replace("return 3;", "return 33;").replace("class B", "class C"))
        write(self.repo, "A.java", "class A {\n  int f() { return 2; }\n}\n")
        self.c2 = self.commit("rename B to C, edit A")
        git(self.repo, "checkout", "-q", "main")
        write(self.repo, "F.java", "class F {}\n")
        self.main_tip = self.commit("trunk work")
        git(self.repo, "checkout", "-q", "feature")
        git(self.repo, "merge", "-q", "--no-ff", "main", "-m", "Merge main into feature")
        self.merge = git(self.repo, "rev-parse", "HEAD")
        write(self.repo, "D.java", "class D {}\n")
        git(self.repo, "rm", "-q", "E.java")
        self.c3 = self.commit("add D, remove E")
        git(self.repo, "update-ref", "refs/prrisk/pr/7", "feature")
        self.shas = [self.c1, self.c2, self.merge, self.c3]

    def tearDown(self):
        gc.collect()
        shutil.rmtree(self.repo, ignore_errors=True)

    def commit(self, message: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def test_the_base_is_the_latest_commit_the_pr_builds_on(self):
        with PRClone(self.repo) as clone:
            base, head = clone.anchors(7, self.shas)
        self.assertEqual(base, self.main_tip)
        self.assertEqual(head, self.c3)

    def test_the_real_change_leaves_out_what_the_merge_brought_in(self):
        with PRClone(self.repo) as clone:
            change = clone.resolve(7, self.shas)
        self.assertIsInstance(change, RealChange)
        by_path = {f.path: f for f in change.files}
        self.assertEqual(set(by_path), {"A.java", "C.java", "D.java", "E.java"})
        self.assertEqual(by_path["A.java"].status, "modified")
        self.assertEqual(by_path["C.java"].status, "renamed")
        self.assertEqual(by_path["C.java"].old_path, "B.java")
        self.assertEqual(by_path["D.java"].status, "added")
        self.assertEqual(by_path["E.java"].status, "removed")
        self.assertEqual(by_path["A.java"], ChangedFile("A.java", "modified", 1, 1))
        self.assertEqual(change.merges, frozenset({self.merge}))
        self.assertEqual(change.renames, (("B.java", "C.java"),))

    def test_both_sides_are_read_from_the_clone(self):
        with PRClone(self.repo) as clone:
            change = clone.resolve(7, self.shas)
            before = clone.file_at(change.base, "B.java")
            after = clone.file_at(change.head, "C.java")
            gone = clone.file_at(change.head, "E.java")
        self.assertIn(b"return 3;", before)
        self.assertIn(b"return 33;", after)
        self.assertIsNone(gone)

    def test_unresolvable_prs_say_why(self):
        with PRClone(self.repo) as clone:
            with self.assertRaisesRegex(Unresolved, "no head ref"):
                clone.anchors(8, self.shas)
            with self.assertRaisesRegex(Unresolved, "no commits recorded"):
                clone.anchors(7, [])
            with self.assertRaisesRegex(Unresolved, "commits on top of the base"):
                clone.anchors(7, [self.c1, self.c2, self.c3])

    def test_a_folder_that_is_not_a_clone_is_unresolved(self):
        with self.assertRaisesRegex(Unresolved, "No git clone"):
            PRClone(tempfile.gettempdir())


if __name__ == "__main__":
    unittest.main()
