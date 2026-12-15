"""NodeLimitBatchSampler: every graph once, within the limits, in a seeded order."""

from __future__ import annotations

import unittest

import torch
from torch_geometric.loader import DataLoader

import support  # noqa: F401  (sets import paths)
from support import code_graph_dict

from batching import NodeLimitBatchSampler, graph_sizes
from code_graph_data import code_graph_to_hetero_data

SIZES = [10, 200, 30, 5, 5, 5, 90, 1000, 40, 60]


class Sampler(unittest.TestCase):
    def test_every_graph_comes_exactly_once(self):
        for shuffle in (False, True):
            s = NodeLimitBatchSampler(SIZES, batch_size=3, max_nodes=150, shuffle=shuffle)
            seen = [i for batch in s for i in batch]
            self.assertEqual(sorted(seen), list(range(len(SIZES))))

    def test_both_limits_hold_and_a_large_graph_is_alone(self):
        s = NodeLimitBatchSampler(SIZES, batch_size=3, max_nodes=150)
        for batch in s:
            self.assertLessEqual(len(batch), 3)
            if len(batch) > 1:
                self.assertLessEqual(sum(SIZES[i] for i in batch), 150)
        self.assertIn([7], list(s))
        self.assertIn([1], list(s))

    def test_without_shuffle_the_dataset_order_is_kept(self):
        s = NodeLimitBatchSampler(SIZES, batch_size=3, max_nodes=150)
        self.assertEqual([i for batch in s for i in batch], list(range(len(SIZES))))

    def test_the_same_seed_gives_the_same_epochs(self):
        def epochs(seed):
            s = NodeLimitBatchSampler(SIZES, batch_size=3, max_nodes=150, shuffle=True,
                                      generator=torch.Generator().manual_seed(seed))
            return [list(s) for _ in range(3)]
        self.assertEqual(epochs(1), epochs(1))
        self.assertNotEqual(epochs(1), epochs(2))
        first = epochs(1)
        self.assertNotEqual(first[0], first[1])

    def test_len_is_the_epoch_just_run(self):
        s = NodeLimitBatchSampler(SIZES, batch_size=3, max_nodes=150, shuffle=True,
                                  generator=torch.Generator().manual_seed(1))
        for _ in range(4):
            batches = list(s)
            self.assertEqual(len(s), len(batches))

    def test_it_drives_a_pyg_loader(self):
        graphs = [code_graph_to_hetero_data(code_graph_dict(seed=i, n_file=1 + i % 3)) for i in range(7)]
        sizes = graph_sizes(graphs)
        self.assertEqual(sizes[0], sum(graphs[0][t].x.size(0) for t in graphs[0].node_types))
        loader = DataLoader(graphs, batch_sampler=NodeLimitBatchSampler(sizes, batch_size=2, max_nodes=10_000))
        self.assertEqual(sum(b.num_graphs for b in loader), 7)
        self.assertEqual(len(loader), 4)


if __name__ == "__main__":
    unittest.main()
