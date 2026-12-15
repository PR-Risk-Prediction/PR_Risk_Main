"""
S12: replay later fixes on frozen Kafka PR heads and rebuild their version 6 code stores.

This module deliberately keeps patching and candidate construction separate from model scoring. The
Kafka clone, S10 table and stored graphs are read-only; a patch is applied only inside a temporary
directory. See docs/studies/S12_RQ5_PLAN.md for the fixed cohort and statistical rules.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple

import numpy as np

from common import DATA, GRAPHS, REPO, read_csv

BUILDING = REPO / "HeterogeneousGraphBuilding"
for _path in (BUILDING / "graph_building", BUILDING / "graph_training", BUILDING):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from ast_pipeline.parse import JavaParser  # noqa: E402
from ast_pipeline.source_provider import ChangedFile, PRClone  # noqa: E402
from code_nodes import assemble_code_nodes, code_nodes_for_file, flags_from_file_node  # noqa: E402
from graph_schema import CODE_EDGE_TYPES, graph_digest  # noqa: E402
from real_pr import pr_numbers  # noqa: E402

DAMAGE_TABLE = DATA / "kafka_damaged_lines.csv.gz"
DEFAULT_GRAPH_DIR = GRAPHS / "kafka_S9"
DEFAULT_CLONE = REPO / "repos" / "kafka_repo"
PR_FEATURE_COLUMNS = {
    "total_churn": 0,
    "num_commits": 1,
    "test_inclusion": 2,
    "test_churn": 3,
    "test_files_count": 4,
    "test_to_src_ratio": 5,
    "src_churn": 6,
    "src_files_count": 7,
}
CONTENT_OPERATION_MARKERS = (
    b"new file mode ",
    b"deleted file mode ",
    b"old mode ",
    b"new mode ",
    b"rename from ",
    b"rename to ",
    b"GIT binary patch",
    b"Binary files ",
)


class ReplayError(ValueError):
    """A fixed, reportable reason why a `(PR, fix)` replay is ineligible."""

    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        self.detail = detail
        super().__init__(reason + (f": {detail}" if detail else ""))


@dataclass(frozen=True, order=True)
class ReplayKey:
    pr_number: int
    fix: str


@dataclass(frozen=True)
class DamageLine:
    pr_number: int
    split: str
    bic: str
    fix: str
    issue: str
    path: str
    line: int
    origin_path: str
    origin_line: int
    fix_parent_line: int
    line_sha256: str

    @classmethod
    def from_row(cls, row: Mapping[str, str]) -> "DamageLine":
        return cls(
            pr_number=int(row["pr_number"]),
            split=row["split"],
            bic=row["bug_introducing_commit"],
            fix=row["bug_fixing_commit"],
            issue=row["issue_key"],
            path=row["path"],
            line=int(row["line"]),
            origin_path=row["origin_path"],
            origin_line=int(row["origin_line"]),
            fix_parent_line=int(row["fix_parent_line"]),
            line_sha256=row["line_sha256"],
        )


@dataclass(frozen=True)
class AppliedFix:
    key: ReplayKey
    parent: str
    patch_sha256: str
    paths: Tuple[str, ...]
    files: Dict[str, bytes]


def load_damage_lines(path: Path = DAMAGE_TABLE, *, split: str = "test",
                      java_only: bool = True) -> list[DamageLine]:
    rows = [DamageLine.from_row(row) for row in read_csv(path)]
    rows = [row for row in rows if row.split == split]
    if java_only:
        rows = [row for row in rows if row.path.endswith(".java") and row.origin_path.endswith(".java")]
    return sorted(rows, key=lambda row: (row.pr_number, row.fix, row.path, row.line, row.issue))


def replay_groups(rows: Iterable[DamageLine]) -> Dict[ReplayKey, list[DamageLine]]:
    groups: Dict[ReplayKey, list[DamageLine]] = {}
    for row in rows:
        groups.setdefault(ReplayKey(row.pr_number, row.fix), []).append(row)
    return {key: sorted(value, key=lambda row: (row.path, row.line, row.issue))
            for key, value in sorted(groups.items())}


def path_mapping(rows: Sequence[DamageLine]) -> Dict[str, str]:
    """Fix-parent path -> frozen PR-head path, refusing any many-to-one ambiguity."""
    mapping: Dict[str, str] = {}
    reverse: Dict[str, str] = {}
    for row in rows:
        old = mapping.setdefault(row.origin_path, row.path)
        if old != row.path:
            raise ReplayError("ambiguous_path", f"{row.origin_path} maps to {old} and {row.path}")
        old_origin = reverse.setdefault(row.path, row.origin_path)
        if old_origin != row.origin_path:
            raise ReplayError("ambiguous_path", f"{row.path} comes from {old_origin} and {row.origin_path}")
    for source, target in mapping.items():
        _safe_relative_path(source)
        _safe_relative_path(target)
        if any(ch.isspace() for ch in source + target):
            raise ReplayError("unsupported_path", "version one does not rewrite whitespace-quoted patch paths")
    return dict(sorted(mapping.items()))


def _safe_relative_path(path: str) -> PurePosixPath:
    value = PurePosixPath(path)
    if not path or value.is_absolute() or ".." in value.parts or "\x00" in path:
        raise ReplayError("unsafe_path", path)
    return value


def _git(repo: Path, *args: str, ok: Sequence[int] = (0,)) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReplayError("git_failed", str(exc)) from exc
    if proc.returncode not in ok:
        detail = proc.stderr.decode("utf-8", "replace").strip() or f"exit {proc.returncode}"
        raise ReplayError("git_failed", detail)
    return proc


def _rewrite_patch(patch: bytes, mapping: Mapping[str, str]) -> bytes:
    if not patch.strip():
        raise ReplayError("empty_patch")
    for marker in CONTENT_OPERATION_MARKERS:
        if any(line.startswith(marker) for line in patch.splitlines()):
            raise ReplayError("non_content_operation", marker.decode("ascii", "replace").strip())

    out = []
    seen = set()
    for line in patch.splitlines(keepends=True):
        if line.startswith(b"diff --git a/"):
            text = line.decode("utf-8", "surrogateescape").rstrip("\r\n")
            prefix = "diff --git a/"
            rest = text[len(prefix):]
            marker = " b/"
            if marker not in rest:
                raise ReplayError("unsupported_patch_header", text)
            left, right = rest.split(marker, 1)
            if left != right or left not in mapping:
                raise ReplayError("unexpected_patch_path", f"{left} -> {right}")
            target = mapping[left]
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
            line = f"diff --git a/{target} b/{target}".encode("utf-8", "surrogateescape") + ending
            seen.add(left)
        elif line.startswith(b"--- a/") or line.startswith(b"+++ b/"):
            tag = line[:6]
            source = line[6:].rstrip(b"\r\n").decode("utf-8", "surrogateescape")
            if source not in mapping:
                raise ReplayError("unexpected_patch_path", source)
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
            line = tag + mapping[source].encode("utf-8", "surrogateescape") + ending
        out.append(line)
    if seen != set(mapping):
        missing = sorted(set(mapping) - seen)
        raise ReplayError("path_not_changed_by_fix", ", ".join(missing))
    return b"".join(out)


def build_fix_patch(repo: Path, key: ReplayKey, rows: Sequence[DamageLine]) -> tuple[str, bytes, Dict[str, str]]:
    mapping = path_mapping(rows)
    parent = _git(repo, "rev-parse", f"{key.fix}^").stdout.decode().strip()
    if not parent:
        raise ReplayError("missing_fix_parent", key.fix)
    raw = _git(repo, "diff", "--binary", "--full-index", "--no-renames", parent, key.fix, "--",
               *mapping.keys()).stdout
    return parent, _rewrite_patch(raw, mapping), mapping


def apply_fix_patch(repo: Path, key: ReplayKey, rows: Sequence[DamageLine],
                    head_files: Mapping[str, bytes]) -> AppliedFix:
    """Apply one restricted real-fix patch to supplied PR-head bytes, inside a temporary directory."""
    parent, patch, mapping = build_fix_patch(repo, key, rows)
    targets = tuple(sorted(mapping.values()))
    missing = [path for path in targets if path not in head_files]
    if missing:
        raise ReplayError("missing_pr_head_file", ", ".join(missing))

    with tempfile.TemporaryDirectory(prefix="s12-replay-") as raw_tmp:
        root = Path(raw_tmp)
        for path in targets:
            destination = root.joinpath(*_safe_relative_path(path).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(head_files[path])
        patch_file = root / "replay.patch"
        patch_file.write_bytes(patch)

        for check in (True, False):
            # Do not let a workstation-wide core.autocrlf setting rewrite every unchanged line.
            # Candidate bytes must differ only where the patch says they do.
            args = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                    "apply", "--whitespace=nowarn", "-p1"]
            if check:
                args.append("--check")
            args.append(str(patch_file))
            try:
                proc = subprocess.run(args, cwd=root, capture_output=True, timeout=120)
            except (OSError, subprocess.SubprocessError) as exc:
                raise ReplayError("patch_apply_failed", str(exc)) from exc
            if proc.returncode:
                detail = proc.stderr.decode("utf-8", "replace").strip() or f"exit {proc.returncode}"
                raise ReplayError("patch_check_failed" if check else "patch_apply_failed", detail)

        files = {path: root.joinpath(*PurePosixPath(path).parts).read_bytes() for path in targets}
    return AppliedFix(key=key, parent=parent, patch_sha256=hashlib.sha256(patch).hexdigest(),
                      paths=targets, files=files)


def git_numstat(before: bytes, after: bytes) -> tuple[int, int]:
    """Git's additions/deletions for two versions of one text file."""
    with tempfile.TemporaryDirectory(prefix="s12-numstat-") as raw_tmp:
        root = Path(raw_tmp)
        left, right = root / "before", root / "after"
        left.write_bytes(before)
        right.write_bytes(after)
        try:
            proc = subprocess.run(
                ["git", "diff", "--no-index", "--numstat", "--text", "--", str(left), str(right)],
                capture_output=True, timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReplayError("numstat_failed", str(exc)) from exc
        if proc.returncode not in (0, 1):
            raise ReplayError("numstat_failed", proc.stderr.decode("utf-8", "replace").strip())
        if proc.returncode == 0:
            return 0, 0
        fields = proc.stdout.decode("utf-8", "replace").splitlines()[0].split("\t", 2)
        if len(fields) < 2 or fields[0] == "-" or fields[1] == "-":
            raise ReplayError("binary_candidate")
        return int(fields[0]), int(fields[1])


def _code_subset(graph: Mapping) -> dict:
    keys = ("method", "ast", "tokens", *CODE_EDGE_TYPES)
    return {key: graph[key] for key in keys}


class CandidateGraphBuilder:
    """Rebuild code stores and final-diff features without modifying the stored graph or clone."""

    def __init__(self, graph: dict, clone: PRClone, parser: Optional[JavaParser] = None):
        self.graph = graph
        self.clone = clone
        self.parser = parser or JavaParser(strict=True)
        self.base = str((graph.get("build") or {}).get("base") or "")
        self.head = str((graph.get("build") or {}).get("head") or "")
        if not self.base or not self.head:
            raise ReplayError("missing_graph_anchors")

        file_store = graph["file"]
        self.paths = list(file_store.get("filenames") or [])
        self.old_paths = list(file_store.get("old_paths") or [""] * len(self.paths))
        self.statuses = list(file_store.get("status") or [])
        if not (len(self.paths) == len(self.old_paths) == len(self.statuses) == int(file_store["num_nodes"])):
            raise ReplayError("file_store_mismatch")

        file_x = np.asarray(file_store["x"], dtype=np.float32).reshape(len(self.paths), -1)
        self.base_files: Dict[str, Optional[bytes]] = {}
        self.head_files: Dict[str, Optional[bytes]] = {}
        self.original_counts: Dict[str, tuple[int, int]] = {}
        code_files = []
        self.original_nodes = {}
        for i, (path, old_path, status) in enumerate(zip(self.paths, self.old_paths, self.statuses)):
            base_path = old_path or path
            before = clone.file_at(self.base, base_path)
            after = clone.file_at(self.head, path)
            self.base_files[path], self.head_files[path] = before, after
            self.original_counts[path] = (int(round(float(file_x[i, 0]))), int(round(float(file_x[i, 1]))))
            if not path.endswith(".java"):
                continue
            nodes = code_nodes_for_file(before, after, path, status, flags_from_file_node(file_x[i]),
                                        self.parser, old_path=old_path or None)
            code_files.append((i, nodes))
            self.original_nodes[path] = nodes
        rebuilt = assemble_code_nodes(code_files)
        if graph_digest(rebuilt) != graph_digest(_code_subset(graph)):
            raise ReplayError("unedited_code_reproduction_failed")
        self._check_original_numbers()

    def _check_original_numbers(self) -> None:
        changed = [ChangedFile(path, status, *self.original_counts[path], old or None)
                   for path, status, old in zip(self.paths, self.statuses, self.old_paths)]
        pr_x = np.asarray(self.graph["pr"]["x"], dtype=np.float32).reshape(-1, 13)
        expected = pr_numbers(changed, int(round(float(pr_x[0, PR_FEATURE_COLUMNS["num_commits"]]))))
        for name, col in PR_FEATURE_COLUMNS.items():
            if not np.isclose(float(pr_x[0, col]), float(expected[name]), rtol=0.0, atol=1e-6):
                raise ReplayError("unedited_size_reproduction_failed",
                                  f"{name}: stored {pr_x[0, col]!r}, rebuilt {expected[name]!r}")

    def build(self, edited: Mapping[str, bytes], *, held_size: bool = False) -> dict:
        unknown = sorted(set(edited) - set(self.paths))
        if unknown:
            raise ReplayError("path_not_in_graph", ", ".join(unknown))
        non_java = sorted(path for path in edited if not path.endswith(".java"))
        if non_java:
            raise ReplayError("non_java_candidate", ", ".join(non_java))

        candidate = copy.deepcopy(self.graph)
        file_x = np.asarray(candidate["file"]["x"], dtype=np.float32).reshape(len(self.paths), -1)
        counts = dict(self.original_counts)
        code_files = []
        for i, (path, old_path, status) in enumerate(zip(self.paths, self.old_paths, self.statuses)):
            if not path.endswith(".java"):
                continue
            if path in edited:
                before, after = self.base_files[path], edited[path]
                if before is None or self.head_files[path] is None:
                    raise ReplayError("non_content_operation", path)
                nodes = code_nodes_for_file(before, after, path, status, flags_from_file_node(file_x[i]),
                                            self.parser, old_path=old_path or None)
                if not bool(nodes.info.get("parse_ok")):
                    raise ReplayError("candidate_parse_failed", path)
                counts[path] = git_numstat(before, after)
            else:
                nodes = self.original_nodes[path]
            code_files.append((i, nodes))

        for key, value in assemble_code_nodes(code_files).items():
            candidate[key] = value
        if not held_size:
            for i, path in enumerate(self.paths):
                file_x[i, 0], file_x[i, 1] = counts[path]
            candidate["file"]["x"] = file_x
            changed = [ChangedFile(path, status, *counts[path], old or None)
                       for path, status, old in zip(self.paths, self.statuses, self.old_paths)]
            pr_x = np.asarray(candidate["pr"]["x"], dtype=np.float32).reshape(-1, 13)
            values = pr_numbers(changed, int(round(float(pr_x[0, PR_FEATURE_COLUMNS["num_commits"]]))))
            for name, col in PR_FEATURE_COLUMNS.items():
                pr_x[0, col] = values[name]
            candidate["pr"]["x"] = pr_x
        return candidate


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--damage-table", type=Path, default=DAMAGE_TABLE)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--list-cohort", action="store_true",
                        help="print the fixed starting cohort only; do not apply patches or score")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    rows = load_damage_lines(args.damage_table)
    groups = replay_groups(rows)
    prs = {key.pr_number for key in groups}
    if args.list_cohort:
        print(f"{len(rows)} Java damaged-line rows; {len(prs)} test PRs; {len(groups)} PR/fix replays")
        return
    raise SystemExit("S12 full replay orchestration is not enabled yet; run --list-cohort for the frozen input audit.")


if __name__ == "__main__":
    main()
