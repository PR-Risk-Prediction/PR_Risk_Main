"""The PR's own diff of one file, the text the code embedding reads (graph_building/pr_diff.py)."""

import unittest

import support  # noqa: F401  (sets import paths)
from pr_diff import decode, embeddable, file_diff
from text_embedding.clean_text import clean_code_patch


class FileDiff(unittest.TestCase):
    def test_a_modified_file_gives_github_style_hunks(self):
        diff = file_diff("a\nb\nc\nd\n", "a\nB\nc\nd\n")
        lines = diff.split("\n")
        self.assertEqual(lines[0], "@@ -1,4 +1,4 @@")
        self.assertEqual(lines[1:], [" a", "-b", "+B", " c", " d"])
        self.assertFalse(any(line.startswith(("--- ", "+++ ")) for line in lines))

    def test_added_and_removed_files_diff_against_empty_text(self):
        self.assertEqual(file_diff("", "x\ny\n").split("\n")[1:], ["+x", "+y"])
        self.assertEqual(file_diff("x\ny\n", "").split("\n")[1:], ["-x", "-y"])

    def test_no_change_and_binary_give_no_text(self):
        self.assertEqual(file_diff("same\n", "same\n"), "")
        self.assertEqual(file_diff(None, "text\n"), "")
        self.assertEqual(file_diff("text\n", None), "")

    def test_a_body_line_that_looks_like_a_header_is_kept(self):
        # A removed line "-- note" reads "--- note" in the diff. Only difflib's own two headers go.
        diff = file_diff("-- note\nkeep\n", "keep\n")
        self.assertIn("--- note", diff.split("\n"))

    def test_the_seniors_cleaning_reads_it_like_a_github_patch(self):
        github_patch = "@@ -1,3 +1,3 @@\n int len = s.length();\n-if (len > n)\n+if (len >= n)"
        ours = file_diff("int len = s.length();\nif (len > n)\n", "int len = s.length();\nif (len >= n)\n")
        self.assertEqual(clean_code_patch(ours), clean_code_patch(github_patch))
        self.assertEqual(clean_code_patch(ours), "int len = s.length();\nif (len > n)\nif (len >= n)")


class Embeddable(unittest.TestCase):
    def test_a_diff_with_code_is_kept_as_it_is(self):
        diff = file_diff("a\n", "b\n")
        self.assertEqual(embeddable(diff), diff)

    def test_a_diff_the_cleaning_leaves_blank_gets_no_text(self):
        # An added file holding one newline, and a diff that only adds blank lines.
        self.assertEqual(embeddable(file_diff("", "\n")), "")
        self.assertEqual(embeddable(file_diff("\n\n", "\n\n\n\n")), "")
        self.assertEqual(embeddable(""), "")

    def test_the_seniors_codebert_call_refuses_that_blank_text(self):
        # Why the rule exists: given the diff, their file encoder would fail the whole PR.
        from text_embedding.codebert_embedding import embed_with_codebert
        with self.assertRaises(ValueError):
            embed_with_codebert(text=clean_code_patch(file_diff("", "\n")), tokenizer=None, model=None)


class Decode(unittest.TestCase):
    def test_sides_text_and_binary(self):
        self.assertEqual(decode(None), "")
        self.assertEqual(decode(b"class A {}\n"), "class A {}\n")
        self.assertIsNone(decode(b"\x89PNG\r\n\x1a\n\0\0\0"))
        self.assertEqual(decode(b"caf\xe9\n"), "caf�\n")       # undecodable bytes are replaced, not dropped


if __name__ == "__main__":
    unittest.main()
