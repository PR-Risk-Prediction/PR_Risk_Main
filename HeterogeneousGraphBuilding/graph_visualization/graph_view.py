"""
What the graph visualizer shows, worked out without drawing anything.

`visualize_graph.py` draws. This module decides what to draw. It reads the graph dicts the builders
write, both the legacy layout (version 5) and version 6 with method and ast nodes, and returns plain
structures:

- `overview()` places every node of a PR in layers: the PR and its authors, then commits, files and
  methods. A layer longer than a limit keeps its most connected nodes and shows the rest as one
  "+N more" node, so a PR with a thousand merge-commit files still draws.
- `method_trees()` and `visible_tree()` give each method's ast nodes as a tree, and collapse a large
  tree to the part that changed.
- `summary_text()` writes out what the graph holds: the build, every node type and edge type, the
  files, the methods and each method's tree.

It needs only numpy and graph_schema, so it is quick to test and runs wherever a pickle can be read.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

PACKAGE = Path(__file__).resolve().parents[1]          # HeterogeneousGraphBuilding
if str(PACKAGE) not in sys.path:
    sys.path.append(str(PACKAGE))

from graph_schema import (AST_COLUMNS, CHANGE_KINDS, EDIT_ACTIONS, METHOD_COLUMNS,  # noqa: E402
                          NODE_TYPES, TYPE_TOKEN_PREFIX, is_code_graph)

KIND_VOCABULARY = PACKAGE / "ast_pipeline" / "java_kinds.json"
FILE_SCOPE_NAME = "<file-scope>"                         # ast_pipeline.parse.FILE_SCOPE_NAME

# The numeric block of each inherited node type, in the order node_encoders.py writes it. Model B
# appends a 768-number CodeBERT vector after it.
LEGACY_COLUMNS: Dict[str, Tuple[str, ...]] = {
    "pr": ("total_churn", "num_commits", "test_inclusion", "test_churn", "test_files_count",
           "test_to_src_ratio", "src_churn", "src_files_count", "title_word_count",
           "description_word_count", "readability_cli", "technical_keyword_count", "bug_fix"),
    "commit": ("additions", "deletions", "total_changes", "commit_position", "time_since_pr",
               "files_changed", "files_added", "files_deleted", "files_modified", "files_renamed"),
    "file": ("additions", "deletions", "is_test", "is_config", "is_source", "is_added", "is_modified",
             "is_deleted", "is_renamed", "extension_index"),
    "author": ("author_prior_prs_in_project", "author_prior_buggy_prs", "author_prior_non_buggy_prs",
               "author_prior_bug_rate", "author_prior_avg_pr_size", "author_is_core_contributor",
               "author_is_first_pr", "commit_count_in_pr"),
}
COLUMNS: Dict[str, Tuple[str, ...]] = {**LEGACY_COLUMNS, "method": tuple(METHOD_COLUMNS),
                                       "ast": tuple(AST_COLUMNS)}

TYPE_NAMES = {"pr": "PR", "commit": "commit", "file": "file", "author": "author", "method": "method",
              "ast": "ast node"}
PLURALS = {"pr": "PRs", "commit": "commits", "file": "files", "author": "authors", "method": "methods",
           "ast": "ast nodes"}
TYPE_COLOURS = {"pr": "#E15759", "author": "#F28E2B", "commit": "#4E79A7", "file": "#59A14F",
                "method": "#B07AA1", "ast": "#9D9D9D"}
OVERFLOW_COLOUR = "#C9C9C9"
ACTION_COLOURS = {"unchanged": "#D0D0D0", "inserted": "#2CA02C", "deleted": "#D62728",
                  "updated": "#FF7F0E", "moved": "#1F77B4"}
ACTION_MARKS = {"unchanged": " ", "inserted": "+", "deleted": "-", "updated": "~", "moved": ">"}
# Border colour of file and method nodes: what happened to them. Anything else is modified.
CHANGE_COLOURS = {"added": "#2CA02C", "removed": "#D62728", "deleted": "#D62728", "renamed": "#1F77B4"}
MODIFIED_COLOUR = "#3A3A3A"

# The edge types the overview draws, all in the direction messages flow towards the PR. Every one of
# them except relates_to and similar_to also has a rev_ copy in the graph, its exact transpose, which
# would only draw the same line twice. The ast edges are drawn in the method trees instead.
OVERVIEW_EDGES = (("file", "modified_by", "commit"), ("commit", "belongs_to", "pr"),
                  ("author", "authored", "commit"), ("author", "created", "pr"),
                  ("pr", "similar_to", "pr"), ("method", "part_of", "file"))
FILE_FILE = ("file", "relates_to", "file")
SYMMETRIC = {("pr", "similar_to", "pr"), FILE_FILE}
CHILD_OF = ("ast", "child_of", "ast")
IN_METHOD = ("ast", "in_method", "method")
PART_OF = ("method", "part_of", "file")
MODIFIED_BY = ("file", "modified_by", "commit")

# Layers of the overview, top to bottom.
ROWS = (("pr", "author"), ("commit",), ("file",), ("method",))
ROW_NAMES = ("PR and authors", "commits", "files", "methods")
GAP = 1.0           # least distance between two nodes of a layer
GROUP_GAP = 2.0     # between the nodes of two PRs (model B graphs hold a sibling PR)
TOP_GAP = 1.6       # PR and author nodes are drawn larger

Key = Tuple[str, int]


# --------------------------------------------------------------------------- reading a graph dict

def graph_version(graph: dict) -> str:
    return str(graph.get("graph_version") or "unknown")


def node_count(graph: dict, node_type: str) -> int:
    """Nodes of one type. Older dicts may lack num_nodes, and a single author can be a 1-d row."""
    block = graph.get(node_type) or {}
    n = block.get("num_nodes")
    if isinstance(n, (int, np.integer)):
        return max(0, int(n))
    x = block.get("x")
    if x is None:
        return 0
    arr = np.asarray(x)
    if arr.size == 0:
        return 0
    return 1 if arr.ndim == 1 else int(arr.shape[0])


def _edge_index(value) -> np.ndarray:
    if isinstance(value, dict):
        value = value.get("edge_index")
    if value is None:
        return np.zeros((2, 0), dtype=np.int64)
    arr = np.asarray(value, dtype=np.int64)
    if arr.size == 0:
        return np.zeros((2, 0), dtype=np.int64)
    if arr.ndim == 1 and arr.shape[0] == 2:
        arr = arr.reshape(2, 1)
    if arr.ndim != 2:
        return np.zeros((2, 0), dtype=np.int64)
    if arr.shape[0] != 2 and arr.shape[1] == 2:
        arr = arr.T
    return arr if arr.shape[0] == 2 else np.zeros((2, 0), dtype=np.int64)


def _edge_key_from_string(key: str) -> Optional[Tuple[str, str, str]]:
    """MongoDB documents store an edge type such as ('file', 'modified_by', 'commit') as
    'file_modified_by_commit'."""
    for src in NODE_TYPES:
        if not key.startswith(src + "_"):
            continue
        for dst in NODE_TYPES:
            if key.endswith("_" + dst) and len(key) > len(src) + len(dst) + 2:
                return src, key[len(src) + 1:-len(dst) - 1], dst
    return None


def edge_stores(graph: dict) -> Dict[Tuple[str, str, str], np.ndarray]:
    """Every edge store of the graph as a (2, E) int64 array, whether keyed by tuple or by string."""
    out: Dict[Tuple[str, str, str], np.ndarray] = {}
    for key, value in graph.items():
        if isinstance(key, tuple) and len(key) == 3:
            out[tuple(key)] = _edge_index(value)
        elif isinstance(key, str) and isinstance(value, dict) and "edge_index" in value:
            parsed = _edge_key_from_string(key)
            if parsed is not None:
                out[parsed] = _edge_index(value)
    return out


def valid_pairs(graph: dict, stores: dict, relation) -> List[Tuple[int, int]]:
    ei = stores.get(relation)
    if ei is None or ei.shape[1] == 0:
        return []
    n_src, n_dst = node_count(graph, relation[0]), node_count(graph, relation[2])
    return [(int(a), int(b)) for a, b in zip(ei[0], ei[1]) if 0 <= a < n_src and 0 <= b < n_dst]


def _list(graph: dict, node_type: str, name: str) -> list:
    value = (graph.get(node_type) or {}).get(name)
    if value is None:
        return []
    return list(value.tolist() if isinstance(value, np.ndarray) else value)


def _features(graph: dict, node_type: str) -> np.ndarray:
    x = (graph.get(node_type) or {}).get("x")
    arr = np.asarray(x if x is not None else [], dtype=np.float64)
    n = node_count(graph, node_type)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1) if (arr.size and n == 1) else np.zeros((0, 0))
    return arr


def feature_width(graph: dict, node_type: str) -> int:
    arr = _features(graph, node_type)
    return int(arr.shape[1]) if arr.ndim == 2 and arr.shape[0] else 0


def named_features(graph: dict, node_type: str, index: int) -> List[Tuple[str, float]]:
    """The node's numeric columns with their names, as stored. An embedding after them is left out."""
    arr = _features(graph, node_type)
    if arr.ndim != 2 or index >= arr.shape[0]:
        return []
    names = COLUMNS.get(node_type, ())
    return [(names[j] if j < len(names) else f"x{j}", float(arr[index, j]))
            for j in range(min(arr.shape[1], len(names) or arr.shape[1]))]


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.3g}"


# --------------------------------------------------------------------------- names and labels

def short_sha(sha: str) -> str:
    return (sha or "")[:7]


def base_name(path: str) -> str:
    return (path or "").replace("\\", "/").rstrip("/").split("/")[-1]


def method_simple_name(name: str) -> str:
    """'StoreChangelogReader.processNext(List<X>, Long)' gives 'processNext()'."""
    if not name or name == FILE_SCOPE_NAME:
        return "file scope"
    head = name.split("(", 1)[0]
    return head.rsplit(".", 1)[-1] + "()"


def wrap_label(text: str, width: int = 16, lines: int = 2) -> str:
    """Break a name at camelCase, dots and underscores into at most `lines` lines of about `width`."""
    if len(text) <= width:
        return text
    parts = [p for p in re.split(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[._/\- ])", text) if p]
    out, current = [], ""
    for part in parts:
        if current and len(current) + len(part) > width:
            out.append(current)
            current = ""
        while len(part) > width:                          # one long piece: cut it
            out.append(part[:width])
            part = part[width:]
        current += part
    if current:
        out.append(current)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1][:max(1, width - 1)] + "…"
    return "\n".join(out)


def _owners(graph: dict, node_type: str) -> List[int]:
    n = node_count(graph, node_type)
    owners = _list(graph, node_type, "owner_pr")
    return [int(owners[i]) if i < len(owners) else 0 for i in range(n)]


def change_kind(graph: dict, index: int) -> str:
    """added, modified, deleted or renamed, from the method's change-kind columns."""
    arr = _features(graph, "method")
    cols = [METHOD_COLUMNS.index(f"change_{k}") for k in CHANGE_KINDS]
    if arr.ndim != 2 or index >= arr.shape[0]:
        return "modified"
    row = arr[index, cols]
    return CHANGE_KINDS[int(np.argmax(row))] if row.max() > 0 else "modified"


def ast_actions(graph: dict) -> List[str]:
    arr = _features(graph, "ast")
    if arr.ndim != 2 or not arr.shape[0]:
        return []
    return [EDIT_ACTIONS[int(j)] for j in np.argmax(arr[:, :len(EDIT_ACTIONS)], axis=1)]


def node_tokens(graph: dict, node_type: str, index: int) -> List[str]:
    block = graph.get(node_type) or {}
    ptr, idx, table = block.get("tok_ptr"), block.get("tok_idx"), graph.get("tokens") or []
    if ptr is None or idx is None or index + 1 >= len(ptr):
        return []
    return [table[int(j)] for j in idx[int(ptr[index]):int(ptr[index + 1])] if 0 <= int(j) < len(table)]


def readable_tokens(tokens: Sequence[str]) -> str:
    """Sub-tokens as words. Type tokens lose their prefix, and literal placeholders are dropped,
    because the node's kind already says what they are."""
    words = [t[len(TYPE_TOKEN_PREFIX):] if t.startswith(TYPE_TOKEN_PREFIX) else t
             for t in tokens if not t.startswith("<")]
    return " ".join(words)


def kind_names(graph: dict) -> Tuple[Optional[List[str]], str]:
    """Names for the graph's ast kind ids, from the committed vocabulary, or None and the reason.
    The ids mean what the vocabulary recorded in the graph's build says, so a different vocabulary
    is refused rather than used."""
    try:
        with open(KIND_VOCABULARY, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError) as exc:
        return None, f"cannot read {KIND_VOCABULARY.name}: {exc}"
    wanted = (graph.get("build") or {}).get("kind_vocabulary_digest")
    if wanted and payload.get("digest") != wanted:
        return None, (f"the graph was built with kind vocabulary {wanted}, but {KIND_VOCABULARY.name} "
                      f"here is {payload.get('digest')}")
    return ["<unknown>"] + list(payload.get("kinds") or []), ""


ABBREVIATIONS = (("statement", "stmt"), ("expression", "expr"), ("declaration", "decl"),
                 ("declarator", "declr"), ("invocation", "call"), ("argument list", "args"),
                 ("formal parameters", "params"), ("formal parameter", "param"), ("identifier", "id"),
                 ("literal", "lit"), ("annotation", "annot"))


def short_kind(kind: str) -> str:
    """'local_variable_declaration' gives 'local variable decl'."""
    text = (kind or "").replace("_", " ")
    for long, short in ABBREVIATIONS:
        text = text.replace(long, short)
    return text


def kind_of(graph: dict, index: int, kinds: Optional[List[str]]) -> str:
    kind_ids = (graph.get("ast") or {}).get("kind")
    if kind_ids is None or index >= len(kind_ids):
        return "?"
    k = int(kind_ids[index])
    return kinds[k] if kinds and 0 <= k < len(kinds) else f"kind {k}"


def _span(graph: dict, node_type: str, name: str, index: int) -> Optional[Tuple[int, int]]:
    arr = (graph.get(node_type) or {}).get(name)
    if arr is None or index >= len(arr):
        return None
    start, end = int(arr[index][0]), int(arr[index][1])
    return None if start < 0 else (start, end)


def _lines(span: Optional[Tuple[int, int]]) -> str:
    if span is None:
        return ""
    return f"{span[0]}" if span[0] == span[1] else f"{span[0]}-{span[1]}"


def method_lines(graph: dict, index: int) -> str:
    """'old 254-261, new 267-275', or one side for an added or deleted method."""
    old, new = _span(graph, "method", "before_span", index), _span(graph, "method", "span", index)
    parts = ([f"old {_lines(old)}"] if old else []) + ([f"new {_lines(new)}"] if new else [])
    return ", ".join(parts)


# --------------------------------------------------------------------------- per-node facts

@dataclass
class Facts:
    """Counts the views and the summary share, worked out once per graph."""
    counts: Dict[str, int]
    stores: Dict[Tuple[str, str, str], np.ndarray]
    owners: Dict[str, List[int]]
    method_file: List[int]
    file_methods: Dict[int, List[int]]
    method_ast: Dict[int, List[int]]
    file_commits: Dict[int, List[int]]
    actions: List[str]


def facts(graph: dict) -> Facts:
    counts = {t: node_count(graph, t) for t in NODE_TYPES}
    stores = edge_stores(graph)
    owners = {t: _owners(graph, t) for t in ("commit", "file", "author")}
    method_file = [-1] * counts["method"]
    file_methods: Dict[int, List[int]] = defaultdict(list)
    for m, f in valid_pairs(graph, stores, PART_OF):
        method_file[m] = f
        file_methods[f].append(m)
    method_ast: Dict[int, List[int]] = defaultdict(list)
    for a, m in valid_pairs(graph, stores, IN_METHOD):
        method_ast[m].append(a)
    file_commits: Dict[int, List[int]] = defaultdict(list)
    for f, c in valid_pairs(graph, stores, MODIFIED_BY):
        file_commits[f].append(c)
    return Facts(counts, stores, owners, method_file, dict(file_methods), dict(method_ast),
                 dict(file_commits), ast_actions(graph))


def owner_of(graph: dict, fx: Facts, node_type: str, index: int) -> int:
    if node_type == "pr":
        return index
    if node_type in fx.owners:
        owners = fx.owners[node_type]
        return owners[index] if index < len(owners) else 0
    if node_type == "method":
        f = fx.method_file[index] if index < len(fx.method_file) else -1
        return owner_of(graph, fx, "file", f) if f >= 0 else 0
    return 0


def label_of(graph: dict, fx: Facts, node_type: str, index: int) -> str:
    """The short name drawn beside a node."""
    if node_type == "pr":
        numbers = _list(graph, "pr", "pr_numbers")
        return f"PR #{numbers[index]}" if index < len(numbers) else f"PR {index}"
    if node_type == "commit":
        shas = _list(graph, "commit", "shas")
        return short_sha(shas[index]) if index < len(shas) and shas[index] else f"C{index}"
    if node_type == "file":
        names = _list(graph, "file", "filenames")
        return base_name(names[index]) if index < len(names) and names[index] else f"F{index}"
    if node_type == "author":
        ids = _list(graph, "author", "identifiers")
        name = str(ids[index]) if index < len(ids) and ids[index] else f"A{index}"
        return name[:28]
    if node_type == "method":
        names = _list(graph, "method", "names")
        return method_simple_name(names[index]) if index < len(names) else f"M{index}"
    return f"{node_type} {index}"


def feature_line(graph: dict, node_type: str, index: int, skip_zeros: bool = False) -> str:
    """The node's stored numbers as name=value pairs, and how many embedding values follow them."""
    named = named_features(graph, node_type, index)
    pairs = [f"{n}={_fmt(v)}" for n, v in named if not (skip_zeros and v == 0)]
    extra = feature_width(graph, node_type) - len(named)
    return ", ".join(pairs) + (f", then {extra} embedding values" if named and extra > 0 else "")


# --------------------------------------------------------------------------- the overview

@dataclass
class ViewNode:
    key: Key
    node_type: str
    index: int                  # -1 for a "+N more" node
    label: str
    owner: int = 0
    border: str = MODIFIED_COLOUR
    size: float = 1.0           # relative marker area
    hidden: int = 0             # nodes a "+N more" node stands for


@dataclass
class ViewEdge:
    src: Key
    dst: Key
    relation: Tuple[str, str, str]
    count: int = 1


@dataclass
class Overview:
    pr_number: int
    version: str
    nodes: Dict[Key, ViewNode]
    edges: List[ViewEdge]
    rows: List[List[Key]]
    row_names: List[str]
    pos: Dict[Key, Tuple[float, float]]
    counts: Dict[str, int]
    shown: Dict[str, int]
    file_file_edges: int = 0
    notes: List[str] = field(default_factory=list)


def _overflow_key(node_type: str, owner: int) -> Key:
    return (node_type, -1 - owner)


def _place(desired: Sequence[float], gaps: Sequence[float]) -> List[float]:
    """Positions in the given order, each at least gaps[i] after the one before, as near to `desired`
    as possible (least squares).

    Taking away the running total of the gaps turns the gaps into a plain order, and the closest
    ordered sequence is found by pooling adjacent values that are out of order."""
    offsets, total = [], 0.0
    for g in gaps:
        total += g
        offsets.append(total)
    blocks: List[List[float]] = []                       # [sum, count] of pooled values
    for d, c in zip(desired, offsets):
        blocks.append([d - c, 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, n = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += n
    pooled = [s / n for s, n in blocks for _ in range(int(n))]
    return [p + c for p, c in zip(pooled, offsets)]


def _mean(values: Iterable[float], default: float) -> float:
    values = list(values)
    return sum(values) / len(values) if values else default


def overview(graph: dict, pr_number: Optional[int] = None, max_row_nodes: int = 30,
             types: Sequence[str] = NODE_TYPES) -> Overview:
    """Every node of the PR in layers, with long layers cut to `max_row_nodes` per PR. Methods are
    drawn only under files that are drawn."""
    fx = facts(graph)
    types = [t for t in NODE_TYPES if t in types and t != "ast"]
    pr_number = int(pr_number if pr_number is not None else graph.get("pr_number") or 0)
    pairs = []
    for rel in OVERVIEW_EDGES:
        if rel[0] not in types or rel[2] not in types:
            continue
        seen = set()
        for a, b in valid_pairs(graph, fx.stores, rel):
            if rel in SYMMETRIC:                             # stored both ways: one line is enough
                if (min(a, b), max(a, b)) in seen or a == b:
                    continue
                seen.add((min(a, b), max(a, b)))
            pairs.append(((rel[0], a), (rel[2], b), rel))
    degree: Counter = Counter()
    for src, dst, _ in pairs:
        degree[src] += 1
        degree[dst] += 1

    def rank(t: str, i: int):
        if t == "file":
            return (-len(fx.file_methods.get(i, [])), -degree[(t, i)], i)
        if t == "method":
            return (-len(fx.method_ast.get(i, [])), i)
        if t == "pr":
            return (i,)
        return (-degree[(t, i)], i)

    nodes: Dict[Key, ViewNode] = {}
    display: Dict[Key, Key] = {}
    for t in types:
        by_owner: Dict[int, List[int]] = defaultdict(list)
        for i in range(fx.counts[t]):
            by_owner[owner_of(graph, fx, t, i)].append(i)
        for owner, members in sorted(by_owner.items()):
            eligible = members
            if t == "method" and "file" in types:
                eligible = [i for i in members if fx.method_file[i] >= 0
                            and display.get(("file", fx.method_file[i])) == ("file", fx.method_file[i])]
            keep = sorted(eligible, key=lambda i: rank(t, i))[:max_row_nodes]
            kept = set(keep)
            for i in members:
                key = (t, i)
                if i in kept:
                    display[key] = key
                    nodes[key] = _view_node(graph, fx, t, i, owner)
                else:
                    display[key] = _overflow_key(t, owner)
            hidden = len(members) - len(keep)
            if hidden:
                okey = _overflow_key(t, owner)
                nodes[okey] = ViewNode(okey, t, -1, f"+{hidden} {PLURALS[t]}", owner=owner, border="#888888",
                                       size=1.0, hidden=hidden)

    merged: Dict[Tuple[Key, Key, Tuple[str, str, str]], int] = Counter()
    for src, dst, rel in pairs:
        s, d = display[src], display[dst]
        if s != d:
            merged[(s, d, rel)] += 1
    edges = [ViewEdge(s, d, rel, n) for (s, d, rel), n in merged.items()]

    rows, row_names = [], []
    for row_types, name in zip(ROWS, ROW_NAMES):
        members = [k for k in nodes if k[0] in row_types]
        if members:
            rows.append(members)
            row_names.append(name)
    pos = _layout(nodes, edges, rows)
    shown = Counter(k[0] for k, n in nodes.items() if n.index >= 0)
    notes = []
    for t in types:
        if shown[t] < fx.counts[t]:
            notes.append(f"{fx.counts[t] - shown[t]} of {fx.counts[t]} {PLURALS[t]} are drawn as one "
                         f"'+N' node per PR")
    return Overview(pr_number, graph_version(graph), nodes, edges, rows, row_names, pos, fx.counts,
                    dict(shown), file_file_edges=len(valid_pairs(graph, fx.stores, FILE_FILE)), notes=notes)


def _view_node(graph: dict, fx: Facts, t: str, i: int, owner: int) -> ViewNode:
    border, size = MODIFIED_COLOUR, 1.0
    if t == "file":
        status = _list(graph, "file", "status")
        if i < len(status):
            border = CHANGE_COLOURS.get(str(status[i]), MODIFIED_COLOUR)
    elif t == "method":
        border = CHANGE_COLOURS.get(change_kind(graph, i), MODIFIED_COLOUR)
        size = 0.6 + 0.12 * math.sqrt(len(fx.method_ast.get(i, [])))
    elif t == "author":
        is_author = _list(graph, "author", "is_pr_author")
        if i < len(is_author) and is_author[i]:
            border = TYPE_COLOURS["pr"]
    return ViewNode((t, i), t, i, label_of(graph, fx, t, i), owner=owner, border=border, size=min(size, 3.0))


def _layout(nodes: Dict[Key, ViewNode], edges: List[ViewEdge], rows: List[List[Key]]
            ) -> Dict[Key, Tuple[float, float]]:
    """Layers top to bottom. Commits keep their order, and every other layer sits under or over the
    nodes it links to (the mean position of its neighbours), with two passes down and up."""
    neighbours: Dict[Key, List[Key]] = defaultdict(list)
    for e in edges:
        neighbours[e.src].append(e.dst)
        neighbours[e.dst].append(e.src)
    x: Dict[Key, float] = {}
    row_of = {k: r for r, members in enumerate(rows) for k in members}

    def order_key(k: Key):
        n = nodes[k]
        return (n.owner, n.index < 0, n.index)

    def place_row(members: List[Key], desired: Dict[Key, Optional[float]], fixed_order: bool, gap: float) -> None:
        desired = dict(desired)
        for owner in sorted({nodes[k].owner for k in members}):
            group = [k for k in sorted(members, key=order_key) if nodes[k].owner == owner]
            known = [desired[k] for k in group if nodes[k].index >= 0 and desired.get(k) is not None]
            end = max(known) if known else 0.0
            # Nodes linked to nothing drawn, then the "+N" node, close their PR's group.
            for k in [k for k in group if nodes[k].index >= 0 and desired.get(k) is None] + \
                     [k for k in group if nodes[k].index < 0]:
                end += gap
                desired[k] = end
        ordered = sorted(members, key=order_key) if fixed_order else \
            sorted(members, key=lambda k: (nodes[k].owner, nodes[k].index < 0, desired[k], order_key(k)))
        gaps = [0.0] + [GROUP_GAP if nodes[a].owner != nodes[b].owner else gap
                        for a, b in zip(ordered, ordered[1:])]
        for k, value in zip(ordered, _place([desired[k] for k in ordered], gaps)):
            x[k] = value

    def from_neighbours(members, towards_rows, default: Dict[Key, float]) -> Dict[Key, Optional[float]]:
        """The mean position of each node's neighbours in `towards_rows`, else its default, else None."""
        out: Dict[Key, Optional[float]] = {}
        for k in members:
            near = [x[n] for n in neighbours[k] if n in x and row_of.get(n) in towards_rows]
            out[k] = sum(near) / len(near) if near else default.get(k)
        return out

    commit_row = next((r for r, m in enumerate(rows) if m and m[0][0] == "commit"), None)
    if commit_row is None:                                  # a graph with no commit: one simple pass
        for r, members in enumerate(rows):
            place_row(members, {k: float(i) for i, k in enumerate(sorted(members, key=order_key))}, True,
                      TOP_GAP if r == 0 else GAP)
    else:
        start = {k: float(i) for i, k in enumerate(sorted(rows[commit_row], key=order_key))}
        place_row(rows[commit_row], start, True, GAP)
        below = list(range(commit_row + 1, len(rows)))
        for _ in range(2):
            for r in below:                                  # down: files under commits, methods under files
                place_row(rows[r], from_neighbours(rows[r], {r - 1}, x), False, GAP)
            if below:                                        # up: commits over their files
                place_row(rows[commit_row], from_neighbours(rows[commit_row], {commit_row + 1}, x), True, GAP)
        for r in below:
            place_row(rows[r], from_neighbours(rows[r], {r - 1}, x), False, GAP)
        for r in range(commit_row - 1, -1, -1):
            # PRs over their commits. Authors over the commits they wrote, or beside the PR they opened.
            desired = from_neighbours(rows[r], {commit_row}, {})
            for k in rows[r]:
                if k[0] != "pr" and desired[k] is None:
                    opened = [desired[n] for n in neighbours[k] if n[0] == "pr" and desired.get(n) is not None]
                    desired[k] = _mean(opened, 0.0) + 0.5 if opened else None
            place_row(rows[r], desired, False, TOP_GAP)
    if x:
        low = min(x.values())
        x = {k: v - low for k, v in x.items()}
    n_rows = len(rows)
    return {k: (x[k], float(n_rows - 1 - row_of[k])) for k in x}


# --------------------------------------------------------------------------- method trees

@dataclass
class MethodTree:
    method: int
    nodes: List[int]
    parent: Dict[int, int]
    children: Dict[int, List[int]]
    roots: List[int]

    def depth(self) -> Dict[int, int]:
        out: Dict[int, int] = {}
        stack = [(r, 0) for r in self.roots]
        while stack:
            v, d = stack.pop()
            out[v] = d
            stack.extend((c, d + 1) for c in self.children.get(v, []))
        return out

    def subtree_sizes(self) -> Dict[int, int]:
        size: Dict[int, int] = {}
        for v in reversed(self.preorder()):
            size[v] = 1 + sum(size[c] for c in self.children.get(v, []))
        return size

    def preorder(self, shown: Optional[set] = None) -> List[int]:
        out, stack = [], list(reversed(self.roots))
        while stack:
            v = stack.pop()
            if shown is not None and v not in shown:
                continue
            out.append(v)
            stack.extend(reversed(self.children.get(v, [])))
        return out


def method_trees(graph: dict, fx: Optional[Facts] = None) -> Dict[int, MethodTree]:
    """Each method's ast nodes as a tree. A method whose old and new declarations the differ did not
    pair has two roots."""
    fx = fx or facts(graph)
    sibling = _features(graph, "ast")
    col = AST_COLUMNS.index("sibling_index")
    parent = {c: p for c, p in valid_pairs(graph, fx.stores, CHILD_OF)}
    trees = {}
    for m, members in sorted(fx.method_ast.items()):
        own = set(members)
        children: Dict[int, List[int]] = defaultdict(list)
        for v in members:
            p = parent.get(v)
            if p is not None and p in own:
                children[p].append(v)
        for p in children:
            children[p].sort(key=lambda v: (float(sibling[v, col]) if sibling.ndim == 2 else 0.0, v))
        roots = sorted(v for v in members if parent.get(v) not in own)
        trees[m] = MethodTree(m, sorted(members), {v: parent[v] for v in members if parent.get(v) in own},
                              dict(children), roots)
    return trees


def visible_tree(tree: MethodTree, actions: Sequence[str], max_nodes: int) -> Tuple[List[int], Dict[int, int]]:
    """The nodes to draw, in pre-order, and for each drawn node how many of its descendants are not.

    A tree within `max_nodes` is drawn whole. A larger one first loses the unchanged subtrees that hold
    no change. If that is still too many, it is cut at the deepest level that fits."""
    order = tree.preorder()
    if len(order) <= max_nodes:
        return order, {}
    changed: Dict[int, bool] = {}
    for v in reversed(order):
        changed[v] = (actions[v] != "unchanged" if v < len(actions) else False) or \
            any(changed[c] for c in tree.children.get(v, []))
    keep = {v for v in order if changed[v]} | set(tree.roots)
    if len(keep) > max_nodes:
        depth = tree.depth()
        levels = Counter(depth[v] for v in keep)
        total, limit = 0, -1
        for d in sorted(levels):
            if total + levels[d] > max_nodes:
                break
            total += levels[d]
            limit = d
        keep = {v for v in keep if depth[v] <= max(limit, 0)}
    shown = [v for v in order if v in keep]
    sizes = tree.subtree_sizes()
    hidden = {}
    for v in shown:
        n = sum(sizes[c] for c in tree.children.get(v, []) if c not in keep)
        if n:
            hidden[v] = n
    return shown, hidden


def tree_positions(tree: MethodTree, shown: Sequence[int]) -> Dict[int, Tuple[float, float]]:
    """A tidy tree: leaves one unit apart in order, each parent centred over its children, depth down."""
    keep = set(shown)
    pos: Dict[int, Tuple[float, float]] = {}
    next_x = 0.0
    for root in tree.roots:
        if root not in keep:
            continue
        stack = [(root, 0, False)]
        while stack:
            v, d, done = stack.pop()
            kids = [c for c in tree.children.get(v, []) if c in keep]
            if not kids:
                pos[v] = (next_x, -float(d))
                next_x += 1.0
            elif done:
                pos[v] = ((pos[kids[0]][0] + pos[kids[-1]][0]) / 2.0, -float(d))
            else:
                stack.append((v, d, True))
                stack.extend((c, d + 1, False) for c in reversed(kids))
        next_x += 1.0                                       # a gap between two trees of one method
    return pos


def tree_label(graph: dict, index: int, kinds: Optional[List[str]]) -> str:
    kind = short_kind(kind_of(graph, index, kinds))
    words = readable_tokens(node_tokens(graph, "ast", index))
    label = wrap_label(kind, 13, 2)
    return label + ("\n" + wrap_label(words, 14, 2) if words else "")


def methods_to_draw(graph: dict, fx: Facts, wanted: Sequence[str] = (), limit: int = 6) -> List[int]:
    """Methods named by `wanted` (case-blind parts of the name), else those with the most changed ast
    nodes."""
    names = _list(graph, "method", "names")
    candidates = [m for m in range(fx.counts["method"]) if fx.method_ast.get(m)]
    if wanted:
        lowered = [w.lower() for w in wanted]
        return [m for m in candidates if m < len(names) and any(w in str(names[m]).lower() for w in lowered)]

    def changed(m):
        return sum(1 for a in fx.method_ast[m] if a < len(fx.actions) and fx.actions[a] != "unchanged")
    return sorted(candidates, key=lambda m: (-changed(m), -len(fx.method_ast[m]), m))[:limit]


# --------------------------------------------------------------------------- text summary

def _table(header: Sequence[str], rows: List[Sequence[str]]) -> List[str]:
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(header)]
    fmt = lambda r: "  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip()  # noqa: E731
    return [fmt(header)] + [fmt(r) for r in rows]


def tree_text(graph: dict, tree: MethodTree, kinds: Optional[List[str]], actions: Sequence[str],
              max_nodes: int) -> List[str]:
    """The tree as a diff-like outline: + inserted, - deleted, ~ updated, > moved."""
    shown, hidden = visible_tree(tree, actions, max_nodes)
    depth = tree.depth()
    out = []
    for v in shown:
        action = actions[v] if v < len(actions) else "unchanged"
        old, new = _span(graph, "ast", "before_span", v), _span(graph, "ast", "after_span", v)
        where = " ".join(([f"old {_lines(old)}"] if old else []) + ([f"new {_lines(new)}"] if new else []))
        words = readable_tokens(node_tokens(graph, "ast", v))
        text = f"{ACTION_MARKS[action]} {'  ' * depth[v]}{kind_of(graph, v, kinds)}"
        if words:
            text += f'  "{words}"'
        if hidden.get(v):
            text += f"  (+{hidden[v]} more below)"
        out.append(f"{text:<72} {where}".rstrip())
    return out


def summary_text(graph: dict, pr_number: Optional[int] = None, max_tree_nodes: int = 300,
                 max_tree_lines: int = 6000, source: str = "") -> str:
    """What the graph holds, for reading beside the drawings. The trees of the methods that changed
    most come first, until `max_tree_lines` lines are written."""
    fx = facts(graph)
    pr_number = int(pr_number if pr_number is not None else graph.get("pr_number") or 0)
    code = is_code_graph(graph)
    out = [f"PR #{pr_number} in {graph.get('repo_owner', '?')}/{graph.get('repo_name', '?')}, "
           f"graph version {graph_version(graph)}"]
    if source:
        out.append(f"read from {source}")
    if "label" in graph:
        out.append(f"label {graph['label']} (is_buggy in ML_Features), created {graph.get('pr_created_at', '?')}")
    build = graph.get("build") or {}
    if build:
        rc, cl = build.get("real_change") or {}, build.get("cleaning") or {}
        out.append(f"real change from base {short_sha(build.get('base', ''))} to head "
                   f"{short_sha(build.get('head', ''))}: {rc.get('files', '?')} files, "
                   f"{rc.get('java_files', '?')} Java, {rc.get('merge_commits', '?')} merge commits, "
                   f"{rc.get('renames', '?')} renames")
        if cl:
            out.append("cleaning: " + ", ".join(f"{k} {v}" for k, v in cl.items()))
        if build.get("missing_sides"):
            out.append(f"files with a side missing in the clone: {', '.join(build['missing_sides'])}")
        out.append(f"built by code {short_sha(str(build.get('code_commit', '')))}, pipeline "
                   f"{build.get('pipeline_digest', '?')}, kind vocabulary {build.get('kind_vocabulary_digest', '?')}")

    out += ["", "Nodes"]
    out += _table(("type", "count", "features"),
                  [(t, fx.counts[t], feature_width(graph, t)) for t in NODE_TYPES if fx.counts[t] or t in
                   ("pr", "commit", "file", "author")])
    out += ["", "Edges (each rev_ type is the transpose of the type above it)"]
    out += _table(("source", "relation", "target", "count"),
                  [(s, r, d, ei.shape[1]) for (s, r, d), ei in fx.stores.items()])

    related = graph.get("related_pr_selection") or {}
    if related.get("mode"):
        picked = ", ".join(f"#{p.get('pr_number')}" for p in related.get("selected") or []) or "none"
        out += ["", f"Sibling PRs ({related['mode']}): {picked}"]

    names, status = _list(graph, "file", "filenames"), _list(graph, "file", "status")
    old = _list(graph, "file", "old_paths")
    shas = _list(graph, "commit", "shas")
    out += ["", "Files (F numbers match the drawings)"]
    rows = []
    for f in range(fx.counts["file"]):
        commits = [short_sha(shas[c]) if c < len(shas) else f"C{c}" for c in sorted(fx.file_commits.get(f, []))]
        n_ast = sum(len(fx.method_ast.get(m, [])) for m in fx.file_methods.get(f, []))
        path = str(names[f]) if f < len(names) else ""
        if f < len(old) and old[f]:
            path += f"  (was {old[f]})"
        rows.append((f"F{f}", owner_of(graph, fx, "file", f), status[f] if f < len(status) else "",
                     len(fx.file_methods.get(f, [])), n_ast, " ".join(commits) or "none", path))
    out += _table(("file", "PR", "status", "methods", "ast", "commits", "path"), rows)

    mnames = _list(graph, "method", "names")
    if code and fx.counts["method"]:
        degraded = (graph.get("method") or {}).get("degraded")
        out += ["", "Methods (M numbers match the drawings). A degraded method's file has over 30,000 syntax nodes, "
                    "so the tree diff skipped its bottom-up matching."]
        rows = []
        for m in range(fx.counts["method"]):
            ast = fx.method_ast.get(m, [])
            mix = Counter(fx.actions[a] for a in ast if a < len(fx.actions))
            f = fx.method_file[m]
            change = change_kind(graph, m)
            if degraded is not None and m < len(degraded) and int(degraded[m]):
                change += ", degraded"
            rows.append((f"M{m}", f"F{f}" if f >= 0 else "?", change, len(ast),
                         " ".join(f"{ACTION_MARKS[a]}{mix[a]}" for a in EDIT_ACTIONS[1:] if mix[a]) or "-",
                         method_lines(graph, m), str(mnames[m]) if m < len(mnames) else ""))
        out += _table(("method", "file", "change", "ast", "changed", "lines", "name"), rows)

    out += ["", "Features as stored: the raw numbers each node carries, before a training run normalises them"]
    for t, prefix in (("pr", "PR"), ("author", "A"), ("commit", "C"), ("file", "F"), ("method", "M")):
        n = fx.counts[t]
        limit = n if t in ("pr", "author", "commit") else min(n, 60)
        for i in range(limit):
            name = label_of(graph, fx, t, i)
            line = feature_line(graph, t, i, skip_zeros=(t == "method"))
            out.append(f"{prefix}{i} {name}: {line}" if t != "pr" else f"{name}: {line}")
        if n > limit:
            out.append(f"... and {n - limit} more {PLURALS[t]}")
    if fx.counts["method"]:
        out.append("(method lines leave out the columns that are 0)")

    if code and fx.counts["method"]:
        kinds, why = kind_names(graph)
        if why:
            out += ["", f"ast kinds are shown as numbers: {why}"]
        trees = method_trees(graph, fx)
        written: Dict[int, List[str]] = {}
        budget = max_tree_lines
        for m in methods_to_draw(graph, fx, limit=len(trees)):
            lines = tree_text(graph, trees[m], kinds, fx.actions, max_tree_nodes)
            if written and len(lines) > budget:
                continue
            written[m] = lines
            budget -= len(lines) + 2
        out += ["", "AST trees, one per method: + inserted, - deleted, ~ updated, > moved, and unmarked nodes "
                    f"are unchanged context. A tree over {max_tree_nodes} nodes keeps what changed."]
        if len(written) < len(trees):
            out.append(f"{len(trees) - len(written)} of {len(trees)} trees are left out to keep this file short. "
                       f"Draw one with --method NAME.")
        for m in sorted(written):
            tree = trees[m]
            file_name = base_name(str(names[fx.method_file[m]])) if 0 <= fx.method_file[m] < len(names) else "?"
            out += ["", f"M{m} {mnames[m] if m < len(mnames) else ''}  [{change_kind(graph, m)}, "
                        f"{file_name}, {len(tree.nodes)} ast nodes, {len(tree.roots)} "
                        f"{'tree' if len(tree.roots) == 1 else 'trees'}]"]
            out += ["  " + line for line in written[m]]
    return "\n".join(out) + "\n"
