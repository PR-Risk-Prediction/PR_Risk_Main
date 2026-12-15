"""Loading version 6 graphs: the schema check, HeteroData conversion and PRGraphDataset integration."""

from __future__ import annotations

import pickle
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict, legacy_graph_dict

from code_graph_data import (
    CodeTokens,
    GraphMismatch,
    LOADER_VERSION,
    BuildIdentity,
    check_one_build,
    code_graph_to_hetero_data,
    validate_code_graph,
)
from data_utils import PRGraphDataset
from graph_schema import EDGE_TYPES, NODE_TYPES
from torch_geometric.data import Batch


class Validate(unittest.TestCase):
    def test_a_good_graph_passes(self):
        validate_code_graph(code_graph_dict(seed=1))

    def test_wrong_version_is_refused(self):
        g = code_graph_dict(seed=1)
        g["graph_version"] = "5.0-bidirectional-bottom-up-expanded-related-prs"
        with self.assertRaises(GraphMismatch):
            validate_code_graph(g)

    def test_a_stale_schema_digest_is_refused(self):
        g = code_graph_dict(seed=1)
        g["build"]["schema_digest"] = "not-this-code"
        with self.assertRaisesRegex(GraphMismatch, "schema_digest"):
            validate_code_graph(g)

    def test_a_wrong_column_count_is_refused(self):
        g = code_graph_dict(seed=1)
        g["method"]["x"] = g["method"]["x"][:, :-1]
        with self.assertRaisesRegex(GraphMismatch, "method"):
            validate_code_graph(g)

    def test_a_row_count_that_disagrees_with_num_nodes_is_refused(self):
        g = code_graph_dict(seed=1, n_file=2, methods_per_file=2)
        g["method"]["num_nodes"] -= 1
        with self.assertRaisesRegex(GraphMismatch, "method"):
            validate_code_graph(g)

    def test_an_out_of_range_edge_is_refused(self):
        g = code_graph_dict(seed=1, n_file=2, methods_per_file=2)
        key = ("ast", "in_method", "method")
        g[key]["edge_index"] = g[key]["edge_index"].copy()
        g[key]["edge_index"][1, 0] = 999
        with self.assertRaisesRegex(GraphMismatch, "in_method"):
            validate_code_graph(g)

    def test_an_out_of_range_kind_is_refused(self):
        g = code_graph_dict(seed=1, kind_vocabulary_size=5)
        g["ast"]["kind"][0] = 10
        with self.assertRaisesRegex(GraphMismatch, "kind"):
            validate_code_graph(g)

    def test_mismatched_token_pointers_are_refused(self):
        g = code_graph_dict(seed=1)
        g["method"]["tok_ptr"] = g["method"]["tok_ptr"][:-1]
        with self.assertRaisesRegex(GraphMismatch, "token pointers"):
            validate_code_graph(g)


class Convert(unittest.TestCase):
    def test_every_store_is_always_present(self):
        for n_file in (0, 1, 3):
            g = code_graph_dict(seed=1, n_file=max(n_file, 1))  # always has a file: exercised separately below
            data = code_graph_to_hetero_data(g)
            self.assertEqual(set(data.node_types), set(NODE_TYPES))
            self.assertEqual(set(data.edge_types), set(EDGE_TYPES))
            for edge_type in EDGE_TYPES:
                self.assertEqual(data[edge_type].edge_index.shape[0], 2)

    def test_a_pr_with_no_java_has_zero_row_method_and_ast_stores(self):
        g = code_graph_dict(seed=1, n_file=2, methods_per_file=0)
        data = code_graph_to_hetero_data(g)
        self.assertEqual(data["method"].x.shape, (0, 39))
        self.assertEqual(data["ast"].x.shape, (0, 10))
        for et in (("ast", "child_of", "ast"), ("ast", "in_method", "method"), ("method", "part_of", "file")):
            self.assertEqual(data[et].edge_index.shape, (2, 0))

    def test_a_pr_with_no_file_gives_none(self):
        self.assertIsNone(code_graph_to_hetero_data(code_graph_dict(seed=1, n_file=0)))

    def test_is_main_marks_only_the_first_pr_node(self):
        data = code_graph_to_hetero_data(code_graph_dict(seed=1))
        self.assertEqual(data["pr"].is_main.tolist(), [True])

    def test_bookkeeping_is_off_by_default(self):
        data = code_graph_to_hetero_data(code_graph_dict(seed=1))
        self.assertFalse(hasattr(data["method"], "span"))
        kept = code_graph_to_hetero_data(code_graph_dict(seed=1), bookkeeping=True)
        self.assertEqual(kept["method"].span.shape[1], 4)
        self.assertTrue(hasattr(kept["method"], "file_index"))

    def test_code_tokens_survive_conversion(self):
        data = code_graph_to_hetero_data(code_graph_dict(seed=1))
        self.assertIsInstance(data.code_tokens, CodeTokens)
        self.assertEqual(data.code_tokens.table, ["foo", "bar", "t:int", "t:String", "baz", "qux"])

    def test_label_defaults_to_zero(self):
        g = code_graph_dict(seed=1)
        g["label"] = None
        self.assertEqual(code_graph_to_hetero_data(g).y.item(), 0)


class Batching(unittest.TestCase):
    def test_a_java_pr_and_a_non_java_pr_batch_together(self):
        """PyG takes a batch's store layout from the first graph, so every graph must carry every store."""
        java = code_graph_to_hetero_data(code_graph_dict(seed=1, n_file=2, methods_per_file=2))
        no_java = code_graph_to_hetero_data(code_graph_dict(seed=2, n_file=1, methods_per_file=0))
        batch = Batch.from_data_list([java, no_java])
        self.assertEqual(batch["method"].x.size(0), java["method"].x.size(0) + no_java["method"].x.size(0))
        self.assertEqual(batch["ast"].x.size(0), java["ast"].x.size(0) + no_java["ast"].x.size(0))
        src, dst = batch[("ast", "in_method", "method")].edge_index
        self.assertTrue(torch.all(dst < batch["method"].x.size(0)))

    def test_a_single_graph_batch_does_not_offset_the_bookkeeping_file_index(self):
        data = code_graph_to_hetero_data(code_graph_dict(seed=1, n_file=2, methods_per_file=1), bookkeeping=True)
        batch = Batch.from_data_list([data, data])
        # edge_index IS offset by PyG (part_of edges), file_index is NOT (documented, per-graph only).
        _, dst = batch[("method", "part_of", "file")].edge_index
        self.assertEqual(int(dst.max()), 2 * data["file"].x.size(0) - 1)
        self.assertEqual(batch["method"].file_index.max().item(), data["method"].file_index.max().item())


class Dataset(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="code_graph_dataset_"))

    def write(self, name, graph):
        with open(self.dir / name, "wb") as f:
            pickle.dump(graph, f)

    def test_a_folder_of_one_build_loads_and_records_its_identity(self):
        self.write("PR_1.pkl", code_graph_dict(seed=1, pr_number=1))
        self.write("PR_2.pkl", code_graph_dict(seed=2, pr_number=2))
        dataset = PRGraphDataset(graph_dir=str(self.dir))
        self.assertEqual(len(dataset), 2)
        self.assertEqual(dataset.graph_version, "6.0-code-nodes")
        self.assertEqual(dataset.build_info["pipeline_digest"], "pipe1")

    def test_a_legacy_only_folder_has_no_build_info(self):
        self.write("PR_1.pkl", legacy_graph_dict(seed=1))
        dataset = PRGraphDataset(graph_dir=str(self.dir))
        self.assertIsNone(dataset.graph_version)
        self.assertIsNone(dataset.build_info)

    def test_mixing_legacy_and_version_6_is_refused(self):
        self.write("PR_1.pkl", legacy_graph_dict(seed=1, pr_number=1))
        self.write("PR_2.pkl", code_graph_dict(seed=2, pr_number=2))
        with self.assertRaisesRegex(ValueError, "mixes legacy and version 6"):
            PRGraphDataset(graph_dir=str(self.dir))

    def test_mixing_two_pipelines_is_refused(self):
        self.write("PR_1.pkl", code_graph_dict(seed=1, pr_number=1, pipeline_digest="pipeA"))
        self.write("PR_2.pkl", code_graph_dict(seed=2, pr_number=2, pipeline_digest="pipeB"))
        with self.assertRaisesRegex(GraphMismatch, "different builds"):
            PRGraphDataset(graph_dir=str(self.dir))

    def test_a_pr_with_no_files_is_skipped_and_counted(self):
        self.write("PR_1.pkl", code_graph_dict(seed=1, pr_number=1, n_file=0))
        self.write("PR_2.pkl", code_graph_dict(seed=2, pr_number=2, n_file=2))
        dataset = PRGraphDataset(graph_dir=str(self.dir))
        self.assertEqual(len(dataset), 1)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)


class OneBuild(unittest.TestCase):
    def test_identical_builds_pass(self):
        ident = BuildIdentity("s", "p", "c", "v")
        self.assertEqual(check_one_build({"a": ident, "b": ident}), ident)

    def test_a_different_pipeline_is_refused(self):
        a = BuildIdentity("s", "p1", "c", "v")
        b = BuildIdentity("s", "p2", "c", "v")
        with self.assertRaises(GraphMismatch):
            check_one_build({"a": a, "b": b})


class SignatureVersion(unittest.TestCase):
    def test_loader_version_is_an_int(self):
        self.assertIsInstance(LOADER_VERSION, int)


if __name__ == "__main__":
    unittest.main()
