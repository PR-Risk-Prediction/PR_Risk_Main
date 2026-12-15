from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

from s12_fim import candidate_from_completion, factual_rankings, gaps_for_pair  # noqa: E402

BUILDING = STUDY.parent / "HeterogeneousGraphBuilding"
if str(BUILDING) not in sys.path:
    sys.path.insert(0, str(BUILDING))
from ast_pipeline.parse import JavaParser, iter_named  # noqa: E402
from graph_schema import AST_COLUMNS  # noqa: E402


SOURCE = b"""class A {
    static final int LIMIT = 4;
    int f(int x) {
        int y = x + LIMIT;
        return y;
    }
}
"""


def fixture():
    parser = JavaParser(strict=True)
    parsed = parser.parse(SOURCE, "A.java")
    method = next(node for node in iter_named(parsed.root) if node.type == "method_declaration")
    start_line = SOURCE.count(b"\n", 0, method.start_byte) + 1
    end_line = SOURCE.count(b"\n", 0, method.end_byte - 1) + 1
    graph = {
        "file": {"filenames": ["A.java"]},
        "method": {
            "num_nodes": 1,
            "names": ["A.f(int)"],
            "file_index": np.array([0]),
            "span": np.array([[start_line, end_line, method.start_byte, method.end_byte]]),
        },
        "ast": {
            "num_nodes": 1,
            "x": np.eye(1, len(AST_COLUMNS), AST_COLUMNS.index("action_updated"), dtype=np.float32),
            "after_span": np.array([[4, 4, SOURCE.index(b"int y"), SOURCE.index(b"int y") + 5]]),
        },
        ("ast", "in_method", "method"): {"edge_index": np.array([[0], [0]])},
    }
    method_id = f"A.java:{start_line}-{end_line}:A.f(int)"
    return parser, graph, method_id


class FimTests(unittest.TestCase):
    def test_reads_only_complete_gnnexplainer_rankings(self):
        with tempfile.TemporaryDirectory(prefix="fim_rows_") as raw:
            path = Path(raw) / "rows.csv"
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["pr_number", "seed", "ranker", "level", "ranking"])
                writer.writeheader()
                writer.writerow({"pr_number": 7, "seed": 42, "ranker": "gnnexplainer",
                                 "level": "method", "ranking": json.dumps(["m"])})
                writer.writerow({"pr_number": 7, "seed": 42, "ranker": "gnnexplainer",
                                 "level": "line", "ranking": json.dumps(["l"])})
                writer.writerow({"pr_number": 7, "seed": 42, "ranker": "largest",
                                 "level": "method", "ranking": json.dumps(["wrong"])})
            self.assertEqual(factual_rankings(path), {(7, 42): {"method": ["m"], "line": ["l"]}})

    def test_gap_placement_is_bounded_to_factual_method(self):
        parser, graph, method_id = fixture()
        gaps = gaps_for_pair(graph, {"A.java": SOURCE}, [method_id],
                             ["A.java:4", "A.java:5"], parser)
        self.assertTrue(any(gap.kind == "statement" for gap in gaps))
        self.assertTrue(any(gap.kind == "identifier" for gap in gaps))
        self.assertLessEqual(sum(gap.kind == "statement" for gap in gaps), 5)
        self.assertLessEqual(sum(gap.kind == "identifier" for gap in gaps), 5)
        self.assertTrue(all(gap.scope == "A.f(int)" for gap in gaps))

    def test_identifier_completion_must_already_occur_and_parse(self):
        parser, graph, method_id = fixture()
        gaps = gaps_for_pair(graph, {"A.java": SOURCE}, [method_id], ["A.java:4"], parser)
        gap = next(value for value in gaps if value.kind == "identifier" and value.original == b"x")
        candidate = candidate_from_completion(gap, "LIMIT extra text", SOURCE, parser)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.generator, "G3")
        self.assertIsNone(candidate_from_completion(gap, "unknownName", SOURCE, parser))

    def test_statement_completion_keeps_one_parseable_statement(self):
        parser, graph, method_id = fixture()
        gaps = gaps_for_pair(graph, {"A.java": SOURCE}, [method_id], ["A.java:4"], parser)
        gap = next(value for value in gaps if value.kind == "statement")
        candidate = candidate_from_completion(gap, "if (x < 0) return -2; ignored", SOURCE, parser)
        self.assertIsNotNone(candidate)
        self.assertIn(b"return -2;", candidate.mutation.replacement)
        self.assertNotIn(b"ignored", candidate.mutation.replacement)


if __name__ == "__main__":
    unittest.main()

