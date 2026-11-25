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
