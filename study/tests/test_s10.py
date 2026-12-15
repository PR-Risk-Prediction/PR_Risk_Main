"""S10 line extraction and mapping through a real temporary Git history."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY))
from s10_damaged_lines import GitEvidence, deleted_lines, parse_blame, shown_path, useful


class Parsers(unittest.TestCase):
    def test_the_report_names_no_local_folder(self):
        self.assertEqual(shown_path(STUDY.parent / "repos" / "kafka_repo"), "repos/kafka_repo")
        self.assertEqual(shown_path(Path(tempfile.gettempdir()) / "kafka_repo"), "kafka_repo")

    def test_zero_context_diff_tracks_only_old_side_lines(self):
        diff = """@@ -2,2 +2,2 @@\n-old two\n+new two\n-old three\n+new three\n@@ -8 +8,0 @@\n-gone\n"""
        self.assertEqual(deleted_lines(diff), {2: "old two", 3: "old three", 8: "gone"})

    def test_szz_comment_filter_is_preserved(self):
        self.assertFalse(useful("   // reason"))
        self.assertFalse(useful(" * detail"))
        self.assertFalse(useful(""))
        self.assertTrue(useful("value = 1; // code"))

    def test_line_porcelain_keeps_origin_identity_and_path(self):
        text = """0123456789abcdef0123456789abcdef01234567 4 9 1\nauthor A\nfilename old/A.java\n\tvalue = 1;\n"""
        line = parse_blame(text)[0]
        self.assertEqual((line.commit, line.origin_line, line.final_line, line.origin_path, line.text),
                         ("0123456789abcdef0123456789abcdef01234567", 4, 9, "old/A.java", "value = 1;"))


class RealHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git("init")
        self.git("config", "user.name", "S10 test")
        self.git("config", "user.email", "s10@example.test")
        self.path = self.repo / "A.java"
        self.path.write_text("class A {\n  int value = 0;\n  int base = 0;\n}\n")
        self.base = self.commit("base")
        self.path.write_text("class A {\n  int value = 1;\n  int base = 0;\n}\n")
        self.pr_commit = self.commit("PR change")
        self.git("tag", "pr-head", self.pr_commit)
        self.git("checkout", "-b", "main", self.base)
        self.path.write_text("class A {\n  int upstream = 9;\n  int value = 0;\n  int base = 0;\n}\n")
        self.commit("upstream drift")
        self.path.write_text("class A {\n  int upstream = 9;\n  int value = 1;\n  int base = 0;\n}\n")
        self.bic = self.commit("squash merge")
        self.path.write_text("class A {\n  int upstream = 9;\n    int value = 1;\n  int base = 0;\n}\n")
        self.commit("later whitespace only")
        self.path.write_text("class A {\n  int upstream = 9;\n    int value = 2;\n  int base = 3;\n}\n")
        self.fix = self.commit("later fix")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout.strip()

    def commit(self, message):
        self.git("add", "A.java")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def test_fix_line_maps_to_the_same_origin_in_pr_head(self):
        self.assertNotEqual(self.git("merge-base", self.bic, "pr-head"), self.bic)
        evidence = GitEvidence(self.repo)
        self.assertEqual(evidence.map_line("pr-head", "A.java", self.bic, "A.java", 2), 3)
        status, deleted, blamed, mapped = evidence.line_evidence(
            self.bic, self.fix, "A.java", "pr-head", "A.java")
        self.assertEqual(status, "mapped")
        self.assertEqual(deleted, 2)
        self.assertEqual([(line.origin_line, line.final_line) for line in blamed], [(3, 3)])
        self.assertEqual([(line.origin_line, line.final_line, line.text.strip()) for line in mapped],
                         [(3, 2, "int value = 1;")])
        self.assertEqual(mapped[0].text, "  int value = 1;")

    def test_a_fix_line_from_before_the_pr_is_not_damage(self):
        status, _, blamed, mapped = GitEvidence(self.repo).line_evidence(
            self.bic, self.fix, "A.java", "pr-head", "A.java")
        self.assertEqual(status, "mapped")
        self.assertEqual(len(blamed), 1)
        self.assertEqual(len(mapped), 1)

    def test_wrong_pr_head_and_path_fail_explicitly(self):
        evidence = GitEvidence(self.repo)
        status = evidence.line_evidence(self.bic, self.fix, "A.java", f"{self.bic}^", "A.java")[0]
        self.assertEqual(status, "no_head_mapping")
        status = evidence.line_evidence(self.bic, self.fix, "A.java", "pr-head", "missing.java")[0]
        self.assertEqual(status, "pr_path_missing")


if __name__ == "__main__":
    unittest.main()
