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
docs/design/EXTENDING_THE_GNN.md section 5.4.1.

There is no size cap. The distribution of retained node counts is reported
first, and the tail is handled by batching on a node budget rather than by
truncating trees and breaking the line-level explanation. See section 5.4.2.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .diff import COMMENT_KINDS, DiffResult, EditAction
from .parse import METHOD_KINDS, MethodDecl, ParsedFile, Span, iter_named, span_of

logger = logging.getLogger(__name__)


# Kept as plain strings rather than an Enum so the value serialises straight
# into the graph dict with no conversion step.
CHANGE_ADDED = "added"
CHANGE_MODIFIED = "modified"
CHANGE_DELETED = "deleted"
CHANGE_RENAMED = "renamed"

# COMMENT_KINDS (from the differ): an edit to a comment alone does not make a method changed. A
# file changed only in comments contributes no method nodes (docs/design/EXTENDING_THE_GNN.md
# section 5.4, step 4). Comments inside a retained region still come along as context.


# ---------------------------------------------------------------------------
# Whether a wholly new file contributes `ast` nodes as well as `method` nodes.
#
# Default False, decided 2026-09-22 on this measurement over 1,156 Kafka file
# versions:
#
#     category    files    ast nodes   share   mean per file
#     added         312      274,678   91.2%             880
#     removed         3        2,759    0.9%             920
#     modified      841       23,592    7.8%              28
#
# 27 percent of files were producing 91 percent of the nodes, at 31 times the
# per-file cost. The reason is that a new file has no before version, so every
# node counts as inserted and the whole syntax tree is retained.
#
# Those nodes say little. An `ast` node earns its place by showing change
# relative to what was there: "this `if` was inserted inside this existing
# method". A new file has nothing to be relative to, so every node is equally
# and uninformatively new, and "this whole file is new" is already carried by
# `files_added` on the PR node and `is_added` on the file node.
#
# Nothing is lost from the readable side. `method` nodes are still emitted for
# every new method, with complexity, nloc, nesting depth, parameter count and
# the kind histogram, so a large deeply nested new class still looks risky and
# the report can still name it.
#
# TO REVERSE: set this True, or pass ast_nodes_for_added_files=True to
# prune_file. Do that if the AST channel underperforms in the ablation, since
# full arrangement inside new files is the main thing this trades away. The
# corresponding graphs must be rebuilt, because this changes node counts.
#
# Measured effect of the default, over the same 1,156 file versions:
#
#     category     files | ast off   methods | ast on    methods
#     added          312 |       0      2219 | 274,678      2378
#     removed          3 |   2,759        33 |   2,759        33
#     modified       841 |  23,592       512 |  23,592       512
#     TOTAL              |  26,351      2764 | 301,029      2923
#
# 91 percent fewer ast nodes. The 159 lost method nodes are file-scope stubs on
# added files, whose measurements were all zero because lizard reports nothing
# for file scope.
#
# Scope note 1: this applies only to whole added FILES. A new method inside an
# existing file keeps its ast nodes, because its placement relative to the
# existing file is meaningful.
#
# Scope note 2: REMOVED files are deliberately not treated the same way, even
# though the argument is symmetric. They are 0.9 percent of nodes here and
# about 1.3 percent of file rows corpus-wide, so the cost does not justify
# losing the only structural view the graph has of deleted code. Revisit if
# that proportion turns out to be higher on another project.
# ---------------------------------------------------------------------------
AST_NODES_FOR_ADDED_FILES = False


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
    # Subtrees that left for another method. They are emitted there, where they
    # arrived, and only counted here.
    n_left: int = 0
    # Set when ast nodes were deliberately not emitted, so the method node can
    # still report how large the method is. See AST_NODES_FOR_ADDED_FILES.
    subtree_size_override: Optional[int] = None

    @property
    def subtree_size(self) -> int:
        if self.subtree_size_override is not None:
            return self.subtree_size_override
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
    # The differ skipped its bottom-up phase because the file was very large,
    # so the same edit can come out with more changed nodes than in a small
    # file. Carried through so affected files can be found and counted.
    degraded: bool = False

    @property
    def total_nodes(self) -> int:
        """`ast` nodes actually emitted.

        Not the same as summing `subtree_size`: that is a method-node feature
        and reports how large the method is, which stays honest even when the
        subtree is deliberately not emitted for an added file.
        """
        return sum(len(m.nodes) for m in self.methods)

    @property
    def notional_nodes(self) -> int:
        """What would have been emitted with AST_NODES_FOR_ADDED_FILES on."""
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


def _owners(
    nodes: Sequence, at: Dict[int, int], methods: Sequence[MethodDecl]
) -> Tuple[List[int], Dict[int, Optional[int]]]:
    """
    For one side of the diff: which method owns each node, and which method encloses each method.

    A node's owner is the innermost method declaration it sits in, or the file scope. A method
    declaration owns itself. ``enclosing`` maps a method's position to the position of the method
    around it, and the file scope to None. One pass in pre-order, where every parent comes before
    its children, replaces a span scan per node.
    """
    if not methods:
        return [], {}
    scope = next((i for i, m in enumerate(methods) if m.is_file_scope), len(methods) - 1)
    decl_pos = {m.node.id: i for i, m in enumerate(methods) if not m.is_file_scope}
    owner: List[int] = [scope] * len(nodes)
    enclosing: Dict[int, Optional[int]] = {scope: None}
    for i, node in enumerate(nodes):
        parent = node.parent
        while parent is not None and parent.id not in at:
            parent = parent.parent
        parent_owner = owner[at[parent.id]] if parent is not None else scope
        pos = decl_pos.get(node.id)
        if pos is not None:
            owner[i] = pos
            enclosing[pos] = parent_owner
        else:
            owner[i] = parent_owner
    return owner, enclosing


def _home(
    index: int,
    owner: Sequence[int],
    enclosing: Dict[int, Optional[int]],
    bucketed: Dict[int, Tuple[Optional[int], Optional[int]]],
) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """The bucket a node belongs to: the innermost method on its chain that changed itself."""
    pos: Optional[int] = owner[index]
    while pos is not None and pos not in bucketed:
        pos = enclosing.get(pos)
    return bucketed.get(pos) if pos is not None else None


def _pair_methods(
    diff: DiffResult,
    after_methods: Sequence[MethodDecl],
    before_methods: Sequence[MethodDecl],
    after_at: Dict[int, int],
    before_at: Dict[int, int],
) -> Tuple[Dict[int, int], Dict[int, int]]:
    """
    Pair each after-side method with its before-side version, by list position.

    First through the diff mapping: if a method's declaration node mapped, the
    two declarations are the same method, whatever its name or parameters
    became. That keeps a rename as one `renamed` method rather than an added
    one plus a deleted one.

    Then, for methods still unpaired, by signature, meaning name plus parameter
    types, and only where that signature is unique on both sides. Overloads and
    constructors differ in their parameters, so they no longer collide.

    The file scopes always pair with each other.
    """
    after_to_before: Dict[int, int] = {}
    before_to_after: Dict[int, int] = {}

    def pair(a: int, b: int) -> None:
        after_to_before[a] = b
        before_to_after[b] = a

    before_by_index = {
        before_at[m.node.id]: pos
        for pos, m in enumerate(before_methods)
        if not m.is_file_scope and m.node.id in before_at
    }
    for a_pos, method in enumerate(after_methods):
        if method.is_file_scope:
            continue
        ai = after_at.get(method.node.id)
        bi = diff.mapping.get(ai) if ai is not None else None
        b_pos = before_by_index.get(bi) if bi is not None else None
        if b_pos is not None and b_pos not in before_to_after:
            pair(a_pos, b_pos)

    def unique(methods: Sequence[MethodDecl], taken: Dict[int, int]) -> Dict[str, int]:
        seen: Dict[str, List[int]] = defaultdict(list)
        for pos, m in enumerate(methods):
            if not m.is_file_scope and pos not in taken:
                seen[m.signature].append(pos)
        return {sig: found[0] for sig, found in seen.items() if len(found) == 1}

    free_before = unique(before_methods, before_to_after)
    for signature, a_pos in unique(after_methods, after_to_before).items():
        b_pos = free_before.get(signature)
        if b_pos is not None:
            pair(a_pos, b_pos)

    a_scope = next((i for i, m in enumerate(after_methods) if m.is_file_scope), None)
    b_scope = next((i for i, m in enumerate(before_methods) if m.is_file_scope), None)
    if a_scope is not None and b_scope is not None:
        pair(a_scope, b_scope)

    return after_to_before, before_to_after


def prune_file(
    diff: DiffResult,
    ast_nodes_for_added_files: Optional[bool] = None,
) -> PrunedFile:
    """
    Turn a diff into the set of method and ast nodes worth keeping.

    Changed nodes are grouped by the method that contains them. A change with no
    enclosing method, a field declaration or an import for example, attaches to
    the synthetic file scope rather than being dropped.

    Code that moved to another method is emitted there, once, with the place it
    came from in its before span. The method it left is kept as well, with a
    count of what left (`n_left`). If nothing else in it changed it has no ast
    nodes of its own.

    A wholly new file emits `method` nodes but no `ast` nodes by default, for
    the reasons recorded at AST_NODES_FOR_ADDED_FILES. Pass True to restore the
    full subtree.
    """
    if ast_nodes_for_added_files is None:
        ast_nodes_for_added_files = AST_NODES_FOR_ADDED_FILES

    after = diff.after
    before = diff.before
    out = PrunedFile(
        path=diff.path,
        parse_ok=(after.parse_ok if after is not None else True)
        and (before.parse_ok if before is not None else True),
        degraded=diff.degraded,
    )

    after_nodes = list(iter_named(after.root)) if after is not None else []
    before_nodes = list(iter_named(before.root)) if before is not None else []
    after_methods = after.methods() if after is not None else []
    before_methods = before.methods() if before is not None else []

    after_at = _build_index(after_nodes)
    before_at = _build_index(before_nodes)

    # A wholly new file: method nodes only, unless explicitly asked otherwise.
    file_is_added = (before is None or not before_nodes) and bool(after_nodes)
    if file_is_added and not ast_nodes_for_added_files:
        return _methods_only_for_added_file(out, after_methods)

    # after index -> before index, and the reverse for deleted-node lookup
    reverse = {b: a for a, b in diff.mapping.items()}

    # Which before-side method each after-side method is. Paired through the
    # diff mapping, never by name alone: overloads and constructors share a
    # name, and a renamed method changes it.
    after_to_before, before_to_after = _pair_methods(
        diff, after_methods, before_methods, after_at, before_at
    )
    after_owner, after_enclosing = _owners(after_nodes, after_at, after_methods)
    before_owner, before_enclosing = _owners(before_nodes, before_at, before_methods)

    # ---------------------------------------------------------------- group
    # (after method position, before method position) -> retained indices
    buckets: Dict[Tuple[Optional[int], Optional[int]], Dict] = {}

    def bucket_for(a_pos: Optional[int], b_pos: Optional[int]) -> Dict:
        key = (a_pos, b_pos)
        entry = buckets.get(key)
        if entry is None:
            entry = {
                "after": after_methods[a_pos] if a_pos is not None else None,
                "before": before_methods[b_pos] if b_pos is not None else None,
                "after_idx": set(),
                "before_idx": set(),
                "n_left": 0,
            }
            buckets[key] = entry
        return entry

    # after-side changes: inserted, updated, moved
    for index, action in diff.action_after.items():
        if action is EditAction.UNCHANGED:
            continue
        node = after_nodes[index]
        if node.type in COMMENT_KINDS:
            continue
        a_pos = after_owner[index]
        method_after = after_methods[a_pos]
        entry = bucket_for(a_pos, after_to_before.get(a_pos))

        for ancestor in _ancestors_within(node, method_after.node):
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
        if node.type in COMMENT_KINDS:
            continue
        b_pos = before_owner[index]
        method_before = before_methods[b_pos]
        entry = bucket_for(before_to_after.get(b_pos), b_pos)

        for ancestor in _ancestors_within(node, method_before.node):
            bi = before_at.get(ancestor.id)
            if bi is not None:
                entry["before_idx"].add(bi)
        for descendant in iter_named(node):
            di = before_at.get(descendant.id)
            if di is not None:
                entry["before_idx"].add(di)

    # code that left for another method, which changes the method it left as well
    left = [
        index in reverse
        and after_owner[reverse[index]] != before_to_after.get(before_owner[index])
        for index in range(len(before_nodes))
    ]
    for index, node in enumerate(before_nodes):
        if not left[index] or node.type in COMMENT_KINDS:
            continue
        b_pos = before_owner[index]
        parent = before_at.get(node.parent.id) if node.parent is not None else None
        if parent is not None and left[parent] and before_owner[parent] == b_pos:
            continue  # part of a subtree already counted
        bucket_for(before_to_after.get(b_pos), b_pos)["n_left"] += 1

    # Each node belongs to exactly one method: the innermost method on its chain that
    # changed itself. Descendants of a changed node can reach into a nested method, a
    # method of an inserted class for example, which has a bucket of its own. Before this
    # step those nodes were emitted twice, once in each bucket. A nested method that did
    # not change is absorbed by the changed method around it.
    after_bucketed = {key[0]: key for key in buckets if key[0] is not None}
    before_bucketed = {key[1]: key for key in buckets if key[1] is not None}
    for key in sorted(buckets, key=lambda k: (k[0] is None, k[0] or 0, k[1] is None, k[1] or 0)):
        entry = buckets[key]
        for side, owner, enclosing, bucketed in (
            ("after_idx", after_owner, after_enclosing, after_bucketed),
            ("before_idx", before_owner, before_enclosing, before_bucketed),
        ):
            for index in sorted(entry[side]):
                target = _home(index, owner, enclosing, bucketed)
                if target is not None and target != key:
                    entry[side].discard(index)
                    buckets[target][side].add(index)

    # A deleted node's ancestors usually survived: the statement went, the block
    # and the method did not. Those ancestors are mapped, so they are emitted
    # once, from the after side, and the deleted node hangs beneath them.
    # Without this the deleted fragment was kept with no parent above it. When the
    # after-side counterpart belongs to another method, the node is emitted from the
    # before side instead, so no node is emitted twice.
    for key, entry in buckets.items():
        for bi in entry["before_idx"]:
            if bi in reverse:
                target = _home(reverse[bi], after_owner, after_enclosing, after_bucketed)
                if target is None or target == key:
                    entry["after_idx"].add(reverse[bi])

    # ---------------------------------------------------------------- emit
    for entry in buckets.values():
        decl = entry["after"] if entry["after"] is not None else entry["before"]
        method = PrunedMethod(
            name=decl.signature,
            change_kind=_change_kind(entry),
            parse_ok=out.parse_ok,
            is_file_scope=bool(
                (entry["after"] is not None and entry["after"].is_file_scope)
                or (entry["before"] is not None and entry["before"].is_file_scope)
            ),
            after_method=entry["after"],
            before_method=entry["before"],
            n_left=entry["n_left"],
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
                    n_children=_named_children(node),
                    sibling_index=_sibling_index(node),
                    subtree_size=sum(1 for _ in iter_named(node)),
                    is_leaf=_named_children(node) == 0,
                )
            )

        for bi in sorted(entry["before_idx"]):
            if bi in reverse and reverse[bi] in entry["after_idx"]:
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
                    n_children=_named_children(node),
                    sibling_index=_sibling_index(node),
                    subtree_size=sum(1 for _ in iter_named(node)),
                    is_leaf=_named_children(node) == 0,
                )
            )

        _link_parents(
            method, local, after_nodes, before_nodes, after_at, before_at, reverse
        )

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


def _methods_only_for_added_file(
    out: PrunedFile, after_methods: Sequence[MethodDecl]
) -> PrunedFile:
    """
    Emit one `method` node per method in a new file, and no `ast` nodes.

    `subtree_size` is still the method's real node count, so the measurement
    stays honest even though those nodes are not emitted. `n_inserted` carries
    the same number, because for a new file every node is an insertion.

    The file scope is emitted only when the file declares no methods at all, so
    that an interface or a constants file still contributes something.
    """
    real = [m for m in after_methods if not m.is_file_scope]
    chosen = real if real else after_methods[-1:]

    for decl in chosen:
        size = sum(1 for _ in iter_named(decl.node))
        out.methods.append(
            PrunedMethod(
                name=decl.signature,
                change_kind=CHANGE_ADDED,
                parse_ok=out.parse_ok,
                is_file_scope=decl.is_file_scope,
                after_method=decl,
                before_method=None,
                nodes=[],
                n_inserted=size,
                subtree_size_override=size,
            )
        )
    return out


def _simple_name(decl: MethodDecl) -> str:
    """The method's own name, without the type it sits in."""
    return decl.name.rsplit(".", 1)[-1]


def _change_kind(entry: Dict) -> str:
    """
    Compares simple names: renaming a class does not rename every method in it. A constructor
    takes its class's name, so a class rename still marks its changed constructors renamed.
    """
    if entry["after"] is None:
        return CHANGE_DELETED
    if entry["before"] is None:
        return CHANGE_ADDED
    if _simple_name(entry["after"]) != _simple_name(entry["before"]):
        return CHANGE_RENAMED
    return CHANGE_MODIFIED


def _named_children(node) -> int:
    return sum(1 for c in node.children if c.is_named)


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
    reverse: Dict[int, int],
) -> None:
    """
    Fill in each retained node's parent, in the retained set's own indexing.

    A deleted node's parent is a before-side node. When that parent survived,
    it was emitted from the after side instead, so the link goes to its after
    counterpart. `reverse` maps before index to after index.
    """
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
        found = local.get((side, parent_index))
        if found is None and side == "before" and parent_index in reverse:
            found = local.get(("after", reverse[parent_index]))
        retained.parent = found if found is not None else -1
