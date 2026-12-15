"""
Reload a GNN run trained by run_gnn.py, with exactly the inputs it was trained on.

Used by the post-hoc steps (S5 context swap, S7 file rankings). TrainedRun itself lives in the training
package (graph_training/trained_run.py), because the main pipeline's score command uses it too, and is
re-exported here. This module keeps what is specific to the study: finding runs, loading graph folders
and editing graphs for the post-hoc steps.
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Dict, List

import torch

from common import use_training_modules

use_training_modules()
from data_utils import PRGraphDataset  # noqa: E402
from trained_run import TrainedRun, device_for  # noqa: E402,F401

AUTHOR_HISTORY_COLS = list(range(7))
PR_AUTHOR_EDGE = ("author", "created", "pr")


def find_runs(gnn_dir: Path, config: str, setting: str, seeds) -> List[Path]:
    paths = [Path(gnn_dir) / config / setting / f"seed{s}" for s in seeds]
    found = [p for p in paths if (p / "run.json").is_file()]
    if not found:
        raise SystemExit(f"No trained runs under {Path(gnn_dir) / config / setting}.")
    return found


def graph_dir_of(run_dir: Path, override: Path | None = None) -> Path:
    """The pickles a run was trained on, unless they were moved (then pass --graph-dir)."""
    return Path(override) if override else Path(json.loads((Path(run_dir) / "run.json").read_text())["args"]["graph_dir"])


def load_graphs(graph_dir: Path, prs: set | None = None, *, expected_build: dict | None = None) -> Dict[int, object]:
    """PR number -> HeteroData, through the same loader as training (graphs without files are dropped)."""
    dataset = PRGraphDataset(graph_dir=str(graph_dir))
    if expected_build is not None:
        if dataset.graph_version != "6.0-code-nodes" or not dataset.build_info:
            raise ValueError("The requested run needs version 6 graphs, not a legacy or empty folder.")
        for key in ("schema_digest", "pipeline_digest", "config_digest", "versions_digest"):
            if not expected_build.get(key) or dataset.build_info.get(key) != expected_build[key]:
                raise ValueError(f"Graph build {key} does not match the trained run.")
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
