"""HeteroGNN on version 6 graphs: code-node modules, per-type widths, and rebuilding from a config."""

from __future__ import annotations

import json
import unittest
import warnings

import torch
from torch_geometric.data import Batch
from torch_geometric.nn import SAGEConv

import support  # noqa: F401  (sets import paths)
from support import LEGACY_DIMS, code_graph_dict

from code_graph_data import code_graph_to_hetero_data
from graph_schema import EDGE_TYPES, LEGACY_EDGE_TYPES, NODE_WIDTHS
from model_definition import HeteroGNN
from token_vocabulary import TokenVocabulary

KINDS = 150


def graphs(seeds=(1, 2, 3), no_java=(4,)):
    out = [code_graph_to_hetero_data(code_graph_dict(seed=s, n_file=2, methods_per_file=2, pr_number=s))
           for s in seeds]
    out += [code_graph_to_hetero_data(code_graph_dict(seed=s, n_file=1, methods_per_file=0, pr_number=s))
            for s in no_java]
    vocab = TokenVocabulary.fit(out, size=50)
    for g in out:
        vocab.apply(g)
    return out, vocab


def code_model(vocab, **changes):
    kw = dict(node_feature_dims=dict(NODE_WIDTHS), readout="per_type", edge_types=EDGE_TYPES,
              hidden_dims={"ast": 32}, relation_aggr={"in_method": "max"}, num_kinds=KINDS,
              token_vocab_size=vocab.size)
    kw.update(changes)
    return HeteroGNN(**kw)


class Forward(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.graphs, self.vocab = graphs()

    def test_forward_and_backward_over_java_and_no_java_prs(self):
        model = code_model(self.vocab)
        batch = Batch.from_data_list(self.graphs)
        out = model(batch)
        self.assertEqual(out.shape, (4, 2))
        self.assertTrue(torch.isfinite(out).all())
        torch.nn.functional.cross_entropy(out, batch.y).backward()
        for name, p in model.named_parameters():
            if p.grad is not None:
                self.assertTrue(torch.isfinite(p.grad).all(), name)
        self.assertIsNotNone(model.kind_embedding.weight.grad)
        self.assertIsNotNone(model.token_bag.weight.grad)

    def test_a_batch_of_only_no_java_prs_works(self):
        model = code_model(self.vocab)
        no_java = self.graphs[-1]
        out = model(Batch.from_data_list([no_java, no_java]))
        self.assertTrue(torch.isfinite(out).all())

    def test_one_graph_scores_the_same_alone_and_in_a_batch(self):
        model = code_model(self.vocab).eval()
        batched = model(Batch.from_data_list(self.graphs))
        for i, g in enumerate(self.graphs):
            alone = model(Batch.from_data_list([g]))
            torch.testing.assert_close(alone[0], batched[i], rtol=1e-5, atol=1e-5)

    def test_a_graph_without_the_token_vocabulary_is_refused(self):
        model = code_model(self.vocab)
        raw = code_graph_to_hetero_data(code_graph_dict(seed=9, n_file=2, methods_per_file=2))
        with self.assertRaisesRegex(ValueError, "token vocabulary"):
            model(Batch.from_data_list([raw]))

    def test_the_ast_nodes_change_the_score(self):
        """The readout must see ast nodes, or every code-node run would be a silent no-op."""
        model = code_model(self.vocab).eval()
        g = self.graphs[0].clone()
        before = model(Batch.from_data_list([g]))
        g["ast"].kind = (g["ast"].kind + 1) % KINDS
        after = model(Batch.from_data_list([g]))
        self.assertFalse(torch.allclose(before, after))


class Reach(unittest.TestCase):
    """Which readouts can see the code nodes. Setting D_pr_node, the bridge to Stage 1, relies on it."""

    def gradients(self, **changes):
        torch.manual_seed(0)
        data, vocab = graphs()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = code_model(vocab, **changes).eval()
        batch = Batch.from_data_list(data)
        for node_type in ("method", "ast"):
            batch[node_type].x.requires_grad_(True)
        model(batch)[:, 1].sum().backward()
        return {t: 0.0 if batch[t].x.grad is None else float(batch[t].x.grad.abs().sum()) for t in ("method", "ast")}

    def test_the_pr_readout_at_two_layers_sees_no_code_node(self):
        self.assertEqual(self.gradients(readout="pr_only", num_layers=2), {"method": 0.0, "ast": 0.0})

    def test_the_pr_readout_reaches_method_at_three_layers_and_ast_at_four(self):
        three = self.gradients(readout="pr_only", num_layers=3)
        self.assertGreater(three["method"], 0.0)
        self.assertEqual(three["ast"], 0.0)
        four = self.gradients(readout="pr_only", num_layers=4)
        self.assertGreater(four["method"], 0.0)
        self.assertGreater(four["ast"], 0.0)

    def test_the_per_type_readout_sees_both(self):
        seen = self.gradients(readout="per_type", num_layers=2)
        self.assertGreater(seen["method"], 0.0)
        self.assertGreater(seen["ast"], 0.0)


class Construction(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.graphs, self.vocab = graphs()

    def conv(self, model, edge_type, layer=0):
        return model.convs[layer].convs[edge_type]

    def test_in_method_uses_max_and_the_rest_mean(self):
        model = code_model(self.vocab)
        self.assertEqual(self.conv(model, ("ast", "in_method", "method")).aggr, "max")
        self.assertEqual(self.conv(model, ("method", "part_of", "file")).aggr, "mean")

    def test_d_mean_uses_mean_everywhere(self):
        model = code_model(self.vocab, relation_aggr={"in_method": "mean"})
        self.assertEqual(self.conv(model, ("ast", "in_method", "method")).aggr, "mean")

    def test_widths_per_type(self):
        model = code_model(self.vocab)
        child = self.conv(model, ("ast", "child_of", "ast"))
        self.assertIsInstance(child, SAGEConv)
        self.assertEqual(child.out_channels, 32)
        self.assertEqual(self.conv(model, ("ast", "in_method", "method")).out_channels, 128)
        # ast raw 10 + kind 32 + tokens 32; method raw 39 + tokens 32
        self.assertEqual(model.input_projs["ast"][0].in_features, 74)
        self.assertEqual(model.input_projs["ast"][0].out_features, 32)
        self.assertEqual(model.input_projs["method"][0].in_features, 71)
        # main pr, mean per type (method and ast also max), one flag per type
        self.assertEqual(model.readout_dim, 128 + 128 * 4 + 2 * 128 + 2 * 32 + 6)

    def test_ast_pool_grid_changes_only_the_ast_slice(self):
        both = code_model(self.vocab, ast_pool="both")
        mean = code_model(self.vocab, ast_pool="mean")
        maximum = code_model(self.vocab, ast_pool="max")
        self.assertEqual(mean.readout_dim, maximum.readout_dim)
        self.assertEqual(both.readout_dim - mean.readout_dim, 32)
        for model in (mean, maximum):
            out = model(Batch.from_data_list(self.graphs))
            self.assertEqual(out.shape, (4, 2))

    def test_unknown_ast_pool_is_refused(self):
        with self.assertRaisesRegex(ValueError, "ast pool"):
            code_model(self.vocab, ast_pool="median")

    def test_a_model_without_ast_has_no_ast_modules(self):
        """The D_no_ast setting: method nodes stay, ast nodes are not an input at all."""
        dims = {t: w for t, w in NODE_WIDTHS.items() if t != "ast"}
        edges = [e for e in EDGE_TYPES if "ast" not in (e[0], e[2])]
        model = HeteroGNN(node_feature_dims=dims, readout="per_type", edge_types=edges, num_kinds=KINDS,
                          token_vocab_size=self.vocab.size)
        self.assertIsNone(model.kind_embedding)
        self.assertNotIn("ast", model.input_projs)
        self.assertFalse(any("ast" in n for n in model.state_dict()))
        out = model(Batch.from_data_list(self.graphs))
        self.assertEqual(out.shape, (4, 2))

    def test_an_unknown_aggregator_is_refused(self):
        with self.assertRaisesRegex(ValueError, "aggregator"):
            code_model(self.vocab, relation_aggr={"in_method": "median"})


class Config(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.graphs, self.vocab = graphs()

    def test_from_config_rebuilds_the_same_model(self):
        model = code_model(self.vocab).eval()
        config = json.loads(json.dumps(model.config))            # what run.json and the checkpoint hold
        again = HeteroGNN.from_config(config)
        again.load_state_dict(model.state_dict())
        again.eval()
        batch = Batch.from_data_list(self.graphs)
        torch.testing.assert_close(model(batch), again(batch))
        self.assertEqual(again.config, model.config)

    def test_a_legacy_model_builds_the_same_from_arguments_and_from_its_config(self):
        """A Stage 1 run has no model_config; its arguments still build the model they always built."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            torch.manual_seed(7)
            legacy = HeteroGNN(node_feature_dims=LEGACY_DIMS, hidden_dim=128, num_layers=2, num_classes=2, dropout=0.3,
                               conv_type="sage", sage_aggr="mean", readout="pr_only")
            torch.manual_seed(7)
            from_config = HeteroGNN.from_config(json.loads(json.dumps(legacy.config)))
        self.assertEqual([tuple(e) for e in legacy.config["edge_types"]], list(LEGACY_EDGE_TYPES))
        self.assertIsNone(legacy.kind_embedding)
        self.assertIsNone(legacy.token_bag)
        self.assertEqual(list(legacy.state_dict()), list(from_config.state_dict()))
        for a, b in zip(legacy.state_dict().values(), from_config.state_dict().values()):
            self.assertTrue(torch.equal(a, b))


if __name__ == "__main__":
    unittest.main()
