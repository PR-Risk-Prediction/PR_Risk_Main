"""
Stage 1 lock: the inherited builder must keep producing exactly the graph it produced before S9.

The golden digest was recorded from the unmodified builder (RECORD_GOLDENS=1). Any change to the
inherited part of the graph, however small, changes the digest.
"""

from __future__ import annotations

import copy
import unittest

import support  # noqa: F401  (sets import paths)
from support import FakeDB, golden
import fixtures

from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up
from graph_schema import graph_digest


def build(**kwargs):
    db = FakeDB(fixtures.collections())
    return build_heterogeneous_graph_bottom_up(
        pr_number=101, repo_owner=fixtures.OWNER, repo_name=fixtures.REPO_NAME, db=db,
        use_file_file_edges=True, use_embeddings=False, use_imports=False, n_similar_prs=0,
        pr_features_doc=copy.deepcopy(fixtures.PR_FEATURES), pr_raw_doc=copy.deepcopy(fixtures.PR_RAW),
        **kwargs)


def summary(graph):
    """A readable view of the graph beside its digest, so a failure shows what moved."""
    return {
        "nodes": {t: int(graph[t]["num_nodes"]) for t in ("pr", "commit", "file", "author")},
        "edges": {"|".join(k): int(v["edge_index"].shape[1]) for k, v in graph.items() if isinstance(k, tuple)},
        "filenames": list(graph["file"]["filenames"]),
        "identifiers": list(graph["author"]["identifiers"]),
        "label": graph["label"],
        "graph_version": graph["graph_version"],
    }


class LegacyBuilderGolden(unittest.TestCase):
    def test_graph_is_unchanged(self):
        graph = build()
        expected = golden("legacy_builder", {"digest": graph_digest(graph), "summary": summary(graph)})
        self.assertEqual(summary(graph), expected["summary"])
        self.assertEqual(graph_digest(graph), expected["digest"])

    def test_building_twice_gives_the_same_graph(self):
        self.assertEqual(graph_digest(build()), graph_digest(build()))


if __name__ == "__main__":
    unittest.main()
