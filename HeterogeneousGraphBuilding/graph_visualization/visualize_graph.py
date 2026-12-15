#!/usr/bin/env python3
"""
Draw one PR's graph: the legacy layout (version 5), or version 6 with method and ast nodes.

    python HeterogeneousGraphBuilding/graph_visualization/visualize_graph.py \
        --from-pickle study/graphs/kafka_S9/PR_4507.pkl --output-dir visualizations

Where the graph comes from:
- `--from-pickle PATH` reads a pickle the batch build wrote. The PR number comes from the graph.
- `--from-mongo` reads the PR's document in Hetero_Graphs_<owner>_<repo>. A version 6 build keeps only an
  index row there, and the row names the pickle, which is then read and checked against its sha256.
- With neither, the graph is built now from MongoDB: by the inherited builder, or with `--code-nodes
  --repo-path repos/kafka_repo` by build_pr_graph, exactly as the version 6 batch build does. A legacy
  build that picks sibling PRs by same_author_recent writes an author index, so then a `prism_*` database
  needs `--work-db-name` to stay read-only.

What it writes to `--output-dir`, for PR <N>:
- graph_full_pr<N>.png: every node in layers. The PR and its authors are at the top, then commits, files
  and methods. A layer over `--max-row-nodes` keeps its most connected nodes and draws the rest as one.
- graph_pca_pr<N>.png: the PR, author and commit layers alone.
- graph_files_pr<N>.png: the file-to-file edges, when the graph has any.
- graph_method_pr<N>_m<M>.png (version 6): method M's ast nodes as a tree, coloured by edit action. The
  `--max-methods` methods with the most changed nodes are drawn, or the ones `--method` names.
- graph_summary_pr<N>.txt: the build, every node and edge type, the files and methods tables, and the
  ast trees as text. The F and M numbers in the drawings refer to these tables.
- related_pr_selection_pr<N>.json and .txt, when the graph holds sibling PRs (model B).

`graph_view.py` works out what to draw, and this file draws it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import pickle
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")                                  # it only writes files, so it needs no display
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import FancyArrowPatch  # noqa: E402

HERE = Path(__file__).resolve().parent
BASE_DIR = HERE.parent
for folder in (HERE, BASE_DIR, BASE_DIR / "graph_building"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))

import graph_view as gv  # noqa: E402
from graph_schema import is_code_graph  # noqa: E402

logger = logging.getLogger("visualize_graph")

DPI = 150
NODE_AREA = {"pr": 1100.0, "author": 650.0, "commit": 420.0, "file": 300.0, "method": 260.0}
LABEL_LIMIT = 12          # a layer of files or methods longer than this is labelled F3, M12 and so on
EDGE_NOTE = "lines take the colour of the node they start from"


class LoadError(Exception):
    """The graph cannot be read or built."""


# --------------------------------------------------------------------------- getting the graph

def _load_graph_from_pickle(path: str) -> Dict[str, Any]:
    with open(path, "rb") as f:
        return pickle.load(f)


def is_index_row(doc: Any) -> bool:
    """A version 6 build stores a small row per PR in MongoDB, naming the pickle, not the graph."""
    return isinstance(doc, dict) and "pickle_path" in doc and "pr" not in doc


def graph_from_index_row(row: dict, where: str) -> Tuple[dict, str]:
    path = row.get("pickle_path") or ""
    if not os.path.isfile(path):
        raise LoadError(f"{where} has only an index row for PR {row.get('pr_number')}, and the pickle it names, "
                        f"{path}, is not on this machine. Copy it here and use --from-pickle.")
    data = Path(path).read_bytes()
    expected = row.get("pickle_sha256")
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise LoadError(f"{path} is not the file the index row in {where} describes (its sha256 differs). "
                        f"Rebuild the PR, or read the file with --from-pickle.")
    return pickle.loads(data), f"{path}, through the index row in {where}"


def _load_graph_from_mongo(db_name: str, repo_owner: str, repo_name: str, pr_number: int,
                           mongo_uri: str) -> Tuple[dict, str]:
    import pymongo

    from utils import get_collection_names

    _, _, collection = get_collection_names(repo_owner, repo_name)
    client = pymongo.MongoClient(mongo_uri)
    try:
        doc = client[db_name][collection].find_one({"pr_number": pr_number}, {"_id": 0})
    finally:
        client.close()
    where = f"{db_name}.{collection}"
    if doc is None:
        raise LoadError(f"PR {pr_number} is not in {where}")
    if is_index_row(doc):
        return graph_from_index_row(doc, where)
    return doc, where


def _check_read_only(args) -> None:
    """The one MongoDB write of a build made here: the inherited builder caches an author index,
    Author_PR_Index_<owner>_<repo>, when it picks sibling PRs by same_author_recent. It goes to the
    database PRISM_WORK_DB names, or else to --db-name."""
    writes = not args.code_nodes and args.n_similar_prs > 0 and args.similar_pr_mode == "same_author_recent"
    if writes and args.db_name.startswith("prism_") and not args.work_db_name:
        raise LoadError("Picking sibling PRs by same_author_recent writes an author index to MongoDB. Pass "
                        "--work-db-name (for example prrisk_study) so that the prism_* databases stay read-only.")


def build_fresh(args) -> Tuple[dict, str]:
    """The PR's graph built now, with the inherited builder or, with --code-nodes, as version 6."""
    _check_read_only(args)
    if args.work_db_name:
        os.environ["PRISM_WORK_DB"] = args.work_db_name          # read by the inherited builder
    if args.code_nodes:
        if not args.repo_path:
            raise LoadError("--code-nodes needs --repo-path: the local clone with the PR heads "
                            "(tools/fetch_pr_refs.py)")
        from pymongo import MongoClient

        from pr_graph import build_pr_graph, make_context

        client = MongoClient(args.mongo_uri)
        try:
            ctx = make_context(client[args.db_name], args.repo_path, args.repo_owner, args.repo_name,
                               allow_version_mismatch=args.allow_version_mismatch)
            try:
                result = build_pr_graph(args.pr_number, ctx)
            finally:
                ctx.close()
        finally:
            client.close()
        if result.graph is None:
            raise LoadError(f"PR {args.pr_number} was not built: {result.reason}")
        return result.graph, "a version 6 build made now"

    from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up

    graph = build_heterogeneous_graph_bottom_up(
        pr_number=args.pr_number, repo_owner=args.repo_owner, repo_name=args.repo_name,
        db_name=args.db_name, mongo_uri=args.mongo_uri, use_file_file_edges=args.use_file_file_edges,
        use_imports=False, use_embeddings=args.use_embeddings, n_similar_prs=args.n_similar_prs,
        similar_pr_mode=args.similar_pr_mode)
    if not graph:
        raise LoadError(f"PR {args.pr_number} was not built: it is missing from ML_Features or the file data")
    return graph, "a legacy build made now"


def load_graph(args) -> Tuple[dict, str]:
    if args.from_pickle:
        return _load_graph_from_pickle(args.from_pickle), args.from_pickle
    if args.from_mongo:
        return _load_graph_from_mongo(args.db_name, args.repo_owner, args.repo_name, args.pr_number,
                                      args.mongo_uri)
    return build_fresh(args)


def pr_number_of(args, graph: dict) -> int:
    if args.pr_number is not None:
        return int(args.pr_number)
    if graph.get("pr_number") is not None:
        return int(graph["pr_number"])
    match = re.search(r"PR_(\d+)", os.path.basename(args.from_pickle or ""))
    if match:
        return int(match.group(1))
    raise LoadError("Cannot tell which PR this is. Pass --pr-number.")


# --------------------------------------------------------------------------- drawing

def _counts_line(counts: Dict[str, int]) -> str:
    return ", ".join(f"{counts[t]:,} {gv.PLURALS[t] if counts[t] != 1 else gv.TYPE_NAMES[t]}"
                     for t in gv.NODE_TYPES if counts.get(t) or t in ("pr", "commit", "file", "author"))


def _label_text(node: gv.ViewNode, row_size: int) -> str:
    if node.index < 0:
        return node.label
    t = node.node_type
    if t in ("file", "method") and row_size > LABEL_LIMIT:
        return f"{t[0].upper()}{node.index}"
    if t == "commit" and row_size > 30:
        return f"C{node.index}"
    if t in ("pr", "author"):
        return gv.wrap_label(node.label, 22, 2)
    return gv.wrap_label(node.label, 16, 3)


def _unit_inches(ov: gv.Overview) -> float:
    """Inches per layout unit, so that the longest label line of a layer fits between two nodes."""
    def longest(rows):
        return max((len(line) for row in rows for k in row
                    for line in _label_text(ov.nodes[k], len(row)).split("\n")), default=0)
    top = [row for row in ov.rows if row and row[0][0] in ("pr", "author")]
    rest = [row for row in ov.rows if row and row[0][0] not in ("pr", "author")]
    char = 0.056                                          # inches per character at the label font size
    return max(0.75, char * longest(rest) + 0.15, (char * longest(top) + 0.2) / gv.TOP_GAP)


def _legend_handles(ov: gv.Overview) -> list:
    def dot(colour, label, edge="#3A3A3A", marker="o"):
        return Line2D([0], [0], marker=marker, linestyle="", markersize=9, markerfacecolor=colour,
                      markeredgecolor=edge, markeredgewidth=1.6, label=label)

    drawn = [n for n in ov.nodes.values() if n.index >= 0]
    present = [t for t in ("pr", "author", "commit", "file", "method") if any(n.node_type == t for n in drawn)]
    handles = []
    for t in present:
        shown, total = ov.shown.get(t, 0), ov.counts[t]
        text = f"{gv.PLURALS[t]}: {total:,}" if shown == total else f"{gv.PLURALS[t]}: {shown:,} of {total:,} drawn"
        handles.append(dot(gv.TYPE_COLOURS[t], text))
    if len(drawn) < len(ov.nodes):
        handles.append(dot(gv.OVERFLOW_COLOUR, "+N: the rest of a layer", edge="#777777", marker="s"))
    borders = {n.border for n in drawn if n.node_type in ("file", "method")}
    for colour, text in ((gv.CHANGE_COLOURS["added"], "border: added"),
                         (gv.CHANGE_COLOURS["removed"], "border: removed or deleted"),
                         (gv.CHANGE_COLOURS["renamed"], "border: renamed")):
        if colour in borders:
            handles.append(dot("white", text, edge=colour))
    if any(n.node_type == "author" and n.border == gv.TYPE_COLOURS["pr"] for n in drawn):
        handles.append(dot(gv.TYPE_COLOURS["author"], "author who opened the PR", edge=gv.TYPE_COLOURS["pr"]))
    if "method" in present:
        handles.append(dot(gv.TYPE_COLOURS["method"], "method size: its number of ast nodes"))
    handles.append(Line2D([0], [0], color="#8A8A8A", linewidth=1.5, label=EDGE_NOTE))
    return handles


def draw_overview(ov: gv.Overview, output_file: str, title: str, footer: Sequence[str] = ()) -> None:
    """The layered drawing of a whole PR graph (or of some of its layers)."""
    xs = [p[0] for p in ov.pos.values()] or [0.0]
    span = max(xs) - min(xs) + 1.0
    n_rows = max(1, len(ov.rows))
    unit = _unit_inches(ov)
    width_in = min(max(9.0, 3.0 + unit * span), 64.0)
    row_in = min(max(1.9, width_in / 10.0), 3.5)          # taller layers for wide drawings, so lines part
    fig, ax = plt.subplots(figsize=(width_in, 0.9 + row_in * n_rows))
    fig.subplots_adjust(left=0.02, right=0.98, top=0.97, bottom=0.03)
    x_scale = (width_in - 3.0) / span                     # inches per unit along x, roughly

    lines = {False: ([], [], []), True: ([], [], [])}    # plain lines, and lines to a "+N" node
    for e in ov.edges:
        (x1, y1), (x2, y2) = ov.pos[e.src], ov.pos[e.dst]
        colour = gv.TYPE_COLOURS[e.relation[0]]
        to_rest = ov.nodes[e.src].index < 0 or ov.nodes[e.dst].index < 0
        width = 0.8 + (0.3 if to_rest else 0.6) * math.log2(e.count) if e.count > 1 else 0.8
        if y1 == y2:                                    # within one layer: an arc, so it misses the nodes between
            reach = max(abs(x2 - x1) * x_scale, 1e-6)     # an arc rises about rad * reach / 2
            rad = -min(0.35, 0.7 * row_in * 0.5 / reach)
            ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), connectionstyle=f"arc3,rad={rad:.3f}",
                                         arrowstyle="-", color=colour, lw=width, alpha=0.6, zorder=1))
        else:
            segments, colours, widths = lines[to_rest]
            segments.append([(x1, y1), (x2, y2)])
            colours.append(colour)
            widths.append(width)
    for to_rest, (segments, colours, widths) in lines.items():
        if segments:
            ax.add_collection(LineCollection(segments, colors=colours, linewidths=widths, zorder=1,
                                             alpha=0.25 if to_rest else 0.5,
                                             linestyles=(0, (3, 2)) if to_rest else "solid"))

    for t in ("pr", "author", "commit", "file", "method"):
        keys = [k for k, n in ov.nodes.items() if n.node_type == t and n.index >= 0]
        if keys:
            ax.scatter([ov.pos[k][0] for k in keys], [ov.pos[k][1] for k in keys],
                       s=[NODE_AREA[t] * ov.nodes[k].size for k in keys], c=gv.TYPE_COLOURS[t],
                       edgecolors=[ov.nodes[k].border for k in keys], linewidths=1.6, zorder=3)
    rest = [k for k, n in ov.nodes.items() if n.index < 0]
    if rest:
        ax.scatter([ov.pos[k][0] for k in rest], [ov.pos[k][1] for k in rest], marker="s", s=520,
                   c=gv.OVERFLOW_COLOUR, edgecolors="#777777", linewidths=1.2, zorder=3)

    for row in ov.rows:
        for k in row:
            node = ov.nodes[k]
            top = node.node_type in ("pr", "author")
            ax.annotate(_label_text(node, len(row)), ov.pos[k], xytext=(0, 14 if top else -12),
                        textcoords="offset points", ha="center", va="bottom" if top else "top",
                        fontsize=7.5 if top else 6.8, zorder=4)

    left = min(xs) - 0.9
    for name, row in zip(ov.row_names, ov.rows):
        ax.text(left, ov.pos[row[0]][1], name, ha="right", va="center", fontsize=9, color="#555555",
                style="italic")
    ax.legend(handles=_legend_handles(ov), loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=8,
              frameon=False)
    ax.set_title(title, fontsize=11, loc="left")
    ax.set_xlim(left - 2.4, max(xs) + 0.9)
    ax.set_ylim(-0.55, n_rows - 1 + 0.6)
    ax.set_axis_off()
    if footer:
        ax.text(0.0, 0.0, "\n".join(footer), transform=ax.transAxes, fontsize=7.5, color="#444444",
                ha="left", va="top")
    fig.savefig(output_file, dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    logger.info("Wrote %s", output_file)


def draw_file_network(graph: dict, fx: gv.Facts, pr_number: int, output_file: str) -> bool:
    """The files joined by relates_to edges. Returns False when there are none."""
    import networkx as nx

    pairs = gv.valid_pairs(graph, fx.stores, gv.FILE_FILE)
    if not pairs:
        return False
    G = nx.Graph()
    G.add_edges_from((a, b) for a, b in pairs if a != b)
    if G.number_of_nodes() == 0:
        return False
    pos = nx.spring_layout(G, seed=42, k=1.4 / math.sqrt(G.number_of_nodes()))
    fig, ax = plt.subplots(figsize=(12, 10))
    nx.draw_networkx_edges(G, pos, ax=ax, width=0.8, alpha=0.4, edge_color=gv.TYPE_COLOURS["file"])
    degree = dict(G.degree())
    nx.draw_networkx_nodes(G, pos, ax=ax, node_color=gv.TYPE_COLOURS["file"], edgecolors="#3A3A3A",
                           linewidths=1.0, node_size=[120 + 30 * degree[n] for n in G.nodes()])
    many = G.number_of_nodes() > 40
    labels = {n: f"F{n}" if many else gv.label_of(graph, fx, "file", n) for n in G.nodes()}
    nx.draw_networkx_labels(G, pos, labels, ax=ax, font_size=6.5)
    ax.set_title(f"PR #{pr_number}: files joined by file-to-file edges (relates_to)\n"
                 f"{G.number_of_nodes()} of {fx.counts['file']} files, {G.number_of_edges()} pairs"
                 + (". F numbers match the summary file" if many else ""), fontsize=11, loc="left")
    ax.set_axis_off()
    fig.savefig(output_file, dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    logger.info("Wrote %s", output_file)
    return True


def draw_method_tree(graph: dict, fx: gv.Facts, tree: gv.MethodTree, kinds: Optional[List[str]],
                     pr_number: int, output_file: str, max_nodes: int) -> None:
    """One method's ast nodes as a tree: colour is the edit action, the label is the syntax kind and,
    for names, the identifier's sub-tokens."""
    shown, hidden = gv.visible_tree(tree, fx.actions, max_nodes)
    pos = gv.tree_positions(tree, shown)
    xs, ys = [pos[v][0] for v in shown], [pos[v][1] for v in shown]
    span, depth = max(xs) - min(xs) + 1.0, -min(ys) + 1.0
    fig, ax = plt.subplots(figsize=(min(max(8.0, 2.0 + 0.8 * span), 70.0), min(max(4.0, 1.9 + 0.9 * depth), 40.0)))
    segments = [[pos[v], pos[tree.parent[v]]] for v in shown if tree.parent.get(v) in pos]
    if segments:
        ax.add_collection(LineCollection(segments, colors="#9A9A9A", linewidths=0.9, zorder=1))
    ax.scatter(xs, ys, s=150, c=[gv.ACTION_COLOURS[fx.actions[v]] for v in shown], edgecolors="#555555",
               linewidths=0.7, zorder=3)
    for v in shown:
        ax.annotate(gv.tree_label(graph, v, kinds), pos[v], xytext=(0, -8), textcoords="offset points",
                    ha="center", va="top", fontsize=6.3, zorder=4)
        if hidden.get(v):
            ax.annotate(f"+{hidden[v]}", pos[v], xytext=(7, 4), textcoords="offset points", fontsize=6.5,
                        color="#666666", zorder=4)

    m = tree.method
    names = gv._list(graph, "method", "names")
    files = gv._list(graph, "file", "filenames")
    f = fx.method_file[m]
    mix = {a: sum(1 for v in tree.nodes if fx.actions[v] == a) for a in gv.EDIT_ACTIONS}
    handles = [Line2D([0], [0], marker="o", linestyle="", markersize=8, markerfacecolor=gv.ACTION_COLOURS[a],
                      markeredgecolor="#555555", label=f"{a}: {mix[a]}") for a in gv.EDIT_ACTIONS if mix[a]]
    ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=8, frameon=False,
              title="edit action", title_fontsize=8)
    name = str(names[m]) if m < len(names) else f"method {m}"
    where = gv.base_name(str(files[f])) if 0 <= f < len(files) else "?"
    lines = [f"PR #{pr_number}, M{m}: {name}",
             f"{gv.change_kind(graph, m)}, {where} (F{f}), {gv.method_lines(graph, m)}, "
             f"{len(tree.nodes)} ast nodes"
             + (f", in {len(tree.roots)} trees because the old and new declarations were not paired"
                if len(tree.roots) > 1 else "")]
    if len(shown) < len(tree.nodes):
        lines.append(f"{len(shown)} of {len(tree.nodes)} nodes drawn: unchanged parts without a change below "
                     f"them are folded first, and '+k' counts the nodes folded under a node")
    ax.set_title("\n".join(_wrap_title(line) for line in lines), fontsize=10, loc="left")
    ax.set_xlim(min(xs) - 0.8, max(xs) + 0.8)
    ax.set_ylim(min(ys) - 0.8, 0.6)
    ax.set_axis_off()
    fig.savefig(output_file, dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    logger.info("Wrote %s", output_file)


def _wrap_title(line: str, width: int = 120) -> str:
    if len(line) <= width:
        return line
    cut = line.rfind(" ", 0, width)
    cut = cut if cut > 40 else width
    return line[:cut] + "\n" + _wrap_title(line[cut:].lstrip(), width)


# --------------------------------------------------------------------------- the sibling-PR report

def write_related_pr_selection_report(graph_dict: Dict[str, Any], pr_number: int, output_dir: str) -> Tuple[str, str]:
    """Per-PR report of how the sibling PRs were picked (JSON and text)."""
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


# --------------------------------------------------------------------------- putting it together

def visualize(graph: dict, pr_number: int, output_dir: str, source: str = "", max_row_nodes: int = 30,
              max_methods: int = 6, methods: Sequence[str] = (), max_tree_nodes: int = 120) -> List[str]:
    """Write every drawing and the summary for one graph. Returns the paths written."""
    os.makedirs(output_dir, exist_ok=True)
    written: List[str] = []
    fx = gv.facts(graph)
    code = is_code_graph(graph)
    path = lambda name: os.path.join(output_dir, name)  # noqa: E731
    summary_name = f"graph_summary_pr{pr_number}.txt"
    repo = f"{graph.get('repo_owner', '?')}/{graph.get('repo_name', '?')}"

    ov = gv.overview(graph, pr_number, max_row_nodes=max_row_nodes)
    footer = list(ov.notes)
    if code:
        footer.append(f"The {fx.counts['ast']:,} ast nodes are drawn per method in graph_method_pr{pr_number}_m*.png "
                      f"and written out in {summary_name}.")
    if ov.file_file_edges:
        footer.append(f"{ov.file_file_edges:,} file-to-file edges are drawn in graph_files_pr{pr_number}.png.")
    if any(len(row) > LABEL_LIMIT and row[0][0] in ("file", "method") for row in ov.rows):
        footer.append(f"F and M numbers are the rows of the tables in {summary_name}.")
    footer.append("Each edge type also has a rev_ copy pointing the other way, which is not drawn.")
    title = f"PR #{pr_number} ({repo}), graph version {gv.graph_version(graph)}\n{_counts_line(fx.counts)}"
    draw_overview(ov, path(f"graph_full_pr{pr_number}.png"), title, footer)
    written.append(path(f"graph_full_pr{pr_number}.png"))

    people = gv.overview(graph, pr_number, max_row_nodes=max_row_nodes, types=("pr", "author", "commit"))
    draw_overview(people, path(f"graph_pca_pr{pr_number}.png"),
                  f"PR #{pr_number} ({repo}): the PR, its authors and its commits", people.notes)
    written.append(path(f"graph_pca_pr{pr_number}.png"))

    if draw_file_network(graph, fx, pr_number, path(f"graph_files_pr{pr_number}.png")):
        written.append(path(f"graph_files_pr{pr_number}.png"))

    if code and fx.counts["method"]:
        kinds, why = gv.kind_names(graph)
        if why:
            logger.warning("AST kinds are drawn as numbers: %s", why)
        trees = gv.method_trees(graph, fx)
        picked = gv.methods_to_draw(graph, fx, methods, limit=max_methods)
        if methods and not picked:
            logger.warning("No method name contains %s. The names are in %s.", ", ".join(methods), summary_name)
        for m in picked:
            name = f"graph_method_pr{pr_number}_m{m}.png"
            draw_method_tree(graph, fx, trees[m], kinds, pr_number, path(name), max_tree_nodes)
            written.append(path(name))

    with open(path(summary_name), "w", encoding="utf-8") as handle:
        handle.write(gv.summary_text(graph, pr_number, source=source))
    written.append(path(summary_name))

    if (graph.get("related_pr_selection") or {}).get("mode"):
        written += list(write_related_pr_selection_report(graph, pr_number, output_dir))
    return written


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Draw one PR's graph, legacy or version 6 with method and ast nodes.",
        epilog="Example: python HeterogeneousGraphBuilding/graph_visualization/visualize_graph.py "
               "--from-pickle study/graphs/kafka_S9/PR_4507.pkl --output-dir visualizations")
    source = parser.add_argument_group("where the graph comes from")
    source.add_argument("--from-pickle", default=None, help="a graph pickle, as the batch build writes them")
    source.add_argument("--from-mongo", action="store_true",
                        help="the PR's document in Hetero_Graphs_<owner>_<repo>, or the pickle its index row names")
    source.add_argument("--db-name", help="MongoDB database")
    source.add_argument("--repo-owner", help="repository owner, for example apache")
    source.add_argument("--repo-name", help="repository name, for example kafka")
    source.add_argument("--pr-number", type=int, default=None, help="PR number (read from the graph for a pickle)")
    source.add_argument("--mongo-uri", default="mongodb://localhost:27017/", help="MongoDB URI")

    build = parser.add_argument_group("building the graph now (neither --from-pickle nor --from-mongo)")
    build.add_argument("--code-nodes", action="store_true",
                       help="build a version 6 graph with build_pr_graph, as build_all_graphs.py --code-nodes does")
    build.add_argument("--repo-path", help="the local clone with the PR heads, needed by --code-nodes")
    build.add_argument("--work-db-name", help="database for the author index that same_author_recent writes. "
                                              "Needed then when --db-name is a read-only prism_* database")
    build.add_argument("--allow-version-mismatch", action="store_true",
                       help="build even when lizard or tree-sitter differ from requirements-graph.txt")
    build.add_argument("--save-graph", default=None, help="also write the built graph to this pickle")
    build.add_argument("--use-embeddings", action="store_true", help="legacy build: CodeBERT and text embeddings")
    build.add_argument("--use-file-file-edges", action="store_true", default=True,
                       help="legacy build: file-to-file edges (the default)")
    build.add_argument("--no-file-file-edges", action="store_false", dest="use_file_file_edges",
                       help="legacy build: no file-to-file edges")
    build.add_argument("--n-similar-prs", type=int, default=0, help="legacy build: sibling PRs to add")
    build.add_argument("--similar-pr-mode", default="cosine",
                       choices=["cosine", "same_author_recent", "author_overlap_recent"],
                       help="legacy build: how sibling PRs are picked")

    draw = parser.add_argument_group("what to draw")
    draw.add_argument("--output-dir", default=".", help="folder for the drawings and the summary")
    draw.add_argument("--max-row-nodes", type=int, default=30,
                      help="nodes drawn one by one per layer and PR. The rest become one '+N' node")
    draw.add_argument("--max-methods", type=int, default=6,
                      help="version 6: method trees to draw, those with the most changed ast nodes first")
    draw.add_argument("--method", action="append", default=[],
                      help="version 6: draw the methods whose name contains this text. Can be repeated")
    draw.add_argument("--max-tree-nodes", type=int, default=120,
                      help="version 6: ast nodes drawn per tree. A larger tree folds its unchanged parts first")
    draw.add_argument("--hide-reverse-edges", action="store_true",
                      help="accepted for old commands. Reverse (rev_) edges are never drawn now")
    args = parser.parse_args(argv)

    if args.from_pickle and args.from_mongo:
        parser.error("use --from-pickle or --from-mongo, not both")
    if not args.from_pickle:
        missing = [flag for flag, value in (("--db-name", args.db_name), ("--repo-owner", args.repo_owner),
                                            ("--repo-name", args.repo_name), ("--pr-number", args.pr_number))
                   if value is None]
        if missing:
            parser.error(f"{'--from-mongo' if args.from_mongo else 'building a graph'} needs {', '.join(missing)}")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        sys.stdout.reconfigure(errors="replace")       # method names can hold characters the console lacks
    except (AttributeError, ValueError):
        pass
    args = parse_args(argv)
    try:
        graph, source = load_graph(args)
        pr_number = pr_number_of(args, graph)
    except LoadError as exc:
        logger.error("%s", exc)
        return 2
    if args.save_graph:
        with open(args.save_graph, "wb") as handle:
            pickle.dump(graph, handle, protocol=pickle.HIGHEST_PROTOCOL)
        logger.info("Wrote %s", args.save_graph)

    written = visualize(graph, pr_number, args.output_dir, source=source, max_row_nodes=args.max_row_nodes,
                        max_methods=args.max_methods, methods=args.method, max_tree_nodes=args.max_tree_nodes)
    summary = [p for p in written if p.endswith(".txt") and "graph_summary" in p][0]
    with open(summary, "r", encoding="utf-8") as handle:
        head = handle.read().split("\n\nFiles", 1)[0]
    print(head)
    print("\nWritten:")
    for p in written:
        print(f"  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
