"""
Shared helpers for the graph_training tests: import paths, synthetic graphs, and golden values
recorded from the unmodified Stage 1 code.

Run the suite through HeterogeneousGraphBuilding/run_tests.py, which gives it its own interpreter.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
GRAPH_TRAINING = HERE.parent
PACKAGE_ROOT = GRAPH_TRAINING.parent          # HeterogeneousGraphBuilding
REPO = PACKAGE_ROOT.parent
GOLDENS = HERE / "goldens"

for path in (PACKAGE_ROOT, GRAPH_TRAINING):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

logging.disable(logging.INFO)

LEGACY_DIMS = {"pr": 13, "commit": 10, "file": 10, "author": 8}


def legacy_graph_dict(seed: int, n_commit: int = 3, n_file: int = 4, n_author: int = 2, label: int = 1,
                      pr_number: int = 1, drop_reverse: bool = True) -> dict:
    """A graph dict shaped like the inherited builder's output, with random features."""
    rng = np.random.default_rng(seed)

    def x(n, w):
        return rng.normal(size=(n, w)).astype(np.float32)

    def edges(pairs):
        if not pairs:
            return {"edge_index": np.array([[], []], dtype=np.int64)}
        return {"edge_index": np.array(list(zip(*pairs)), dtype=np.int64)}

    file_commit = [(f, int(rng.integers(n_commit))) for f in range(n_file)]
    author_commit = [(int(rng.integers(n_author)), c) for c in range(n_commit)]
    g = {
        "pr_number": pr_number, "repo_owner": "apache", "repo_name": "kafka",
        "pr_created_at": f"2020-01-{1 + seed % 27:02d}T00:00:00Z", "label": label,
        "graph_version": "5.0-bidirectional-bottom-up-expanded-related-prs",
        "pr": {"x": x(1, 13), "num_nodes": 1, "pr_numbers": [pr_number]},
        "commit": {"x": x(n_commit, 10), "num_nodes": n_commit, "owner_pr": [0] * n_commit},
        "file": {"x": x(n_file, 10), "num_nodes": n_file, "filenames": [f"F{i}.java" for i in range(n_file)],
                 "patch": [""] * n_file, "owner_pr": [0] * n_file},
        "author": {"x": x(n_author, 8), "num_nodes": n_author, "identifiers": [f"a{i}" for i in range(n_author)],
                   "owner_pr": [0] * n_author, "is_pr_author": [1] + [0] * (n_author - 1)},
        ("file", "modified_by", "commit"): edges(file_commit),
        ("commit", "belongs_to", "pr"): edges([(c, 0) for c in range(n_commit)]),
        ("author", "authored", "commit"): edges(author_commit),
        ("author", "created", "pr"): edges([(0, 0)]),
        ("file", "relates_to", "file"): edges([(0, 1), (1, 0)] if n_file > 1 else []),
        ("pr", "similar_to", "pr"): edges([]),
    }
    if not drop_reverse:
        g[("commit", "rev_modified_by", "file")] = edges([(c, f) for f, c in file_commit])
        g[("pr", "rev_belongs_to", "commit")] = edges([(0, c) for c in range(n_commit)])
        g[("commit", "rev_authored", "author")] = edges([(c, a) for a, c in author_commit])
        g[("pr", "rev_created", "author")] = edges([(0, 0)])
    return g


def code_graph_dict(seed: int, n_commit: int = 2, n_file: int = 3, n_author: int = 1,
                    methods_per_file: int = 1, ast_per_method: int = 3, label: int = 1, pr_number: int = 1,
                    tokens: "list[str] | None" = None, kind_vocabulary_size: int = 150,
                    schema_digest_value: "str | None" = None, pipeline_digest: str = "pipe1",
                    config_digest: str = "conf1", versions_digest: str = "ver1") -> dict:
    """A version 6 graph dict (graph_schema.CODE_GRAPH_VERSION), small and fully valid: method and ast
    nodes on `n_file` files, a chain of ast nodes per method, and the inherited part like
    `legacy_graph_dict`. `n_file=0` gives a PR with no file at all, which the loader drops; every
    other count gives a Java PR with that many methods and ast nodes."""
    import graph_schema as gs

    rng = np.random.default_rng(seed)
    n_method = n_file * methods_per_file
    n_ast = n_method * ast_per_method
    n_author = max(n_author, 1)

    def x(n, w):
        return rng.normal(size=(n, w)).astype(np.float32)

    def edges(pairs):
        if not pairs:
            return {"edge_index": np.zeros((2, 0), dtype=np.int64)}
        return {"edge_index": np.array(list(zip(*pairs)), dtype=np.int64)}

    method_x = x(n_method, len(gs.METHOD_COLUMNS))
    if n_method:
        kind_col = rng.integers(len(gs.CHANGE_KINDS), size=n_method)
        for j, c in enumerate(gs.METHOD_COLUMNS[-len(gs.CHANGE_KINDS):]):
            method_x[:, gs.METHOD_COLUMNS.index(c)] = (kind_col == j).astype(np.float32)
    ast_x = x(n_ast, len(gs.AST_COLUMNS))
    if n_ast:
        action_col = rng.integers(len(gs.EDIT_ACTIONS), size=n_ast)
        for j in range(len(gs.EDIT_ACTIONS)):
            ast_x[:, j] = (action_col == j).astype(np.float32)
    ast_kind = rng.integers(1, kind_vocabulary_size, size=n_ast).astype(np.int16) if n_ast else \
        np.zeros(0, dtype=np.int16)

    method_file = [i // max(methods_per_file, 1) for i in range(n_method)] if methods_per_file else []
    ast_method = [i // max(ast_per_method, 1) for i in range(n_ast)] if ast_per_method else []
    # A simple chain of ast nodes per method: node 0 of each chain is the root.
    child = [(i, i - 1) for i in range(n_ast) if ast_per_method and i % ast_per_method != 0]

    table = tokens if tokens is not None else ["foo", "bar", "t:int", "t:String", "baz", "qux"]

    def ragged(n):
        """One token per node, cycling through `table`, except every third node gets two tokens."""
        ptr, idx = [0], []
        for i in range(n):
            if not table:
                ptr.append(len(idx))
                continue
            idx.append(i % len(table))
            if i % 3 == 0:
                idx.append((i + 1) % len(table))
            ptr.append(len(idx))
        return np.array(ptr, dtype=np.int32), np.array(idx, dtype=np.int32)

    m_ptr, m_idx = ragged(n_method)
    a_ptr, a_idx = ragged(n_ast)

    g = legacy_graph_dict(seed, n_commit=n_commit, n_file=n_file, n_author=n_author, label=label,
                          pr_number=pr_number, drop_reverse=False)
    g["graph_version"] = "6.0-code-nodes"
    g["file"]["filenames"] = [f"F{i}.java" for i in range(n_file)]
    g["file"]["old_paths"] = ["" for _ in range(n_file)]
    g["file"]["status"] = ["modified" for _ in range(n_file)]
    g["commit"]["shas"] = [f"{i:040d}" for i in range(n_commit)]
    g["build"] = {
        "schema_digest": schema_digest_value or gs.schema_digest(), "pipeline_digest": pipeline_digest,
        "config_digest": config_digest, "versions_digest": versions_digest,
        "kind_vocabulary_size": kind_vocabulary_size, "base": "b" * 40, "head": "h" * 40,
    }
    g["method"] = {
        "x": method_x, "num_nodes": n_method, "names": [f"m{i}" for i in range(n_method)],
        "file_index": np.array(method_file, dtype=np.int32),
        "span": np.zeros((n_method, 4), dtype=np.int32), "before_span": np.zeros((n_method, 4), dtype=np.int32),
        "degraded": np.zeros(n_method, dtype=np.uint8), "tok_ptr": m_ptr, "tok_idx": m_idx,
    }
    g["ast"] = {
        "x": ast_x, "num_nodes": n_ast, "kind": ast_kind, "file_index": np.array(ast_method, dtype=np.int32),
        "before_span": np.zeros((n_ast, 4), dtype=np.int32), "after_span": np.zeros((n_ast, 4), dtype=np.int32),
        "tok_ptr": a_ptr, "tok_idx": a_idx,
    }
    g["tokens"] = list(table)
    in_method = edges([(i, ast_method[i]) for i in range(n_ast)])
    part_of = edges([(i, method_file[i]) for i in range(n_method)])
    child_edges = edges(child)
    g[("ast", "child_of", "ast")] = child_edges
    g[("ast", "rev_child_of", "ast")] = {"edge_index": child_edges["edge_index"][::-1].copy()}
    g[("ast", "in_method", "method")] = in_method
    g[("method", "rev_in_method", "ast")] = {"edge_index": in_method["edge_index"][::-1].copy()}
    g[("method", "part_of", "file")] = part_of
    g[("file", "rev_part_of", "method")] = {"edge_index": part_of["edge_index"][::-1].copy()}
    return g


def _plain(value):
    try:
        import torch
        if isinstance(value, torch.Tensor):
            return value.detach().cpu().numpy()
    except ImportError:  # pragma: no cover
        pass
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_plain(v) for v in value)
    return value


def hetero_to_plain(data) -> dict:
    """A HeteroData as nested dicts of numpy arrays, for hashing with graph_digest."""
    out = {}
    for key, value in data.to_dict().items():
        out["|".join(key) if isinstance(key, tuple) else str(key)] = _plain(value)
    return out


def recording() -> bool:
    return os.environ.get("RECORD_GOLDENS") == "1"


def golden(name, value):
    """Record `value` (with RECORD_GOLDENS=1) or return the recorded one for comparison."""
    path = GOLDENS / f"{name}.json"
    if recording():
        GOLDENS.mkdir(exist_ok=True)
        path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return value
    if not path.exists():
        raise AssertionError(f"No golden recorded for {name}. Record it from unmodified code first.")
    return json.loads(path.read_text(encoding="utf-8"))
