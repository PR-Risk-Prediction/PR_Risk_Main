from __future__ import annotations

import csv
import json
import sqlite3
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

from s12_candidates import CandidateEdit, SearchResult  # noqa: E402
from s12_controls import Mutation, Scope, Unit  # noqa: E402
from s12_engine import FimCache, baseline_pairs, location_scores  # noqa: E402
from s12_localisation import location_universe  # noqa: E402
from s12_source_cache import SQLiteSourceCache  # noqa: E402
from test_s12_localisation import graph_fixture  # noqa: E402


class EngineTests(unittest.TestCase):
    def test_baseline_pair_values_must_agree_across_ranker_rows(self):
        with tempfile.TemporaryDirectory(prefix="engine_rows_") as raw:
            path = Path(raw) / "rows.csv"
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["pr_number", "seed", "original_prob", "threshold"])
                writer.writeheader()
                writer.writerow({"pr_number": 7, "seed": 42, "original_prob": 0.8, "threshold": 0.5})
                writer.writerow({"pr_number": 7, "seed": 42, "original_prob": 0.8, "threshold": 0.5})
            self.assertEqual(baseline_pairs(path), {(7, 42): (0.8, 0.5)})

    def test_only_clearing_edits_receive_marginal_location_scores(self):
        universe = location_universe(graph_fixture(), {("src/A.java", 3)})
        method = next(iter(universe.methods.values()))
        unit = Unit(method.path, method.name, 1, 2, "return_statement")
        edit = CandidateEdit("G1", "id", Mutation(unit, 1, 2, b"x", b"y"), 3, 3)
        cleared = SearchResult(True, (edit,), (0.4,), {method.path: b"y"}, 1, 1, 0, "cleared")
        scores = location_scores(cleared, universe, original_prob=0.8)
        self.assertAlmostEqual(scores["method"][method.location_id], 0.4)
        self.assertAlmostEqual(scores["line"]["src/A.java:3"], 0.4)
        failed = SearchResult(False, (edit,), (0.6,), {method.path: b"y"}, 1, 1, 0, "budget_exhausted")
        self.assertEqual(location_scores(failed, universe, 0.8), {"method": {}, "line": {}})

    def test_engine_refuses_an_incomplete_fim_cache(self):
        with tempfile.TemporaryDirectory(prefix="fim_cache_") as raw:
            root = Path(raw)
            (root / "manifest.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not complete"):
                FimCache(root)

    def test_sqlite_source_cache_is_prclone_compatible(self):
        with tempfile.TemporaryDirectory(prefix="source_cache_") as raw:
            path = Path(raw) / "source.sqlite"
            connection = sqlite3.connect(path)
            connection.execute("create table source (commit_sha text, path text, content blob, sha256 text, "
                               "primary key (commit_sha, path)) without rowid")
            connection.execute("create table metadata (key text primary key, value text) without rowid")
            connection.execute("insert into source values (?, ?, ?, ?)",
                               ("c", "A.java", zlib.compress(b"class A {}\n"), "digest"))
            connection.execute("insert into metadata values (?, ?)",
                               ("format", json.dumps("s12-source-cache-v1")))
            connection.commit()
            connection.close()
            cache = SQLiteSourceCache(path)
            try:
                self.assertEqual(cache.file_at("c", "A.java"), b"class A {}\n")
                self.assertIsNone(cache.file_at("missing", "A.java"))
            finally:
                cache.close()


if __name__ == "__main__":
    unittest.main()

