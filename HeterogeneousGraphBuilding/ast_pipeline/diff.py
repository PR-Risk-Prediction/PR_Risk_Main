"""
Match two syntax trees and derive an edit script.

This is a GumTree-style differ implemented over tree-sitter trees. It is written
here rather than taken from a library for three reasons. Official GumTree is a
JVM tool with no Scala frontend, so it cannot be a universal answer for us.
`code-diff`, the Python reimplementation, warns that its edit script "might
significantly differ" from GumTree's. And `type_id` has to be our own
vocabulary either way, so a wrapper would spend most of its effort translating.

The algorithm follows Falleri et al., in three phases:

    1. top-down    match identical subtrees, biggest first. Order independent,
                   so this is what catches a subtree that merely relocated
    2. token seed  align the remaining leaf tokens with a sequence diff. Order
                   dependent, so this is what catches ordinary local edits
    3. bottom-up   match containers whose descendants already largely match,
                   then align their still-unmatched children

Phase 2 exists because phase 1 alone cannot bootstrap. A one-character edit
changes the hash of every subtree containing it, all the way to the root, so on
a small file nothing matches and phase 3 has no seeds. Phase 1 alone reported a
changed integer literal as a whole-file rewrite.

From the mapping, four actions fall out: insert, delete, update, move. A fifth
value, unchanged, covers everything that mapped with no change.

Why bother, when changed line ranges are nearly free: `move` is the action a
line diff cannot express. A relocated block reads as a large delete plus a large
insert, which is the maximally wrong signal, and refactoring is the dominant
source of noise in our SZZ labels. See docs/impl/Graph/NODE_FEATURE_DESIGN.md
section 12.2.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple

from .parse import ParsedFile, Span, iter_named, span_of

logger = logging.getLogger(__name__)


class EditAction(str, Enum):
    """The five-way field carried on every `ast` node."""

    UNCHANGED = "unchanged"
    INSERTED = "inserted"
    DELETED = "deleted"
    UPDATED = "updated"
    MOVED = "moved"


# A subtree must have at least this many nodes to be matched in the top-down
# phase. Falleri's minHeight, expressed in nodes rather than height because our
# trees are wide. Smaller subtrees are left to the token seed and the bottom-up
# phase, where surrounding context disambiguates them; matching them here would
# pair arbitrary occurrences of `i` with each other.
MIN_SUBTREE_NODES = 3

# Bottom-up: two container nodes match when this fraction of their descendants
# already match each other. Falleri's minDice.
MIN_DICE = 0.5

# Guard against pathological files. Above this node count the bottom-up phase
# is skipped, because it is the quadratic part. The result is flagged as
# `degraded` so callers can tell these files apart and count them. Measured on
# Kafka at trunk: 8 of 6,149 Java files are above it, 7 of them tests.
MAX_NODES_FOR_BOTTOM_UP = 30_000

# Anonymous tokens that only delimit syntax. They are left out of hashes and
# labels, so adding an argument does not also mark its `argument_list` as
# updated. Every other anonymous token is kept: operators (`<`, `<=`, `==`,
# `&&`, `++`) and keywords (`public`, `static`, `else`) are exactly where many
# one-token defects live.
_DELIMITERS = frozenset({"(", ")", "{", "}", "[", "]", ";", ",", ".", "@", "...", "::"})

# Comments are the reader's prose. They never mark a method as changed (prune.py), and their
# whitespace is collapsed here so that a re-indented comment does not read as an edit.
COMMENT_KINDS = frozenset({"line_comment", "block_comment"})


@dataclass(frozen=True)
class NodeRef:
    """A node identified by side and index, so it is hashable and printable."""

    side: str  # "before" or "after"
    index: int


@dataclass
class DiffResult:
    """
    The outcome of comparing two versions of one file.

    `action_after` and `action_before` are indexed by the node's position in the
    depth-first named-node order of that side, which is the same order
    `iter_named` produces. Callers index into them with that order, so the two
    must not drift apart.
    """

    path: str
    before: Optional[ParsedFile]
    after: Optional[ParsedFile]

    # node index -> action, per side
    action_after: Dict[int, EditAction] = field(default_factory=dict)
    action_before: Dict[int, EditAction] = field(default_factory=dict)

    # after index -> before index, for nodes that mapped
    mapping: Dict[int, int] = field(default_factory=dict)

    # counts, for the method node's edit summary
    n_inserted: int = 0
    n_deleted: int = 0
    n_updated: int = 0
    n_moved: int = 0
    n_unchanged: int = 0

    degraded: bool = False

    @property
    def n_changed(self) -> int:
        return self.n_inserted + self.n_deleted + self.n_updated + self.n_moved

    def summary(self) -> Dict[str, int]:
        return {
            "n_inserted": self.n_inserted,
            "n_deleted": self.n_deleted,
            "n_updated": self.n_updated,
            "n_moved": self.n_moved,
            "n_unchanged": self.n_unchanged,
        }


def _node_list(parsed: Optional[ParsedFile]) -> List:
    return list(iter_named(parsed.root)) if parsed is not None else []


def _node_text(node, source: bytes) -> bytes:
    return source[node.start_byte : node.end_byte]


def _precompute(nodes: Sequence, source: bytes) -> Tuple[List[int], List[int]]:
    """
    Subtree size and structure hash for every node, in one pass.

    Both were previously computed by re-walking the subtree per node, which is
    quadratic and was 49 percent of the pipeline's runtime on real files. Here
    each node reuses its children's results, so the whole thing is linear.

    `iter_named` is pre-order, so every descendant appears after its ancestor.
    Iterating in reverse therefore settles children before parents.

    The hash is recursive rather than a flat token sequence. That is strictly
    more discriminating, because it encodes where each child sits rather than
    only that it exists.

    An interior node's hash includes its anonymous tokens in order, not only its
    named children. Without them `i < n` and `i <= n` hash identically, the
    whole subtree matches as unchanged, and an off-by-one edit produces no
    changed node at all.
    """
    count = len(nodes)
    size = [1] * count
    digest = [0] * count
    position = {node.id: i for i, node in enumerate(nodes)}

    for i in range(count - 1, -1, -1):
        node = nodes[i]
        named = [
            position[c.id] for c in node.children if c.is_named and c.id in position
        ]
        if not named:
            size[i] = 1
            digest[i] = hash((node.type, _leaf_text(node, source)))
        else:
            size[i] = 1 + sum(size[c] for c in named)
            parts = []
            for c in node.children:
                if c.is_named:
                    if c.id in position:
                        parts.append(digest[position[c.id]])
                elif c.type not in _DELIMITERS:
                    parts.append(("tok", c.type))
            digest[i] = hash((node.type, tuple(parts)))

    return size, digest


def _leaf_text(node, source: bytes) -> str:
    """
    A named leaf's text, with whitespace collapsed only where it is layout.

    A named leaf can still hold several anonymous tokens, for example
    `modifiers` holding `public static`. Collapsing whitespace stops a line
    break between them from reading as an edit, and it does the same for
    comments. A leaf with no children at all is one token otherwise, and
    whitespace inside one belongs to the code: a string literal, a text block
    or a character. Those are compared byte for byte, so adding a space to a
    message is an edit.
    """
    text = _node_text(node, source).decode("utf-8", "replace")
    if node.child_count == 0 and node.type not in COMMENT_KINDS:
        return text
    return " ".join(text.split())


def _significant_tokens(node) -> Tuple[str, ...]:
    """The anonymous tokens of a node, minus pure delimiters, in order."""
    return tuple(
        c.type for c in node.children if not c.is_named and c.type not in _DELIMITERS
    )


def _label(node, source: bytes) -> Optional[str]:
    """
    The value a node carries, used to tell update from insert plus delete.

    Two cases, because tree-sitter hides much of Java's meaning in anonymous
    tokens that are never nodes of their own:

    - **No named children.** The node is a leaf for our purposes even if it has
      anonymous children, so its text is the label. That covers `identifier`
      and literals, but also `integral_type` (`int` to `long`) and `modifiers`
      (`private` to `public`), which have anonymous children and were
      previously never compared.
    - **Named children.** The label is the node's own operator or keyword
      tokens. `binary_expression` for `i < n` carries `<`, so changing it to
      `<=` updates the expression. `update_expression` carries `++` or `--`.

    Returns None when an interior node has no such tokens, in which case its
    identity is fully described by its children.
    """
    if not any(c.is_named for c in node.children):
        return _leaf_text(node, source)
    tokens = _significant_tokens(node)
    return " ".join(tokens) if tokens else None


def diff_trees(
    before: Optional[ParsedFile],
    after: Optional[ParsedFile],
    path: str = "",
) -> DiffResult:
    """
    Compare two parsed versions of one file.

    Either side may be None: an added file has no before, a removed file has no
    after. In those cases every node on the surviving side is inserted or
    deleted outright, which is correct and costs no matching.
    """
    result = DiffResult(path=path, before=before, after=after)

    before_nodes = _node_list(before)
    after_nodes = _node_list(after)

    # Whole-file add or delete. No matching to do.
    if before is None or not before_nodes:
        for i in range(len(after_nodes)):
            result.action_after[i] = EditAction.INSERTED
        result.n_inserted = len(after_nodes)
        return result

    if after is None or not after_nodes:
        for i in range(len(before_nodes)):
            result.action_before[i] = EditAction.DELETED
        result.n_deleted = len(before_nodes)
        return result

    before_src = before.source
    after_src = after.source

    # Index lookups, because tree-sitter Nodes are not stable dict keys.
    before_index = {n.id: i for i, n in enumerate(before_nodes)}
    after_index = {n.id: i for i, n in enumerate(after_nodes)}

    before_size, before_digest = _precompute(before_nodes, before_src)
    after_size, after_digest = _precompute(after_nodes, after_src)

    mapping: Dict[int, int] = {}  # after index -> before index
    matched_before: Set[int] = set()

    _top_down(
        before_nodes, after_nodes, before_index, after_index,
        before_size, after_size, before_digest, after_digest,
        mapping, matched_before,
    )

    _descend_align(
        after_nodes[0], before_nodes[0], after_index, before_index,
        after_digest, before_digest, mapping, matched_before,
    )

    _token_seed(
        before_nodes, after_nodes, before_src, after_src, mapping, matched_before,
    )

    degraded = (
        len(before_nodes) > MAX_NODES_FOR_BOTTOM_UP
        or len(after_nodes) > MAX_NODES_FOR_BOTTOM_UP
    )
    if degraded:
        logger.debug(
            "%s: %d/%d nodes, skipping bottom-up matching",
            path, len(before_nodes), len(after_nodes),
        )
    else:
        _bottom_up(
            before_nodes, after_nodes, before_index, after_index,
            before_size, after_size, mapping, matched_before,
        )

    _classify(
        result, before_nodes, after_nodes, before_src, after_src,
        before_index, after_index, mapping, matched_before,
    )
    result.degraded = degraded
    return result


def _top_down(
    before_nodes, after_nodes, before_index, after_index,
    before_size, after_size, before_digest, after_digest,
    mapping, matched_before,
) -> None:
    """
    Phase 1: match identical subtrees, largest first.

    Bucketing by structure hash makes this linear in practice. Size ordering
    matters: matching a whole class before its methods stops a method being
    paired with the wrong one in a file with near-duplicate helpers.
    """
    before_buckets: Dict[int, List[int]] = defaultdict(list)
    for i in range(len(before_nodes)):
        if before_size[i] >= MIN_SUBTREE_NODES:
            before_buckets[before_digest[i]].append(i)

    candidates: List[Tuple[int, int, int]] = []  # (-size, after idx, hash)
    for i in range(len(after_nodes)):
        if after_size[i] >= MIN_SUBTREE_NODES:
            candidates.append((-after_size[i], i, after_digest[i]))
    candidates.sort()

    for _, after_i, digest in candidates:
        if after_i in mapping:
            continue
        pool = before_buckets.get(digest)
        if not pool:
            continue
        free = [b for b in pool if b not in matched_before]
        if not free:
            continue
        # Several identical subtrees can exist, for example repeated getters.
        # Prefer the one at a similar position, so an unchanged occurrence is
        # not paired with a distant twin and then reported as a move.
        target = after_nodes[after_i].start_byte
        chosen = min(free, key=lambda b: abs(before_nodes[b].start_byte - target))
        _map_recursive(
            after_nodes[after_i], before_nodes[chosen],
            after_index, before_index, mapping, matched_before,
        )


def _descend_align(
    after_root, before_root, after_index, before_index,
    after_digest, before_digest, mapping, matched_before,
) -> None:
    """
    Phase 1b: anchor the two roots and align downwards.

    General tree differing cannot assume the roots correspond. We can: both
    trees are the same file at two commits, so their `program` nodes are the
    same program node. Anchoring there and aligning children level by level
    guarantees the structural spine matches, and leaves only genuinely differing
    nodes unmatched.

    Without this, a single changed integer literal invalidates the hash of every
    ancestor up to the root, no ancestor matches, and the file reads as a
    rewrite. Phases 2 and 3 cannot recover from that on their own.

    Nodes already claimed by the top-down phase are left alone, which is what
    preserves a relocated subtree as a move rather than re-pairing it here.
    """
    from difflib import SequenceMatcher

    queue: List[Tuple[object, object]] = [(after_root, before_root)]
    while queue:
        a_node, b_node = queue.pop()

        ai = after_index.get(a_node.id)
        bi = before_index.get(b_node.id)
        if ai is not None and bi is not None:
            if ai not in mapping and bi not in matched_before:
                mapping[ai] = bi
                matched_before.add(bi)

        a_kids = [c for c in a_node.children if c.is_named]
        b_kids = [c for c in b_node.children if c.is_named]
        if not a_kids or not b_kids:
            continue

        # Align on identical children first, then pair same-kind children
        # inside the regions that differ.
        a_keys = [
            (c.type, after_digest[after_index[c.id]]) if c.id in after_index
            else (c.type, -1)
            for c in a_kids
        ]
        b_keys = [
            (c.type, before_digest[before_index[c.id]]) if c.id in before_index
            else (c.type, -2)
            for c in b_kids
        ]
        matcher = SequenceMatcher(None, b_keys, a_keys, autojunk=False)

        for tag, b_lo, b_hi, a_lo, a_hi in matcher.get_opcodes():
            if tag == "equal":
                for offset in range(a_hi - a_lo):
                    queue.append((a_kids[a_lo + offset], b_kids[b_lo + offset]))
            elif tag == "replace":
                # Same kind in the same differing region is the same element
                # edited, not one deleted and another added.
                taken: Set[int] = set()
                for a_pos in range(a_lo, a_hi):
                    for b_pos in range(b_lo, b_hi):
                        if b_pos in taken:
                            continue
                        if a_kids[a_pos].type == b_kids[b_pos].type:
                            taken.add(b_pos)
                            queue.append((a_kids[a_pos], b_kids[b_pos]))
                            break


def _token_seed(
    before_nodes, after_nodes, before_src, after_src, mapping, matched_before
) -> None:
    """
    Phase 2: align the leaf tokens that phase 1 left unmatched.

    Phase 1 is order independent but all-or-nothing on a subtree: one changed
    character and nothing inside that subtree matches. This phase aligns the
    remaining leaves as two sequences, which is exactly the shape of an ordinary
    local edit, and gives phase 3 the seeds it needs to work at all.

    `SequenceMatcher` is deterministic and in the standard library. `autojunk`
    is disabled because it discards tokens appearing in more than one percent of
    a long sequence, which in source code means every common identifier.
    """
    from difflib import SequenceMatcher

    before_leaves = [
        i for i, n in enumerate(before_nodes)
        if n.child_count == 0 and i not in matched_before
    ]
    after_leaves = [
        i for i, n in enumerate(after_nodes)
        if n.child_count == 0 and i not in mapping
    ]
    if not before_leaves or not after_leaves:
        return

    b_tokens = [
        (before_nodes[i].type, _node_text(before_nodes[i], before_src))
        for i in before_leaves
    ]
    a_tokens = [
        (after_nodes[i].type, _node_text(after_nodes[i], after_src))
        for i in after_leaves
    ]

    matcher = SequenceMatcher(None, b_tokens, a_tokens, autojunk=False)
    for b_start, a_start, length in matcher.get_matching_blocks():
        for offset in range(length):
            bi = before_leaves[b_start + offset]
            ai = after_leaves[a_start + offset]
            if ai in mapping or bi in matched_before:
                continue
            mapping[ai] = bi
            matched_before.add(bi)


def _map_recursive(
    after_node, before_node, after_index, before_index, mapping, matched_before
) -> None:
    """Map two identical subtrees node for node, in the same traversal order."""
    for a, b in zip(iter_named(after_node), iter_named(before_node)):
        ai = after_index.get(a.id)
        bi = before_index.get(b.id)
        if ai is None or bi is None or ai in mapping or bi in matched_before:
            continue
        mapping[ai] = bi
        matched_before.add(bi)


def _bottom_up(
    before_nodes, after_nodes, before_index, after_index,
    before_size, after_size, mapping, matched_before,
) -> None:
    """
    Phase 2: match containers whose descendants already match.

    A method whose body changed will not match top-down, because its hash
    differs. But if most of its statements matched, the method itself should
    map, and that is what turns a body edit into a few node changes instead of
    a whole-method delete and insert.
    """
    # `iter_named` is pre-order, so a node's descendants occupy the contiguous
    # range [i, i + size[i]). That replaces a set per node, which was O(n^2)
    # memory, with two integer comparisons.
    order = sorted(
        range(len(after_nodes)),
        key=lambda i: (-after_nodes[i].start_byte, after_size[i]),
    )

    by_kind: Dict[str, List[int]] = defaultdict(list)
    for i, node in enumerate(before_nodes):
        by_kind[node.type].append(i)

    for after_i in order:
        if after_i in mapping:
            continue
        node = after_nodes[after_i]
        if node.child_count == 0:
            continue  # leaves are handled by the parent's child alignment

        span_end = after_i + after_size[after_i]
        mapped_children = [
            mapping[d] for d in range(after_i, span_end) if d in mapping
        ]
        if not mapped_children:
            continue

        best_i: Optional[int] = None
        best_dice = 0.0
        for before_i in by_kind.get(node.type, ()):
            if before_i in matched_before:
                continue
            b_end = before_i + before_size[before_i]
            overlap = sum(1 for m in mapped_children if before_i <= m < b_end)
            if not overlap:
                continue
            dice = (2.0 * overlap) / (
                after_size[after_i] + before_size[before_i]
            )
            if dice > best_dice:
                best_dice, best_i = dice, before_i

        if best_i is not None and best_dice >= MIN_DICE:
            mapping[after_i] = best_i
            matched_before.add(best_i)
            _align_children(
                node, before_nodes[best_i], after_index, before_index,
                mapping, matched_before,
            )


def _align_children(
    after_parent, before_parent, after_index, before_index, mapping, matched_before
) -> None:
    """
    Pair still-unmatched children of two matched parents.

    Same kind and same position first, then same kind anywhere among the
    remaining. This is what recovers a renamed identifier as one update rather
    than a delete plus an insert.
    """
    after_kids = [c for c in after_parent.children if c.is_named]
    before_kids = [c for c in before_parent.children if c.is_named]

    used: Set[int] = set()
    for position, a in enumerate(after_kids):
        ai = after_index.get(a.id)
        if ai is None or ai in mapping:
            continue
        if position < len(before_kids):
            b = before_kids[position]
            bi = before_index.get(b.id)
            if (
                bi is not None
                and bi not in matched_before
                and position not in used
                and b.type == a.type
            ):
                mapping[ai] = bi
                matched_before.add(bi)
                used.add(position)
                continue
        for position_b, b in enumerate(before_kids):
            if position_b in used or b.type != a.type:
                continue
            bi = before_index.get(b.id)
            if bi is None or bi in matched_before:
                continue
            mapping[ai] = bi
            matched_before.add(bi)
            used.add(position_b)
            break


def _classify(
    result, before_nodes, after_nodes, before_src, after_src,
    before_index, after_index, mapping, matched_before,
) -> None:
    """
    Turn the mapping into per-node actions.

    A node that persisted is a **move** in two cases: its parent is now a
    different node that also existed before, or it kept its parent but changed
    order among its siblings, such as a null check swapped with the
    dereference it guards.

    A node whose new parent did not exist before stays **unchanged** on
    purpose. Wrapping two statements in a new `if` inserts the `if`; the
    statements themselves are untouched and are kept as its context. Calling
    them moved would make the report say those lines moved, which is not what
    happened.
    """
    reordered = _reordered(after_nodes, before_nodes, after_index, before_index, mapping)

    for after_i, node in enumerate(after_nodes):
        before_i = mapping.get(after_i)

        if before_i is None:
            result.action_after[after_i] = EditAction.INSERTED
            result.n_inserted += 1
            continue

        before_node = before_nodes[before_i]

        # Update: the node persisted but its own value changed.
        if _relabelled(node, before_node, after_src, before_src):
            result.action_after[after_i] = EditAction.UPDATED
            result.action_before[before_i] = EditAction.UPDATED
            result.n_updated += 1
            continue

        # Move: a different surviving parent, or the same parent in a different
        # sibling order. Comparing parents and relative order rather than byte
        # positions means reindentation and sibling insertion do not register.
        if after_i in reordered or _parent_changed(
            node, before_node, after_index, before_index, mapping
        ):
            result.action_after[after_i] = EditAction.MOVED
            result.action_before[before_i] = EditAction.MOVED
            result.n_moved += 1
            continue

        result.action_after[after_i] = EditAction.UNCHANGED
        result.action_before[before_i] = EditAction.UNCHANGED
        result.n_unchanged += 1

    for before_i in range(len(before_nodes)):
        if before_i not in matched_before:
            result.action_before[before_i] = EditAction.DELETED
            result.n_deleted += 1

    result.mapping = dict(mapping)


def _relabelled(after_node, before_node, after_src: bytes, before_src: bytes) -> bool:
    """
    Whether the own value of a matched node changed: a leaf's text, or an
    interior node's operator and keyword tokens.

    When one side has no value of its own, the tokens decide. `@Override f()`
    to `@Override public f()` gives a `modifiers` node its first keyword, and
    comparing two existing values only would call the node unchanged. Tokens
    exclude delimiters, so an `argument_list` that gains an argument still
    counts as unchanged.
    """
    a_label = _label(after_node, after_src)
    b_label = _label(before_node, before_src)
    if a_label is None or b_label is None:
        return _significant_tokens(after_node) != _significant_tokens(before_node)
    return a_label != b_label


def _parent_changed(
    after_node, before_node, after_index, before_index, mapping
) -> bool:
    """
    True when the after parent maps to a different before node than the before
    parent.

    False when the after parent is unmapped, meaning it was inserted. See
    `_classify` for why that is not a move.
    """
    a_parent = after_node.parent
    b_parent = before_node.parent
    if a_parent is None or b_parent is None:
        return False  # both roots, or one is, which is not a move
    ai = after_index.get(a_parent.id)
    bi = before_index.get(b_parent.id)
    if ai is None or bi is None:
        return False
    mapped = mapping.get(ai)
    return mapped is not None and mapped != bi


def _reordered(
    after_nodes, before_nodes, after_index, before_index, mapping
) -> Set[int]:
    """
    After-side nodes that kept their parent but changed order among siblings.

    For each pair of mapped parents, the children mapped under both are listed
    in after order with their before positions. The longest run that is still
    in increasing before order stayed put; everything else moved. This is the
    sibling alignment GumTree performs with a longest common subsequence.
    Children that were inserted or deleted are left out, so adding or removing
    a statement does not make its neighbours look moved.
    """
    out: Set[int] = set()
    for a_parent_i, b_parent_i in mapping.items():
        before_position: Dict[int, int] = {}
        for c in before_nodes[b_parent_i].children:
            if c.is_named and c.id in before_index:
                before_position[before_index[c.id]] = len(before_position)

        kids: List[Tuple[int, int]] = []  # (after index, before position)
        for c in after_nodes[a_parent_i].children:
            if not c.is_named:
                continue
            ai = after_index.get(c.id)
            bi = mapping.get(ai) if ai is not None else None
            if bi is not None and bi in before_position:
                kids.append((ai, before_position[bi]))

        if len(kids) < 2:
            continue
        stayed = _longest_increasing(kids)
        out.update(ai for ai, _ in kids if ai not in stayed)
    return out


def _longest_increasing(pairs: Sequence[Tuple[int, int]]) -> Set[int]:
    """First elements of one longest subsequence increasing in the second."""
    from bisect import bisect_left

    tail_values: List[int] = []
    tail_items: List[int] = []
    previous = [-1] * len(pairs)
    for i, (_, value) in enumerate(pairs):
        k = bisect_left(tail_values, value)
        if k:
            previous[i] = tail_items[k - 1]
        if k == len(tail_values):
            tail_values.append(value)
            tail_items.append(i)
        else:
            tail_values[k] = value
            tail_items[k] = i

    kept: Set[int] = set()
    i = tail_items[-1] if tail_items else -1
    while i >= 0:
        kept.add(pairs[i][0])
        i = previous[i]
    return kept


def changed_node_indices(
    result: DiffResult, side: str = "after"
) -> Set[int]:
    """Indices whose action is anything other than unchanged. Pruning starts here."""
    actions = result.action_after if side == "after" else result.action_before
    return {i for i, a in actions.items() if a is not EditAction.UNCHANGED}
