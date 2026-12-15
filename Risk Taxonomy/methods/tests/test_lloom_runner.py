import importlib.util
import argparse
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd


METHODS_DIR = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lloom_runner", METHODS_DIR / "lloom" / "run.py")
lloom_runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lloom_runner
spec.loader.exec_module(lloom_runner)


class LLooMRunnerTests(unittest.TestCase):
    def test_gemini_provider_uses_gemini_defaults(self):
        args = argparse.Namespace(
            provider="gemini", distill_model=None, embedding_model=None,
            synthesis_model=None, score_model=None,
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False):
            lloom_runner.load_environment(args)
        self.assertEqual(args.provider, "gemini")
        self.assertEqual(args.distill_model, "gemini-3.5-flash-lite")
        self.assertEqual(args.embedding_model, "gemini-embedding-001")
        self.assertEqual(args.synthesis_model, "gemini-3.8-flash")
        self.assertEqual(args.score_model, "gemini-3.5-flash-lite")

    def test_score_rows_applies_threshold_and_validates_quote(self):
        frame = pd.DataFrame(
            [
                {
                    "doc_id": "e1", "text": "Authorization was bypassed by the request.",
                    "concept_id": "c1", "concept_name": "Security Risk",
                    "concept_prompt": "Does it describe a security failure?", "score": 1.0,
                    "rationale": "Direct evidence", "highlight": "Authorization was bypassed",
                },
                {
                    "doc_id": "e2", "text": "A harmless cleanup.", "concept_id": "c1",
                    "concept_name": "Security Risk", "concept_prompt": "Security?", "score": 0.75,
                    "rationale": "Weak", "highlight": "not in text",
                },
            ]
        )
        rows = lloom_runner.score_rows(frame, 1.0)
        self.assertTrue(rows[0]["matched"])
        self.assertTrue(rows[0]["evidence_valid"])
        self.assertFalse(rows[1]["matched"])
        self.assertFalse(rows[1]["evidence_valid"])


if __name__ == "__main__":
    unittest.main()
