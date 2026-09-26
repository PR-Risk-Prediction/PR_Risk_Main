"""Method signatures and the committed node kind vocabulary."""

from __future__ import annotations

import os
import tempfile
import unittest

from ast_pipeline.parse import (
    DEFAULT_VOCABULARY_PATH,
    JavaParser,
    KindVocabulary,
    build_default_vocabulary,
)


class Signatures(unittest.TestCase):
    def test_parameter_types_tell_overloads_apart(self):
        source = (
            b"class A {\n"
            b"  A(int x, java.util.List<String> ys) {}\n"
            b"  A() {}\n"
            b"  void v(final int... xs) {}\n"
            b"  int[] g(Map<K, V> m, int a[]) { return null; }\n"
            b"}\n"
        )
        signatures = [m.signature for m in JavaParser().parse(source).methods()]
        self.assertEqual(
            signatures,
            [
                "A.A(int, java.util.List<String>)",
                "A.A()",
                "A.v(int...)",
                "A.g(Map<K, V>, int[])",
                "<file-scope>",
            ],
        )


class Vocabulary(unittest.TestCase):
    def test_the_committed_file_exists_and_is_what_the_parser_uses(self):
        self.assertTrue(os.path.isfile(DEFAULT_VOCABULARY_PATH))
        committed = KindVocabulary.load(DEFAULT_VOCABULARY_PATH)
        self.assertEqual(JavaParser().vocabulary.digest, committed.digest)

    def test_the_committed_file_covers_the_pinned_grammar(self):
        # Fails when the installed grammar gains kinds the file lacks. Extend
        # the file with KindVocabulary.extended(); never regenerate it.
        committed = KindVocabulary.load(DEFAULT_VOCABULARY_PATH)
        self.assertEqual(set(build_default_vocabulary().kinds) - set(committed.kinds), set())

    def test_extending_never_moves_an_existing_id(self):
        vocab = KindVocabulary.load(DEFAULT_VOCABULARY_PATH)
        extended = vocab.extended(["aaa_sorts_first", "zzz_sorts_last"])
        for kind in vocab.kinds:
            self.assertEqual(extended.id_for(kind), vocab.id_for(kind))
        self.assertEqual(extended.id_for("aaa_sorts_first"), len(vocab.kinds) + 1)

    def test_save_and_load_keep_the_order(self):
        vocab = KindVocabulary(["zeta", "alpha", "mid"], abi_version=14)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "kinds.json")
            vocab.save(path)
            loaded = KindVocabulary.load(path)
        self.assertEqual(loaded.kinds, ("zeta", "alpha", "mid"))
        self.assertEqual(loaded.id_for("zeta"), 1)

    def test_unknown_kinds_map_to_zero(self):
        vocab = KindVocabulary.load(DEFAULT_VOCABULARY_PATH)
        self.assertEqual(vocab.id_for("not_a_real_kind"), KindVocabulary.UNKNOWN_ID)


if __name__ == "__main__":
    unittest.main()
