"""Deterministic G1 undo and G2 mutation candidates for S12 localisation.

Candidates edit the frozen PR-head source only.  They do not inspect a later fix.  This module makes
and validates one-statement edits; the engine's greedy scoring and three-statement budget live in the
orchestrator so the same candidate graphs can be scored by any frozen seed.
"""

from __future__ import annotations

import base64
import hashlib
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence

import numpy as np

from common import REPO
from s12_controls import FILE_SCOPE, Mutation, Scope, Unit, _nearest_unit, _scope, mutation_units
from s12_replay import ReplayError

BUILDING = REPO / "HeterogeneousGraphBuilding"
if str(BUILDING) not in sys.path:
    sys.path.insert(0, str(BUILDING))

from ast_pipeline.diff import EditAction, diff_trees  # noqa: E402
from ast_pipeline.parse import JavaParser, iter_named  # noqa: E402
from graph_schema import METHOD_COLUMNS  # noqa: E402

EDITABLE_UNITS = frozenset({"local_variable_declaration", "field_declaration", "constant_declaration"})


@dataclass(frozen=True)
class CandidateEdit:
    generator: str
    candidate_id: str
    mutation: Mutation
    start_line: int
    end_line: int

    @property
    def path(self) -> str:
        return self.mutation.unit.path

    @property
    def scope(self) -> Scope:
        return Scope(self.path, self.mutation.unit.scope)


@dataclass(frozen=True)
class SearchResult:
    cleared: bool
    selected: tuple[CandidateEdit, ...]
    probabilities: tuple[float, ...]
    files: Dict[str, bytes]
    model_calls: int
    candidates_considered: int
    invalid_candidates: int
    reason: str


def candidate_record(candidate: CandidateEdit) -> dict:
    """JSON-safe, byte-exact representation used by the frozen G3 cache."""
    mutation = candidate.mutation
    unit = mutation.unit
    return {
        "generator": candidate.generator,
        "candidate_id": candidate.candidate_id,
        "path": unit.path,
        "scope": unit.scope,
        "unit_start_byte": unit.start_byte,
        "unit_end_byte": unit.end_byte,
        "unit_kind": unit.kind,
        "start_byte": mutation.start_byte,
        "end_byte": mutation.end_byte,
        "original_b64": base64.b64encode(mutation.original).decode("ascii"),
        "replacement_b64": base64.b64encode(mutation.replacement).decode("ascii"),
        "start_line": candidate.start_line,
        "end_line": candidate.end_line,
    }


def candidate_from_record(row: Mapping) -> CandidateEdit:
    """Restore a candidate while refusing a cache whose id does not match its bytes."""
    unit = Unit(str(row["path"]), str(row["scope"]), int(row["unit_start_byte"]),
                int(row["unit_end_byte"]), str(row["unit_kind"]))
    mutation = Mutation(unit, int(row["start_byte"]), int(row["end_byte"]),
                        base64.b64decode(row["original_b64"], validate=True),
                        base64.b64decode(row["replacement_b64"], validate=True))
    candidate = CandidateEdit(str(row["generator"]), str(row["candidate_id"]), mutation,
                              int(row["start_line"]), int(row["end_line"]))
    expected = _candidate(candidate.generator, mutation, b"", line=candidate.start_line).candidate_id
    if expected != candidate.candidate_id:
        raise ReplayError("candidate_cache_digest_mismatch", candidate.candidate_id)
    return candidate


def _editable(node) -> bool:
    return node is not None and (node.type.endswith("_statement") or node.type in EDITABLE_UNITS)


def _line_range(source: bytes, start: int, end: int) -> tuple[int, int]:
    first = source.count(b"\n", 0, start) + 1
    last_byte = max(start, end - 1)
    last = source.count(b"\n", 0, last_byte) + 1
    return first, max(first, last)


def _candidate(generator: str, mutation: Mutation, source: bytes, *, line: int | None = None) -> CandidateEdit:
    start, end = _line_range(source, mutation.start_byte, mutation.end_byte)
    if line is not None:
        start = end = int(line)
    digest = hashlib.sha256()
    for value in (generator, mutation.unit.path, mutation.unit.scope, mutation.start_byte, mutation.end_byte,
                  mutation.original, mutation.replacement):
        data = value if isinstance(value, bytes) else str(value).encode("utf-8")
        digest.update(data + b"\0")
    return CandidateEdit(generator, digest.hexdigest(), mutation, start, end)


def _indent_at(source: bytes, position: int) -> bytes:
    start = source.rfind(b"\n", 0, position) + 1
    prefix = source[start:position]
    return prefix if not prefix.strip() else b""


def _mapped_in_subtree(node, before_at: Mapping[int, int], inverse: Mapping[int, int]) -> list[int]:
    return [inverse[index] for child in iter_named(node)
            if (index := before_at.get(child.id)) is not None and index in inverse]


def _restore_anchor(before_unit, before, after, before_at: Mapping[int, int], inverse: Mapping[int, int],
                    after_nodes: Sequence) -> tuple[int, bytes, int] | None:
    """Insertion byte, bytes and head line for a deleted statement-level unit."""
    parent = before_unit.parent
    if parent is None:
        return None
    siblings = [child for child in parent.children if child.is_named]
    try:
        position = next(i for i, child in enumerate(siblings) if child.id == before_unit.id)
    except StopIteration:
        return None
    text = before.source[before_unit.start_byte:before_unit.end_byte]

    for sibling in siblings[position + 1:]:
        mapped = _mapped_in_subtree(sibling, before_at, inverse)
        if mapped:
            anchor = after_nodes[min(mapped)].start_byte
            indent = _indent_at(after.source, anchor)
            line = after.source.count(b"\n", 0, anchor) + 1
            return anchor, text + b"\n" + indent, line
    for sibling in reversed(siblings[:position]):
        mapped = _mapped_in_subtree(sibling, before_at, inverse)
        if mapped:
            anchor = after_nodes[max(mapped)].end_byte
            indent = before.source[before.source.rfind(b"\n", 0, before_unit.start_byte) + 1:before_unit.start_byte]
            line = after.source.count(b"\n", 0, anchor) + 1
            return anchor, b"\n" + indent + text, line

    parent_index = before_at.get(parent.id)
    if parent_index is not None and parent_index in inverse:
        after_parent = after_nodes[inverse[parent_index]]
        anchor = after.source.rfind(b"}", after_parent.start_byte, after_parent.end_byte)
        if anchor < 0:
            anchor = after_parent.end_byte
        indent = _indent_at(after.source, anchor)
        line = after.source.count(b"\n", 0, anchor) + 1
        return anchor, text + b"\n" + indent, line
    return None


def apply_edits(head_files: Mapping[str, bytes], edits: Sequence[CandidateEdit]) -> Dict[str, bytes]:
    """Apply non-overlapping edits, whose offsets all refer to the same frozen head files."""
    by_path: Dict[str, list[Mutation]] = {}
    used_units = set()
    for edit in edits:
        mutation = edit.mutation
        unit_key = (mutation.unit.path, mutation.unit.start_byte, mutation.unit.end_byte)
        if unit_key in used_units:
            raise ReplayError("overlapping_candidate_edits", mutation.unit.path)
        used_units.add(unit_key)
        by_path.setdefault(mutation.unit.path, []).append(mutation)

    out: Dict[str, bytes] = {}
    for path, mutations in by_path.items():
        source = head_files[path]
        occupied: list[tuple[int, int]] = []
        for mutation in sorted(mutations, key=lambda row: (row.start_byte, row.end_byte), reverse=True):
            interval = (mutation.start_byte, mutation.end_byte)
            if any((interval[0] < end and start < interval[1]) or
                   (interval[0] == interval[1] == start == end) for start, end in occupied):
                raise ReplayError("overlapping_candidate_edits", path)
            if source[mutation.start_byte:mutation.end_byte] != mutation.original:
                raise ReplayError("candidate_source_mismatch", path)
            source = source[:mutation.start_byte] + mutation.replacement + source[mutation.end_byte:]
            occupied.append(interval)
        out[path] = source
    return out


def compatible(selected: Sequence[CandidateEdit], candidate: CandidateEdit) -> bool:
    a = candidate.mutation
    for edit in selected:
        b = edit.mutation
        if a.unit.path != b.unit.path:
            continue
        if (a.unit.start_byte, a.unit.end_byte) == (b.unit.start_byte, b.unit.end_byte):
            return False
        if (a.start_byte < b.end_byte and b.start_byte < a.end_byte) or (
                a.start_byte == a.end_byte == b.start_byte == b.end_byte):
            return False
    return True


def _valid_candidate(head_files: Mapping[str, bytes], candidate: CandidateEdit, parser: JavaParser) -> bool:
    try:
        files = apply_edits(head_files, [candidate])
    except ReplayError:
        return False
    parsed = parser.parse(files[candidate.path], candidate.path)
    return parsed is not None and parsed.parse_ok


def undo_candidates(base_files: Mapping[str, Optional[bytes]], head_files: Mapping[str, bytes],
                    parser: Optional[JavaParser] = None) -> list[CandidateEdit]:
    """G1: undo an inserted/updated unit or restore one deleted unit."""
    parser = parser or JavaParser(strict=True)
    candidates: Dict[str, CandidateEdit] = {}
    for path in sorted(head_files):
        if not path.endswith(".java"):
            continue
        after = parser.parse(head_files[path], path)
        before_source = base_files.get(path)
        before = parser.parse(before_source, path) if before_source is not None else None
        if after is None or not after.parse_ok or (before is not None and not before.parse_ok):
            continue
        diff = diff_trees(before, after, path)
        after_nodes = list(iter_named(after.root))
        before_nodes = list(iter_named(before.root)) if before is not None else []
        after_at = {node.id: index for index, node in enumerate(after_nodes)}
        before_at = {node.id: index for index, node in enumerate(before_nodes)}
        inverse = {before_index: after_index for after_index, before_index in diff.mapping.items()}

        def replace(after_unit, before_unit=None):
            if not _editable(after_unit):
                return
            scope = _scope(after, after_unit)
            unit = Unit(path, scope, after_unit.start_byte, after_unit.end_byte, after_unit.type)
            original = after.source[after_unit.start_byte:after_unit.end_byte]
            replacement = (before.source[before_unit.start_byte:before_unit.end_byte]
                           if before_unit is not None else b";")
            if replacement == original:
                return
            edit = _candidate("G1", Mutation(unit, unit.start_byte, unit.end_byte, original, replacement),
                              after.source)
            candidates.setdefault(edit.candidate_id, edit)

        seen_after = set()
        for index, action in diff.action_after.items():
            if action is EditAction.UNCHANGED:
                continue
            unit = _nearest_unit(after_nodes[index])
            if not _editable(unit) or unit.id in seen_after:
                continue
            seen_after.add(unit.id)
            unit_index = after_at[unit.id]
            before_index = diff.mapping.get(unit_index)
            replace(unit, before_nodes[before_index] if before_index is not None else None)

        seen_before = set()
        for index, action in diff.action_before.items():
            if action is EditAction.UNCHANGED:
                continue
            unit = _nearest_unit(before_nodes[index])
            if not _editable(unit) or unit.id in seen_before:
                continue
            seen_before.add(unit.id)
            unit_index = before_at[unit.id]
            after_index = inverse.get(unit_index)
            if after_index is not None:
                replace(after_nodes[after_index], unit)
                continue
            anchor = _restore_anchor(unit, before, after, before_at, inverse, after_nodes)
            if anchor is None:
                continue
            position, replacement, line = anchor
            scope = _scope(before, unit)
            candidate_unit = Unit(path, scope, position, position, unit.type)
            edit = _candidate("G1", Mutation(candidate_unit, position, position, b"", replacement),
                              after.source, line=line)
            candidates.setdefault(edit.candidate_id, edit)

    return [candidate for candidate in sorted(candidates.values(), key=lambda row: row.candidate_id)
            if _valid_candidate(head_files, candidate, parser)]


def changed_scopes(graph: Mapping) -> set[Scope]:
    paths = [str(path).replace("\\", "/") for path in graph["file"].get("filenames", [])]
    x = np.asarray(graph["method"]["x"], dtype=float).reshape(int(graph["method"]["num_nodes"]), -1)
    files = np.asarray(graph["method"]["file_index"], dtype=int).reshape(-1)
    names = list(graph["method"].get("names", []))
    change_columns = [METHOD_COLUMNS.index(f"n_{name}") for name in ("inserted", "deleted", "updated", "moved")]
    file_scope = METHOD_COLUMNS.index("is_file_scope")
    out = set()
    for index in range(len(x)):
        file_index = int(files[index])
        if not (0 <= file_index < len(paths)) or float(x[index, change_columns].sum()) <= 0:
            continue
        signature = FILE_SCOPE if bool(round(float(x[index, file_scope]))) else str(names[index])
        out.add(Scope(paths[file_index], signature))
    return out


def mutation_candidates(head_files: Mapping[str, bytes], allowed_scopes: Optional[set[Scope]] = None,
                        parser: Optional[JavaParser] = None) -> list[CandidateEdit]:
    """G2: every fixed operator/literal mutation in a changed method or file scope."""
    parser = parser or JavaParser(strict=True)
    candidates: Dict[str, CandidateEdit] = {}
    for path in sorted(head_files):
        if not path.endswith(".java"):
            continue
        by_scope = mutation_units(path, head_files[path], parser)
        for scope, by_unit in by_scope.items():
            if allowed_scopes is not None and scope not in allowed_scopes:
                continue
            for mutations in by_unit.values():
                for mutation in mutations:
                    if mutation.replacement == b";":
                        continue
                    edit = _candidate("G2", mutation, head_files[path])
                    candidates.setdefault(edit.candidate_id, edit)
    return [candidate for candidate in sorted(candidates.values(), key=lambda row: row.candidate_id)
            if _valid_candidate(head_files, candidate, parser)]


def greedy_search(head_files: Mapping[str, bytes], tiers: Sequence[tuple[str, Sequence[CandidateEdit]]],
                  scorer: Callable[[Sequence[Dict[str, bytes]]], Sequence[Optional[float]]], *,
                  original_prob: float, threshold: float, max_edits: int = 3,
                  min_improvement: float = 1e-12) -> SearchResult:
    """Run the fixed tiered search with a caller-supplied frozen-model scorer.

    Every edit offset refers to ``head_files``.  The scorer receives complete edited-file mappings
    for compatible extensions and returns a probability or ``None`` for an invalid rebuild.
    """
    selected: list[CandidateEdit] = []
    probabilities: list[float] = []
    current = float(original_prob)
    current_files: Dict[str, bytes] = {}
    model_calls = considered = invalid = 0
    tier_index = 0
    any_candidate = False

    while len(selected) < max_edits:
        accepted = False
        while tier_index < len(tiers):
            _, candidates = tiers[tier_index]
            extensions = [candidate for candidate in candidates
                          if candidate not in selected and compatible(selected, candidate)]
            if not extensions:
                tier_index += 1
                continue
            any_candidate = True
            files = []
            usable = []
            for candidate in extensions:
                try:
                    files.append(apply_edits(head_files, [*selected, candidate]))
                    usable.append(candidate)
                except ReplayError:
                    invalid += 1
            if not usable:
                tier_index += 1
                continue
            values = list(scorer(files))
            if len(values) != len(usable):
                raise ValueError(f"scorer returned {len(values)} values for {len(usable)} candidates")
            considered += len(usable)
            model_calls += sum(value is not None and math.isfinite(float(value)) for value in values)
            valid = [(float(value), candidate, edited) for value, candidate, edited in zip(values, usable, files)
                     if value is not None and math.isfinite(float(value))]
            invalid += len(usable) - len(valid)
            if not valid:
                tier_index += 1
                continue
            best_prob, best, best_files = min(valid, key=lambda row: (row[0], row[1].candidate_id))
            if best_prob < threshold:
                selected.append(best)
                probabilities.append(best_prob)
                return SearchResult(True, tuple(selected), tuple(probabilities), best_files, model_calls,
                                    considered, invalid, "cleared")
            if best_prob < current - min_improvement:
                selected.append(best)
                probabilities.append(best_prob)
                current, current_files = best_prob, best_files
                tier_index = 0
                accepted = True
                break
            tier_index += 1
        if not accepted:
            reason = "no_candidates" if not any_candidate else "no_improving_candidate"
            return SearchResult(False, tuple(selected), tuple(probabilities), current_files, model_calls,
                                considered, invalid, reason)
    return SearchResult(False, tuple(selected), tuple(probabilities), current_files, model_calls,
                        considered, invalid, "budget_exhausted")
