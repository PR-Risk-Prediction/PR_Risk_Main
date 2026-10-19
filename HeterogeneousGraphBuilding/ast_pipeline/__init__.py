"""
Build `method` and `ast` graph nodes from the two versions of each changed file.

The pipeline is five steps, and each is a module here:

    source_provider  ->  parse  ->  diff  ->  prune  ->  nodes

`source_provider` resolves a pull request to two commits and hands back the file
content at each. `parse` turns that into syntax trees. `diff` matches the two
trees and produces an edit script. `prune` keeps the changed region plus enough
surrounding structure to be readable. `nodes` turns the result into graph node
records with their features.

The node kind vocabulary is committed as `java_kinds.json`, so feature ids do
not depend on the installed grammar. Tests are in `tests/`.

Design and rationale:
    docs/design/EXTENDING_THE_GNN.md section 5
    docs/impl/AST/AST_DATA_AVAILABILITY.md
    docs/impl/Graph/NODE_FEATURE_DESIGN.md
"""

from __future__ import annotations

__all__ = ["source_provider", "parse", "diff", "prune", "nodes"]
