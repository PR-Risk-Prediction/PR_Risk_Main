"""
Keep the changed region of a syntax tree, plus enough structure to read it.

The rule is: for every method that changed, retain the changed nodes, their
ancestors up to the method declaration, and their descendants.

Ancestors give the change its context, so the report can name the method that
contains it. Descendants mean an inserted `if` arrives with the condition and
body it introduced, rather than as a bare node with nothing underneath.

**Pruning is deterministic on purpose.** The reference study prunes with Louvain
community detection, which is stochastic, so the same pull request would produce
a different graph on different runs and the explanation-stability experiments
would end up measuring graph variance rather than explainer variance. See
docs/EXTENDING_THE_GNN.md section 5.4.1.

There is no size cap. The distribution of retained node counts is reported
first, and the tail is handled by batching on a node budget rather than by
truncating trees and breaking the line-level explanation. See section 5.4.2.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .diff import DiffResult, EditAction
from .parse import METHOD_KINDS, MethodDecl, ParsedFile, Span, iter_named, span_of

logger = logging.getLogger(__name__)


# Kept as plain strings rather than an Enum so the value serialises straight
# into the graph dict with no conversion step.
CHANGE_ADDED = "added"
CHANGE_MODIFIED = "modified"
CHANGE_DELETED = "deleted"
CHANGE_RENAMED = "renamed"


@dataclass
class RetainedNode:
    """One node that survived pruning, on whichever side it exists."""

    kind: str
    action: EditAction
    after_index: Optional[int]
    before_index: Optional[int]
    after_span: Optional[Span]
    before_span: Optional[Span]
    depth: int
    n_children: int
    sibling_index: int
    subtree_size: int
    is_leaf: bool
    # parent, in the retained set's own index space. -1 for a subtree root.
    parent: int = -1

    @property
    def primary_span(self) -> Span:
        """The span to address this node by. Deleted nodes only have a before."""
        return self.after_span or self.before_span


@dataclass
class PrunedMethod:
    """One changed method and the subtree kept for it."""

    name: str
    change_kind: str
    parse_ok: bool
    is_file_scope: bool
    after_method: Optional[MethodDecl]
    before_method: Optional[MethodDecl]
    nodes: List[RetainedNode] = field(default_factory=list)
    n_inserted: int = 0
    n_deleted: int = 0
    n_updated: int = 0
    n_moved: int = 0
    n_unchanged: int = 0

    @property
    def subtree_size(self) -> int:
        return len(self.nodes)

    @property
    def span(self) -> Optional[Span]:
        if self.after_method is not None:
            return self.after_method.span
        if self.before_method is not None:
            return self.before_method.span
        return None

    def summary(self) -> Dict[str, int]:
        return {
            "n_inserted": self.n_inserted,
            "n_deleted": self.n_deleted,
            "n_updated": self.n_updated,
            "n_moved": self.n_moved,
            "n_unchanged": self.n_unchanged,
            "subtree_size": self.subtree_size,
        }


@dataclass
class PrunedFile:
    """Everything kept for one changed file."""

    path: str
    methods: List[PrunedMethod] = field(default_factory=list)
    parse_ok: bool = True

    @property
    def total_nodes(self) -> int:
        return sum(m.subtree_size for m in self.methods)

    @property
    def changed_methods(self) -> int:
        return len(self.methods)


def _ancestors_within(node, stop_node) -> List:
    """Walk up from ``node`` to ``stop_node`` inclusive."""
    chain = []
    current = node
    while current is not None:
        chain.append(current)
        if current.id == stop_node.id:
            break
        current = current.parent
    return chain


def _owner_of(node, methods: Sequence[MethodDecl]) -> MethodDecl:
    """Smallest method whose byte span contains ``node``, else the file scope."""
    best: Optional[MethodDecl] = None
    for method in methods:
        if method.is_file_scope:
            continue
        if (
            method.span.start_byte <= node.start_byte
            and node.end_byte <= method.span.end_byte
        ):
            if best is None or (
                method.span.end_byte - method.span.start_byte
                < best.span.end_byte - best.span.start_byte
            ):
                best = method
    return best if best is not None else methods[-1]


def prune_file(diff: DiffResult) -> PrunedFile:
    """
    Turn a diff into the set of method and ast nodes worth keeping.

    Changed nodes are grouped by the method that contains them. A change with no
    enclosing method, a field declaration or an import for example, attaches to
    the synthetic file scope rather than being dropped.
    """
    after = diff.after
    before = diff.before
    out = PrunedFile(
        path=diff.path,
        parse_ok=(after.parse_ok if after is not None else True)
        and (before.parse_ok if before is not None else True),
    )

    after_nodes = list(iter_named(after.root)) if after is not None else []
    before_nodes = list(iter_named(before.root)) if before is not None else []
    after_methods = after.methods() if after is not None else []
    before_methods = before.methods() if before is not None else []

    after_at = _build_index(after_nodes)
    before_at = _build_index(before_nodes)

    # after index -> before index, and the reverse for deleted-node lookup
    reverse = {b: a for a, b in diff.mapping.items()}

    # ---------------------------------------------------------------- group
    # method key -> (after method, before method, retained after idx, retained before idx)
    buckets: Dict[str, Dict] = {}

    def bucket_for(
        method_after: Optional[MethodDecl], method_before: Optional[MethodDecl]
    ) -> Dict:
        name = (
            method_after.name
            if method_after is not None
            else method_before.name  # type: ignore[union-attr]
        )
        entry = buckets.get(name)
        if entry is None:
            entry = {
                "after": method_after,
                "before": method_before,
                "after_idx": set(),
                "before_idx": set(),
            }
            buckets[name] = entry
        else:
            entry["after"] = entry["after"] or method_after
            entry["before"] = entry["before"] or method_before
        return entry

    # after-side changes: inserted, updated, moved
    for index, action in diff.action_after.items():
        if action is EditAction.UNCHANGED:
            continue
        node = after_nodes[index]
        method_after = _owner_of(node, after_methods) if after_methods else None
        method_before = None
        mapped = diff.mapping.get(index)
        if mapped is not None and before_methods:
            method_before = _owner_of(before_nodes[mapped], before_methods)
        elif method_after is not None and before_methods:
            # An inserted node has no counterpart, so the mapping cannot say
            # which before-side method it belongs to. Fall back to the name.
            # Without this, a method that only gained statements looks new.
            method_before = next(
                (m for m in before_methods if m.name == method_after.name), None
            )
        entry = bucket_for(method_after, method_before)

        stop = method_after.node if method_after is not None else after.root
        for ancestor in _ancestors_within(node, stop):
            ai = after_at.get(ancestor.id)
            if ai is not None:
                entry["after_idx"].add(ai)
        for descendant in iter_named(node):
            di = after_at.get(descendant.id)
            if di is not None:
                entry["after_idx"].add(di)

    # before-side deletions, which have no after-side counterpart at all
    for index, action in diff.action_before.items():
        if action is not EditAction.DELETED:
            continue
        node = before_nodes[index]
        method_before = _owner_of(node, before_methods) if before_methods else None
        method_after = None
        if method_before is not None and after_methods:
            # if the containing method survived, attach the deletion to it
            for candidate in after_methods:
                if candidate.name == method_before.name:
                    method_after = candidate
                    break
        entry = bucket_for(method_after, method_before)

        stop = method_before.node if method_before is not None else before.root
        for ancestor in _ancestors_within(node, stop):
            bi = before_at.get(ancestor.id)
            if bi is not None:
                entry["before_idx"].add(bi)
        for descendant in iter_named(node):
            di = before_at.get(descendant.id)
            if di is not None:
                entry["before_idx"].add(di)

    # ---------------------------------------------------------------- emit
    for name, entry in buckets.items():
        method = PrunedMethod(
            name=name,
            change_kind=_change_kind(entry),
            parse_ok=out.parse_ok,
            is_file_scope=bool(
                (entry["after"] is not None and entry["after"].is_file_scope)
                or (entry["before"] is not None and entry["before"].is_file_scope)
            ),
            after_method=entry["after"],
            before_method=entry["before"],
        )

        local: Dict[Tuple[str, int], int] = {}

        for ai in sorted(entry["after_idx"]):
            node = after_nodes[ai]
            bi = diff.mapping.get(ai)
            action = diff.action_after.get(ai, EditAction.UNCHANGED)
            local[("after", ai)] = len(method.nodes)
            method.nodes.append(
                RetainedNode(
                    kind=node.type,
                    action=action,
                    after_index=ai,
                    before_index=bi,
                    after_span=span_of(node),
                    before_span=span_of(before_nodes[bi]) if bi is not None else None,
                    depth=_depth(node),
                    n_children=sum(1 for c in node.children if c.is_named),
                    sibling_index=_sibling_index(node),
                    subtree_size=sum(1 for _ in iter_named(node)),
                    is_leaf=node.child_count == 0,
                )
            )

        for bi in sorted(entry["before_idx"]):
            if bi in reverse:
                continue  # already emitted from the after side
            node = before_nodes[bi]
            local[("before", bi)] = len(method.nodes)
            method.nodes.append(
                RetainedNode(
                    kind=node.type,
                    action=diff.action_before.get(bi, EditAction.DELETED),
                    after_index=None,
                    before_index=bi,
                    after_span=None,
                    before_span=span_of(node),
                    depth=_depth(node),
                    n_children=sum(1 for c in node.children if c.is_named),
                    sibling_index=_sibling_index(node),
                    subtree_size=sum(1 for _ in iter_named(node)),
                    is_leaf=node.child_count == 0,
                )
            )

        _link_parents(method, local, after_nodes, before_nodes, after_at, before_at)

        for retained in method.nodes:
            if retained.action is EditAction.INSERTED:
                method.n_inserted += 1
            elif retained.action is EditAction.DELETED:
                method.n_deleted += 1
            elif retained.action is EditAction.UPDATED:
                method.n_updated += 1
            elif retained.action is EditAction.MOVED:
                method.n_moved += 1
            else:
                method.n_unchanged += 1

        out.methods.append(method)

    out.methods.sort(
        key=lambda m: (
            m.span.start_byte if m.span is not None else 0,
            m.name,
        )
    )
    return out


def _change_kind(entry: Dict) -> str:
    if entry["after"] is None:
        return CHANGE_DELETED
    if entry["before"] is None:
        return CHANGE_ADDED
    if entry["after"].name != entry["before"].name:
        return CHANGE_RENAMED
    return CHANGE_MODIFIED


def _build_index(nodes: Sequence) -> Dict[int, int]:
    """node.id -> position, built once per side per file.

    `node.id` is the stable identifier. Python's `id()` is not: the tree-sitter
    binding returns a fresh wrapper object on every `.parent` or `.children`
    access, so `id()` is only accidentally stable and silently fails lookups.
    """
    return {n.id: i for i, n in enumerate(nodes)}


def _depth(node) -> int:
    depth = 0
    current = node.parent
    while current is not None:
        depth += 1
        current = current.parent
    return depth


def _sibling_index(node) -> int:
    parent = node.parent
    if parent is None:
        return 0
    position = 0
    for child in parent.children:
        if not child.is_named:
            continue
        if child.id == node.id:
            return position
        position += 1
    return 0


def _link_parents(
    method: PrunedMethod,
    local: Dict[Tuple[str, int], int],
    after_nodes: Sequence,
    before_nodes: Sequence,
    after_at: Dict[int, int],
    before_at: Dict[int, int],
) -> None:
    """Fill in each retained node's parent, in the retained set's own indexing."""
    for position, retained in enumerate(method.nodes):
        if retained.after_index is not None:
            node = after_nodes[retained.after_index]
            side = "after"
            lookup = after_at
        else:
            node = before_nodes[retained.before_index]  # type: ignore[index]
            side = "before"
            lookup = before_at
        parent = node.parent
        if parent is None:
            continue
        parent_index = lookup.get(parent.id)
        if parent_index is None:
            continue
        retained.parent = local.get((side, parent_index), -1)
