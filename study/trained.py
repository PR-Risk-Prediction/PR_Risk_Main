"""
Reload a GNN run trained by run_gnn.py, with exactly the inputs it was trained on.

Used by the post-hoc steps (S5 context swap, S7 file rankings). A run folder holds best_model.pt,
normalisation.json (fitted on the training split) and run.json (the arguments and the feature groups
that were removed). Graphs are normalised and masked the same way before they are scored, and
TrainedRun.check() confirms that the reloaded model reproduces the test predictions it wrote.
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Dict, List

import numpy as np
import torch

from common import choose_threshold, read_predictions, use_training_modules

use_training_modules()
from data_utils import PRGraphDataset  # noqa: E402
from feature_groups import apply_feature_mask, apply_normalisation  # noqa: E402
from model_definition import HeteroGNN  # noqa: E402
from model_util import load_checkpoint  # noqa: E402
from torch_geometric.loader import DataLoader  # noqa: E402

AUTHOR_HISTORY_COLS = list(range(7))
PR_AUTHOR_EDGE = ("author", "created", "pr")


def device_for(no_cuda: bool = False) -> torch.device:
    return torch.device("cuda" if torch.cuda.is_available() and not no_cuda else "cpu")


class TrainedRun:
    def __init__(self, path: Path, device: torch.device):
        self.path = Path(path)
        record = json.loads((self.path / "run.json").read_text())
        self.record = record
        self.args = record["args"]
        self.seed = record["seed"]
        self.dropped = record.get("dropped_groups") or []
        self.device = device
        a = self.args
        self.model = HeteroGNN(
            node_feature_dims=record["node_feature_dims"], hidden_dim=a["hidden_dim"],
            num_layers=a["num_layers"], num_classes=2, dropout=a["dropout"],
            conv_type=a["conv_type"], sage_aggr=a["sage_aggr"], readout=a["readout"],
        ).to(device)
        state = load_checkpoint(str(self.path / "best_model.pt"), device)["model_state_dict"]
        self.model.load_state_dict(state)
        self.model.eval()
        self.stats = json.loads((self.path / "normalisation.json").read_text())
        self.predictions = read_predictions(self.path / "predictions.csv")
        val = self.predictions["val"]
        self.threshold = choose_threshold(val["label"], val["prob"])

    def prepare(self, graphs: List) -> None:
        """Normalise with this run's training statistics and remove its dropped groups, in place."""
        for g in graphs:
            apply_normalisation(g, self.stats)
            if self.dropped:
                apply_feature_mask(g, self.dropped)

    @torch.no_grad()
    def score(self, graphs: List, batch_size: int = 64) -> np.ndarray:
        probs = []
        for batch in DataLoader(graphs, batch_size=batch_size, shuffle=False):
            batch = batch.to(self.device)
            probs.append(torch.softmax(self.model(batch), dim=1)[:, 1].cpu().numpy())
        return np.concatenate(probs) if probs else np.zeros(0)

    def check(self, graphs_by_pr: Dict[int, object]) -> float:
        """Largest difference between re-scored and stored test probabilities."""
        test = self.predictions["test"]
        probs = self.score([graphs_by_pr[int(p)] for p in test["pr"]])
        return float(np.max(np.abs(probs - test["prob"]))) if len(probs) else 0.0


def find_runs(gnn_dir: Path, config: str, setting: str, seeds) -> List[Path]:
    paths = [Path(gnn_dir) / config / setting / f"seed{s}" for s in seeds]
    found = [p for p in paths if (p / "run.json").is_file()]
    if not found:
        raise SystemExit(f"No trained runs under {Path(gnn_dir) / config / setting}.")
    return found


def graph_dir_of(run_dir: Path, override: Path | None = None) -> Path:
    """The pickles a run was trained on, unless they were moved (then pass --graph-dir)."""
    return Path(override) if override else Path(json.loads((Path(run_dir) / "run.json").read_text())["args"]["graph_dir"])


def load_graphs(graph_dir: Path, prs: set | None = None) -> Dict[int, object]:
    """PR number -> HeteroData, through the same loader as training (graphs without files are dropped)."""
    dataset = PRGraphDataset(graph_dir=str(graph_dir))
    graphs = {}
    for g in dataset.graphs:
        n = int(g.pr_number)
        if prs is None or n in prs:
            graphs[n] = g
    return graphs


def raw_graph(graph_dir: Path, pr_number: int) -> dict:
    with open(Path(graph_dir) / f"PR_{pr_number}.pkl", "rb") as f:
        return pickle.load(f)


def pr_author_nodes(graph) -> torch.Tensor:
    """Author nodes linked to the target PR (pr node 0) by an authorship edge."""
    if PR_AUTHOR_EDGE in graph.edge_types:
        ei = graph[PR_AUTHOR_EDGE].edge_index
        nodes = ei[0][ei[1] == 0]
        if nodes.numel():
            return nodes.unique()
    return torch.tensor([0])


def remove_node_type_edges(graph, node_type: str):
    """A copy of the graph in which no message reaches or leaves nodes of node_type."""
    g = graph.clone()
    for et in g.edge_types:
        if node_type in (et[0], et[2]):
            g[et].edge_index = torch.empty((2, 0), dtype=torch.long)
    return g
