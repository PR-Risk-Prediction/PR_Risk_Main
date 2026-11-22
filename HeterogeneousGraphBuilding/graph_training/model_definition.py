"""
Model definition for heterogeneous GNN training.
"""

from __future__ import annotations

import warnings
from typing import Dict

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import HeteroData
from torch_geometric.nn import (
    HeteroConv,
    SAGEConv,
    GATConv,
    global_add_pool,
    global_max_pool,
    global_mean_pool,
)

# Node types where one element can carry the risk on its own, so an average
# would wash it out. A mean over 468 `ast` nodes gives each one 1/468; a max
# does not divide at all. Measured in docs/impl/AST/AST_CORPUS_MEASUREMENT.md.
MEAN_MAX_TYPES = ("method", "ast")


class HeteroGNN(nn.Module):
    """
    Heterogeneous Graph Neural Network for PR bug prediction.

    Architecture:
    - Multiple heterogeneous convolutional layers
    - Node-type specific transformations
    - Readout, see `readout` below
    - MLP classifier

    **On the readout.** `readout="pr_only"` is the inherited behaviour: read the
    answer from the main `pr` node alone. That makes reachability and
    contextualisation the same problem, because anything further than
    `num_layers` hops away is not merely under-informed, it is absent. With
    `num_layers=2` that puts `file` at the edge and `method` and `ast` outside
    it entirely, so they would contribute nothing at all.

    `readout="per_type"` pools every node type separately and concatenates:

        z = [ h_pr_main | mean(h_pr) | mean(h_commit) | mean(h_file)
              | mean(h_author) | mean(h_method) | max(h_method)
              | mean(h_ast) | max(h_ast) | presence flags ]

    Three things follow. Nothing can swamp anything, because a thousand `ast`
    nodes and one `author` node both contribute `hidden_dim` numbers. Depth
    stops mattering for reachability, so `num_layers` can stay at 2. And the
    main PR node is kept separately, because sibling PRs attached as context are
    also `pr` nodes and pooling them together would blend the target with its
    context.

    Both are kept because the experiment needs to compare them: `pr_only` is
    arm B0a, `per_type` is arm B0b, and every later arm compares against B0b.

    See docs/design/EXTENDING_THE_GNN.md section 5.5.
    """

    def __init__(
        self,
        node_feature_dims: Dict[str, int],
        hidden_dim: int = 128,
        num_layers: int = 2,
        num_classes: int = 2,
        dropout: float = 0.3,
        conv_type: str = "sage",
        sage_aggr: str = "mean",
        readout: str = "pr_only",
    ):
        super().__init__()

        if readout not in {"pr_only", "per_type"}:
            raise ValueError(f"Unsupported readout: {readout}")

        self.node_types = list(node_feature_dims.keys())
        # Concatenation order has to be stable across runs, so it is sorted
        # rather than left to dict insertion order.
        self.readout_types = sorted(self.node_types)
        self.readout = readout
        self.hidden_dim = hidden_dim

        # The commonest way to waste a training run is to add node types and
        # leave the readout on pr_only, where they sit outside num_layers hops
        # and contribute exactly nothing. Say so rather than let it look like a
        # negative result.
        if readout == "pr_only":
            inert = [t for t in MEAN_MAX_TYPES if t in self.node_types]
            if inert:
                warnings.warn(
                    f"readout='pr_only' with node types {inert} present. These sit "
                    f"further than num_layers={num_layers} hops from the pr node, so "
                    f"they will contribute nothing to the prediction. Pass "
                    f"readout='per_type' unless you are deliberately running the "
                    f"B0a reproduction arm.",
                    RuntimeWarning,
                    stacklevel=2,
                )
        self.num_layers = num_layers
        self.dropout = dropout
        self.conv_type = conv_type
        self.sage_aggr = sage_aggr

        # projecttion of input dimension to the hiddren dimesion used in GNN
        # each node type get different type of compression.
        self.input_projs = nn.ModuleDict()
        for node_type, in_dim in node_feature_dims.items():
            self.input_projs[node_type] = nn.Sequential(
                nn.Linear(in_dim, hidden_dim),
                nn.ReLU(),
                # nn.Dropout(dropout),
                nn.Linear(hidden_dim, hidden_dim),
            )

        self.convs = nn.ModuleList()

        self.edge_types = [
            ("file", "modified_by", "commit"),
            ("commit", "rev_modified_by", "file"),
            ("commit", "belongs_to", "pr"),
            ("pr", "rev_belongs_to", "commit"),
            ("author", "authored", "commit"),
            ("commit", "rev_authored", "author"),
            ("author", "created", "pr"),
            ("pr", "rev_created", "author"),
            ("file", "relates_to", "file"),
            ("pr", "similar_to", "pr"),
        ]

        if conv_type not in {"sage", "gat"}:
            raise ValueError(f"Unsupported conv_type: {conv_type}")
        if conv_type == "sage" and sage_aggr not in {"mean", "max", "lstm"}:
            raise ValueError(f"Unsupported SAGE aggregator: {sage_aggr}")

        for _ in range(num_layers):
            conv_dict = {}
            for edge_type in self.edge_types:
                if conv_type == "sage":
                    conv_dict[edge_type] = SAGEConv(
                        (hidden_dim, hidden_dim), hidden_dim, aggr=sage_aggr
                    )
                elif conv_type == "gat":
                    conv_dict[edge_type] = GATConv(
                        (hidden_dim, hidden_dim), hidden_dim, heads=1, add_self_loops=False
                    )
            self.convs.append(HeteroConv(conv_dict, aggr="sum"))

        self.readout_dim = self._compute_readout_dim()

        self.classifier = nn.Sequential(
            nn.Linear(self.readout_dim, 128),
            nn.ReLU(),
            nn.Dropout(0.1),
            nn.Linear(128, 64),
            nn.ReLU(),
            nn.Dropout(0.1),
            nn.Linear(64, 32),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(32, num_classes),
        )

    def _compute_readout_dim(self) -> int:
        """Width of the vector the classifier sees."""
        if self.readout == "pr_only":
            return self.hidden_dim

        width = self.hidden_dim  # h_pr_main
        for node_type in self.readout_types:
            width += self.hidden_dim  # mean
            if node_type in MEAN_MAX_TYPES:
                width += self.hidden_dim  # max
        width += len(self.readout_types)  # one presence flag per type
        return width

    @staticmethod
    def _graph_count(data: HeteroData) -> int:
        """How many graphs are in this batch. 1 when it is a single graph."""
        if hasattr(data, "num_graphs"):
            return int(data.num_graphs)
        pr_store = data["pr"]
        if hasattr(pr_store, "batch") and pr_store.batch.numel() > 0:
            return int(pr_store.batch.max()) + 1
        return 1

    @staticmethod
    def _batch_index(
        data: HeteroData, node_type: str, num_nodes: int, device: torch.device
    ) -> torch.Tensor:
        """Which graph each node belongs to. All zeros for a single graph."""
        if node_type in data.node_types:
            store = data[node_type]
            if hasattr(store, "batch"):
                return store.batch
        return torch.zeros(num_nodes, dtype=torch.long, device=device)

    def _main_pr_embedding(
        self, data: HeteroData, pr_x: torch.Tensor, n_graphs: int
    ) -> torch.Tensor:
        """
        The target PR's own vector, kept out of the `pr` pool.

        Sibling PRs are attached as context and are also `pr` nodes, so pooling
        all of them together would blend the target with its neighbours.
        """
        batch = self._batch_index(data, "pr", pr_x.size(0), pr_x.device)
        if hasattr(data["pr"], "is_main"):
            is_main = data["pr"].is_main.bool()
            if is_main.any():
                return global_mean_pool(pr_x[is_main], batch[is_main], size=n_graphs)
        return global_mean_pool(pr_x, batch, size=n_graphs)

    def _readout_vector(
        self, data: HeteroData, x_dict: Dict[str, torch.Tensor], n_graphs: int
    ) -> torch.Tensor:
        """Pool each node type separately, then concatenate."""
        device = x_dict["pr"].device
        parts = [self._main_pr_embedding(data, x_dict["pr"], n_graphs)]
        flags = []

        for node_type in self.readout_types:
            x = x_dict[node_type]
            batch = self._batch_index(data, node_type, x.size(0), device)

            if x.size(0) == 0:
                # No nodes of this type anywhere in the batch. Emitting zeros
                # rather than skipping keeps the vector a fixed width, which is
                # what lets a PR with no Java stay in the dataset at all.
                zeros = torch.zeros((n_graphs, self.hidden_dim), device=device)
                parts.append(zeros)
                if node_type in MEAN_MAX_TYPES:
                    parts.append(zeros)
                flags.append(torch.zeros((n_graphs, 1), device=device))
                continue

            parts.append(global_mean_pool(x, batch, size=n_graphs))
            if node_type in MEAN_MAX_TYPES:
                pooled_max = global_max_pool(x, batch, size=n_graphs)
                # A graph with no nodes of this type gets whatever the scatter
                # identity is, which is not guaranteed finite across versions.
                parts.append(torch.nan_to_num(pooled_max, neginf=0.0, posinf=0.0))

            counts = global_add_pool(
                torch.ones((x.size(0), 1), device=device), batch, size=n_graphs
            )
            flags.append((counts > 0).float())

        return torch.cat(parts + flags, dim=1)

    def forward(self, data: HeteroData) -> torch.Tensor:
        device = data.y.device

        x_dict = {}
        for node_type in self.node_types:
            if node_type in data.x_dict:
                x_dict[node_type] = self.input_projs[node_type](data[node_type].x)
            else:
                x_dict[node_type] = torch.zeros((0, self.hidden_dim), device=device)

        for conv in self.convs:
            edge_index_dict = {}
            for edge_type in self.edge_types:
                if edge_type in data.edge_index_dict:
                    edge_index_dict[edge_type] = data[edge_type].edge_index
                else:
                    edge_index_dict[edge_type] = torch.empty(
                        (2, 0), dtype=torch.long, device=device
                    )

            out_dict = conv(x_dict, edge_index_dict)

            for node_type in x_dict.keys():
                if node_type not in out_dict or out_dict[node_type] is None:
                    out_dict[node_type] = x_dict[node_type]

            x_dict = out_dict
            x_dict = {key: F.relu(x) for key, x in x_dict.items()}
            x_dict = {
                key: F.dropout(x, p=self.dropout, training=self.training)
                for key, x in x_dict.items()
            }

        n_graphs = self._graph_count(data)

        if self.readout == "per_type":
            z = self._readout_vector(data, x_dict, n_graphs)
        else:
            z = self._main_pr_embedding(data, x_dict["pr"], n_graphs)

        logits = self.classifier(z)
        return logits
