from __future__ import annotations

import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
if str(STUDY) not in sys.path:
    sys.path.insert(0, str(STUDY))

from s12_replay import (  # noqa: E402
    CandidateGraphBuilder,
    DamageLine,
    ReplayError,
    ReplayKey,
    apply_fix_patch,
    git_numstat,
    path_mapping,
)
from s12_controls import FILE_SCOPE, ReplayError as ControlReplayError, Scope, random_controls, replay_profile  # noqa: E402
from s12_fix_replay import aggregate_prs  # noqa: E402

BUILDING = STUDY.parent / "HeterogeneousGraphBuilding"
for _path in (BUILDING / "graph_building", BUILDING):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from ast_pipeline.parse import JavaParser  # noqa: E402
from ast_pipeline.source_provider import ChangedFile  # noqa: E402
from code_nodes import assemble_code_nodes, code_nodes_for_file  # noqa: E402
from graph_schema import CODE_EDGE_TYPES, CODE_GRAPH_VERSION, graph_digest, schema_digest  # noqa: E402
from real_pr import pr_numbers  # noqa: E402

PATH = "src/main/java/A.java"
BEFORE = b"""class A {
  int f(int n) {
    return n + 1;
  }
}
"""
HEAD = BEFORE.replace(b"n + 1", b"n + 2")
FIXED = HEAD.replace(b"n + 2", b"n - 2")


def _damage(fix: str, **changes) -> DamageLine:
    values = dict(pr_number=7, split="test", bic="b" * 40, fix=fix, issue="KAFKA-1", path=PATH,
                  line=3, origin_path=PATH, origin_line=3, fix_parent_line=3, line_sha256="0" * 64)
    values.update(changes)
    return DamageLine(**values)


def _run(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _repo_with_fix(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(repo, "init")
    _run(repo, "config", "user.name", "S12 test")
    _run(repo, "config", "user.email", "s12@example.invalid")
    target = repo / PATH
    target.parent.mkdir(parents=True)
    target.write_bytes(HEAD)
    _run(repo, "add", ".")
    _run(repo, "commit", "-m", "PR head equivalent")
    target.write_bytes(FIXED)
    _run(repo, "add", ".")
    _run(repo, "commit", "-m", "later fix")
    return repo, _run(repo, "rev-parse", "HEAD")


class FakeClone:
    def __init__(self, base_files, head_files):
        self.base_files = base_files
        self.head_files = head_files

    def file_at(self, sha, path):
        return (self.base_files if sha == "base" else self.head_files).get(path)


def _raw_graph():
    parser = JavaParser(strict=True)
    flags = {"is_test": False, "is_config": False, "is_source": True}
    nodes = code_nodes_for_file(BEFORE, HEAD, PATH, "modified", flags, parser)
    code = assemble_code_nodes([(0, nodes)])
    additions, deletions = git_numstat(BEFORE, HEAD)
    changed = [ChangedFile(PATH, "modified", additions, deletions)]
    values = pr_numbers(changed, 1)
    pr_x = np.zeros((1, 13), dtype=np.float32)
    for col, name in enumerate(("total_churn", "num_commits", "test_inclusion", "test_churn",
                                "test_files_count", "test_to_src_ratio", "src_churn", "src_files_count")):
        pr_x[0, col] = values[name]
    file_x = np.zeros((1, 10), dtype=np.float32)
    file_x[0, 0:2] = [additions, deletions]
    file_x[0, 4] = 1
    file_x[0, 6] = 1
    graph = {
        "pr_number": 7,
        "graph_version": CODE_GRAPH_VERSION,
        "build": {"base": "base", "head": "head", "schema_digest": schema_digest()},
        "pr": {"x": pr_x, "num_nodes": 1},
        "commit": {"x": np.zeros((1, 10), np.float32), "num_nodes": 1, "shas": ["c"]},
        "file": {"x": file_x, "num_nodes": 1, "filenames": [PATH], "old_paths": [""],
                 "status": ["modified"]},
        "author": {"x": np.zeros((0, 8), np.float32), "num_nodes": 0},
    }
    graph.update(code)
    return graph


class ReplayTests(unittest.TestCase):
    def test_real_fix_patch_is_restricted_rewritten_and_applied(self):
        tmp_path = Path(tempfile.mkdtemp(prefix="s12_replay_test_"))
        repo, fix = _repo_with_fix(tmp_path)
        key = ReplayKey(7, fix)
        result = apply_fix_patch(repo, key, [_damage(fix)], {PATH: HEAD})
        self.assertEqual(result.files, {PATH: FIXED})
        self.assertEqual(result.paths, (PATH,))
        self.assertEqual(len(result.patch_sha256), 64)

    def test_ambiguous_path_mapping_is_refused(self):
        rows = [_damage("f", path="a/A.java", origin_path="old/A.java"),
                _damage("f", path="b/A.java", origin_path="old/A.java")]
        with self.assertRaisesRegex(ReplayError, "ambiguous_path"):
            path_mapping(rows)

    def test_unedited_code_reproduces_and_candidate_updates_code_and_size(self):
        raw = _raw_graph()
        builder = CandidateGraphBuilder(raw, FakeClone({PATH: BEFORE}, {PATH: HEAD}))
        candidate = builder.build({PATH: FIXED})
        held = builder.build({PATH: FIXED}, held_size=True)

        self.assertEqual(graph_digest(raw), graph_digest(_raw_graph()))
        self.assertNotEqual(graph_digest(candidate["method"]), graph_digest(raw["method"]))
        expected = git_numstat(BEFORE, FIXED)
        self.assertEqual(tuple(candidate["file"]["x"][0, :2].astype(int)), expected)
        np.testing.assert_array_equal(held["file"]["x"], raw["file"]["x"])
        np.testing.assert_array_equal(held["pr"]["x"], raw["pr"]["x"])
        for edge in CODE_EDGE_TYPES:
            self.assertIn(edge, candidate)

    def test_a_stored_code_mismatch_is_never_silently_repaired(self):
        raw = _raw_graph()
        broken = copy.deepcopy(raw)
        broken["method"]["x"][0, 0] += 1
        with self.assertRaisesRegex(ReplayError, "unedited_code_reproduction_failed"):
            CandidateGraphBuilder(broken, FakeClone({PATH: BEFORE}, {PATH: HEAD}))

    def test_an_unedited_second_java_file_uses_its_cached_nodes(self):
        raw = _raw_graph()
        other = "src/main/java/B.java"
        parser = JavaParser(strict=True)
        flags = {"is_test": False, "is_config": False, "is_source": True}
        first = code_nodes_for_file(BEFORE, HEAD, PATH, "modified", flags, parser)
        second = code_nodes_for_file(BEFORE, HEAD, other, "modified", flags, parser)
        raw.update(assemble_code_nodes([(0, first), (1, second)]))
        raw["file"]["num_nodes"] = 2
        raw["file"]["filenames"] = [PATH, other]
        raw["file"]["old_paths"] = ["", ""]
        raw["file"]["status"] = ["modified", "modified"]
        raw["file"]["x"] = np.vstack([raw["file"]["x"], raw["file"]["x"]])
        raw["pr"]["x"][0, 0] *= 2
        raw["pr"]["x"][0, 6] *= 2
        raw["pr"]["x"][0, 7] = 2
        clone = FakeClone({PATH: BEFORE, other: BEFORE}, {PATH: HEAD, other: HEAD})
        candidate = CandidateGraphBuilder(raw, clone).build({PATH: FIXED})
        self.assertGreaterEqual(candidate["method"]["num_nodes"], 2)

    def test_random_controls_match_the_real_statement_count_and_are_deterministic(self):
        head = b"""class A {
  int f(int n) {
    int x = n + 2;
    if (x > 0 && n != 1) { return x * 2; }
    return n + 4;
  }
}
"""
        fixed = head.replace(b"n + 2", b"n - 2")
        key = ReplayKey(7, "f" * 40)
        profile, first = random_controls(key, {PATH: head}, {PATH: fixed})
        _, second = random_controls(key, {PATH: head}, {PATH: fixed})
        self.assertEqual(profile, {Scope(PATH, "A.f(int)"): 1})
        self.assertEqual([row.digest for row in first], [row.digest for row in second])
        self.assertEqual(len({row.digest for row in first}), 5)
        self.assertTrue(all(len(row.mutations) == 1 for row in first))

    def test_random_controls_refuse_when_five_unique_controls_do_not_exist(self):
        head = b"class A { int f(int n) { return n; } }\n"
        fixed = head.replace(b"return n;", b"return n; return n;")
        with self.assertRaisesRegex(ControlReplayError, "duplicate_random_controls"):
            random_controls(ReplayKey(7, "f" * 40), {PATH: head}, {PATH: fixed})

    def test_replay_statistics_average_seeds_then_fixes_within_pr(self):
        rows = []
        for pr, fix, real, random in ((1, "a", 0.2, 0.1), (1, "b", 0.4, 0.2), (2, "c", 0.1, 0.05)):
            for seed in (42, 43, 44, 45, 46):
                rows.append({"pr_number": pr, "fix": fix, "seed": seed, "real_drop": real,
                             "random_drop": random, "held_real_drop": real / 2,
                             "held_random_drop": random / 2})
        values = aggregate_prs(rows)
        self.assertEqual(len(values), 2)
        self.assertEqual(values[0]["n_replays"], 2)
        self.assertAlmostEqual(values[0]["real_drop"], 0.3)
        self.assertAlmostEqual(values[0]["random_drop"], 0.15)
