import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


METHODS_DIR = Path(__file__).resolve().parents[1]
TOPICGPT_DIR = METHODS_DIR / "topicgpt"
sys.path.insert(0, str(TOPICGPT_DIR))

from gemini_topicgpt import (  # noqa: E402
    assign_documents,
    generate_topics,
    read_topics,
    refine_topics,
    write_topics,
)


class PlannedRunner:
    def __init__(self, payloads):
        self.payloads = iter(payloads)
        self.api_key = ""

    def call(self, **kwargs):
        return next(self.payloads), {"stage": kwargs["stage"], "model": kwargs["model"]}


def document(episode_id, text):
    return SimpleNamespace(
        episode_id=episode_id,
        text=text,
        project="demo",
        jira_key="DEMO-1",
    )


def starter_topics():
    return [
        {"label": "Security Risk", "description": "Security failures", "source": "starter", "frequency": 0},
        {"label": "Performance Risk", "description": "Performance failures", "source": "starter", "frequency": 0},
        {"label": "Maintainability Risk", "description": "Maintenance failures", "source": "starter", "frequency": 0},
    ]


class TopicGPTTests(unittest.TestCase):
    def test_generation_incrementally_adds_then_reuses_topic(self):
        docs = [
            document("e1", "Checkpoint recovery loses state after restart."),
            document("e2", "Checkpoint recovery fails when a worker restarts."),
        ]
        runner = PlannedRunner(
            [
                {
                    "action": "new",
                    "topic_label": "Checkpoint State Recovery Risk",
                    "description": "State is lost or corrupted during recovery.",
                    "evidence_quote": "Checkpoint recovery loses state",
                    "rationale": "Direct state-loss evidence.",
                },
                {
                    "action": "existing",
                    "topic_label": "Checkpoint State Recovery Risk",
                    "description": "",
                    "evidence_quote": "Checkpoint recovery fails",
                    "rationale": "Same recovery mechanism.",
                },
            ]
        )
        with tempfile.TemporaryDirectory() as folder:
            topics, summary = generate_topics(
                runner=runner,
                model="test-model",
                documents=docs,
                topics=starter_topics(),
                output_path=Path(folder) / "generation.jsonl",
                max_chars=1000,
            )
            self.assertEqual(summary["new_topic_count"], 1)
            discovered = next(topic for topic in topics if topic["label"] == "Checkpoint State Recovery Risk")
            self.assertEqual(discovered["frequency"], 2)

    def test_refinement_and_grounded_correction(self):
        topics = starter_topics() + [
            {"label": "Slow Query Risk", "description": "Slow queries", "source": "discovered", "frequency": 2},
            {"label": "Query Latency Risk", "description": "Query latency", "source": "discovered", "frequency": 3},
        ]
        refine_runner = PlannedRunner(
            [{"merges": [{
                "source_labels": ["Slow Query Risk", "Query Latency Risk"],
                "target_label": "Database Query Performance Risk",
                "target_description": "Database queries cause excessive latency.",
                "rationale": "Near-duplicate mechanisms.",
            }]}]
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            refined, summary = refine_topics(
                runner=refine_runner,
                model="test-model",
                topics=topics,
                output_path=root / "refinement.json",
            )
            self.assertEqual(summary["merges_applied"], 1)
            self.assertTrue(any(topic["label"] == "Database Query Performance Risk" for topic in refined))

            assignment_runner = PlannedRunner(
                [
                    {"assignments": [{
                        "topic_label": "Performance Risk", "evidence_quote": "not present",
                        "rationale": "Bad quote.", "confidence": 0.8,
                    }]},
                    {"assignments": [{
                        "topic_label": "Performance Risk", "evidence_quote": "response time increased",
                        "rationale": "Direct evidence.", "confidence": 0.9,
                    }]},
                ]
            )
            rows, assignment_summary = assign_documents(
                runner=assignment_runner,
                model="test-model",
                documents=[document("e3", "The response time increased after the change.")],
                topics=starter_topics(),
                initial_path=root / "initial.jsonl",
                final_path=root / "final.jsonl",
                correct_invalid=True,
                max_chars=1000,
            )
            self.assertEqual(assignment_summary["documents_corrected"], 1)
            self.assertEqual(rows[0]["topic_label"], "Performance Risk")
            self.assertTrue(rows[0]["corrected"])

    def test_markdown_round_trip_removes_bold_markup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_topics(root / "topics.json", root / "topics.md", starter_topics())
            self.assertEqual(
                [topic["label"] for topic in read_topics(root / "topics.md")],
                ["Security Risk", "Performance Risk", "Maintainability Risk"],
            )
            self.assertEqual(len(json.loads((root / "topics.json").read_text(encoding="utf-8"))["topics"]), 3)


if __name__ == "__main__":
    unittest.main()
