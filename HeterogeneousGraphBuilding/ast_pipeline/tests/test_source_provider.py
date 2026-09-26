"""The git layer, on small throwaway repositories built per test."""

from __future__ import annotations

import gc
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import weakref
from unittest import mock

from ast_pipeline import source_provider as sp
from ast_pipeline.source_provider import GitSourceProvider, SourceUnavailable, versions_for_pr


def git(repo: str, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", repo, "-c", "core.autocrlf=false", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def write(repo: str, name: str, text: str) -> None:
    with open(os.path.join(repo, name), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


class Repo(unittest.TestCase):
    """A fresh repository per test, with origin/main pointing at main."""

    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="ast_pipeline_test_")
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "test")

    def tearDown(self):
        gc.collect()
        shutil.rmtree(self.repo, ignore_errors=True)

    def commit(self, message: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def publish_main(self) -> None:
        git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        git(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")


class MergeCommitPRs(Repo):
    def test_a_pr_merged_with_a_merge_commit_gets_its_real_base(self):
        write(self.repo, "A.java", "class A {\n  int f() { return 1; }\n}\n")
        base = self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        write(self.repo, "A.java", "class A {\n  int f() { return 2; }\n}\n")
        head = self.commit("pr")
        git(self.repo, "checkout", "-q", "main")
        write(self.repo, "B.java", "class B {}\n")
        self.commit("other work")
        git(self.repo, "merge", "-q", "--no-ff", "feature", "-m", "Merge PR")
        self.publish_main()

        with GitSourceProvider(self.repo) as provider:
            self.assertEqual(provider.default_branch, "origin/main")
            self.assertEqual(provider.merge_base(head), base)
            doc = {"pr_number": 7, "commits": [{"sha": head}],
                   "files": [{"filename": "A.java", "status": "modified"}]}
            versions = versions_for_pr(provider, doc)["A.java"]
        self.assertIn(b"return 1", versions.before)
        self.assertIn(b"return 2", versions.after)

    def test_an_open_pr_still_uses_the_ordinary_merge_base(self):
        write(self.repo, "A.java", "class A {}\n")
        base = self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        write(self.repo, "A.java", "class A { int x; }\n")
        head = self.commit("pr")
        git(self.repo, "checkout", "-q", "main")
        self.publish_main()
        with GitSourceProvider(self.repo) as provider:
            self.assertEqual(provider.merge_base(head), base)


class Renames(Repo):
    def setUp(self):
        super().setUp()
        write(self.repo, "Old.java", "class Old {\n  int f() { return 1; }\n  int g() { return 2; }\n}\n")
        self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        git(self.repo, "mv", "Old.java", "New.java")
        write(self.repo, "New.java", "class Old {\n  int f() { return 10; }\n  int g() { return 2; }\n}\n")
        self.head = self.commit("rename and edit")
        git(self.repo, "checkout", "-q", "main")
        self.publish_main()

    def test_the_old_path_is_recovered_when_it_was_never_stored(self):
        doc = {"pr_number": 9, "commits": [{"sha": self.head}],
               "files": [{"filename": "New.java", "status": "renamed"}]}
        with GitSourceProvider(self.repo) as provider:
            versions = versions_for_pr(provider, doc)["New.java"]
        self.assertEqual(versions.before_path, "Old.java")
        self.assertTrue(versions.is_renamed)
        self.assertFalse(versions.is_added)

    def test_an_unrecoverable_rename_is_flagged_not_treated_as_added(self):
        with GitSourceProvider(self.repo) as provider:
            base = provider.merge_base(self.head)
            versions = provider.versions_for_file(base, self.head, "Nowhere.java", "renamed")
        self.assertTrue(versions.before_unknown)
        self.assertFalse(versions.is_added)


class Lifecycle(Repo):
    def test_an_unclosed_provider_is_released_with_its_process(self):
        write(self.repo, "A.java", "class A {}\n")
        self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")
        write(self.repo, "A.java", "class A { int x; }\n")
        head = self.commit("pr")
        git(self.repo, "checkout", "-q", "main")
        self.publish_main()

        provider = GitSourceProvider(self.repo)
        provider.merge_base(head)
        provider.file_at(head, "A.java")
        process = provider._batch
        ref = weakref.ref(provider)
        del provider
        gc.collect()

        self.assertIsNone(ref())
        deadline = time.time() + 5
        while process.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        self.assertIsNotNone(process.poll())

    def test_a_git_timeout_is_reported_as_unavailable(self):
        write(self.repo, "A.java", "class A {}\n")
        self.commit("base")
        self.publish_main()
        with GitSourceProvider(self.repo) as provider:
            timeout = subprocess.TimeoutExpired(cmd="git", timeout=120)
            with mock.patch.object(sp.subprocess, "run", side_effect=timeout):
                with self.assertRaises(SourceUnavailable):
                    provider.merge_base("HEAD")


if __name__ == "__main__":
    unittest.main()
