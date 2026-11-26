"""
Batches for version 6 graphs, limited by node count (docs/studies/S9_BUILD_PLAN.md D8).

Version 6 graphs differ in size by four orders of magnitude, so a batch of 16 graphs can hold 50 nodes or
several hundred thousand. `NodeLimitBatchSampler` closes a batch at `batch_size` graphs, or before the
next graph would take it past `max_nodes`. A graph larger than the limit is a batch of its own.

Runs on legacy graphs keep the plain DataLoader, so their random-number stream is unchanged.
"""

from __future__ import annotations

from typing import Iterator, List, Optional, Sequence

import torch
from torch.utils.data import Sampler


def graph_sizes(graphs: Sequence) -> List[int]:
    """Nodes of every type in each graph."""
    return [sum(int(g[t].x.size(0)) for t in g.node_types) for g in graphs]


class NodeLimitBatchSampler(Sampler):
    """
    Lists of graph indices. With `shuffle`, each epoch is a new permutation drawn from `generator`, so a
    seeded generator gives the same batches in every run. Without it, the order is the dataset's.
    """

    def __init__(self, sizes: Sequence[int], batch_size: int = 16, max_nodes: int = 100_000,
                 shuffle: bool = False, generator: Optional[torch.Generator] = None):
        if batch_size < 1 or max_nodes < 1:
            raise ValueError("batch_size and max_nodes must be at least 1")
        self.sizes = [int(s) for s in sizes]
        self.batch_size = batch_size
        self.max_nodes = max_nodes
        self.shuffle = shuffle
        self.generator = generator
        self._epoch: Optional[List[List[int]]] = None      # the batches of the epoch last started

    def _close(self, order: Sequence[int]) -> List[List[int]]:
        batches: List[List[int]] = []
        current: List[int] = []
        nodes = 0
        for i in order:
            if current and (len(current) >= self.batch_size or nodes + self.sizes[i] > self.max_nodes):
                batches.append(current)
                current, nodes = [], 0
            current.append(i)
            nodes += self.sizes[i]
        if current:
            batches.append(current)
        return batches

    def __iter__(self) -> Iterator[List[int]]:
        n = len(self.sizes)
        order = torch.randperm(n, generator=self.generator).tolist() if self.shuffle else list(range(n))
        self._epoch = self._close(order)
        yield from self._epoch

    def __len__(self) -> int:
        """Batches in the epoch last started. Before the first one, those of the dataset's own order."""
        return len(self._epoch) if self._epoch is not None else len(self._close(range(len(self.sizes))))
