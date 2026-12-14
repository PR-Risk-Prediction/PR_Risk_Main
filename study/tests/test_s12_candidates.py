import sys
import unittest
from pathlib import Path

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

from s12_candidates import (  # noqa: E402
    CandidateEdit,
    apply_edits,
    candidate_from_record,
    candidate_record,
    changed_scopes,
    compatible,
    greedy_search,
    mutation_candidates,
    undo_candidates,
)
from s12_controls import FILE_SCOPE, Mutation, Scope, Unit  # noqa: E402

BUILDING = STUDY.parent / "HeterogeneousGraphBuilding"
if str(BUILDING) not in sys.path:
    sys.path.insert(0, str(BUILDING))
from ast_pipeline.parse import JavaParser  # noqa: E402
from graph_schema import METHOD_COLUMNS  # noqa: E402


BEFORE = b"""class A {
    static final int LIMIT = 3;
    int f(int x) {
        if (x > 0) return 1;
        if (x == 0) return 0;
        return -1;
    }
}
"""

AFTER = b"""class A {
    static final int LIMIT = 4;
    int f(int x) {
        if (x >= 0) return 2;
        int y = 3;
        return -1;
    }
}
"""


class CandidateGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.parser = JavaParser(strict=True)
        self.base = {"A.java": BEFORE}
        self.head = {"A.java": AFTER}

    def test_undo_candidates_are_parseable_and_include_restore(self):
        candidates = undo_candidates(self.base, self.head, self.parser)
        self.assertTrue(candidates)
        outputs = [apply_edits(self.head, [candidate])["A.java"] for candidate in candidates]
        self.assertTrue(any(b"x > 0" in source and b"return 1" in source for source in outputs))
        self.assertTrue(any(b"x == 0" in source and b"return 0" in source for source in outputs))
        self.assertTrue(all(self.parser.parse(source, "A.java").parse_ok for source in outputs))

    def test_g2_respects_allowed_method_scope_and_never_neutralises_statement(self):
        allowed = {Scope("A.java", "A.f(int)")}
        candidates = mutation_candidates(self.head, allowed, self.parser)
        self.assertTrue(candidates)
        self.assertTrue(all(candidate.scope in allowed for candidate in candidates))
        self.assertTrue(all(candidate.mutation.replacement != b";" for candidate in candidates))
        self.assertTrue(any(candidate.mutation.original == b">=" for candidate in candidates))

    def test_same_unit_alternatives_are_incompatible(self):
        candidates = mutation_candidates(self.head, {Scope("A.java", "A.f(int)")}, self.parser)
        by_unit = {}
        for candidate in candidates:
            key = (candidate.mutation.unit.start_byte, candidate.mutation.unit.end_byte)
            if key in by_unit:
                self.assertFalse(compatible([by_unit[key]], candidate))
                return
            by_unit[key] = candidate
        self.fail("fixture did not produce two alternatives in one unit")

    def test_candidate_cache_round_trip_is_byte_exact(self):
        candidate = mutation_candidates(self.head, {Scope("A.java", "A.f(int)")}, self.parser)[0]
        restored = candidate_from_record(candidate_record(candidate))
        self.assertEqual(restored, candidate)

    def test_changed_scopes_translates_graph_file_scope(self):
        x = np.zeros((2, len(METHOD_COLUMNS)), dtype=np.float32)
        x[:, METHOD_COLUMNS.index("n_inserted")] = 1
        x[1, METHOD_COLUMNS.index("is_file_scope")] = 1
        graph = {
            "file": {"filenames": ["A.java"]},
            "method": {"x": x, "num_nodes": 2, "file_index": np.array([0, 0]),
                       "names": ["A.f(int)", "<file-scope>"]},
        }
        self.assertEqual(changed_scopes(graph), {Scope("A.java", "A.f(int)"), Scope("A.java", FILE_SCOPE)})

    def test_greedy_search_opens_next_tier_then_returns_to_g1(self):
        source = {"A.java": b"abc"}

        def edit(generator, identifier, start, original, replacement):
            unit = Unit("A.java", "A.f()", start, start + 1, "expression_statement")
            mutation = Mutation(unit, start, start + 1, original, replacement)
            return CandidateEdit(generator, identifier, mutation, 1, 1)

        g1 = edit("G1", "g1", 0, b"a", b"A")
        g2 = edit("G2", "g2", 1, b"b", b"B")

        def score(files):
            out = []
            for row in files:
                value = row["A.java"]
                out.append(0.4 if b"A" in value and b"B" in value else
                           0.8 if b"A" in value else 0.5)
            return out

        result = greedy_search(source, [("G1", [g1]), ("G2", [g2])], score,
                               original_prob=0.7, threshold=0.45)
        self.assertTrue(result.cleared)
        self.assertEqual([row.generator for row in result.selected], ["G2", "G1"])
        self.assertEqual(result.probabilities, (0.5, 0.4))
        self.assertEqual(result.model_calls, 3)


if __name__ == "__main__":
    unittest.main()
