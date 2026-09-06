#!/usr/bin/env python3
"""
Visualize heterogeneous PR graphs built by build_hetero_graph_bottom_up.py.

Supports:
1. Building a fresh graph for a PR.
2. Loading a graph from a pickle file.
3. Loading a graph from MongoDB (Hetero_Graphs_<owner>_<repo>).

Examples:
    python visualize_graph.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --pr-number 16393
    python visualize_graph.py --from-pickle graphs/apache_kafka/PR_16393.pkl --pr-number 16393
    python visualize_graph.py --from-mongo --db-name prism_kafka_test --repo-owner apache --repo-name kafka --pr-number 16393
"""

import argparse
import json
import logging
import os
import pickle
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import networkx as nx
import numpy as np

BASE_DIR = Path(__file__).resolve().parents[1]
GRAPH_BUILDING_DIR = BASE_DIR / "graph_building"
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
if str(GRAPH_BUILDING_DIR) not in sys.path:
    sys.path.insert(0, str(GRAPH_BUILDING_DIR))

from utils import get_collection_names

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


NODE_ORDER = ["pr", "commit", "file", "author"]
NODE_DISPLAY = {"pr": "PR", "commit": "Commit", "file": "File", "author": "Author"}
NODE_COLORS = {"PR": "#FF6B6B", "Commit": "#4ECDC4", "File": "#95E1D3", "Author": "#FFE66D"}

EDGE_SPECS = {
    ("file", "modified_by", "commit"): {"label": "File->Commit", "color": "#3498DB", "width": 1.6, "alpha": 0.85, "style": "solid", "arrows": True, "rad": 0.10},
    ("commit", "rev_modified_by", "file"): {"label": "Commit->File", "color": "#5DADE2", "width": 1.2, "alpha": 0.60, "style": "dashed", "arrows": True, "rad": -0.10},
    ("commit", "belongs_to", "pr"): {"label": "Commit->PR", "color": "#E74C3C", "width": 2.8, "alpha": 0.85, "style": "solid", "arrows": True, "rad": 0.10},
    ("pr", "rev_belongs_to", "commit"): {"label": "PR->Commit", "color": "#F1948A", "width": 1.8, "alpha": 0.65, "style": "dashed", "arrows": True, "rad": -0.10},
    ("author", "authored", "commit"): {"label": "Author->Commit", "color": "#F39C12", "width": 2.3, "alpha": 0.85, "style": "solid", "arrows": True, "rad": 0.10},
    ("commit", "rev_authored", "author"): {"label": "Commit->Author", "color": "#F8C471", "width": 1.6, "alpha": 0.65, "style": "dashed", "arrows": True, "rad": -0.10},
    ("author", "created", "pr"): {"label": "Author->PR", "color": "#9B59B6", "width": 2.8, "alpha": 0.85, "style": "solid", "arrows": True, "rad": 0.10},
    ("pr", "rev_created", "author"): {"label": "PR->Author", "color": "#C39BD3", "width": 1.8, "alpha": 0.65, "style": "dashed", "arrows": True, "rad": -0.10},
    ("file", "relates_to", "file"): {"label": "File<->File", "color": "#117A65", "width": 0.9, "alpha": 0.55, "style": "solid", "arrows": True, "rad": 0.05},
    ("pr", "similar_to", "pr"): {"label": "PR<->PR", "color": "#2C3E50", "width": 2.2, "alpha": 0.85, "style": "solid", "arrows": True, "rad": 0.14},
}


def _edge_key_from_mongo_string(key: str) -> Optional[Tuple[str, str, str]]:
    for src in NODE_ORDER:
        src_prefix = src + "_"
        if not key.startswith(src_prefix):
            continue
        for dst in NODE_ORDER:
            dst_suffix = "_" + dst
            if not key.endswith(dst_suffix):
                continue
            relation = key[len(src_prefix):-len(dst_suffix)]
            if relation:
                return (src, relation, dst)
    return None


def _to_edge_index(value: Any) -> np.ndarray:
    if isinstance(value, dict):
        value = value.get("edge_index")
    if value is None:
        return np.array([[], []], dtype=np.int64)
    arr = np.asarray(value, dtype=np.int64)
    if arr.size == 0:
        return np.array([[], []], dtype=np.int64)
    if arr.ndim == 1 and arr.shape[0] == 2:
        arr = arr.reshape(2, 1)
    if arr.ndim != 2:
        return np.array([[], []], dtype=np.int64)
    if arr.shape[0] != 2 and arr.shape[1] == 2:
        arr = arr.T
    if arr.shape[0] != 2:
        return np.array([[], []], dtype=np.int64)
    return arr


def _get_node_count(graph_dict: Dict[str, Any], node_type: str) -> int:
    node_block = graph_dict.get(node_type, {}) or {}
    num_nodes = node_block.get("num_nodes")
    if isinstance(num_nodes, int):
        return max(0, num_nodes)

    x = node_block.get("x")
    if isinstance(x, np.ndarray):
        if x.ndim == 0:
            return 0
        if x.ndim == 1:
            return 1 if x.size > 0 else 0
        return int(x.shape[0])
    if isinstance(x, list):
        if not x:
            return 0
        if isinstance(x[0], list):
            return len(x)
        return 1
    return 0


def _get_node_label(graph_dict: Dict[str, Any], node_type: str, index: int, pr_number: int) -> str:
    block = graph_dict.get(node_type, {}) or {}
    if node_type == "pr":
        pr_numbers = block.get("pr_numbers") or [pr_number]
        pr_id = pr_numbers[index] if index < len(pr_numbers) else f"related_{index}"
        return f"PR #{pr_id}"
    if node_type == "file":
        names = block.get("filenames") or []
        if index < len(names) and isinstance(names[index], str) and names[index]:
            short = names[index].replace("\\", "/").split("/")[-1]
            return short[:28]
        return f"F{index}"
    if node_type == "author":
        ids = block.get("identifiers") or []
        if index < len(ids) and isinstance(ids[index], str) and ids[index]:
            return ids[index][:28]
        return f"A{index}"
    if node_type == "commit":
        return f"C{index}"
    return f"{node_type}_{index}"


def _get_node_embedding_dims(graph_dict: Dict[str, Any], node_type: str, count: int) -> List[int]:
    block = graph_dict.get(node_type, {}) or {}
    x = block.get("x")
    dims = [0] * count
    if count == 0 or x is None:
        return dims

    arr = np.asarray(x)
    if arr.size == 0:
        return dims
    if arr.ndim == 1:
        if count == 1:
            dims[0] = int(arr.shape[0])
        return dims
    if arr.ndim >= 2:
        per_dim = int(arr.shape[1]) if arr.shape[1] > 0 else 0
        return [per_dim] * count
    return dims


def hetero_to_networkx(
    graph_dict: Dict[str, Any],
    pr_number: int,
    include_reverse_edges: bool = True,
) -> Tuple[nx.DiGraph, Dict[str, str], Dict[str, str], Dict[str, int]]:
    G = nx.DiGraph()
    node_types: Dict[str, str] = {}
    node_labels: Dict[str, str] = {}
    node_dims: Dict[str, int] = {}

    counts = {nt: _get_node_count(graph_dict, nt) for nt in NODE_ORDER}
    per_type_dims = {nt: _get_node_embedding_dims(graph_dict, nt, counts[nt]) for nt in NODE_ORDER}
    for nt in NODE_ORDER:
        for idx in range(counts[nt]):
            node_id = f"{NODE_DISPLAY[nt]}_{idx}"
            display_type = NODE_DISPLAY[nt]
            G.add_node(node_id, node_type=display_type)
            node_types[node_id] = display_type
            node_labels[node_id] = _get_node_label(graph_dict, nt, idx, pr_number)
            node_dims[node_id] = int(per_type_dims[nt][idx]) if idx < len(per_type_dims[nt]) else 0

    edge_items: List[Tuple[Tuple[str, str, str], np.ndarray]] = []
    for key, value in graph_dict.items():
        if isinstance(key, tuple) and len(key) == 3:
            edge_items.append((key, _to_edge_index(value)))
        elif isinstance(key, str):
            parsed = _edge_key_from_mongo_string(key)
            if parsed is not None:
                edge_items.append((parsed, _to_edge_index(value)))

    for edge_key, edge_index in edge_items:
        spec = EDGE_SPECS.get(edge_key)
        if spec is None:
            continue
        if not include_reverse_edges and edge_key[1].startswith("rev_"):
            continue
        if edge_index.shape[1] == 0:
            continue
        src_nt, _, dst_nt = edge_key
        src_prefix = NODE_DISPLAY[src_nt]
        dst_prefix = NODE_DISPLAY[dst_nt]
        for i in range(edge_index.shape[1]):
            src_idx = int(edge_index[0, i])
            dst_idx = int(edge_index[1, i])
            if src_idx < 0 or dst_idx < 0 or src_idx >= counts[src_nt] or dst_idx >= counts[dst_nt]:
                continue
            src = f"{src_prefix}_{src_idx}"
            dst = f"{dst_prefix}_{dst_idx}"
            G.add_edge(src, dst, edge_type=spec["label"], edge_key=edge_key)

    return G, node_types, node_labels, node_dims


def plot_full_graph(
    G: nx.DiGraph,
    node_types: Dict[str, str],
    node_labels: Dict[str, str],
    node_dims: Dict[str, int],
    pr_number: int,
    output_file: str,
) -> None:
    plt.figure(figsize=(20, 16))

    pos = nx.spring_layout(G, k=1.9, iterations=120, seed=42)
    node_size_map = {"PR": 3200, "Commit": 1400, "Author": 1400, "File": 320}

    for node_type in ["PR", "Commit", "File", "Author"]:
        nodes = [n for n in G.nodes() if node_types.get(n) == node_type]
        if not nodes:
            continue
        nx.draw_networkx_nodes(
            G,
            pos,
            nodelist=nodes,
            node_color=NODE_COLORS[node_type],
            node_size=node_size_map[node_type],
            alpha=0.9,
            linewidths=1.8,
            edgecolors="black",
        )

    for edge_key, spec in EDGE_SPECS.items():
        edge_type = spec["label"]
        edges = [(u, v) for u, v, d in G.edges(data=True) if d.get("edge_type") == edge_type]
        if not edges:
            continue
        bidirectional_edges = [(u, v) for (u, v) in edges if G.has_edge(v, u)]
        unidirectional_edges = [(u, v) for (u, v) in edges if not G.has_edge(v, u)]
        # Deduplicate reciprocal pairs so each bidirectional node-pair is drawn once.
        dedup_bidir = []
        seen_pairs = set()
        for u, v in bidirectional_edges:
            pair = tuple(sorted((u, v)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            dedup_bidir.append((u, v))

        if unidirectional_edges:
            nx.draw_networkx_edges(
                G,
                pos,
                edgelist=unidirectional_edges,
                width=spec["width"],
                alpha=spec["alpha"],
                style=spec["style"],
                edge_color=spec["color"],
                arrows=spec["arrows"],
                arrowsize=12,
                arrowstyle="->",
                connectionstyle=f"arc3,rad={spec['rad']}",
            )

        if dedup_bidir:
            nx.draw_networkx_edges(
                G,
                pos,
                edgelist=dedup_bidir,
                width=spec["width"],
                alpha=spec["alpha"],
                style=spec["style"],
                edge_color=spec["color"],
                arrows=True,
                arrowsize=12,
                arrowstyle="<->",
                connectionstyle=f"arc3,rad={spec['rad']}",
            )

    important_labels = {
        n: f"{node_labels[n]}\n(d={node_dims.get(n, 0)})"
        for n in G.nodes()
        if node_types[n] in ["PR", "Commit", "Author"]
    }
    nx.draw_networkx_labels(G, pos, important_labels, font_size=9, font_weight="bold")
    dim_labels = {n: f"d={node_dims.get(n, 0)}" for n in G.nodes() if node_types[n] == "File"}
    nx.draw_networkx_labels(G, pos, dim_labels, font_size=5, font_color="#2C3E50")

    node_legend = [
        mpatches.Patch(color=NODE_COLORS["PR"], label=f"PR ({sum(1 for n in G.nodes() if node_types[n] == 'PR')})"),
        mpatches.Patch(color=NODE_COLORS["Commit"], label=f"Commits ({sum(1 for n in G.nodes() if node_types[n] == 'Commit')})"),
        mpatches.Patch(color=NODE_COLORS["File"], label=f"Files ({sum(1 for n in G.nodes() if node_types[n] == 'File')})"),
        mpatches.Patch(color=NODE_COLORS["Author"], label=f"Authors ({sum(1 for n in G.nodes() if node_types[n] == 'Author')})"),
    ]

    from matplotlib.lines import Line2D

    used_edge_types = sorted(set(d.get("edge_type") for _, _, d in G.edges(data=True)))
    edge_legend = [
        Line2D([0], [0], color=spec["color"], linewidth=max(1.5, spec["width"]), linestyle=spec["style"], label=spec["label"])
        for spec in EDGE_SPECS.values()
        if spec["label"] in used_edge_types
    ]
    direction_legend = [
        Line2D([0], [0], color="#000000", linewidth=1.5, label="-> single direction"),
        Line2D([0], [0], color="#000000", linewidth=1.5, linestyle="dashed", label="<-> bidirectional pair"),
    ]
    plt.legend(handles=node_legend + edge_legend + direction_legend, loc="upper right", fontsize=10, title="Nodes and Edges")

    plt.title(
        f"Heterogeneous Graph for PR #{pr_number}\n"
        f"Nodes: {G.number_of_nodes()}, Edges: {G.number_of_edges()}",
        fontsize=15,
        fontweight="bold",
        pad=18,
    )
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(output_file, dpi=250, bbox_inches="tight")
    plt.close()
    logger.info("Saved full graph visualization: %s", output_file)


def plot_file_network(
    G: nx.DiGraph,
    node_types: Dict[str, str],
    node_dims: Dict[str, int],
    pr_number: int,
    output_file: str,
) -> None:
    file_nodes = [n for n in G.nodes() if node_types[n] == "File"]
    file_subgraph = G.subgraph(file_nodes).copy()
    if file_subgraph.number_of_nodes() == 0:
        logger.warning("No file nodes found; skipped file network plot.")
        return

    plt.figure(figsize=(14, 14))
    pos = nx.spring_layout(file_subgraph, k=1.1, iterations=80, seed=42)
    degrees = dict(file_subgraph.degree())
    node_colors = [degrees[n] for n in file_subgraph.nodes()]

    nx.draw_networkx_nodes(
        file_subgraph,
        pos,
        node_color=node_colors,
        node_size=90,
        cmap=plt.cm.viridis,
        alpha=0.85,
        linewidths=0.6,
        edgecolors="black",
    )
    nx.draw_networkx_edges(
        file_subgraph,
        pos,
        width=1.1,
        alpha=0.55,
        edge_color="#117A65",
        arrows=True,
        arrowsize=8,
        arrowstyle="->",
        connectionstyle="arc3,rad=0.08",
    )
    file_dim_labels = {n: f"d={node_dims.get(n, 0)}" for n in file_subgraph.nodes()}
    nx.draw_networkx_labels(file_subgraph, pos, file_dim_labels, font_size=6, font_color="#2C3E50")

    if node_colors:
        norm = plt.Normalize(vmin=min(node_colors), vmax=max(node_colors))
        sm = plt.cm.ScalarMappable(cmap=plt.cm.viridis, norm=norm)
        sm.set_array([])
        plt.colorbar(sm, ax=plt.gca(), label="Node Degree")

    plt.title(
        f"File Network for PR #{pr_number}\n"
        f"Files: {file_subgraph.number_of_nodes()}, File Edges: {file_subgraph.number_of_edges()}",
        fontsize=13,
        fontweight="bold",
        pad=16,
    )
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(output_file, dpi=250, bbox_inches="tight")
    plt.close()
    logger.info("Saved file network visualization: %s", output_file)


def plot_pr_commit_author(
    G: nx.DiGraph,
    node_types: Dict[str, str],
    node_labels: Dict[str, str],
    node_dims: Dict[str, int],
    pr_number: int,
    output_file: str,
) -> None:
    keep = {"PR", "Commit", "Author"}
    pca_nodes = [n for n in G.nodes() if node_types[n] in keep]
    subgraph = G.subgraph(pca_nodes).copy()
    if subgraph.number_of_nodes() == 0:
        logger.warning("No PR/Commit/Author nodes found; skipped PCA plot.")
        return

    plt.figure(figsize=(14, 10))
    pos = nx.spring_layout(subgraph, k=2.2, iterations=100, seed=42)

    for node_type in ["PR", "Commit", "Author"]:
        nodes = [n for n in subgraph.nodes() if node_types[n] == node_type]
        if not nodes:
            continue
        size = 3600 if node_type == "PR" else 1800
        nx.draw_networkx_nodes(
            subgraph,
            pos,
            nodelist=nodes,
            node_color=NODE_COLORS[node_type],
            node_size=size,
            alpha=0.9,
            linewidths=1.6,
            edgecolors="black",
        )

    nx.draw_networkx_edges(subgraph, pos, width=1.8, alpha=0.7, edge_color="#34495E", arrows=True, arrowsize=10)
    labels = {n: f"{node_labels.get(n, n)}\n(d={node_dims.get(n, 0)})" for n in subgraph.nodes()}
    nx.draw_networkx_labels(subgraph, pos, labels, font_size=10, font_weight="bold")

    plt.title(f"PR-Commit-Author Subgraph for PR #{pr_number}", fontsize=14, fontweight="bold", pad=16)
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(output_file, dpi=250, bbox_inches="tight")
    plt.close()
    logger.info("Saved PR-Commit-Author visualization: %s", output_file)


def print_graph_stats(G: nx.DiGraph, node_types: Dict[str, str], node_dims: Dict[str, int]) -> None:
    print("\n" + "=" * 64)
    print("GRAPH STATISTICS")
    print("=" * 64)
    for nt in ["PR", "Commit", "File", "Author"]:
        count = sum(1 for n in G.nodes() if node_types.get(n) == nt)
        print(f"{nt:>8}: {count}")
    print(f"{'Edges':>8}: {G.number_of_edges()}")
    print("\nEmbedding Dimensions:")
    for nt in ["PR", "Commit", "File", "Author"]:
        dims = sorted({node_dims.get(n, 0) for n in G.nodes() if node_types.get(n) == nt})
        print(f"  {nt}: {dims if dims else [0]}")

    edge_type_counts = defaultdict(int)
    for _, _, data in G.edges(data=True):
        edge_type_counts[data.get("edge_type", "Unknown")] += 1
    print("\nEdge Types:")
    for edge_type, count in sorted(edge_type_counts.items()):
        print(f"  {edge_type}: {count}")
    print("=" * 64)


def _load_graph_from_pickle(path: str) -> Dict[str, Any]:
    with open(path, "rb") as f:
        return pickle.load(f)


def _load_graph_from_mongo(
    db_name: str,
    repo_owner: str,
    repo_name: str,
    pr_number: int,
    mongo_uri: str,
) -> Optional[Dict[str, Any]]:
    import pymongo

    _, _, graph_collection_name = get_collection_names(repo_owner, repo_name)
    client = pymongo.MongoClient(mongo_uri)
    try:
        doc = client[db_name][graph_collection_name].find_one({"pr_number": pr_number})
        return doc
    finally:
        client.close()


def write_related_pr_selection_report(graph_dict: Dict[str, Any], pr_number: int, output_dir: str) -> Tuple[str, str]:
    """
    Write per-PR related-PR selection report files (JSON + TXT).
    """
    meta = graph_dict.get("related_pr_selection", {}) or {}
    mode = meta.get("mode")
    selected = meta.get("selected", []) or []

    basis_map = {
        "cosine": "Selected by top cosine similarity between target PR feature embedding and prior PR embeddings.",
        "same_author_recent": "Selected from prior PRs linked to target commit-author keys, prioritized by recency.",
        "author_overlap_recent": "Selected from prior PRs with overlapping commit authors, ranked by overlap_count then recency.",
        None: "No related-PR selection mode was used.",
    }

    report_obj = {
        "pr_number": int(pr_number),
        "mode": mode,
        "basis": basis_map.get(mode, f"Selection mode: {mode}"),
        "requested_n_similar_prs": meta.get("requested_n_similar_prs"),
        "selected_count": meta.get("selected_count", 0),
        "target_pr_created_at": meta.get("target_pr_created_at"),
        "diagnostics": {
            "target_author_keys_count": meta.get("target_author_keys_count"),
            "author_keys_in_index": meta.get("author_keys_in_index"),
            "author_keys_with_prior": meta.get("author_keys_with_prior"),
            "unique_prior_pr_candidates": meta.get("unique_prior_pr_candidates"),
            "target_commit_authors_count": meta.get("target_commit_authors_count"),
            "prior_candidates_count": meta.get("prior_candidates_count"),
            "overlap_candidates_count": meta.get("overlap_candidates_count"),
        },
        "target_commit_authors": meta.get("target_commit_authors", []),
        "selected_related_prs": selected,
        "notes": [
            "overlap_count appears per selected PR when mode='author_overlap_recent'.",
            "same_author_recent mode may not include per-PR overlap_count in metadata.",
        ],
    }

    json_path = os.path.join(output_dir, f"related_pr_selection_pr{pr_number}.json")
    txt_path = os.path.join(output_dir, f"related_pr_selection_pr{pr_number}.txt")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_obj, f, indent=2, ensure_ascii=True)

    lines = [
        f"PR #{pr_number} related PR selection report",
        "=" * 64,
        f"Mode: {mode}",
        f"Basis: {report_obj['basis']}",
        f"Requested: {meta.get('requested_n_similar_prs')}  Selected: {meta.get('selected_count', 0)}",
        f"Target PR created_at: {meta.get('target_pr_created_at')}",
        "",
        "Diagnostics:",
    ]
    for k, v in report_obj["diagnostics"].items():
        if v is not None:
            lines.append(f"  - {k}: {v}")

    if report_obj["target_commit_authors"]:
        lines.append("")
        lines.append("Target commit authors:")
        for a in report_obj["target_commit_authors"]:
            lines.append(f"  - {a}")

    lines.append("")
    lines.append("Selected related PRs:")
    if selected:
        for idx, item in enumerate(selected, start=1):
            details = ", ".join([f"{k}={v}" for k, v in item.items()])
            lines.append(f"  {idx}. {details}")
    else:
        lines.append("  (none)")

    lines.append("")
    lines.append("Notes:")
    for n in report_obj["notes"]:
        lines.append(f"  - {n}")

    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return json_path, txt_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Visualize heterogeneous graph for a PR")
    parser.add_argument("--db-name", help="MongoDB database name")
    parser.add_argument("--repo-owner", help="Repository owner")
    parser.add_argument("--repo-name", help="Repository name")
    parser.add_argument("--pr-number", type=int, required=True, help="PR number")
    parser.add_argument("--mongo-uri", default="mongodb://localhost:27017/", help="MongoDB URI")
    parser.add_argument("--output-dir", default=".", help="Directory to save PNG outputs")

    parser.add_argument("--from-pickle", type=str, default=None, help="Load graph from pickle path")
    parser.add_argument("--from-mongo", action="store_true", help="Load graph from Mongo graph collection")

    parser.add_argument("--use-embeddings", action="store_true", help="Use embedding-based node encoders (when building fresh)")
    parser.add_argument("--use-file-file-edges", action="store_true", default=True, help="Include file-to-file edges when building fresh (default: True)")
    parser.add_argument("--no-file-file-edges", action="store_false", dest="use_file_file_edges", help="Exclude file-to-file edges when building fresh")
    parser.add_argument("--n-similar-prs", type=int, default=0, help="Number of related PRs to link")
    parser.add_argument(
        "--similar-pr-mode",
        type=str,
        default="cosine",
        choices=["cosine", "same_author_recent", "author_overlap_recent"],
        help="How to choose related PRs (when building fresh)",
    )
    parser.add_argument("--hide-reverse-edges", action="store_true", help="Hide reverse (rev_*) edges in plots")

    args = parser.parse_args()
    os.makedirs(args.output_dir, exist_ok=True)

    graph_dict: Optional[Dict[str, Any]] = None
    if args.from_pickle:
        logger.info("Loading graph from pickle: %s", args.from_pickle)
        graph_dict = _load_graph_from_pickle(args.from_pickle)
    elif args.from_mongo:
        if not args.db_name or not args.repo_owner or not args.repo_name:
            raise ValueError("--from-mongo requires --db-name, --repo-owner, and --repo-name")
        logger.info("Loading graph from MongoDB for PR #%s", args.pr_number)
        graph_dict = _load_graph_from_mongo(
            db_name=args.db_name,
            repo_owner=args.repo_owner,
            repo_name=args.repo_name,
            pr_number=args.pr_number,
            mongo_uri=args.mongo_uri,
        )
    else:
        if not args.db_name or not args.repo_owner or not args.repo_name:
            raise ValueError("Building fresh graph requires --db-name, --repo-owner, and --repo-name")
        from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up

        logger.info("Building fresh graph for PR #%s", args.pr_number)
        graph_dict = build_heterogeneous_graph_bottom_up(
            pr_number=args.pr_number,
            repo_owner=args.repo_owner,
            repo_name=args.repo_name,
            db_name=args.db_name,
            mongo_uri=args.mongo_uri,
            use_file_file_edges=args.use_file_file_edges,
            use_imports=False,
            use_embeddings=args.use_embeddings,
            n_similar_prs=args.n_similar_prs,
            similar_pr_mode=args.similar_pr_mode,
        )

    if not graph_dict:
        logger.error("No graph data found for PR #%s", args.pr_number)
        return

    G, node_types, node_labels, node_dims = hetero_to_networkx(
        graph_dict=graph_dict,
        pr_number=args.pr_number,
        include_reverse_edges=not args.hide_reverse_edges,
    )

    print_graph_stats(G, node_types, node_dims)

    full_path = os.path.join(args.output_dir, f"graph_full_pr{args.pr_number}.png")
    files_path = os.path.join(args.output_dir, f"graph_files_pr{args.pr_number}.png")
    pca_path = os.path.join(args.output_dir, f"graph_pca_pr{args.pr_number}.png")

    plot_full_graph(G, node_types, node_labels, node_dims, args.pr_number, full_path)
    plot_file_network(G, node_types, node_dims, args.pr_number, files_path)
    plot_pr_commit_author(G, node_types, node_labels, node_dims, args.pr_number, pca_path)
    report_json, report_txt = write_related_pr_selection_report(graph_dict, args.pr_number, args.output_dir)

    logger.info("All visualizations saved in %s", args.output_dir)
    logger.info("  - %s", full_path)
    logger.info("  - %s", files_path)
    logger.info("  - %s", pca_path)
    logger.info("  - %s", report_json)
    logger.info("  - %s", report_txt)


if __name__ == "__main__":
    main()
