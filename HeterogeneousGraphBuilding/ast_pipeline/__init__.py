"""
Build `method` and `ast` graph nodes from the two versions of each changed file.

The pipeline is four steps, and each is a module here:

    source_provider  ->  parse  ->  diff  ->  prune

`source_provider` resolves a pull request to two commits and hands back the file
content at each. `parse` turns that into syntax trees. `diff` matches the two
trees and produces an edit script. `prune` keeps the changed region plus enough
surrounding structure to be readable.

Design and rationale:
    docs/EXTENDING_THE_GNN.md section 5
    docs/impl/AST_DATA_AVAILABILITY.md
    docs/impl/NODE_FEATURE_DESIGN.md
"""

from __future__ import annotations

__all__ = ["source_provider", "parse"]
