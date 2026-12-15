"""clean_pr_documents: stored PR documents made consistent with the PR's real change (S9 decision D2)."""

from __future__ import annotations

import copy
import unittest

import support  # noqa: F401  (sets import paths)

from ast_pipeline.source_provider import ChangedFile
from real_change import clean_pr_documents, commit_only, file_aliases, names_by_file


def row(name, status, additions, deletions):
    return {"filename": name, "status": status, "additions": additions, "deletions": deletions,
            "changes": additions + deletions, "patch": "@@"}


MERGE = "m" * 40

# The stored rows of a PR that edited B, renamed it to C, merged main (bringing in F and resolving a
# conflict in A), then added D and removed E. Kafka's stored rows never carry previous_filename.
RAW = {
    "pr_number": 7,
    "commits": [
        {"sha": "1" * 40, "additions": 1, "deletions": 1, "total": 2, "files": [row("B.java", "modified", 1, 1)]},
        {"sha": "2" * 40, "additions": 3, "deletions": 2, "total": 5,
         "files": [row("C.java", "renamed", 2, 1), row("A.java", "modified", 1, 1)]},
        {"sha": MERGE, "additions": 40, "deletions": 3, "total": 43,
         "files": [row("F.java", "added", 38, 0), row("A.java", "modified", 2, 3)]},
        {"sha": "3" * 40, "additions": 1, "deletions": 1, "total": 2,
         "files": [row("D.java", "added", 1, 0), row("E.java", "removed", 0, 1)]},
    ],
    "files": [row("B.java", "modified", 1, 1), row("C.java", "renamed", 2, 1), row("A.java", "modified", 3, 4),
              row("F.java", "added", 38, 0), row("D.java", "added", 1, 0), row("E.java", "removed", 0, 1)],
}
CHANGED = [ChangedFile("A.java", "modified", 3, 3), ChangedFile("C.java", "renamed", 3, 2, old_path="B.java"),
           ChangedFile("D.java", "added", 1, 0), ChangedFile("E.java", "removed", 0, 1)]
RENAMES = (("B.java", "C.java"),)


class CleanDocuments(unittest.TestCase):
    def setUp(self):
        self.raw = copy.deepcopy(RAW)
        self.cleaned = clean_pr_documents(self.raw, CHANGED, {MERGE}, RENAMES)

    def test_file_rows_are_the_real_change(self):
        files = self.cleaned.raw["files"]
        self.assertEqual([f["filename"] for f in files], ["A.java", "C.java", "D.java", "E.java"])
        self.assertEqual(files[0], {"filename": "A.java", "status": "modified", "additions": 3,
                                    "deletions": 3, "changes": 6})
        self.assertEqual(files[1]["previous_filename"], "B.java")
        self.assertNotIn("patch", files[0])

    def test_merge_commits_keep_only_real_change_rows(self):
        merge = self.cleaned.raw["commits"][2]
        self.assertEqual([f["filename"] for f in merge["files"]], ["A.java"])
        self.assertEqual((merge["additions"], merge["deletions"], merge["total"]), (2, 3, 5))

    def test_other_commits_are_unchanged(self):
        for i in (0, 1, 3):
            self.assertEqual(self.cleaned.raw["commits"][i], RAW["commits"][i])

    def test_older_names_alias_to_the_file(self):
        self.assertEqual(self.cleaned.aliases, {"B.java": "C.java"})

    def test_stats(self):
        self.assertEqual(self.cleaned.stats, {
            "files": 4, "merge_commits": 1, "merge_rows_kept": 1, "merge_rows_dropped": 1,
            "aliases": 1, "ambiguous_names": 0, "files_without_commit": 0})

    def test_the_input_is_not_modified(self):
        self.assertEqual(self.raw, RAW)


class Aliases(unittest.TestCase):
    def test_a_merge_with_no_real_change_rows_has_zero_totals(self):
        c = commit_only({"sha": MERGE, "additions": 9, "deletions": 9, "total": 18, "files": []}, [])
        self.assertEqual((c["additions"], c["deletions"], c["total"], c["files"]), (0, 0, 0, []))

    def test_a_name_that_is_a_path_is_never_an_alias(self):
        # A was renamed to Z, and a new file A was added: rows under "A.java" belong to the new file.
        changed = [ChangedFile("Z.java", "renamed", 1, 1, old_path="A.java"), ChangedFile("A.java", "added", 5, 0)]
        raw = {"commits": [{"sha": "1" * 40, "files": [row("A.java", "modified", 1, 1)]}]}
        by_file = names_by_file(changed, raw, (("A.java", "Z.java"),))
        aliases, ambiguous = file_aliases(changed, by_file)
        self.assertEqual(aliases, {})
        self.assertEqual(ambiguous, [])

    def test_a_name_claimed_by_two_files_is_ambiguous(self):
        changed = [ChangedFile("X.java", "modified", 1, 1), ChangedFile("Y.java", "modified", 1, 1)]
        by_file = {"X.java": {"X.java", "Old.java"}, "Y.java": {"Y.java", "Old.java"}}
        aliases, ambiguous = file_aliases(changed, by_file)
        self.assertEqual(aliases, {"Old.java": "X.java"})
        self.assertEqual(ambiguous, ["Old.java"])


if __name__ == "__main__":
    unittest.main()
