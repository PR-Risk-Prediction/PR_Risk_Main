from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd


METHODS_DIR = Path(__file__).resolve().parents[1]
BERTopic_DIR = METHODS_DIR / "bertopic"
sys.path.insert(0, str(BERTopic_DIR))

from gemini_labeling import label_topics


class FakeModel:
    def get_topic_info(self):
        return pd.DataFrame(
            [
                {"Topic": -1, "Count": 2, "Name": "outlier"},
                {"Topic": 0, "Count": 8, "Name": "state_checkpoint_failure"},
            ]
        )

    def get_topic(self, topic_id):
        self.last_topic_id = topic_id
        return [("checkpoint", 0.8), ("state", 0.7), ("recovery", 0.6)]

    def get_representative_docs(self, topic_id):
        return [
            "Problem:\nCheckpoint recovery loses state.\n\nRepair:\nValidate metadata first.",
            "Problem:\nA missing state handle breaks restore.",
        ]


class FakeModels:
    def __init__(self):
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            parsed={
                "label": "Checkpoint State Recovery Failure",
                "description": "Invalid checkpoint state prevents reliable recovery.",
                "risk_mechanism": "Missing or inconsistent metadata breaks restoration.",
                "evidence_signals": ["checkpoint metadata", "missing state handle"],
            },
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=30,
                thoughts_token_count=10,
                total_token_count=140,
            ),
            model_version="fake-model-version",
        )


class GeminiLabelingTests(unittest.TestCase):
    def test_labels_non_outlier_topics_and_writes_auditable_results(self) -> None:
        documents = [
            SimpleNamespace(
                episode_id="episode-1",
                text="Problem:\nCheckpoint recovery loses state.\n\nRepair:\nValidate metadata first.",
            ),
            SimpleNamespace(
                episode_id="episode-2",
                text="Problem:\nA missing state handle breaks restore.",
            ),
        ]
        fake_models = FakeModels()
        client = SimpleNamespace(models=fake_models)
        config = {
            "model": "fake-gemini",
            "representative_docs": 2,
            "max_chars_per_doc": 1000,
            "temperature": 0.1,
            "request_delay_seconds": 0,
            "max_retries": 1,
            "retry_delay_seconds": 0,
        }

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            labels, summary = label_topics(
                FakeModel(), documents, config, output, client=client, sleep=lambda _: None
            )

            self.assertEqual(labels, {0: "Checkpoint State Recovery Failure"})
            self.assertEqual(summary["topics_labeled"], 1)
            self.assertEqual(summary["topics_using_fallback"], 0)
            self.assertEqual(summary["total_tokens"], 140)
            self.assertEqual(len(fake_models.calls), 1)
            self.assertIn("response_json_schema", fake_models.calls[0]["config"])
            self.assertFalse((output / "llm_topic_labels.partial.json").exists())
            self.assertTrue((output / "llm_topic_report.html").exists())

            payload = json.loads((output / "llm_topic_labels.json").read_text())
            self.assertEqual(payload[0]["representative_episode_ids"], ["episode-1", "episode-2"])
            with (output / "llm_topic_labels.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["status"], "success")
            self.assertEqual(rows[0]["llm_label"], "Checkpoint State Recovery Failure")


if __name__ == "__main__":
    unittest.main()
