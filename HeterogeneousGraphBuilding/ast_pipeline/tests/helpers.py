"""Shared fixtures: run the whole pipeline on two versions of a Java file."""

from __future__ import annotations

from typing import NamedTuple, Optional

from ast_pipeline.diff import DiffResult, diff_trees
from ast_pipeline.nodes import FileNodes, build_file_nodes
from ast_pipeline.parse import JavaParser, ParsedFile
from ast_pipeline.prune import PrunedFile, prune_file

PARSER = JavaParser()


class Run(NamedTuple):
    before: Optional[ParsedFile]
    after: Optional[ParsedFile]
    diff: DiffResult
    pruned: PrunedFile
    nodes: FileNodes


def run(before: Optional[str], after: Optional[str], path: str = "A.java") -> Run:
    b = PARSER.parse(before.encode(), path) if before is not None else None
    a = PARSER.parse(after.encode(), path) if after is not None else None
    diff = diff_trees(b, a, path)
    pruned = prune_file(diff)
    nodes = build_file_nodes(pruned, PARSER.vocabulary, a, b, {})
    return Run(b, a, diff, pruned, nodes)


def in_method(body: str) -> str:
    """A class with one method whose body is `body`."""
    return (
        "class A {\n"
        "  int f(int n, Object o) {\n"
        f"{body}\n"
        "    return 0;\n"
        "  }\n"
        "}\n"
    )
