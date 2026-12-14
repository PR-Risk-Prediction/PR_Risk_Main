"""
What a stored PR graph contains, and a canonical digest of one.

This module needs only the standard library and numpy, so the training server can import it
without tree-sitter, MongoDB or the graph builder.

`graph_digest` hashes a graph dict (or any nest of dicts, lists, tuples, strings, numbers and numpy
arrays) independently of dict insertion order. Two builds of the same PR are the same graph exactly
when their digests match, which is what the rebuild checks and the explainer's first test rely on.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any, Dict, Optional

import numpy as np

# --------------------------------------------------------------------------- node and edge types

LEGACY_GRAPH_VERSION = "5.0-bidirectional-bottom-up-expanded-related-prs"
CODE_GRAPH_VERSION = "6.0-code-nodes"

LEGACY_NODE_TYPES = ("pr", "commit", "file", "author")
CODE_NODE_TYPES = ("method", "ast")
NODE_TYPES = LEGACY_NODE_TYPES + CODE_NODE_TYPES

# In the order the inherited model builds its convolutions. The order fixes the order in which
# the model's parameters are created, so it must not change.
LEGACY_EDGE_TYPES = (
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
)
CODE_EDGE_TYPES = (
    ("ast", "child_of", "ast"),            # child to parent: the tree itself
    ("ast", "rev_child_of", "ast"),
    ("ast", "in_method", "method"),        # every ast node to its method
    ("method", "rev_in_method", "ast"),
    ("method", "part_of", "file"),         # every method to its file
    ("file", "rev_part_of", "method"),
)
EDGE_TYPES = LEGACY_EDGE_TYPES + CODE_EDGE_TYPES

# --------------------------------------------------------------------------- feature columns

# The 35 method measurements, in ast_pipeline.nodes.METHOD_FEATURE_ORDER order (a test checks this).
METHOD_MEASUREMENTS = (
    "cyclomatic_before", "cyclomatic_after", "cyclomatic_delta",
    "nloc_before", "nloc_after", "nloc_delta",
    "token_count_before", "token_count_after", "token_count_delta",
    "n_params_before", "n_params_after", "max_depth_before", "max_depth_after",
    "rel_churn", "n_inserted", "n_deleted", "n_updated", "n_moved", "n_unchanged", "subtree_size",
    "parse_ok", "is_file_scope", "is_test", "is_config", "is_source",
    "n_if", "n_loop", "n_try", "n_catch", "n_throw", "n_return", "n_call", "n_ternary", "n_switch", "n_sync",
)
CHANGE_KINDS = ("added", "modified", "deleted", "renamed")
METHOD_COLUMNS = METHOD_MEASUREMENTS + tuple(f"change_{k}" for k in CHANGE_KINDS)

EDIT_ACTIONS = ("unchanged", "inserted", "deleted", "updated", "moved")
AST_COLUMNS = tuple(f"action_{a}" for a in EDIT_ACTIONS) + (
    "depth", "n_children", "sibling_index", "subtree_size", "is_leaf")

NODE_WIDTHS = {"pr": 13, "commit": 10, "file": 10, "author": 8,
               "method": len(METHOD_COLUMNS), "ast": len(AST_COLUMNS)}

# 0/1 columns, which are never log-transformed.
METHOD_FLAG_COLUMNS = tuple(METHOD_COLUMNS.index(c) for c in (
    "parse_ok", "is_file_scope", "is_test", "is_config", "is_source")) + tuple(
    METHOD_COLUMNS.index(f"change_{k}") for k in CHANGE_KINDS)
AST_FLAG_COLUMNS = tuple(range(len(EDIT_ACTIONS))) + (AST_COLUMNS.index("is_leaf"),)
# is_test, is_config and is_source on the file node (graph_building/node_encoders.py, FileNodeEncoder)
FILE_FLAG_COLUMNS = {"is_test": 2, "is_config": 3, "is_source": 4}

# Sub-tokens of declared types are kept apart from identifier sub-tokens by this prefix.
TYPE_TOKEN_PREFIX = "t:"
# Each span is (start_line, end_line, start_byte, end_byte), with -1 for a side that does not exist.
SPAN_FIELDS = ("start_line", "end_line", "start_byte", "end_byte")

# Text embeddings (Stage 3 CF study). A build with --text-embeddings appends the seniors' 768-wide CodeBERT
# vector to every PR, commit and file node, after its numeric columns. These widths stay out of
# schema_digest(): graphs without embeddings keep the digest they were built with, and the build record
# says when the extra columns are there (node_widths).
TEXT_EMBEDDING_DIM = 768
EMBEDDED_NODE_TYPES = ("pr", "commit", "file")


def node_widths(build: Optional[dict] = None) -> Dict[str, int]:
    """The feature width of each node type in a version 6 graph with this build record."""
    widths = dict(NODE_WIDTHS)
    if build and build.get("text_embeddings"):
        for node_type in EMBEDDED_NODE_TYPES:
            widths[node_type] += TEXT_EMBEDDING_DIM
    return widths


def is_code_graph(graph: Any) -> bool:
    """A graph dict with method and ast nodes (version 6)."""
    return isinstance(graph, dict) and str(graph.get("graph_version", "")).startswith("6.")


def schema_digest() -> str:
    """Short hash of everything above. Stored in every graph's build record."""
    payload = json.dumps({
        "version": CODE_GRAPH_VERSION, "node_types": NODE_TYPES, "edge_types": EDGE_TYPES,
        "method_columns": METHOD_COLUMNS, "ast_columns": AST_COLUMNS, "widths": NODE_WIDTHS,
        "type_token_prefix": TYPE_TOKEN_PREFIX, "span_fields": SPAN_FIELDS,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def _key_order(key: Any):
    """A total order over dict keys of mixed types (strings, ints and tuples)."""
    return (type(key).__name__, repr(key))


def _feed(h, obj: Any) -> None:
    if obj is None:
        h.update(b"N;")
    elif isinstance(obj, (bool, np.bool_)):
        h.update(b"B1;" if bool(obj) else b"B0;")
    elif isinstance(obj, (int, np.integer)):
        h.update(b"I" + str(int(obj)).encode() + b";")
    elif isinstance(obj, (float, np.floating)):
        h.update(b"F" + repr(float(obj)).encode() + b";")
    elif isinstance(obj, str):
        data = obj.encode("utf-8", "surrogatepass")
        h.update(b"S%d:" % len(data) + data)
    elif isinstance(obj, (bytes, bytearray)):
        h.update(b"Y%d:" % len(obj) + bytes(obj))
    elif isinstance(obj, (datetime, date)):
        _feed(h, obj.isoformat())
    elif isinstance(obj, np.ndarray):
        arr = np.ascontiguousarray(obj)
        h.update(b"A" + arr.dtype.str.encode() + repr(arr.shape).encode() + b":")
        if arr.dtype == object:
            for item in arr.ravel():
                _feed(h, item)
        else:
            h.update(arr.tobytes())
    elif isinstance(obj, dict):
        h.update(b"D%d:" % len(obj))
        for key in sorted(obj, key=_key_order):
            _feed(h, key)
            _feed(h, obj[key])
    elif isinstance(obj, (list, tuple)):
        h.update((b"L" if isinstance(obj, list) else b"T") + b"%d:" % len(obj))
        for item in obj:
            _feed(h, item)
    elif isinstance(obj, (set, frozenset)):
        h.update(b"E%d:" % len(obj))
        for item in sorted(obj, key=_key_order):
            _feed(h, item)
    else:
        raise TypeError(f"graph_digest cannot hash a {type(obj).__name__}")


def graph_digest(obj: Any) -> str:
    """sha256 of a graph dict, independent of dict insertion order."""
    h = hashlib.sha256()
    _feed(h, obj)
    return h.hexdigest()
