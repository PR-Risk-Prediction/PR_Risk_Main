"""Deterministic statement-level random controls for S12 real-fix replay."""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple

import numpy as np

from common import REPO
from s12_replay import ReplayError, ReplayKey

BUILDING = REPO / "HeterogeneousGraphBuilding"
if str(BUILDING) not in sys.path:
    sys.path.insert(0, str(BUILDING))

from ast_pipeline.diff import COMMENT_KINDS, EditAction, diff_trees  # noqa: E402
from ast_pipeline.parse import JavaParser, ParsedFile, iter_named  # noqa: E402

FILE_SCOPE = "<file>"
UNIT_TYPES = frozenset({
    "local_variable_declaration",
    "field_declaration",
    "constant_declaration",
    "method_declaration",
    "constructor_declaration",
    "compact_constructor_declaration",
})
OPERATOR_ALTERNATIVES = {
    b"==": (b"!=",),
    b"!=": (b"==",),
    b"<": (b"<=", b">="),
    b"<=": (b"<", b">"),
    b">": (b">=", b"<="),
    b">=": (b">", b"<"),
    b"&&": (b"||",),
    b"||": (b"&&",),
    b"+": (b"-",),
    b"-": (b"+",),
    b"*": (b"/", b"%"),
    b"/": (b"*", b"%"),
    b"%": (b"*", b"/"),
}
INTEGER = re.compile(rb"^(?P<number>[0-9][0-9_]*)(?P<suffix>[lL]?)$")


@dataclass(frozen=True, order=True)
class Scope:
    path: str
    signature: str


@dataclass(frozen=True, order=True)
class Unit:
    path: str
    scope: str
    start_byte: int
    end_byte: int
    kind: str


@dataclass(frozen=True, order=True)
class Mutation:
    unit: Unit
    start_byte: int
    end_byte: int
    original: bytes
    replacement: bytes


@dataclass(frozen=True)
class RandomControl:
    index: int
    attempt: int
    digest: str
    files: Dict[str, bytes]
    mutations: Tuple[Mutation, ...]


def _is_unit(node) -> bool:
    return node.type.endswith("_statement") or node.type in UNIT_TYPES


def _nearest_unit(node):
    current = node
    while current is not None:
        if _is_unit(current):
            return current
        current = current.parent
    return None


def _scope(parsed: ParsedFile, node) -> str:
    matches = []
    for method in parsed.methods():
        if method.is_file_scope:
            continue
        span = method.span
        if span.start_byte <= node.start_byte and node.end_byte <= span.end_byte:
            matches.append(method)
    if not matches:
        return FILE_SCOPE
    return min(matches, key=lambda method: method.span.end_byte - method.span.start_byte).signature


def _nodes(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _profile_one(path: str, before: ParsedFile, after: ParsedFile) -> Dict[Scope, int]:
    diff = diff_trees(before, after, path)
    before_nodes = list(iter_named(before.root))
    after_nodes = list(iter_named(after.root))
    before_at = {node.id: i for i, node in enumerate(before_nodes)}
    after_at = {node.id: i for i, node in enumerate(after_nodes)}
    before_signatures = {method.signature for method in before.methods() if not method.is_file_scope}
    units: Dict[tuple[str, int], Scope] = {}

    for index, action in diff.action_after.items():
        node = after_nodes[index]
        if action is EditAction.UNCHANGED or node.type in COMMENT_KINDS:
            continue
        unit = _nearest_unit(node)
        if unit is None or unit.id not in after_at:
            continue
        unit_index = after_at[unit.id]
        before_index = diff.mapping.get(unit_index)
        if before_index is not None:
            key = ("before", before_index)
            scope = _scope(before, before_nodes[before_index])
        else:
            key = ("after", unit_index)
            after_scope = _scope(after, unit)
            scope = after_scope if after_scope in before_signatures else FILE_SCOPE
        units[key] = Scope(path, scope)

    for index, action in diff.action_before.items():
        node = before_nodes[index]
        if action is EditAction.UNCHANGED or node.type in COMMENT_KINDS:
            continue
        unit = _nearest_unit(node)
        if unit is None or unit.id not in before_at:
            continue
        unit_index = before_at[unit.id]
        units[("before", unit_index)] = Scope(path, _scope(before, unit))

    counts: Dict[Scope, int] = {}
    for scope in units.values():
        counts[scope] = counts.get(scope, 0) + 1
    return counts


def replay_profile(head_files: Mapping[str, bytes], fixed_files: Mapping[str, bytes],
                   parser: Optional[JavaParser] = None) -> Dict[Scope, int]:
    parser = parser or JavaParser(strict=True)
    counts: Dict[Scope, int] = {}
    for path in sorted(fixed_files):
        if path not in head_files:
            raise ReplayError("missing_pr_head_file", path)
        before = parser.parse(head_files[path], path)
        after = parser.parse(fixed_files[path], path)
        if before is None or after is None or not before.parse_ok or not after.parse_ok:
            raise ReplayError("candidate_parse_failed", path)
        for scope, count in _profile_one(path, before, after).items():
            counts[scope] = counts.get(scope, 0) + count
    if not counts:
        raise ReplayError("no_statement_units")
    return dict(sorted(counts.items()))


def _integer_alternatives(token: bytes) -> Tuple[bytes, ...]:
    match = INTEGER.match(token)
    if not match:
        return ()
    value = int(match.group("number").replace(b"_", b""))
    suffix = match.group("suffix")
    alternatives = [1 if value == 0 else 0, value + 1]
    return tuple(str(other).encode() + suffix for other in dict.fromkeys(alternatives) if other != value)


def _alternatives(node, source: bytes) -> Tuple[bytes, ...]:
    token = source[node.start_byte:node.end_byte]
    if token in OPERATOR_ALTERNATIVES:
        return OPERATOR_ALTERNATIVES[token]
    if token == b"true":
        return (b"false",)
    if token == b"false":
        return (b"true",)
    if node.type == "string_literal":
        return (b'"x"',) if token == b'""' else (b'""',)
    return _integer_alternatives(token)


def mutation_units(path: str, source: bytes, parser: Optional[JavaParser] = None) -> Dict[Scope, Dict[Unit, list[Mutation]]]:
    parser = parser or JavaParser(strict=True)
    parsed = parser.parse(source, path)
    if parsed is None or not parsed.parse_ok:
        raise ReplayError("candidate_parse_failed", path)
    out: Dict[Scope, Dict[Unit, list[Mutation]]] = {}
    for node in _nodes(parsed.root):
        unit_node = _nearest_unit(node)
        if unit_node is None:
            continue
        scope = Scope(path, _scope(parsed, node))
        unit = Unit(path, scope.signature, unit_node.start_byte, unit_node.end_byte, unit_node.type)
        # G0 may remove/neutralise one statement, as G1 may undo an added one. A bare empty statement
        # parses in a method or class body and gives short methods a matched control even when they
        # contain no mutable operator or literal. Method declarations themselves are never erased.
        if node.id == unit_node.id and (node.type.endswith("_statement") or node.type in {
                "local_variable_declaration", "field_declaration", "constant_declaration"}):
            original = source[node.start_byte:node.end_byte]
            if original.strip() != b";":
                out.setdefault(scope, {}).setdefault(unit, []).append(
                    Mutation(unit, node.start_byte, node.end_byte, original, b";"))
        alternatives = _alternatives(node, source)
        if not alternatives:
            continue
        rows = out.setdefault(scope, {}).setdefault(unit, [])
        original = source[node.start_byte:node.end_byte]
        rows.extend(Mutation(unit, node.start_byte, node.end_byte, original, replacement)
                    for replacement in alternatives if replacement != original)
    for by_unit in out.values():
        for unit, rows in by_unit.items():
            by_unit[unit] = sorted(set(rows))
    return out


def _seed(key: ReplayKey, control: int, attempt: int) -> int:
    text = f"{key.pr_number}\0{key.fix}\0{control}\0{attempt}".encode()
    return int.from_bytes(hashlib.sha256(text).digest()[:8], "big")


def _apply(head_files: Mapping[str, bytes], mutations: Sequence[Mutation]) -> Dict[str, bytes]:
    out = {}
    by_path: Dict[str, list[Mutation]] = {}
    for mutation in mutations:
        by_path.setdefault(mutation.unit.path, []).append(mutation)
    for path, rows in by_path.items():
        source = head_files[path]
        for mutation in sorted(rows, key=lambda row: row.start_byte, reverse=True):
            if source[mutation.start_byte:mutation.end_byte] != mutation.original:
                raise ReplayError("overlapping_random_mutations", path)
            source = source[:mutation.start_byte] + mutation.replacement + source[mutation.end_byte:]
        out[path] = source
    return out


def random_controls(key: ReplayKey, head_files: Mapping[str, bytes], fixed_files: Mapping[str, bytes],
                    *, count: int = 5, max_attempts: int = 100,
                    parser: Optional[JavaParser] = None) -> tuple[Dict[Scope, int], list[RandomControl]]:
    parser = parser or JavaParser(strict=True)
    profile = replay_profile(head_files, fixed_files, parser)
    eligible: Dict[Scope, Dict[Unit, list[Mutation]]] = {}
    for scope in profile:
        if scope.path not in head_files:
            raise ReplayError("missing_pr_head_file", scope.path)
        eligible.update({k: v for k, v in mutation_units(scope.path, head_files[scope.path], parser).items()
                         if k in profile})
    for scope, needed in profile.items():
        available = len(eligible.get(scope, {}))
        if available < needed:
            raise ReplayError("insufficient_random_units", f"{scope.path}:{scope.signature} needs {needed}, has {available}")

    controls: list[RandomControl] = []
    seen = set()
    for index in range(count):
        made = None
        for attempt in range(max_attempts):
            rng = np.random.default_rng(_seed(key, index, attempt))
            chosen: list[Mutation] = []
            for scope, needed in profile.items():
                units = sorted(eligible[scope])
                selected = rng.choice(len(units), size=needed, replace=False)
                for position in sorted(int(i) for i in np.atleast_1d(selected)):
                    options = eligible[scope][units[position]]
                    chosen.append(options[int(rng.integers(len(options)))])
            try:
                files = _apply(head_files, chosen)
            except ReplayError as exc:
                if exc.reason == "overlapping_random_mutations":
                    continue
                raise
            digest = hashlib.sha256()
            for path in sorted(files):
                digest.update(path.encode() + b"\0" + files[path] + b"\0")
                parsed = parser.parse(files[path], path)
                if parsed is None or not parsed.parse_ok:
                    break
            else:
                value = digest.hexdigest()
                if value not in seen:
                    made = RandomControl(index, attempt, value, files, tuple(sorted(chosen)))
                    seen.add(value)
                    break
        if made is None:
            raise ReplayError("duplicate_random_controls", f"made {len(controls)} of {count}")
        controls.append(made)
    return profile, controls
