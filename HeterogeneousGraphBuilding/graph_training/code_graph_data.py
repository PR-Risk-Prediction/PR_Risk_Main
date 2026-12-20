"""
Loading version 6 graphs (graph_schema.CODE_GRAPH_VERSION: method and ast nodes) into PyTorch
Geometric, for PRGraphDataset.

Legacy graphs (graph_schema.LEGACY_GRAPH_VERSION) are loaded by PRGraphDataset._dict_to_hetero_data
itself, unchanged. This module only adds the version 6 path, so Stage 1 stays byte-identical.

`code_graph_to_hetero_data` always emits all 6 node stores and all 16 edge stores, with zero rows of
the right width when a PR has none of that kind (no Java, a commit with no file rows, ...). PyG's
batch collation takes a batch's layout from the first graph in it, so a store missing from one graph
but present in another makes `Batch.from_data_list` raise.

Sub-tokens still need a fixed-width id per node before batching: `token_vocabulary.TokenVocabulary`
does that in place. Until it runs, a graph's `tok` attributes are absent, and `HeteroGNN` refuses the
graph with a clear message rather than silently skipping the token bag.
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from torch_geometric.data import HeteroData

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]        # HeterogeneousGraphBuilding
if str(_PACKAGE_ROOT) not in sys.path:
    sys.path.append(str(_PACKAGE_ROOT))                     # appended: never shadows a sibling script

from graph_schema import (  # noqa: E402
    CODE_GRAPH_VERSION,
    EDGE_TYPES,
    NODE_TYPES,
    NODE_WIDTHS,
    extras,
    extras_digest,
    graph_edge_types,
    graph_node_types,
    is_code_graph,
    node_widths,
    schema_digest,
)

# Bumped whenever code_graph_to_hetero_data changes what a loaded graph holds, so a dataset cached
# with an older loader is not mistaken for the current one (train_gnn._dataset_signature).
LOADER_VERSION = 1


@dataclass
class CodeTokens:
    """Ragged per-node sub-token lists of one graph, before a vocabulary turns them into ids.

    Kept as compact arrays (a string table plus int64 pointers and indices) rather than Python lists
    of strings, because a graph can have tens of thousands of ast nodes.
    """

    table: List[str]
    ptr: Dict[str, np.ndarray]         # "method" or "ast" -> int64 [n + 1]
    idx: Dict[str, np.ndarray]         # "method" or "ast" -> int64, indices into `table`


class GraphMismatch(ValueError):
    """A version 6 graph does not match the schema the loader was built for."""


def _check_widths(graph: dict, node_type: str, widths: Optional[Dict[str, int]] = None) -> int:
    store = graph[node_type]
    x = np.asarray(store["x"])
    n = int(store["num_nodes"])
    width = (widths or NODE_WIDTHS)[node_type]
    if x.size == 0:
        if n != 0:
            raise GraphMismatch(f"{node_type}: {n} nodes recorded, but x is empty")
        return 0
    if x.ndim != 2 or x.shape[0] != n or x.shape[1] != width:
        raise GraphMismatch(f"{node_type}: x has shape {x.shape}, expected ({n}, {width})")
    return n


def _check_edge(graph: dict, edge_type: Tuple[str, str, str], sizes: Dict[str, int]) -> None:
    if edge_type not in graph:
        return
    edge_index = np.asarray(graph[edge_type]["edge_index"])
    if edge_index.size == 0:
        return
    src_type, _, dst_type = edge_type
    if edge_index.ndim != 2 or edge_index.shape[0] != 2:
        raise GraphMismatch(f"{edge_type}: edge_index has shape {edge_index.shape}")
    if edge_index[0].max() >= sizes[src_type] or edge_index[0].min() < 0:
        raise GraphMismatch(f"{edge_type}: a source index is out of range for {src_type}")
    if edge_index[1].max() >= sizes[dst_type] or edge_index[1].min() < 0:
        raise GraphMismatch(f"{edge_type}: a target index is out of range for {dst_type}")


def validate_code_graph(graph: dict) -> None:
    """
    Raise GraphMismatch with the reason when a version 6 graph does not match its schema. Cheap and
    local: called on every graph a dataset loads, so it must not scan the whole corpus.
    """
    if not is_code_graph(graph):
        raise GraphMismatch(f"graph_version {graph.get('graph_version')!r} is not a version 6 graph")
    build = graph.get("build") or {}
    if build.get("schema_digest") != schema_digest():
        raise GraphMismatch(
            f"schema_digest {build.get('schema_digest')!r} does not match this code's {schema_digest()!r}. "
            "The graph was built with an incompatible version of graph_schema.py; rebuild it.")
    widths = node_widths(build)
    for name in extras(build)["node_types"]:
        if name not in graph:
            raise GraphMismatch(f"the build record declares {name} nodes, but the graph has no {name} store")
    sizes = {t: _check_widths(graph, t, widths) for t in graph_node_types(build)}
    for edge_type in graph_edge_types(build):
        _check_edge(graph, edge_type, sizes)
    ast_kind = np.asarray(graph["ast"]["kind"]) if sizes["ast"] else np.zeros(0)
    vocab_size = build.get("kind_vocabulary_size")
    if ast_kind.size and (ast_kind.min() < 0 or (vocab_size is not None and ast_kind.max() >= vocab_size)):
        raise GraphMismatch(f"ast.kind is out of range [0, {vocab_size})")
    for node_type in ("method", "ast"):
        ptr, idx = np.asarray(graph[node_type]["tok_ptr"]), np.asarray(graph[node_type]["tok_idx"])
        n = sizes[node_type]
        if ptr.shape != (n + 1,) or (n and (ptr[0] != 0 or np.any(np.diff(ptr) < 0))) or (
                idx.size and idx.max() >= len(graph["tokens"])) or (n == 0 and ptr.tolist() != [0]):
            raise GraphMismatch(f"{node_type}: token pointers do not match {n} nodes")


def code_graph_to_hetero_data(graph: dict, *, bookkeeping: bool = False, validate: bool = True
                              ) -> Optional[HeteroData]:
    """
    A version 6 graph dict (build_all_graphs.py --code-nodes) as HeteroData, or None when it has no
    file node at all (as the legacy loader drops a graph with no files).

    `bookkeeping=True` also keeps spans and each node's file index, which the explainer and
    score_pr.py need but training does not. They are left off by default to keep a corpus of them in
    memory small. A file index from `bookkeeping` is local to this one graph: `Batch.from_data_list`
    does not offset it, unlike `edge_index`.
    """
    if validate:
        validate_code_graph(graph)
    if graph["file"]["num_nodes"] == 0:
        return None

    data = HeteroData()
    data.pr_number = graph.get("pr_number")
    data.repo_owner = graph.get("repo_owner")
    data.repo_name = graph.get("repo_name")
    data.graph_version = graph.get("graph_version")
    data.base = graph["build"].get("base")
    data.head = graph["build"].get("head")
    if "pr_created_at" in graph:
        data.pr_created_at = graph.get("pr_created_at")

    widths = node_widths(graph["build"])
    for node_type in graph_node_types(graph["build"]):
        store = graph[node_type]
        x = np.asarray(store["x"], dtype=np.float32).reshape(store["num_nodes"], widths[node_type])
        data[node_type].x = torch.from_numpy(x.copy())
    data["pr"].is_main = torch.zeros(data["pr"].x.size(0), dtype=torch.bool)
    if data["pr"].x.size(0) > 0:
        data["pr"].is_main[0] = True
    data["ast"].kind = torch.from_numpy(np.asarray(graph["ast"]["kind"], dtype=np.int64).copy())

    data["file"].filenames = list(graph["file"].get("filenames", []))
    data["file"].old_paths = list(graph["file"].get("old_paths", []))
    data["file"].status = list(graph["file"].get("status", []))
    data["commit"].shas = list(graph["commit"].get("shas", []))
    data["method"].names = list(graph["method"].get("names", []))
    if bookkeeping:
        data["method"].span = torch.from_numpy(np.asarray(graph["method"]["span"], dtype=np.int32).copy())
        data["method"].before_span = torch.from_numpy(
            np.asarray(graph["method"]["before_span"], dtype=np.int32).copy())
        data["ast"].before_span = torch.from_numpy(
            np.asarray(graph["ast"]["before_span"], dtype=np.int32).copy())
        data["ast"].after_span = torch.from_numpy(
            np.asarray(graph["ast"]["after_span"], dtype=np.int32).copy())
        data["method"].file_index = torch.from_numpy(np.asarray(graph["method"]["file_index"], dtype=np.int64))
        data["ast"].file_index = torch.from_numpy(np.asarray(graph["ast"]["file_index"], dtype=np.int64))
        for name in extras(graph["build"])["node_types"]:
            # Where each extra node sits (its source line and method), for the explainer, never a feature.
            for key in ("lines", "method_index"):
                if key in graph[name]:
                    data[name][key] = torch.from_numpy(np.asarray(graph[name][key], dtype=np.int64).copy())

    for edge_type in graph_edge_types(graph["build"]):
        edge_index = np.asarray(graph[edge_type]["edge_index"], dtype=np.int64) if edge_type in graph else \
            np.zeros((2, 0), dtype=np.int64)
        data[edge_type].edge_index = torch.from_numpy(edge_index.reshape(2, -1).copy())

    data.code_tokens = CodeTokens(
        table=list(graph["tokens"]),
        ptr={"method": np.asarray(graph["method"]["tok_ptr"], dtype=np.int64),
             "ast": np.asarray(graph["ast"]["tok_ptr"], dtype=np.int64)},
        idx={"method": np.asarray(graph["method"]["tok_idx"], dtype=np.int64),
             "ast": np.asarray(graph["ast"]["tok_idx"], dtype=np.int64)},
    )

    label = graph.get("label", 0)
    data.y = torch.tensor([int(label) if label is not None else 0], dtype=torch.long)
    return data


# Parts of a build record that describe one PR rather than the build.
PER_PR_BUILD_KEYS = ("pr_number", "base", "head", "real_change", "cleaning", "missing_sides", "missing_text")


def build_info_of(graph: dict) -> Dict[str, object]:
    """What a graph's build record says about the build it came from, without that PR's own details."""
    return {k: v for k, v in (graph.get("build") or {}).items() if k not in PER_PR_BUILD_KEYS}


# Configuration entries that name the repository a build read. Builds of two repositories with the same
# settings differ only in these, so one run may train on both.
REPO_CONFIG_KEYS = ("repo", "collections")


def shared_config_digest(info: dict) -> Optional[str]:
    """Digest of a build's configuration without the entries that name its repository (None without one)."""
    config = (info or {}).get("config")
    if not config:
        return None
    shared = {k: v for k, v in config.items() if k not in REPO_CONFIG_KEYS}
    return hashlib.sha256(repr(sorted(shared.items())).encode()).hexdigest()[:16]


@dataclass
class BuildIdentity:
    """The parts of a build record two graphs in one dataset must share, or a run would train on a mixture."""

    schema_digest: str
    pipeline_digest: str
    config_digest: str
    versions_digest: str
    extras: str = ""                 # graph_schema.extras_digest: "" for a build that declares none

    @classmethod
    def of(cls, graph: dict) -> "BuildIdentity":
        build = graph.get("build") or {}
        return cls(schema_digest=build.get("schema_digest"), pipeline_digest=build.get("pipeline_digest"),
                  config_digest=build.get("config_digest"), versions_digest=build.get("versions_digest"),
                  extras=extras_digest(build))

    def key(self) -> Tuple[str, str, str, str, str]:
        return (self.schema_digest, self.pipeline_digest, self.config_digest, self.versions_digest, self.extras)


def check_one_build(identities: Dict[str, BuildIdentity]) -> BuildIdentity:
    """
    Every identity must be the same one build, or raise naming a couple of the files that disagree. A
    dataset trains one model on one pipeline; mixed pipelines would be a silent confound.
    """
    distinct: Dict[Tuple[str, str, str, str, str], List[str]] = {}
    for path, identity in identities.items():
        distinct.setdefault(identity.key(), []).append(path)
    if len(distinct) > 1:
        examples = "; ".join(f"{', '.join(paths[:2])}{', ...' if len(paths) > 2 else ''}"
                             for paths in distinct.values())
        raise GraphMismatch(f"This folder mixes {len(distinct)} different builds, for example: {examples}. "
                            "Rebuild all of them with the same code and configuration.")
    return next(iter(identities.values()))
