"""Context artifacts must remain paired by PR and preserve conditional seed denominators."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

import s11_context as context


class ContextSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "context"
        self.sources = Path(self.tmp.name) / "outputs"
        self.test = np.array([101, 102, 103, 104])
        self.table = {n: {"split": "train", "total_churn": n * 5, "author_login": f"donor{n}",
                          "first_time": int(n % 2 == 1), "label": n % 2} for n in range(1, 7)}
        self.table.update({n: {"split": "test", "total_churn": (n - 100) * 6, "author_login": f"target{n}",
                               "first_time": int(n % 2 == 1), "label": int(n % 2 == 0)} for n in self.test})
        self.runs = []
        for seed, probs in ((42, [.8, .8, .8, .2]), (43, [.2, .2, .2, .8])):
            self.runs.append({"seed": seed, "threshold": .5,
                              "pred": {"test": {"pr": self.test, "prob": np.array(probs),
                                                "label": np.array([self.table[n]["label"] for n in self.test])}}})

    def generate(self):
        train = list(range(1, 7))
        for run in self.runs:
            seed = run["seed"]
            folder = self.root / "S9_D" / f"seed{seed}"
            folder.mkdir(parents=True, exist_ok=True)
            source = self.sources / "gnn" / "S9" / "D" / f"seed{seed}"
            source.mkdir(parents=True, exist_ok=True)
            source.joinpath("predictions.csv").write_text(f"fixture predictions {seed}\n")
            build = {"pipeline_digest": "test-pipeline"}
            source.joinpath("run.json").write_text(json.dumps({"git_sha": "abc", "build_info": build}))
            record = {"config": "S9", "setting": "D", "seed": seed, "threshold": .5,
                      "graph_version": "6.0-code-nodes", "training_git_sha": "abc", "build_info": build,
                      "reload_max_abs_diff": 0, "n_donors": 5, "train_prs": train,
                      "test_prs": self.test.tolist(),
                      "flagged_prs": [int(n) for n, p in zip(self.test, run["pred"]["test"]["prob"]) if p >= .5],
                      "prediction_sha256": hashlib.sha256(source.joinpath("predictions.csv").read_bytes()).hexdigest()}
            folder.joinpath("run.json").write_text(json.dumps(record))
            rows = []
            for n, p in zip(self.test, run["pred"]["test"]["prob"]):
                for kind in context.KINDS:
                    if (kind == "forward" and p < .5) or (kind == "reverse" and p >= .5):
                        continue
                    donors = context._donors(int(n), train, self.table, reverse=kind == "reverse")
                    swapped = 1 - p if seed == 42 else p
                    rows.append({"seed": seed, "swap": kind, "pr_number": int(n), "label": self.table[n]["label"],
                                 "first_time": self.table[n]["first_time"], "base_prob": p,
                                 "mean_swapped_prob": swapped, "mean_abs_change": abs(swapped - p),
                                 "flip_share": int(seed == 42), "donors": " ".join(map(str, donors))})
            self.write_rows(seed, rows)

    def write_rows(self, seed, rows):
        with (self.root / "S9_D" / f"seed{seed}" / "swaps.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def read_rows(self, seed):
        with (self.root / "S9_D" / f"seed{seed}" / "swaps.csv").open(newline="") as stream:
            return list(csv.DictReader(stream))

    def summarize(self, reps=80):
        return context.summarize_context(self.root, {"D": self.runs}, self.table, self.test,
                                         reps=reps, prediction_root=self.sources)

    def swap(self, result, kind, group="all"):
        return next(row for row in result["swaps"] if row["swap"] == kind and row["group"] == group)

    def test_absent_is_pending_but_partial_is_an_error(self):
        self.assertEqual(self.summarize()["status"], "pending")
        (self.root / "S9_D" / "seed42").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Partial"):
            self.summarize()

    def test_each_seed_must_have_both_artifacts(self):
        self.generate()
        (self.root / "S9_D" / "seed43" / "run.json").unlink()
        with self.assertRaisesRegex(ValueError, "Partial"):
            self.summarize()

    def test_shared_pr_draws_keep_complementary_seeds_paired(self):
        self.generate()
        result = self.summarize()
        metric = self.swap(result, "author_any")["metrics"]["flip_share"]
        self.assertEqual(metric["mean"], .5)
        self.assertEqual(metric["ci"], [.5, .5])
        self.assertEqual(metric["valid_resamples"], 80)
        self.assertTrue(all(p["source_hash_verified"] for p in result["provenance"]))
        json.dumps(result, allow_nan=False)

    def test_conditional_masks_average_seed_means_not_pooled_rows(self):
        self.generate()
        row = self.swap(self.summarize(), "forward")
        self.assertEqual(row["n_by_seed"], {"42": 3, "43": 1})
        self.assertEqual(row["metrics"]["flip_share"]["mean"], .5)  # pooled rows would give .75
        rng, samples = np.random.default_rng(0), []
        for _ in range(80):
            idx = rng.integers(0, 4, 4)
            defined = [value for value, mask in ((1., idx < 3), (0., idx == 3)) if mask.any()]
            samples.append(np.mean(defined))
        self.assertEqual(row["metrics"]["flip_share"]["ci"], np.percentile(samples, [2.5, 97.5]).tolist())

    def test_row_order_does_not_change_alignment_or_author_rates(self):
        self.generate()
        before = self.summarize()
        self.write_rows(42, list(reversed(self.read_rows(42))))
        after = self.summarize()
        self.assertEqual(before["swaps"], after["swaps"])
        all_authors = next(row for row in after["author_groups"] if row["group"] == "all")
        self.assertEqual(all_authors["metrics"]["flag_rate"]["mean"], .5)
        self.assertEqual(all_authors["metrics"]["flag_rate"]["ci"], [.5, .5])

    def test_missing_or_duplicate_pr_rows_are_rejected(self):
        self.generate()
        rows = self.read_rows(42)
        self.write_rows(42, rows[1:])
        with self.assertRaisesRegex(ValueError, "missing PR"):
            self.summarize()
        self.write_rows(42, rows + [rows[0]])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.summarize()

    def test_invalid_labels_donors_probabilities_and_flag_cohorts_are_rejected(self):
        self.generate()
        original = self.read_rows(42)
        for field, value in (("label", "9"), ("donors", "101"), ("base_prob", "nan"), ("swap", "reverse")):
            with self.subTest(field=field):
                rows = [dict(row) for row in original]
                rows[0][field] = value
                self.write_rows(42, rows)
                with self.assertRaises(ValueError):
                    self.summarize()

    def test_stale_source_hash_is_rejected(self):
        self.generate()
        (self.sources / "gnn" / "S9" / "D" / "seed42" / "predictions.csv").write_text("changed")
        with self.assertRaisesRegex(ValueError, "hash differs"):
            self.summarize()

    def test_invalid_provenance_or_reload_disagreement_is_rejected(self):
        self.generate()
        path = self.root / "S9_D" / "seed42" / "run.json"
        original = json.loads(path.read_text())
        for field, value in (("reload_max_abs_diff", .01), ("threshold", .6),
                             ("train_prs", [1, 2]), ("flagged_prs", [101])):
            with self.subTest(field=field):
                path.write_text(json.dumps({**original, field: value}))
                with self.assertRaises(ValueError):
                    self.summarize()


if __name__ == "__main__":
    unittest.main()
