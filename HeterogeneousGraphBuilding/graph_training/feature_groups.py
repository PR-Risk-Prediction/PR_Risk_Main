"""
Feature groups of the inherited inputs, and train-only normalisation.

Used by the Stage 1 reliance study (docs/studies/EMPIRICAL_STUDY_DESIGN.md, RQ1). Column indices
follow graph_building/node_encoders.py. The embedding encoders in
node_encoders_with_embedding.py put the same numbers in the same order first and append a
768-wide CodeBERT vector, so the same indices hold for both builds.

Masking zeroes columns after normalisation, so a masked input equals the training mean: the model
sees a constant and can learn nothing from it.
"""

from __future__ import annotations

from typing import Dict, Iterable, List

import torch

# Width of the numeric block on each node type. Anything after it is a text or code embedding.
NUMERIC_DIMS: Dict[str, int] = {"pr": 13, "commit": 10, "file": 10, "author": 8}

# The eight groups of the 41 inputs. Indices refer to the numeric block of each node type.
GROUPS: Dict[str, Dict[str, List[int]]] = {
    # process
    "author_history": {"author": [0, 1, 2, 3, 4, 5, 6]},
    "assembly_timing": {"pr": [1], "author": [7], "commit": [3, 4]},
    "text": {"pr": [8, 9, 10, 11]},
    "intent": {"pr": [12]},
    # the change seen from outside
    "tests": {"pr": [2, 3, 4, 5]},
    "size": {"pr": [0, 6, 7], "commit": [0, 1, 2], "file": [0, 1]},
    "change_shape": {"commit": [5, 6, 7, 8, 9], "file": [5, 6, 7, 8]},
    "file_type": {"file": [2, 3, 4, 9]},
}
PROCESS_GROUPS = ("author_history", "assembly_timing", "text", "intent")
OUTSIDE_GROUPS = ("tests", "size", "change_shape", "file_type")

# Groups that exist only in the build with embeddings and sibling PRs (Stage 1 model B).
EXTRA_GROUPS = ("embeddings", "siblings")
ALL_GROUPS = tuple(GROUPS) + EXTRA_GROUPS

SIBLING_EDGE = ("pr", "similar_to", "pr")

# Names that stand for several groups at once: "process" is every input that describes who wrote the
# change, how it was put together and how it is described, rather than the change itself.
COMPOSITES = {"process": PROCESS_GROUPS, "outside": OUTSIDE_GROUPS}


def _check(names: Iterable[str]) -> List[str]:
    names = [n.strip() for n in names if n and n.strip()]
    unknown = [n for n in names if n not in ALL_GROUPS and n not in COMPOSITES]
    if unknown:
        raise ValueError(f"Unknown feature group(s) {unknown}. Known: {list(ALL_GROUPS) + list(COMPOSITES)}")
    expanded = []
    for n in names:
        for g in COMPOSITES.get(n, (n,)):
            if g not in expanded:
                expanded.append(g)
    return expanded


def groups_to_drop(drop: Iterable[str] = (), keep: Iterable[str] | None = None) -> List[str]:
    """Resolve --drop_groups / --keep_groups into the list of groups to remove."""
    drop = _check(drop)
    if keep:
        keep = _check(keep)
        return [g for g in ALL_GROUPS if g not in keep]
    return drop


def apply_feature_mask(graph, dropped: Iterable[str]) -> None:
    """Remove the given groups from one HeteroData graph, in place."""
    dropped = list(dropped)
    for name in dropped:
        if name == "siblings":
            if SIBLING_EDGE in graph.edge_types:
                graph[SIBLING_EDGE].edge_index = torch.empty((2, 0), dtype=torch.long)
            continue
        if name == "embeddings":
            for node_type, width in NUMERIC_DIMS.items():
                if node_type in graph.node_types and graph[node_type].x.size(1) > width:
                    graph[node_type].x[:, width:] = 0.0
            continue
        for node_type, cols in GROUPS[name].items():
            if node_type in graph.node_types and graph[node_type].x.numel() > 0:
                graph[node_type].x[:, cols] = 0.0


def fit_normalisation(graphs) -> Dict[str, Dict[str, List[float]]]:
    """Mean and standard deviation of each numeric column, from the given (training) graphs."""
    stats: Dict[str, Dict[str, List[float]]] = {}
    for node_type, width in NUMERIC_DIMS.items():
        blocks = [g[node_type].x[:, :width] for g in graphs
                  if node_type in g.node_types and g[node_type].x.numel() > 0]
        if not blocks:
            continue
        x = torch.cat(blocks, dim=0).double()
        mean = x.mean(dim=0)
        std = x.std(dim=0, unbiased=False)
        std = torch.where(std < 1e-8, torch.ones_like(std), std)
        stats[node_type] = {"mean": mean.tolist(), "std": std.tolist()}
    return stats


def apply_normalisation(graph, stats: Dict[str, Dict[str, List[float]]]) -> None:
    """Z-score the numeric columns of one graph in place. Embedding columns are left alone."""
    if getattr(graph, "_normalised", False):
        return
    for node_type, s in stats.items():
        if node_type not in graph.node_types or graph[node_type].x.numel() == 0:
            continue
        width = len(s["mean"])
        mean = torch.tensor(s["mean"], dtype=graph[node_type].x.dtype)
        std = torch.tensor(s["std"], dtype=graph[node_type].x.dtype)
        graph[node_type].x[:, :width] = (graph[node_type].x[:, :width] - mean) / std
    graph._normalised = True
