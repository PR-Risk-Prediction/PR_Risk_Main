"""
Turn a pruned file into `method` and `ast` graph nodes.

This is the last step of the pipeline. Everything before it works on syntax
trees; everything after it works on feature vectors.

Two decisions carried in from the literature survey, because they are easy to
reverse by accident:

**Identifiers are not optional.** Three papers added AST structure to defect
prediction and disagreed on whether it helped. IVDetect's ablation settles it:
the AST subtree alone moved AUC by 0.01, and adding variable names with their
static types moved it by 0.06. JITGNN shipped bare structure and found nothing.
So identifier and type sub-tokens are a required part of the `ast` node, and the
ablation runs the other way, measuring what is lost by removing them.

**Spans are never model features.** They live beside the vector, not in it. A
raw line number as an input lets the model learn that defects cluster around
line 200, which is an artefact of this corpus rather than a property of code.

See docs/impl/Graph/NODE_FEATURE_DESIGN.md sections 1, 3 and 4.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .diff import EditAction
from .parse import METHOD_KINDS, KindVocabulary, ParsedFile, Span, iter_named, parameter_type_nodes
from .prune import PrunedFile, PrunedMethod, RetainedNode

logger = logging.getLogger(__name__)

try:
    import lizard
except ImportError:  # pragma: no cover - dependency guard
    lizard = None
    logger.warning("lizard is not installed; method measurements will be zero")


# Order is fixed and must not change: it is the feature vector's column order.
EDIT_ACTIONS: Tuple[EditAction, ...] = (
    EditAction.UNCHANGED,
    EditAction.INSERTED,
    EditAction.DELETED,
    EditAction.UPDATED,
    EditAction.MOVED,
)

# Risk-relevant constructs, counted per method. A full histogram over all 142
# kinds would swamp a 25-number node, so this is a short list chosen from what
# the literature associates with defects: branching, exception handling, loops
# and call density. Which kinds actually earn a slot is decision D2 in
# docs/impl/Feature/FEATURE_INVENTORY.md, to be settled by measuring the corpus.
HISTOGRAM_KINDS: Dict[str, Tuple[str, ...]] = {
    "n_if": ("if_statement",),
    "n_loop": (
        "for_statement",
        "enhanced_for_statement",
        "while_statement",
        "do_statement",
    ),
    "n_try": ("try_statement", "try_with_resources_statement"),
    "n_catch": ("catch_clause",),
    "n_throw": ("throw_statement",),
    "n_return": ("return_statement",),
    "n_call": ("method_invocation",),
    "n_ternary": ("ternary_expression",),
    # tree-sitter-java parses switch statements and switch expressions alike as
    # switch_expression. It has no switch_statement kind.
    "n_switch": ("switch_expression",),
    "n_sync": ("synchronized_statement",),
}

# Java keywords and single letters carry no signal and would dominate a
# bag-of-words. Xu filters "stop words and programming keywords" the same way.
_JAVA_KEYWORDS = frozenset(
    """abstract assert boolean break byte case catch char class const continue
    default do double else enum extends final finally float for goto if
    implements import instanceof int interface long native new package private
    protected public return short static strictfp super switch synchronized this
    throw throws transient try void volatile while var record yield sealed
    permits true false null""".split()
)

_CAMEL_SPLIT = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|[0-9]+")


def split_identifier(name: str) -> List[str]:
    """
    Break an identifier into lower-cased sub-tokens.

    `getRequestToken` becomes `get`, `request`, `token`; `HTTPServer` becomes
    `http`, `server`. Xu's recipe, which splits on CamelCase, drops keywords and
    drops one-character fragments as noise.
    """
    out: List[str] = []
    for part in re.split(r"[^0-9A-Za-z]+", name):
        if not part:
            continue
        for piece in _CAMEL_SPLIT.findall(part):
            token = piece.lower()
            if len(token) > 1 and token not in _JAVA_KEYWORDS:
                out.append(token)
    return out


@dataclass
class AstNodeRecord:
    """One `ast` graph node: a feature vector plus the bookkeeping beside it."""

    # ---- model features
    type_id: int
    kind: str
    action: EditAction
    depth: int
    n_children: int
    sibling_index: int
    subtree_size: int
    is_leaf: bool
    identifier_tokens: List[str] = field(default_factory=list)
    type_tokens: List[str] = field(default_factory=list)

    # ---- bookkeeping, never fed to the model
    file_path: str = ""
    before_span: Optional[Span] = None
    after_span: Optional[Span] = None

    # ---- graph wiring, local to this file
    parent: int = -1  # index into the file's ast node list, -1 for a root
    method_index: int = -1  # index into the file's method node list

    def numeric_features(self) -> List[float]:
        """The fixed-width numeric part. Order is the column order."""
        one_hot = [1.0 if self.action is a else 0.0 for a in EDIT_ACTIONS]
        return [
            float(self.type_id),
            *one_hot,
            float(self.depth),
            float(self.n_children),
            float(self.sibling_index),
            float(self.subtree_size),
            1.0 if self.is_leaf else 0.0,
        ]

    def bookkeeping(self) -> Dict:
        return {
            "file_path": self.file_path,
            "before_span": self.before_span.to_dict() if self.before_span else None,
            "after_span": self.after_span.to_dict() if self.after_span else None,
        }


@dataclass
class MethodNodeRecord:
    """One `method` graph node. Its features end up in the reviewer's report."""

    name: str
    file_path: str
    change_kind: str
    parse_ok: bool
    is_file_scope: bool
    measurements: Dict[str, float] = field(default_factory=dict)
    # name_tokens followed by type_tokens (return type, then parameter types)
    identity_tokens: List[str] = field(default_factory=list)
    name_tokens: List[str] = field(default_factory=list)
    type_tokens: List[str] = field(default_factory=list)
    span: Optional[Span] = None
    before_span: Optional[Span] = None
    # Bookkeeping, not a feature: the file was too large for full matching.
    # See MAX_NODES_FOR_BOTTOM_UP in diff.py.
    diff_degraded: bool = False

    def numeric_features(self, order: Sequence[str]) -> List[float]:
        return [float(self.measurements.get(name, 0.0)) for name in order]

    def bookkeeping(self) -> Dict:
        return {
            "file_path": self.file_path,
            "name": self.name,
            "span": self.span.to_dict() if self.span else None,
            "before_span": self.before_span.to_dict() if self.before_span else None,
            "diff_degraded": self.diff_degraded,
        }


# The method vector's column order. Fixed, because it is a feature vector.
METHOD_FEATURE_ORDER: Tuple[str, ...] = (
    "cyclomatic_before",
    "cyclomatic_after",
    "cyclomatic_delta",
    "nloc_before",
    "nloc_after",
    "nloc_delta",
    "token_count_before",
    "token_count_after",
    "token_count_delta",
    "n_params_before",
    "n_params_after",
    "max_depth_before",
    "max_depth_after",
    "rel_churn",
    "n_inserted",
    "n_deleted",
    "n_updated",
    "n_moved",
    "n_unchanged",
    "subtree_size",
    "parse_ok",
    "is_file_scope",
    # inherited from the file node rather than recomputed
    "is_test",
    "is_config",
    "is_source",
) + tuple(HISTOGRAM_KINDS.keys())


@dataclass
class FileNodes:
    """Everything one changed file contributes to the graph."""

    path: str
    methods: List[MethodNodeRecord] = field(default_factory=list)
    ast_nodes: List[AstNodeRecord] = field(default_factory=list)

    def child_of_edges(self) -> List[Tuple[int, int]]:
        """ast -> ast. The tree itself, which is what carries arrangement."""
        return [
            (i, n.parent)
            for i, n in enumerate(self.ast_nodes)
            if n.parent >= 0
        ]

    def in_method_edges(self) -> List[Tuple[int, int]]:
        """
        ast -> method, for **every** node, not only the subtree root.

        With only the root attached, a leaf's information would have to climb
        the whole tree to reach its method, so the message-passing depth needed
        would depend on how deep the tree happens to be. Attaching every node
        makes that one hop regardless.
        """
        return [
            (i, n.method_index)
            for i, n in enumerate(self.ast_nodes)
            if n.method_index >= 0
        ]


class _LizardMeasurements:
    """Per-method complexity for one file version, matched back by line span."""

    def __init__(self, source: Optional[bytes], path: str):
        self.by_line: Dict[Tuple[int, int], object] = {}
        self.by_name: Dict[str, object] = {}
        if source is None or lizard is None:
            return
        try:
            analysed = lizard.analyze_file.analyze_source_code(
                path or "X.java", source.decode("utf-8", "replace")
            )
        except Exception as exc:  # lizard is not tolerant of odd input
            logger.debug("lizard failed on %s: %s", path, exc)
            return
        for fn in analysed.function_list:
            self.by_line[(fn.start_line, fn.end_line)] = fn
            # lizard spells it Class::method; we spell it Class.method
            self.by_name[fn.name.replace("::", ".")] = fn

    def lookup(self, name: str, span: Optional[Span]):
        """
        Line range first, name only as a fallback.

        Names are not unique: overloads and constructors share one, and
        `by_name` keeps only the last function lizard reports under it, so a
        name lookup can return another overload's measurements. The span is
        always known here, so it decides.

        Ranges are scored by overlap over union rather than raw overlap. A
        method containing an anonymous class overlaps that class's methods
        completely, so raw overlap would tie. Overlap over union prefers the
        range that matches in size as well. Line counts are inclusive, which
        is why both lengths add one: a one-line method overlaps itself by one.
        """
        if span is not None:
            best = None
            best_score = 0.0
            for (start, end), fn in self.by_line.items():
                overlap = min(end, span.end_line) - max(start, span.start_line) + 1
                if overlap <= 0:
                    continue
                union = (end - start + 1) + (span.end_line - span.start_line + 1) - overlap
                score = overlap / union
                if score > best_score:
                    best_score, best = score, fn
            if best is not None:
                return best
        return self.by_name.get(name)


def _identity_tokens(method: PrunedMethod) -> Tuple[List[str], List[str]]:
    """
    Sub-tokens of the method name, and of its return type and parameter types.

    These are the "semantic parts" Xu extracts by AST path. Their paths are
    Eclipse JDT names, so they are re-derived here against the tree-sitter
    grammar rather than copied: `MethodDeclaration-SimpleName` becomes the
    `name` field, `MethodDeclaration-SingleVariableDeclaration-SimpleType-
    SimpleName` becomes `parameters > formal_parameter > type`. Varargs
    parameters have no `type` field, so their type comes from
    `parse.parameter_type_nodes`, the same helper the signature uses.

    Returns (name tokens, type tokens).
    """
    decl = method.after_method or method.before_method
    if decl is None or decl.is_file_scope:
        return [], []

    node = decl.node

    def raw(child) -> str:
        """tree-sitter carries each node's own bytes, so no file slice is needed."""
        if child is None:
            return ""
        try:
            return child.text.decode("utf-8", "replace")
        except Exception:
            return ""

    names = split_identifier(raw(node.child_by_field_name("name")))
    types = split_identifier(raw(node.child_by_field_name("type")))
    for ptype in parameter_type_nodes(node.child_by_field_name("parameters")):
        types.extend(split_identifier(raw(ptype)))
    return names, types


def _node_tokens(retained: RetainedNode, node) -> Tuple[List[str], List[str]]:
    """Identifier and static-type sub-tokens for one ast node."""
    identifier: List[str] = []
    types: List[str] = []
    if node is None:
        return identifier, types

    try:
        raw = node.text.decode("utf-8", "replace")
    except Exception:
        return identifier, types

    kind = retained.kind
    if kind in ("identifier", "type_identifier", "field_access", "scoped_identifier"):
        tokens = split_identifier(raw)
        if kind == "type_identifier":
            types.extend(tokens)
        else:
            identifier.extend(tokens)
    elif kind.endswith("_literal"):
        # JITLine abstracts literals and found it useful; JITGNN abstracted
        # further, including operators, and lost 0.09 AUC. So: literals only.
        identifier.append(f"<{kind}>")

    # A declaration carries its declared type, which is IVDetect's F3 and the
    # single largest jump in their ablation.
    if kind in ("local_variable_declaration", "formal_parameter", "field_declaration"):
        type_child = node.child_by_field_name("type")
        if type_child is not None:
            try:
                types.extend(
                    split_identifier(type_child.text.decode("utf-8", "replace"))
                )
            except Exception:
                pass
    return identifier, types


def _max_depth(decl_node, skip_methods: bool = False) -> int:
    """
    Deepest nesting inside a method, relative to its declaration.

    With ``skip_methods`` (the file scope), method declarations and everything
    inside them are left out, so the file scope measures only what sits outside
    every method, as its kind histogram does.

    Walked downwards with an explicit stack rather than upwards from every node.
    The upward version re-traversed the ancestor chain per node, which is
    quadratic and showed up in profiling on large methods.
    """
    if decl_node is None:
        return 0
    deepest = 0
    stack = [(decl_node, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > deepest:
            deepest = depth
        for child in node.children:
            if child.is_named and not (skip_methods and child.type in METHOD_KINDS):
                stack.append((child, depth + 1))
    return deepest


def _decl_size(decl) -> int:
    """Named nodes in a declaration. The file scope counts only nodes outside every method."""
    if decl is None:
        return 0
    count = 0
    stack = [decl.node]
    while stack:
        node = stack.pop()
        if decl.is_file_scope and node.type in METHOD_KINDS:
            continue
        count += 1
        stack.extend(c for c in node.children if c.is_named)
    return count


def build_file_nodes(
    pruned: PrunedFile,
    vocabulary: KindVocabulary,
    after: Optional[ParsedFile],
    before: Optional[ParsedFile],
    file_flags: Optional[Dict[str, bool]] = None,
) -> FileNodes:
    """
    Emit the `method` and `ast` nodes for one changed file.

    `file_flags` carries `is_test`, `is_config` and `is_source` down from the
    file node. The method inherits them rather than recomputing, because the
    classification helpers already exist in the inherited encoder and a second
    implementation would be a second thing to keep in step.
    """
    out = FileNodes(path=pruned.path)
    flags = file_flags or {}

    liz_after = _LizardMeasurements(after.source if after else None, pruned.path)
    liz_before = _LizardMeasurements(before.source if before else None, pruned.path)

    after_nodes = list(iter_named(after.root)) if after is not None else []
    before_nodes = list(iter_named(before.root)) if before is not None else []

    for method_index, method in enumerate(pruned.methods):
        record = _build_method_record(
            method, liz_after, liz_before, flags, pruned.path, pruned.degraded
        )
        out.methods.append(record)

        # Over the error budget: keep the method node and its parse_ok flag,
        # drop the ast nodes. See ParsedFile in parse.py.
        if not pruned.parse_ok:
            continue

        base = len(out.ast_nodes)
        for retained in method.nodes:
            node = None
            if retained.after_index is not None and after_nodes:
                node = after_nodes[retained.after_index]
            elif retained.before_index is not None and before_nodes:
                node = before_nodes[retained.before_index]

            identifier, types = _node_tokens(retained, node)
            out.ast_nodes.append(
                AstNodeRecord(
                    type_id=vocabulary.id_for(retained.kind),
                    kind=retained.kind,
                    action=retained.action,
                    depth=retained.depth,
                    n_children=retained.n_children,
                    sibling_index=retained.sibling_index,
                    subtree_size=retained.subtree_size,
                    is_leaf=retained.is_leaf,
                    identifier_tokens=identifier,
                    type_tokens=types,
                    file_path=pruned.path,
                    before_span=retained.before_span,
                    after_span=retained.after_span,
                    # prune.py numbers parents within the method; shift into
                    # the file's own index space.
                    parent=base + retained.parent if retained.parent >= 0 else -1,
                    method_index=method_index,
                )
            )

    return out


def _build_method_record(
    method: PrunedMethod,
    liz_after: _LizardMeasurements,
    liz_before: _LizardMeasurements,
    flags: Dict[str, bool],
    path: str,
    degraded: bool = False,
) -> MethodNodeRecord:
    after_decl = method.after_method
    before_decl = method.before_method

    # lizard measures functions only. The file scope's whole-file span would otherwise match
    # the largest function in the file and borrow its numbers, so the file scope gets none
    # and `is_file_scope` tells the model why.
    use_lizard = not method.is_file_scope
    fn_after = (
        liz_after.lookup(after_decl.name, after_decl.span)
        if after_decl is not None and use_lizard
        else None
    )
    fn_before = (
        liz_before.lookup(before_decl.name, before_decl.span)
        if before_decl is not None and use_lizard
        else None
    )

    def value(fn, attribute: str) -> float:
        return float(getattr(fn, attribute, 0) or 0) if fn is not None else 0.0

    ccn_before = value(fn_before, "cyclomatic_complexity")
    ccn_after = value(fn_after, "cyclomatic_complexity")
    nloc_before = value(fn_before, "nloc")
    nloc_after = value(fn_after, "nloc")
    tok_before = value(fn_before, "token_count")
    tok_after = value(fn_after, "token_count")
    par_before = float(len(fn_before.parameters)) if fn_before is not None else 0.0
    par_after = float(len(fn_after.parameters)) if fn_after is not None else 0.0

    measurements: Dict[str, float] = {
        "cyclomatic_before": ccn_before,
        "cyclomatic_after": ccn_after,
        "cyclomatic_delta": ccn_after - ccn_before,
        "nloc_before": nloc_before,
        "nloc_after": nloc_after,
        "nloc_delta": nloc_after - nloc_before,
        "token_count_before": tok_before,
        "token_count_after": tok_after,
        "token_count_delta": tok_after - tok_before,
        "n_params_before": par_before,
        "n_params_after": par_after,
        "max_depth_before": float(
            _max_depth(before_decl.node, method.is_file_scope) if before_decl is not None else 0
        ),
        "max_depth_after": float(
            _max_depth(after_decl.node, method.is_file_scope) if after_decl is not None else 0
        ),
        # Fukushima replaced raw LA and LD with relative churn, so we carry a
        # ratio rather than the counts. Both parts are syntax nodes: the nodes
        # the change touched (inserted, deleted, updated or moved) over the
        # declaration's size on both sides. It runs from 0 to 1, and an added or
        # deleted method is 1.
        "rel_churn": _relative_churn(method, before_decl, after_decl),
        "n_inserted": float(method.n_inserted),
        "n_deleted": float(method.n_deleted),
        "n_updated": float(method.n_updated),
        "n_moved": float(method.n_moved),
        "n_unchanged": float(method.n_unchanged),
        "subtree_size": float(method.subtree_size),
        "parse_ok": 1.0 if method.parse_ok else 0.0,
        "is_file_scope": 1.0 if method.is_file_scope else 0.0,
    }

    measurements.update(_kind_histogram(after_decl or before_decl))

    # Over the error budget, every measurement is zeroed and the flag says why
    # (docs/design/EXTENDING_THE_GNN.md section 5.4, NODE_FEATURE_DESIGN.md
    # section 2.4). lizard's numbers are matched to methods through spans taken
    # from the broken tree, so they cannot be trusted either.
    if not method.parse_ok:
        measurements = {name: 0.0 for name in measurements}
        measurements["parse_ok"] = 0.0
        measurements["is_file_scope"] = 1.0 if method.is_file_scope else 0.0

    for flag in ("is_test", "is_config", "is_source"):
        measurements[flag] = 1.0 if flags.get(flag) else 0.0

    name_tokens, type_tokens = _identity_tokens(method)
    return MethodNodeRecord(
        name=method.name,
        file_path=path,
        change_kind=method.change_kind,
        parse_ok=method.parse_ok,
        is_file_scope=method.is_file_scope,
        measurements=measurements,
        identity_tokens=name_tokens + type_tokens,
        name_tokens=name_tokens,
        type_tokens=type_tokens,
        span=after_decl.span if after_decl is not None else None,
        before_span=before_decl.span if before_decl is not None else None,
        diff_degraded=degraded,
    )


def _relative_churn(method: PrunedMethod, before_decl, after_decl) -> float:
    size = _decl_size(before_decl) + _decl_size(after_decl)
    if size <= 0:
        return 0.0
    touched = method.n_inserted + method.n_deleted + method.n_updated + method.n_moved
    return min(1.0, touched / size)


def _kind_histogram(decl) -> Dict[str, float]:
    """
    Count risk-relevant constructs over the whole method.

    These are per-method counts in the style of Xu's CK extras, as
    docs/impl/Graph/NODE_FEATURE_DESIGN.md specifies, so they read the whole
    declaration: the version the PR leaves behind, or the removed version for a
    deleted method. Counting only the retained region made them zero for every
    method in an added file, which retains no region at all, and made the same
    column mean something different for added and modified methods.

    The file scope counts only what sits outside every method, so a construct
    is never counted twice.
    """
    counts = {name: 0.0 for name in HISTOGRAM_KINDS}
    if decl is None:
        return counts
    stack = [decl.node]
    while stack:
        node = stack.pop()
        if decl.is_file_scope and node.type in METHOD_KINDS:
            continue
        for slot, kinds in HISTOGRAM_KINDS.items():
            if node.type in kinds:
                counts[slot] += 1.0
        stack.extend(c for c in node.children if c.is_named)
    return counts
