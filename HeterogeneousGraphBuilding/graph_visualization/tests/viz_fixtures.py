"""
Small graphs for the visualizer tests, written by hand so that every expected label, tree and count can
be checked exactly. Importing this module also puts the visualizer and its imports on sys.path.

Run the suite through HeterogeneousGraphBuilding/run_tests.py, which gives it its own interpreter.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np

HERE = Path(__file__).resolve().parent
VISUALIZATION = HERE.parent
PACKAGE_ROOT = VISUALIZATION.parent                      # HeterogeneousGraphBuilding
for path in (VISUALIZATION, PACKAGE_ROOT, PACKAGE_ROOT / "graph_building"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

logging.disable(logging.WARNING)

import graph_schema as gs  # noqa: E402

VOCABULARY = json.loads((PACKAGE_ROOT / "ast_pipeline" / "java_kinds.json").read_text(encoding="utf-8"))


def kind_id(name: str) -> int:
    return VOCABULARY["kinds"].index(name) + 1


def edges(pairs: Sequence[Tuple[int, int]]) -> dict:
    if not pairs:
        return {"edge_index": np.zeros((2, 0), dtype=np.int64)}
    return {"edge_index": np.array(list(zip(*pairs)), dtype=np.int64)}


def with_reverse(graph: dict, relation: Tuple[str, str, str], pairs) -> None:
    src, rel, dst = relation
    graph[relation] = edges(pairs)
    graph[(dst, f"rev_{rel}", src)] = edges([(b, a) for a, b in pairs])


# One row per ast node of code_graph(): (method, parent or None, kind, action, sibling index, tokens).
AST_ROWS: List[Tuple[int, object, str, str, int, List[str]]] = [
    (0, None, "method_declaration", "unchanged", 3, []),            # 0  M0 A.run()
    (0, 0, "block", "unchanged", 4, []),                             # 1
    (0, 1, "expression_statement", "inserted", 0, []),               # 2
    (0, 2, "identifier", "inserted", 0, ["do", "work"]),             # 3
    (0, 1, "if_statement", "deleted", 1, []),                        # 4
    (1, None, "method_declaration", "inserted", 0, []),              # 5  M1 B.helper(int)
    (1, 5, "identifier", "inserted", 1, ["helper"]),                 # 6
    (1, 5, "formal_parameters", "inserted", 2, ["t:int"]),           # 7
    (2, None, "import_declaration", "inserted", 0, []),              # 8  M2 <file-scope>, two roots
    (2, None, "field_declaration", "unchanged", 1, []),              # 9
    (2, 9, "variable_declarator", "updated", 0, []),                 # 10
]
METHOD_NAMES = ["A.run()", "B.helper(int)", "<file-scope>"]
METHOD_FILES = [0, 1, 0]
METHOD_KINDS = ["modified", "added", "modified"]


def code_graph(pr_number: int = 7) -> dict:
    """A version 6 graph: 3 commits, 3 files (one renamed, one not Java), 2 authors, 3 methods and the
    11 ast nodes of AST_ROWS."""
    rng = np.random.default_rng(0)
    g = {
        "pr_number": pr_number, "repo_owner": "apache", "repo_name": "kafka", "label": 1,
        "pr_created_at": "2021-03-04T05:06:07Z", "graph_version": gs.CODE_GRAPH_VERSION,
        "related_pr_selection": {"mode": None, "selected": []},
        "pr": {"x": rng.integers(0, 9, size=(1, 13)).astype(np.float32), "num_nodes": 1, "pr_numbers": [pr_number]},
        "commit": {"x": np.ones((3, 10), dtype=np.float32), "num_nodes": 3, "owner_pr": [0, 0, 0],
                   "shas": ["a" * 40, "b" * 40, "c" * 40]},
        "file": {"x": np.zeros((3, 10), dtype=np.float32), "num_nodes": 3, "owner_pr": [0, 0, 0],
                 "filenames": ["src/main/A.java", "src/main/B.java", "README.md"], "patch": ["", "", ""],
                 "status": ["modified", "renamed", "modified"], "old_paths": ["", "src/main/OldB.java", ""]},
        "author": {"x": np.zeros((2, 8), dtype=np.float32), "num_nodes": 2, "owner_pr": [0, 0],
                   "identifiers": ["alice", "bob"], "is_pr_author": [1, 0]},
        "tokens": ["do", "work", "helper", "t:int"],
        "build": {"schema_digest": gs.schema_digest(), "kind_vocabulary_digest": VOCABULARY["digest"],
                  "kind_vocabulary_size": len(VOCABULARY["kinds"]) + 1, "base": "1" * 40, "head": "2" * 40,
                  "real_change": {"files": 3, "java_files": 2, "merge_commits": 0, "renames": 1},
                  "cleaning": {"files": 3}, "missing_sides": [], "code_commit": "f" * 40,
                  "pipeline_digest": "pipe"},
    }
    g["file"]["x"][:, 0] = [5, 2, 1]                                  # additions

    n_method, n_ast = len(METHOD_NAMES), len(AST_ROWS)
    method_x = np.zeros((n_method, len(gs.METHOD_COLUMNS)), dtype=np.float32)
    for m, kind in enumerate(METHOD_KINDS):
        method_x[m, gs.METHOD_COLUMNS.index(f"change_{kind}")] = 1.0
    method_x[0, gs.METHOD_COLUMNS.index("cyclomatic_after")] = 3.0
    method_x[2, gs.METHOD_COLUMNS.index("is_file_scope")] = 1.0
    span = np.array([[10, 20, 100, 300], [30, 35, 400, 500], [1, 40, 0, 900]], dtype=np.int32)
    before = np.array([[10, 18, 100, 280], [-1, -1, -1, -1], [1, 38, 0, 880]], dtype=np.int32)
    g["method"] = {"x": method_x, "num_nodes": n_method, "names": list(METHOD_NAMES),
                   "file_index": np.array(METHOD_FILES, dtype=np.int32), "span": span, "before_span": before,
                   "degraded": np.array([0, 0, 1], dtype=np.uint8),
                   "tok_ptr": np.zeros(n_method + 1, dtype=np.int32), "tok_idx": np.zeros(0, dtype=np.int32)}

    ast_x = np.zeros((n_ast, len(gs.AST_COLUMNS)), dtype=np.float32)
    kinds = np.zeros(n_ast, dtype=np.int16)
    ptr, idx = [0], []
    for i, (_, parent, kind, action, sibling, tokens) in enumerate(AST_ROWS):
        ast_x[i, gs.EDIT_ACTIONS.index(action)] = 1.0
        ast_x[i, gs.AST_COLUMNS.index("sibling_index")] = sibling
        kinds[i] = kind_id(kind)
        idx += [g["tokens"].index(t) for t in tokens]
        ptr.append(len(idx))
    after = np.full((n_ast, 4), -1, dtype=np.int32)
    old = np.full((n_ast, 4), -1, dtype=np.int32)
    for i, (_, _, _, action, _, _) in enumerate(AST_ROWS):
        if action != "deleted":
            after[i] = [12 + i, 12 + i, 0, 0]
        if action != "inserted":
            old[i] = [11 + i, 11 + i, 0, 0]
    g["ast"] = {"x": ast_x, "num_nodes": n_ast, "kind": kinds,
                "file_index": np.array([METHOD_FILES[r[0]] for r in AST_ROWS], dtype=np.int32),
                "before_span": old, "after_span": after,
                "tok_ptr": np.array(ptr, dtype=np.int32), "tok_idx": np.array(idx, dtype=np.int32)}

    with_reverse(g, ("file", "modified_by", "commit"), [(0, 0), (0, 1), (1, 1), (2, 2)])
    with_reverse(g, ("commit", "belongs_to", "pr"), [(0, 0), (1, 0), (2, 0)])
    with_reverse(g, ("author", "authored", "commit"), [(1, 0), (1, 1), (1, 2)])
    with_reverse(g, ("author", "created", "pr"), [(0, 0)])
    g[("file", "relates_to", "file")] = edges([(0, 1), (1, 0)])
    g[("pr", "similar_to", "pr")] = edges([])
    with_reverse(g, ("ast", "child_of", "ast"), [(i, r[1]) for i, r in enumerate(AST_ROWS) if r[1] is not None])
    with_reverse(g, ("ast", "in_method", "method"), [(i, r[0]) for i, r in enumerate(AST_ROWS)])
    with_reverse(g, ("method", "part_of", "file"), list(enumerate(METHOD_FILES)))
    return g


def legacy_graph(n_files: int = 4, n_commits: int = 2, sibling: bool = False, pr_number: int = 11) -> dict:
    """A version 5 graph. File f is changed by commit f % n_commits. With `sibling`, a second PR (owner 1)
    with its own commit, file and author is added, as model B's builds do."""
    owners_c = [0] * n_commits + ([1] if sibling else [])
    owners_f = [0] * n_files + ([1] if sibling else [])
    owners_a = [0, 0] + ([1] if sibling else [])
    n_c, n_f, n_a, n_p = len(owners_c), len(owners_f), len(owners_a), 2 if sibling else 1
    g = {
        "pr_number": pr_number, "repo_owner": "apache", "repo_name": "kafka", "label": 0,
        "graph_version": gs.LEGACY_GRAPH_VERSION,
        "related_pr_selection": {"mode": "author_overlap_recent" if sibling else None,
                                 "selected": [{"pr_number": 5, "overlap_count": 1}] if sibling else []},
        "pr": {"x": np.zeros((n_p, 13), dtype=np.float32), "num_nodes": n_p,
               "pr_numbers": [pr_number] + ([5] if sibling else [])},
        "commit": {"x": np.zeros((n_c, 10), dtype=np.float32), "num_nodes": n_c, "owner_pr": owners_c},
        "file": {"x": np.zeros((n_f, 10), dtype=np.float32), "num_nodes": n_f, "owner_pr": owners_f,
                 "filenames": [f"dir/File{i}.java" for i in range(n_f)], "patch": [""] * n_f},
        "author": {"x": np.zeros((n_a, 8), dtype=np.float32), "num_nodes": n_a, "owner_pr": owners_a,
                   "identifiers": ["carol", "dave"] + (["erin"] if sibling else []),
                   "is_pr_author": [1, 0] + ([1] if sibling else [])},
    }
    file_commit = [(f, f % n_commits) for f in range(n_files)] + ([(n_files, n_commits)] if sibling else [])
    with_reverse(g, ("file", "modified_by", "commit"), file_commit)
    with_reverse(g, ("commit", "belongs_to", "pr"), [(c, owners_c[c]) for c in range(n_c)])
    with_reverse(g, ("author", "authored", "commit"),
                 [(1, c) for c in range(n_commits)] + ([(2, n_commits)] if sibling else []))
    with_reverse(g, ("author", "created", "pr"), [(0, 0)] + ([(2, 1)] if sibling else []))
    g[("file", "relates_to", "file")] = edges([])
    g[("pr", "similar_to", "pr")] = edges([(0, 1), (1, 0)] if sibling else [])
    return g
