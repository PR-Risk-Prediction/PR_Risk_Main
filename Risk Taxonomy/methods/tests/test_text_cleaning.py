from __future__ import annotations

import sys
import unittest
from pathlib import Path


METHODS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(METHODS_DIR))

from common.text_cleaning import ANALYSIS_TEXT_POLICY_VERSION, build_analysis_text


class AnalysisTextTests(unittest.TestCase):
    def test_problem_and_repair_are_preserved_while_templates_are_removed(self) -> None:
        description = (
            "Restarting a Camel route can raise NullPointerException because the route "
            "state has already been removed from the registry."
        )
        row = {
            "project": "camel",
            "repository": "apache/camel",
            "jira_title": "CAMEL-1234 Route restart throws NullPointerException",
            "jira_description": description,
            "fixing_prs": [
                {
                    "title": "CAMEL-1234 Guard missing route state",
                    "body": (
                        "Thank you for your contribution.\n"
                        "## Checklist\n"
                        "- [x] I have run the tests\n"
                        "<!-- explain the change -->\n"
                        f"{description}\n\n"
                        "Return early when the route state is absent. "
                        "Regression coverage restarts the route twice.\n"
                        "Signed-off-by: Example <example@example.com>"
                    ),
                }
            ],
        }

        result = build_analysis_text(row)

        self.assertTrue(result.text.startswith("Problem:\n"))
        self.assertIn("Repair:\n", result.text)
        self.assertIn("NullPointerException", result.text)
        self.assertIn("Return early when the route state is absent", result.text)
        self.assertNotIn("CAMEL-1234", result.text)
        self.assertNotIn("Thank you", result.text)
        self.assertNotIn("Checklist", result.text)
        self.assertNotIn("Signed-off-by", result.text)
        self.assertNotIn("apache", result.text.lower())
        self.assertEqual(result.text.lower().count("restarting a route"), 1)
        self.assertGreaterEqual(result.cleaning_log["checklist_lines_removed"], 1)
        self.assertEqual(result.cleaning_log["exact_issue_description_copies_removed"], 1)

    def test_legacy_model_text_is_a_safe_fallback(self) -> None:
        result = build_analysis_text(
            {
                "project": "beam",
                "model_text": "BEAM-99 Failure while decoding a malformed row.",
            }
        )
        self.assertEqual(result.text, "Failure while decoding a malformed row.")
        self.assertEqual(result.cleaning_log["model_text_fallbacks"], 1)
        self.assertTrue(ANALYSIS_TEXT_POLICY_VERSION.startswith("analysis-text-v"))

    def test_research_guided_artifacts_are_removed_without_losing_the_failure(self) -> None:
        row = {
            "project": "flink",
            "repository": "apache/flink",
            "jira_title": "Checkpoint recovery fails after a worker restart",
            "jira_description": (
                "Recovery fails because the checkpoint metadata references an unavailable state file.\n"
                "```text\n"
                "2026-10-03 08:54:35 ERROR org.apache.flink.runtime.Worker\n"
                "java.lang.NullPointerException: state handle is null\n"
                "    at org.apache.flink.runtime.Worker.restore(Worker.java:417)\n"
                "```\n"
                "08:54:35.123 INFO org.apache.flink.runtime.Worker - retrying\n"
                "at org.apache.flink.runtime.Worker.restore(Worker.java:417)\n"
                "Artifact: /home/jenkins/.m2/repository/org/apache/flink/flink-dist/2.1.1/flink-dist-2.1.1.jar\n"
                "Commit 7f8a6d7fa70086c7f730d4d9cecd12d2 caused the regression."
            ),
            "fixing_prs": [
                {
                    "title": "Validate checkpoint state before restoration",
                    "body": (
                        "The repair rejects missing state metadata before the restore operation.\n"
                        "TEST-INFO: org.apache.flink.runtime.WorkerTest\n"
                        "Tests run: 24, Failures: 0\n"
                        "The recovery path now reports a clear failure and allows a clean retry."
                    ),
                }
            ],
        }

        result = build_analysis_text(row)

        self.assertIn("checkpoint metadata", result.text.lower())
        self.assertIn("clean retry", result.text.lower())
        self.assertIn("NullPointerException", result.text)
        self.assertNotIn("08:54:35", result.text)
        self.assertNotIn("Worker.java:417", result.text)
        self.assertNotIn("7f8a6d7fa700", result.text)
        self.assertNotIn("/home/jenkins", result.text)
        self.assertNotIn("flink-dist-2.1.1.jar", result.text)
        self.assertNotIn("TEST-INFO", result.text)
        self.assertEqual(result.cleaning_log["marked_artifact_blocks_removed"], 1)
        self.assertGreaterEqual(result.cleaning_log["stack_trace_lines_removed"], 1)
        self.assertGreaterEqual(result.cleaning_log["log_lines_removed"], 1)
        self.assertGreaterEqual(result.cleaning_log["build_output_lines_removed"], 2)
        self.assertGreaterEqual(result.cleaning_log["exception_types_preserved"], 1)
        self.assertEqual(ANALYSIS_TEXT_POLICY_VERSION, "analysis-text-v2.0.0")

    def test_long_test_identifier_in_issue_title_is_preserved(self) -> None:
        identifier = (
            "AdaptiveExecutionPlanSchedulingContextTest."
            "testGetParallelismAndMaxParallelism"
        )
        result = build_analysis_text(
            {
                "project": "flink",
                "repository": "apache/flink",
                "jira_title": f"{identifier} fails",
                "jira_description": "{code}\n12:00:00 [ERROR] expected 5 but was 128\n{code}",
            }
        )

        self.assertIn(identifier, result.text)
        self.assertIn("fails", result.text)

    def test_documentation_issue_title_is_not_mistaken_for_template_heading(self) -> None:
        result = build_analysis_text(
            {
                "project": "beam",
                "repository": "apache/beam",
                "jira_title": (
                    "Documentation mistake in the global window example refers "
                    "to session windows"
                ),
                "fixing_prs": [
                    {
                        "title": "BEAM-9038 Fix global window example",
                        "body": "R: @reviewer\nThank you for your contribution!",
                    }
                ],
            }
        )

        self.assertIn("Documentation mistake", result.problem_text)
        self.assertNotIn("R: @reviewer", result.text)

    def test_removed_version_does_not_leave_isolated_punctuation(self) -> None:
        result = build_analysis_text(
            {
                "jira_title": (
                    "Documentation mistake in version 8.3.4. Global window "
                    "example refers to session windows"
                )
            }
        )

        self.assertNotIn("version .", result.text)
        self.assertIn("version Global window", result.text)


if __name__ == "__main__":
    unittest.main()
