"""
The `method` and `ast` nodes of a PR graph, from the two versions of each changed Java file.

`code_nodes_for_file` is the one place where source bytes become code nodes. It is a pure function:
given a file's base bytes, head bytes, path and status, it returns its nodes, with no database access
and no global state. The corpus build calls it for every changed file, and the counterfactual
explainer will call it for every candidate edit, so the two can never drift apart
(docs/design/EXTENDING_THE_GNN.md section 5.7).

`assemble_code_nodes` joins a PR's files into the arrays stored in the graph, and `attach_code_nodes`
adds them to the graph the inherited builder made. The stored layout is described in graph_schema.py
and in docs/studies/S9_BUILD_PLAN.md (Phase 3).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from ast_pipeline.diff import diff_trees
from ast_pipeline.nodes import METHOD_FEATURE_ORDER, build_file_nodes
from ast_pipeline.parse import JavaParser, Span
from ast_pipeline.prune import AST_NODES_FOR_ADDED_FILES, prune_file
from graph_schema import (AST_COLUMNS, CHANGE_KINDS, CODE_EDGE_TYPES, CODE_GRAPH_VERSION, FILE_FLAG_COLUMNS,
                          LEGACY_NODE_TYPES, METHOD_COLUMNS, METHOD_MEASUREMENTS, NODE_WIDTHS, TYPE_TOKEN_PREFIX)

if tuple(METHOD_FEATURE_ORDER) != METHOD_MEASUREMENTS:  # pragma: no cover - guarded by a test as well
    raise ImportError("graph_schema.METHOD_MEASUREMENTS no longer matches ast_pipeline.nodes.METHOD_FEATURE_ORDER")

NO_SPAN = (-1, -1, -1, -1)


class MissingSide(ValueError):
    """A file's status says a side exists, but its bytes were not found."""


def _span(span: Optional[Span]) -> Tuple[int, int, int, int]:
    if span is None:
        return NO_SPAN
    return (span.start_line, span.end_line, span.start_byte, span.end_byte)


def _spans(rows: Sequence[Tuple[int, int, int, int]]) -> np.ndarray:
    return np.array(rows, dtype=np.int32).reshape(len(rows), 4)


@dataclass(frozen=True)
class FileCodeNodes:
    """The code nodes of one changed file. Indices are local to the file."""

    path: str
    method_x: np.ndarray                      # float32 [m, 39], graph_schema.METHOD_COLUMNS
    method_names: List[str]
    method_tokens: List[List[str]]            # name sub-tokens, then "t:"-prefixed type sub-tokens
    method_span: np.ndarray                   # int32 [m, 4], head side
    method_before_span: np.ndarray            # int32 [m, 4], base side
    method_degraded: np.ndarray               # uint8 [m]
    ast_x: np.ndarray                         # float32 [a, 10], graph_schema.AST_COLUMNS
    ast_kind: np.ndarray                      # int16 [a], kind vocabulary id
    ast_tokens: List[List[str]]               # identifier sub-tokens, then "t:"-prefixed type sub-tokens
    ast_before_span: np.ndarray               # int32 [a, 4]
    ast_after_span: np.ndarray                # int32 [a, 4]
    ast_parent: np.ndarray                    # int64 [a], -1 for a method's root
    ast_method: np.ndarray                    # int64 [a]
    info: Dict[str, object] = field(default_factory=dict)


def flags_from_file_node(file_x_row) -> Dict[str, bool]:
    """is_test, is_config and is_source as the file node has them, so the rules exist only once."""
    row = np.asarray(file_x_row, dtype=np.float32).ravel()
    return {name: bool(row[col] > 0.5) for name, col in FILE_FLAG_COLUMNS.items()}


def code_nodes_for_file(base: Optional[bytes], head: Optional[bytes], path: str, status: str,
                        flags: Optional[Dict[str, bool]], parser: JavaParser, *, old_path: Optional[str] = None,
                        ast_nodes_for_added_files: bool = AST_NODES_FOR_ADDED_FILES) -> FileCodeNodes:
    """
    Code nodes of one changed file.

    `status` is the real change's: added (no base), removed (no head), or modified, renamed or copied
    (both sides). The same bytes always give the same nodes in the same order.
    """
    if status == "added":
        if head is None:
            raise MissingSide(f"{path}: added, but its head version was not found")
        base = None
    elif status == "removed":
        if base is None:
            raise MissingSide(f"{path}: removed, but its base version was not found")
        head = None
    elif base is None or head is None:
        side = "base" if base is None else "head"
        raise MissingSide(f"{path}: {status}, but its {side} version was not found")

    before = parser.parse(base, old_path or path) if base is not None else None
    after = parser.parse(head, path) if head is not None else None
    diff = diff_trees(before, after, path)
    pruned = prune_file(diff, ast_nodes_for_added_files=ast_nodes_for_added_files)

    seen = set()
    for method in pruned.methods:
        for node in method.nodes:
            key = ("after", node.after_index) if node.after_index is not None else ("before", node.before_index)
            if key in seen:
                raise AssertionError(f"{path}: syntax node {key} retained twice")
            seen.add(key)

    nodes = build_file_nodes(pruned, parser.vocabulary, after, before, flags or {})

    method_rows, method_tokens, method_span, method_before = [], [], [], []
    for record in nodes.methods:
        kind = [1.0 if record.change_kind == k else 0.0 for k in CHANGE_KINDS]
        method_rows.append(record.numeric_features(METHOD_FEATURE_ORDER) + kind)
        method_tokens.append(list(record.name_tokens) + [TYPE_TOKEN_PREFIX + t for t in record.type_tokens])
        method_span.append(_span(record.span))
        method_before.append(_span(record.before_span))

    ast_rows, ast_kind, ast_tokens, ast_before, ast_after, ast_parent, ast_method = [], [], [], [], [], [], []
    for record in nodes.ast_nodes:
        numbers = record.numeric_features()
        ast_kind.append(int(numbers[0]))
        ast_rows.append(numbers[1:])
        ast_tokens.append(list(record.identifier_tokens) + [TYPE_TOKEN_PREFIX + t for t in record.type_tokens])
        ast_before.append(_span(record.before_span))
        ast_after.append(_span(record.after_span))
        ast_parent.append(record.parent)
        ast_method.append(record.method_index)

    return FileCodeNodes(
        path=path,
        method_x=np.array(method_rows, dtype=np.float32).reshape(len(method_rows), NODE_WIDTHS["method"]),
        method_names=[record.name for record in nodes.methods],
        method_tokens=method_tokens,
        method_span=_spans(method_span),
        method_before_span=_spans(method_before),
        method_degraded=np.array([1 if r.diff_degraded else 0 for r in nodes.methods], dtype=np.uint8),
        ast_x=np.array(ast_rows, dtype=np.float32).reshape(len(ast_rows), NODE_WIDTHS["ast"]),
        ast_kind=np.array(ast_kind, dtype=np.int16),
        ast_tokens=ast_tokens,
        ast_before_span=_spans(ast_before),
        ast_after_span=_spans(ast_after),
        ast_parent=np.array(ast_parent, dtype=np.int64),
        ast_method=np.array(ast_method, dtype=np.int64),
        info={"status": status, "parse_ok": bool(pruned.parse_ok), "degraded": bool(pruned.degraded),
              "methods": len(nodes.methods), "ast_nodes": len(nodes.ast_nodes)},
    )


def _edges(src: Sequence[int], dst: Sequence[int]) -> np.ndarray:
    if not len(src):
        return np.zeros((2, 0), dtype=np.int64)
    return np.array([src, dst], dtype=np.int64)


def _ragged(rows: Sequence[Sequence[str]], table: Dict[str, int]) -> Tuple[np.ndarray, np.ndarray]:
    ptr = [0]
    idx: List[int] = []
    for tokens in rows:
        for token in tokens:
            if token not in table:
                table[token] = len(table)
            idx.append(table[token])
        ptr.append(len(idx))
    return np.array(ptr, dtype=np.int32), np.array(idx, dtype=np.int32)


def assemble_code_nodes(files: Sequence[Tuple[int, FileCodeNodes]]) -> Dict[str, object]:
    """
    The code nodes of a whole PR, from (file node index, nodes) pairs in file order.

    A PR with no Java file gives stores with zero rows and the right widths (decision D7).
    """
    methods_x, names, m_tokens, m_span, m_before, m_degraded, m_file = [], [], [], [], [], [], []
    ast_x, a_kind, a_tokens, a_before, a_after, a_file = [], [], [], [], [], []
    child_src, child_dst, in_src, in_dst, part_src, part_dst = [], [], [], [], [], []
    m_offset = a_offset = 0
    for file_index, f in files:
        m = len(f.method_names)
        a = len(f.ast_tokens)
        methods_x.append(f.method_x)
        names.extend(f.method_names)
        m_tokens.extend(f.method_tokens)
        m_span.append(f.method_span)
        m_before.append(f.method_before_span)
        m_degraded.append(f.method_degraded)
        m_file.extend([file_index] * m)
        ast_x.append(f.ast_x)
        a_kind.append(f.ast_kind)
        a_tokens.extend(f.ast_tokens)
        a_before.append(f.ast_before_span)
        a_after.append(f.ast_after_span)
        a_file.extend([file_index] * a)
        for i in range(a):
            parent = int(f.ast_parent[i])
            if parent >= 0:
                child_src.append(a_offset + i)
                child_dst.append(a_offset + parent)
            in_src.append(a_offset + i)
            in_dst.append(m_offset + int(f.ast_method[i]))
        for j in range(m):
            part_src.append(m_offset + j)
            part_dst.append(file_index)
        m_offset += m
        a_offset += a

    def stack(parts, width, dtype):
        parts = [p for p in parts if len(p)]
        return np.concatenate(parts).astype(dtype) if parts else np.zeros((0, width), dtype=dtype)

    def flat(parts, dtype):
        parts = [p for p in parts if len(p)]
        return np.concatenate(parts).astype(dtype) if parts else np.zeros((0,), dtype=dtype)

    table: Dict[str, int] = {}
    m_ptr, m_idx = _ragged(m_tokens, table)
    a_ptr, a_idx = _ragged(a_tokens, table)

    child = _edges(child_src, child_dst)
    in_method = _edges(in_src, in_dst)
    part_of = _edges(part_src, part_dst)
    return {
        "method": {
            "x": stack(methods_x, NODE_WIDTHS["method"], np.float32), "num_nodes": m_offset,
            "names": names, "file_index": np.array(m_file, dtype=np.int32),
            "span": stack(m_span, 4, np.int32), "before_span": stack(m_before, 4, np.int32),
            "degraded": flat(m_degraded, np.uint8), "tok_ptr": m_ptr, "tok_idx": m_idx,
        },
        "ast": {
            "x": stack(ast_x, NODE_WIDTHS["ast"], np.float32), "num_nodes": a_offset,
            "kind": flat(a_kind, np.int16), "file_index": np.array(a_file, dtype=np.int32),
            "before_span": stack(a_before, 4, np.int32), "after_span": stack(a_after, 4, np.int32),
            "tok_ptr": a_ptr, "tok_idx": a_idx,
        },
        "tokens": list(table),
        CODE_EDGE_TYPES[0]: {"edge_index": child},
        CODE_EDGE_TYPES[1]: {"edge_index": child[::-1].copy()},
        CODE_EDGE_TYPES[2]: {"edge_index": in_method},
        CODE_EDGE_TYPES[3]: {"edge_index": in_method[::-1].copy()},
        CODE_EDGE_TYPES[4]: {"edge_index": part_of},
        CODE_EDGE_TYPES[5]: {"edge_index": part_of[::-1].copy()},
    }


def attach_code_nodes(graph: dict, code: Dict[str, object], changed: Sequence, commit_shas: Sequence[str],
                      build: Dict[str, object]) -> dict:
    """
    The builder's graph with the code nodes added and the version raised to 6.

    File node i must be changed[i]: the builder keeps the order of the cleaned file rows, and this is
    checked. Empty inherited stores get shape (0, width), so every graph has the same layout.
    """
    filenames = list(graph["file"].get("filenames", []))
    paths = [f.path for f in changed]
    if filenames != paths:
        raise ValueError(f"file nodes {filenames[:5]} do not follow the real change {paths[:5]}")
    if len(commit_shas) != int(graph["commit"]["num_nodes"]):
        raise ValueError(f"{len(commit_shas)} commit SHAs for {graph['commit']['num_nodes']} commit nodes")

    for node_type in LEGACY_NODE_TYPES:
        store = graph[node_type]
        x = np.asarray(store["x"], dtype=np.float32)
        store["x"] = x.reshape(-1, NODE_WIDTHS[node_type]) if x.size == 0 else x
    graph["file"]["old_paths"] = [f.old_path or "" for f in changed]
    graph["file"]["status"] = [f.status for f in changed]
    graph["commit"]["shas"] = list(commit_shas)

    for key, value in code.items():
        graph[key] = value
    graph["graph_version"] = CODE_GRAPH_VERSION
    graph["build"] = dict(build)
    return graph


# Kept beside the arrays so a reader can check a graph without importing graph_schema.
COLUMNS = {"method": METHOD_COLUMNS, "ast": AST_COLUMNS}
