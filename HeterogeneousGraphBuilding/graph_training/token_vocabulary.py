"""
Turns the ragged sub-tokens of `method` and `ast` nodes (code_graph_data.CodeTokens) into a fixed-width
id per node, fitted on the training split only (docs/studies/S9_BUILD_PLAN.md D4).

A node type's tokens are its identifier sub-tokens followed by its declared-type sub-tokens, each type
token prefixed "t:" (graph_schema.TYPE_TOKEN_PREFIX, already applied by the graph builder). Truncating to
k tokens per node therefore drops types before names, keeping the informative part of long signatures.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import numpy as np
import torch

PAD, UNK = 0, 1
TOKEN_NODE_TYPES = ("method", "ast")


def _node_lengths(tokens, node_type: str) -> np.ndarray:
    """Sub-tokens per node of the type, from CodeTokens' pointer array."""
    return np.diff(tokens.ptr[node_type])


@dataclass
class TokenVocabulary:
    """`index[token]` is the token's id, 2 and up (0 is padding, 1 is unknown). `k[node_type]` is the
    fixed width `apply` pads or truncates to."""

    index: Dict[str, int]
    k: Dict[str, int]
    size: int = field(init=False)

    def __post_init__(self):
        self.size = len(self.index) + 2

    @classmethod
    def fit(cls, graphs: Iterable, size: int = 5000, k: Optional[Dict[str, int]] = None) -> "TokenVocabulary":
        """
        The vocabulary of the given (training) graphs: the `size` most common tokens of both node
        types combined, by training-split occurrence count, ties broken alphabetically.

        `k` fixes the tokens kept per node of each type. When not given, each type's 99th percentile
        of tokens per node in these graphs, rounded up (at least 1).
        """
        counts: Counter = Counter()
        lengths: Dict[str, List[np.ndarray]] = {t: [] for t in TOKEN_NODE_TYPES}
        for g in graphs:
            tokens = g.code_tokens
            for node_type in TOKEN_NODE_TYPES:
                node_lengths = _node_lengths(tokens, node_type)
                if node_lengths.size:
                    lengths[node_type].append(node_lengths)
                idx = tokens.idx[node_type]
                if idx.size:
                    occurrences = np.bincount(idx, minlength=len(tokens.table))
                    for j in np.flatnonzero(occurrences):
                        counts[tokens.table[j]] += int(occurrences[j])

        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        index = {token: i + 2 for i, (token, _) in enumerate(ranked[:size])}
        if k is None:
            k = {}
            for node_type in TOKEN_NODE_TYPES:
                arr = np.concatenate(lengths[node_type]) if lengths[node_type] else np.zeros(1)
                k[node_type] = max(1, int(np.ceil(np.percentile(arr, 99))))
        return cls(index=index, k=dict(k))

    def _encode_lut(self, tokens) -> np.ndarray:
        """Table index -> vocabulary id, UNK (1) for a token this vocabulary never saw."""
        lut = np.ones(len(tokens.table) + 1, dtype=np.int64)   # extra slot guards an empty table
        for j, token in enumerate(tokens.table):
            lut[j] = self.index.get(token, UNK)
        return lut

    def apply(self, data) -> None:
        """
        Give `data["method"].tok` and `data["ast"].tok` (int64 [n, k], PAD-padded, truncated to k) from
        `data.code_tokens`, in place. Calling it again with the same vocabulary reproduces the same
        tensors; calling it with a different one is allowed and simply overwrites them.
        """
        tokens = data.code_tokens
        lut = self._encode_lut(tokens)
        for node_type in TOKEN_NODE_TYPES:
            ptr, idx = tokens.ptr[node_type], tokens.idx[node_type]
            n = len(ptr) - 1
            k = self.k[node_type]
            lengths = np.minimum(np.diff(ptr), k)
            tok = np.zeros((n, k), dtype=np.int64)
            if idx.size:
                rows = np.repeat(np.arange(n), lengths)
                offsets = np.repeat(np.cumsum(lengths) - lengths, lengths)
                cols = np.arange(rows.size) - offsets
                starts = np.repeat(ptr[:-1], lengths)
                tok[rows, cols] = lut[idx[starts + cols]]
            data[node_type].tok = torch.from_numpy(tok)

    def coverage(self, graphs: Iterable) -> Dict[str, Dict[str, float]]:
        """
        How much of these graphs' tokens the vocabulary covers, and how much truncation to `k` costs,
        for the run record. `unknown_share`: token occurrences outside the vocabulary. `truncated_*`:
        nodes and token occurrences whose full list was longer than k.
        """
        out: Dict[str, Dict[str, float]] = {}
        for node_type in TOKEN_NODE_TYPES:
            occ_total = occ_unknown = 0
            nodes_total = nodes_truncated = occ_kept = 0
            k = self.k[node_type]
            for g in graphs:
                tokens = g.code_tokens
                lengths = _node_lengths(tokens, node_type)
                nodes_total += lengths.size
                occ_total += int(lengths.sum())
                kept = np.minimum(lengths, k)
                occ_kept += int(kept.sum())
                nodes_truncated += int((lengths > k).sum())
                idx = tokens.idx[node_type]
                if idx.size:
                    lut = np.zeros(len(tokens.table) + 1, dtype=np.int64)
                    for j, token in enumerate(tokens.table):
                        lut[j] = 1 if token in self.index else 0
                    occ_unknown += int((lut[idx] == 0).sum())
            out[node_type] = {
                "nodes": nodes_total, "tokens": occ_total,
                "unknown_share": round(occ_unknown / occ_total, 4) if occ_total else 0.0,
                "truncated_nodes_share": round(nodes_truncated / nodes_total, 4) if nodes_total else 0.0,
                "truncated_tokens_share": round((occ_total - occ_kept) / occ_total, 4) if occ_total else 0.0,
                "k": k,
            }
        return out

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"index": self.index, "k": self.k}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "TokenVocabulary":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(index={t: int(i) for t, i in raw["index"].items()}, k={t: int(v) for t, v in raw["k"].items()})
