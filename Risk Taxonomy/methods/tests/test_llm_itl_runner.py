import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


METHODS_DIR = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("llm_itl_runner", METHODS_DIR / "llm_itl" / "run.py")
llm_itl_runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = llm_itl_runner
spec.loader.exec_module(llm_itl_runner)


class LLMITLRunnerTests(unittest.TestCase):
    def test_auto_quantization_uses_4bit_for_16_gib_gpu(self):
        sixteen_gib = 16 * 1024**3
        self.assertEqual(
            llm_itl_runner.resolve_quantization_mode("auto", sixteen_gib),
            "4bit",
        )
        self.assertEqual(
            llm_itl_runner.resolve_quantization_mode("none", sixteen_gib),
            "none",
        )

    def test_parse_final_ntm_and_llm_topics(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "epoch10_tm_words.txt").write_text(
                "latency cpu memory throughput\nauth access token permission\n", encoding="utf-8"
            )
            (root / "epoch10_llm_topics.txt").write_text(
                "Performance Risk: 0.82\nSecurity Risk: 0.91\n", encoding="utf-8"
            )
            (root / "epoch10_llm_words.txt").write_text(
                "latency: 0.25 cpu: 0.25 memory: 0.25 throughput: 0.25\n"
                "auth: 0.25 access: 0.25 token: 0.25 permission: 0.25\n",
                encoding="utf-8",
            )
            rows = llm_itl_runner.parse_topic_results(root, 10, True)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["llm_label"], "Performance Risk")
            self.assertAlmostEqual(rows[1]["llm_confidence"], 0.91)
            self.assertIn("permission", rows[1]["llm_refined_words"])


if __name__ == "__main__":
    unittest.main()
