"""
Feature groups of the inherited inputs, and train-only normalisation.

Used by the Stage 1 reliance study (docs/studies/EMPIRICAL_STUDY_DESIGN.md, RQ1). Column indices
follow graph_building/node_encoders.py. The embedding encoders in
node_encoders_with_embedding.py put the same numbers in the same order first and append a
768-wide CodeBERT vector, so the same indices hold for both builds.

Masking zeroes columns after normalisation, so a masked input equals the training mean: the model
sees a constant and can learn nothing from it.

Version 6 graphs add three groups. Dropping `method` or `ast` removes the nodes and their edges, and
dropping `identifiers` removes the sub-tokens, so the model is built without those modules. These groups
exist only when a caller says the graphs have code nodes, so nothing changes for Stage 1.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Iterable, List

import torch

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]        # HeterogeneousGraphBuilding
if str(_PACKAGE_ROOT) not in sys.path:
    sys.path.append(str(_PACKAGE_ROOT))                     # appended: never shadows a sibling script

from graph_schema import AST_COLUMNS, METHOD_COLUMNS, METHOD_FLAG_COLUMNS, NODE_WIDTHS  # noqa: E402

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

# Version 6 graphs: the code node types, normalised like the others after a signed log of the columns
# that count things, because those reach thousands (decision D9). 0/1 flags and rel_churn, which is a
# share, stay as they are.
CODE_NUMERIC_DIMS: Dict[str, int] = {"method": NODE_WIDTHS["method"], "ast": NODE_WIDTHS["ast"]}
SIGNED_LOG_COLUMNS: Dict[str, List[int]] = {
    "method": [i for i, c in enumerate(METHOD_COLUMNS) if i not in METHOD_FLAG_COLUMNS and c != "rel_churn"],
    "ast": [AST_COLUMNS.index(c) for c in ("depth", "n_children", "sibling_index", "subtree_size")],
}
CODE_GROUPS = ("method", "ast", "identifiers")

# Names that stand for several groups at once: "process" is every input that describes who wrote the
# change, how it was put together and how it is described, rather than the change itself.
COMPOSITES = {"process": PROCESS_GROUPS, "outside": OUTSIDE_GROUPS}


def _check(names: Iterable[str], known: Iterable[str] = ALL_GROUPS) -> List[str]:
    known = tuple(known)
    names = [n.strip() for n in names if n and n.strip()]
    unknown = [n for n in names if n not in known and n not in COMPOSITES]
    if unknown:
        raise ValueError(f"Unknown feature group(s) {unknown}. Known: {list(known) + list(COMPOSITES)}")
    expanded = []
    for n in names:
        for g in COMPOSITES.get(n, (n,)):
            if g not in expanded:
                expanded.append(g)
    return expanded


def groups_to_drop(drop: Iterable[str] = (), keep: Iterable[str] | None = None,
                   code_nodes: bool = False) -> List[str]:
    """
    Resolve --drop_groups / --keep_groups into the list of groups to remove. With `code_nodes` the groups
    of version 6 graphs count too, so keeping only `size` also removes the method and ast nodes.
    """
    known = ALL_GROUPS + CODE_GROUPS if code_nodes else ALL_GROUPS
    drop = _check(drop, known)
    if keep:
        keep = _check(keep, known)
        return [g for g in known if g not in keep]
    return drop


def _remove_node_type(graph, node_type: str) -> None:
    for edge_type in list(graph.edge_types):
        if node_type in (edge_type[0], edge_type[2]):
            del graph[edge_type]
    if node_type in graph.node_types:
        del graph[node_type]


def _remove_identifiers(graph) -> None:
    for node_type in ("method", "ast"):
        if node_type in graph.node_types and "tok" in graph[node_type]:
            del graph[node_type].tok
    if "code_tokens" in graph:
        del graph.code_tokens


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
        if name in ("method", "ast"):
            _remove_node_type(graph, name)
            continue
        if name == "identifiers":
            _remove_identifiers(graph)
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
    stats.update(_fit_code_normalisation(graphs))
    return stats


def signed_log(x: torch.Tensor, columns: Iterable[int]) -> torch.Tensor:
    """A copy of x with sign(v) * log(1 + |v|) in the given columns."""
    out = x.clone()
    cols = list(columns)
    if cols:
        values = out[:, cols]
        out[:, cols] = torch.sign(values) * torch.log1p(values.abs())
    return out


def _fit_code_normalisation(graphs) -> Dict[str, Dict[str, List[float]]]:
    """
    Statistics of the code node columns, after the signed log. One graph at a time in float64, because
    the corpus has millions of ast nodes. Empty when no graph has code nodes, as in Stage 1.
    """
    stats: Dict[str, Dict[str, List[float]]] = {}
    for node_type, width in CODE_NUMERIC_DIMS.items():
        cols = SIGNED_LOG_COLUMNS[node_type]

        def blocks():
            for g in graphs:
                if node_type in g.node_types and g[node_type].x.numel() > 0:
                    yield signed_log(g[node_type].x[:, :width].double(), cols)

        n, total = 0, torch.zeros(width, dtype=torch.double)
        for x in blocks():
            n += x.size(0)
            total += x.sum(dim=0)
        if not n:
            continue
        mean = total / n
        squares = torch.zeros(width, dtype=torch.double)
        for x in blocks():
            squares += ((x - mean) ** 2).sum(dim=0)
        std = (squares / n).sqrt()
        std = torch.where(std < 1e-8, torch.ones_like(std), std)
        stats[node_type] = {"mean": mean.tolist(), "std": std.tolist(), "signed_log1p": list(cols)}
    return stats


def apply_normalisation(graph, stats: Dict[str, Dict[str, List[float]]]) -> None:
    """
    Z-score the numeric columns of one graph in place, after the signed log of the columns the statistics
    name (code nodes only). Embedding columns are left alone.
    """
    if getattr(graph, "_normalised", False):
        return
    for node_type, s in stats.items():
        if node_type not in graph.node_types or graph[node_type].x.numel() == 0:
            continue
        width = len(s["mean"])
        if s.get("signed_log1p"):
            graph[node_type].x[:, :width] = signed_log(graph[node_type].x[:, :width].double(),
                                                       s["signed_log1p"]).to(graph[node_type].x.dtype)
        mean = torch.tensor(s["mean"], dtype=graph[node_type].x.dtype)
        std = torch.tensor(s["std"], dtype=graph[node_type].x.dtype)
        graph[node_type].x[:, :width] = (graph[node_type].x[:, :width] - mean) / std
    graph._normalised = True
