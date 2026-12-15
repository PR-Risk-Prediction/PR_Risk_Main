from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path


METHODS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(METHODS_DIR))

from common.dataset import load_documents, resolve_jsonl, sample_documents


class DatasetLoaderTests(unittest.TestCase):
    def write_rows(self, folder: Path, rows: list[dict], name: str = "episodes.jsonl") -> Path:
        path = folder / name
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        return path

    def test_review_gate_and_split_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = self.write_rows(
                folder,
                [
                    {
                        "episode_id": "episode-1",
                        "model_text": "accepted evidence",
                        "split": "discovery",
                        "project": "beam",
                        "link_review_status": "accepted",
                    },
                    {
                        "episode_id": "episode-2",
                        "model_text": "pending evidence",
                        "split": "discovery",
                        "project": "kafka",
                        "link_review_status": "pending",
                    },
                    {
                        "episode_id": "episode-3",
                        "model_text": "held out evidence",
                        "split": "held_out_evaluation",
                        "project": "beam",
                        "link_review_status": "accepted",
                    },
                ],
            )
            with self.assertRaisesRegex(ValueError, "pending/mixed"):
                load_documents(source, split="discovery")
            documents, metadata = load_documents(
                source,
                split="discovery",
                allow_pending_review=True,
            )
            self.assertEqual([item.episode_id for item in documents], ["episode-1", "episode-2"])
            self.assertEqual(metadata["selected_documents"], 2)

    def test_directory_resolution_and_sampling_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = self.write_rows(
                folder,
                [
                    {
                        "episode_id": f"episode-{index}",
                        "model_text": f"evidence {index}",
                        "split": "discovery",
                        "project": "beam" if index % 2 else "kafka",
                        "link_review_status": "accepted",
                    }
                    for index in range(1, 9)
                ],
            )
            self.assertEqual(resolve_jsonl(folder), source.resolve())
            documents, _ = load_documents(source, split="discovery")
            first = sample_documents(documents, maximum=4, seed=42)
            second = sample_documents(documents, maximum=4, seed=42)
            self.assertEqual(first, second)
            self.assertEqual({item.project for item in first}, {"beam", "kafka"})

    def test_analysis_text_is_preferred_and_structured_rows_are_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = self.write_rows(
                folder,
                [
                    {
                        "episode_id": "episode-prepared",
                        "analysis_text": "prepared topic evidence",
                        "model_text": "unclean template evidence",
                        "split": "discovery",
                        "project": "camel",
                        "link_review_status": "accepted",
                    },
                    {
                        "episode_id": "episode-derived",
                        "jira_title": "Camel route restart throws NullPointerException",
                        "jira_description": "A route restart accesses a missing route state.",
                        "fixing_prs": [
                            {
                                "title": "CAMEL-1234 Guard the route state",
                                "body": "Thank you for your contribution.\n\nReturn before the missing state is accessed.",
                            }
                        ],
                        "model_text": "legacy version",
                        "split": "discovery",
                        "project": "camel",
                        "link_review_status": "accepted",
                    },
                ],
            )

            documents, metadata = load_documents(source, split="discovery")
            self.assertEqual(documents[0].text, "prepared topic evidence")
            self.assertEqual(documents[0].text_source, "analysis_text")
            self.assertIn("NullPointerException", documents[1].text)
            self.assertIn("missing state", documents[1].text)
            self.assertNotIn("Thank you", documents[1].text)
            self.assertNotIn("CAMEL-1234", documents[1].text)
            self.assertEqual(documents[1].text_source, "analysis_text_derived_at_load")
            self.assertEqual(
                metadata["text_sources"],
                {"analysis_text": 1, "analysis_text_derived_at_load": 1},
            )

    def test_csv_with_multiline_analysis_text_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "episodes.csv"
            with source.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "episode_id",
                        "analysis_text",
                        "split",
                        "project",
                        "jira_key",
                        "link_review_status",
                        "fixing_prs",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "episode_id": "episode-csv",
                        "analysis_text": "Problem:\nFailure with commas, quotes, and Unicode ✓\n\nRepair:\nGuard the state.",
                        "split": "discovery",
                        "project": "flink",
                        "jira_key": "FLINK-1",
                        "link_review_status": "accepted",
                        "fixing_prs": '[{"pr_id":"apache/flink#1"}]',
                    }
                )

            documents, metadata = load_documents(source, split="discovery")

            self.assertEqual(len(documents), 1)
            self.assertIn("Unicode ✓", documents[0].text)
            self.assertEqual(documents[0].problem_text, "Failure with commas, quotes, and Unicode ✓")
            self.assertEqual(documents[0].repair_text, "Guard the state.")
            self.assertEqual(metadata["text_sources"], {"analysis_text": 1})


if __name__ == "__main__":
    unittest.main()
