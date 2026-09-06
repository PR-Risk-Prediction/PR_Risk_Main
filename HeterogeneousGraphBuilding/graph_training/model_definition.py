"""
Model definition for heterogeneous GNN training.
"""

from __future__ import annotations

from typing import Dict

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import HeteroData
from torch_geometric.nn import HeteroConv, SAGEConv, GATConv, global_mean_pool


class HeteroGNN(nn.Module):
    """
    Heterogeneous Graph Neural Network for PR bug prediction.

    Architecture:
    - Multiple heterogeneous convolutional layers
    - Node-type specific transformations
    - Global pooling on PR node
    - MLP classifier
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
    ):
        super().__init__()

        self.node_types = list(node_feature_dims.keys())
        self.hidden_dim = hidden_dim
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

        self.classifier = nn.Sequential(
            nn.Linear(hidden_dim, 128),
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

        pr_x = x_dict["pr"]

        if hasattr(data["pr"], "is_main"):
            is_main = data["pr"].is_main
            main_pr_x = pr_x[is_main]
            if hasattr(data["pr"], "batch"):
                main_pr_batch = data["pr"].batch[is_main]
                pr_embedding = global_mean_pool(main_pr_x, main_pr_batch)
            else:
                pr_embedding = main_pr_x
        elif hasattr(data["pr"], "batch"):
            pr_embedding = global_mean_pool(pr_x, data["pr"].batch)
        else:
            pr_embedding = pr_x[0] if pr_x.size(0) > 0 else pr_x

        logits = self.classifier(pr_embedding)
        return logits
