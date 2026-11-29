"""
Parse Java source into a syntax tree, with spans and a stable kind vocabulary.

tree-sitter is used rather than javalang for two measured reasons. It gives a
start line, an end line and byte offsets for **every** node, where javalang gives
a start position only and nothing at all for several node kinds; line-level
explanation needs an end line. And it returns a partial tree on unparseable
input, where javalang raises and loses the whole file, which matters because we
parse arbitrary historical revisions including code that never compiled.

See docs/impl/AST/AST_DATA_AVAILABILITY.md section 8.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

try:
    import tree_sitter_java
    from tree_sitter import Language, Node, Parser
except ImportError as exc:  # pragma: no cover - dependency guard
    raise ImportError(
        "tree-sitter and tree-sitter-java are required. "
        "pip install tree-sitter tree-sitter-java"
    ) from exc


# A file whose ERROR nodes cover more than this fraction of its bytes is treated
# as unparsed. Provisional: the distribution has not been measured yet, and
# docs/impl/Graph/NODE_FEATURE_DESIGN.md section 2.3 lists choosing it as open work.
DEFAULT_ERROR_BUDGET = 0.20

# Kinds that introduce a method-like scope. Records add compact constructors,
# and initialiser blocks hold statements that belong to no method at all.
METHOD_KINDS = frozenset(
    {
        "method_declaration",
        "constructor_declaration",
        "compact_constructor_declaration",
    }
)

# Used when a changed node has no enclosing method: field declarations, imports,
# annotations, static initialisers. They still belong somewhere, so they attach
# to a synthetic per-file scope rather than being dropped.
FILE_SCOPE_NAME = "<file-scope>"


@dataclass(frozen=True)
class Span:
    """Where a node sits, in both coordinate systems.

    Lines are what SARIF and the GitHub diff want. Bytes are what the renderer
    wants, because ``source[start_byte:end_byte]`` quotes the node exactly with
    no re-splitting. Both are bookkeeping and neither is ever a model feature.
    """

    start_line: int
    end_line: int
    start_byte: int
    end_byte: int

    def text(self, source: bytes) -> str:
        return source[self.start_byte : self.end_byte].decode("utf-8", "replace")

    def to_dict(self) -> dict:
        return {
            "start_line": self.start_line,
            "end_line": self.end_line,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
        }


def span_of(node: Node) -> Span:
    """tree-sitter rows are zero-based; everything downstream expects 1-based."""
    return Span(
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        start_byte=node.start_byte,
        end_byte=node.end_byte,
    )


class KindVocabulary:
    """
    Maps a syntax kind string to a small integer, stably.

    ``type_id`` indexes a learned ``nn.Embedding``, so if the mapping shifts
    between training and inference every row silently means something else. That
    is the same failure as KNOWN_ISSUES issue 8, where risk labels are mapped by
    positional index. So the vocabulary is generated once from the grammar,
    written to disk, and carries a digest that is stored alongside the graph
    version.

    The committed file `java_kinds.json` beside this module is the source of
    truth, and `JavaParser` loads it by default. Its order is the id order and
    is never re-sorted, so ids cannot shift. A kind the installed grammar has
    but the file lacks maps to index 0, the unknown slot, and is reported. To
    adopt it, `extended()` appends it at the end, which gives it a new id
    without renumbering any existing one.

    Previously the list was re-sorted on every construction, so a grammar that
    gained one kind shifted every id after it alphabetically, while the
    docstring said the opposite.
    """

    UNKNOWN_ID = 0
    UNKNOWN_KIND = "<unknown>"

    def __init__(self, kinds: Sequence[str], abi_version: int, grammar: str = "java"):
        # Order is preserved exactly: it is the id order. Duplicates keep their
        # first position.
        seen: Dict[str, None] = {}
        for kind in kinds:
            seen.setdefault(kind, None)
        self.kinds: Tuple[str, ...] = tuple(seen)
        self.abi_version = abi_version
        self.grammar = grammar
        self._index = {kind: i + 1 for i, kind in enumerate(self.kinds)}

    @classmethod
    def from_language(cls, language: Language, grammar: str = "java") -> "KindVocabulary":
        """
        A fresh vocabulary from a grammar, sorted so it does not depend on the
        grammar's internal numbering. Use this once, to create the committed
        file; after that, load the file and use `extended()`.
        """
        kinds = sorted(
            {
                language.node_kind_for_id(i)
                for i in range(language.node_kind_count)
                if language.node_kind_is_named(i)
            }
            - {None, ""}
        )
        return cls(kinds, abi_version=language.abi_version, grammar=grammar)

    def missing_from(self, language: Language) -> List[str]:
        """Named kinds the grammar has that this vocabulary does not, sorted."""
        return sorted(set(KindVocabulary.from_language(language).kinds) - set(self.kinds))

    def extended(self, new_kinds: Sequence[str]) -> "KindVocabulary":
        """A copy with unseen kinds appended at the end. Existing ids are unchanged."""
        return KindVocabulary(
            list(self.kinds) + [k for k in new_kinds if k not in self._index],
            abi_version=self.abi_version,
            grammar=self.grammar,
        )

    def id_for(self, kind: str) -> int:
        return self._index.get(kind, self.UNKNOWN_ID)

    def kind_for(self, type_id: int) -> str:
        if type_id == self.UNKNOWN_ID:
            return self.UNKNOWN_KIND
        return self.kinds[type_id - 1]

    def __len__(self) -> int:
        return len(self.kinds) + 1  # plus the unknown slot

    @property
    def digest(self) -> str:
        """Short hash of the vocabulary. Store this with the graph version."""
        payload = json.dumps(
            {"grammar": self.grammar, "abi": self.abi_version, "kinds": self.kinds},
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    def to_dict(self) -> dict:
        return {
            "grammar": self.grammar,
            "abi_version": self.abi_version,
            "digest": self.digest,
            "unknown_id": self.UNKNOWN_ID,
            "kinds": list(self.kinds),
        }

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2)
        logger.info(
            "Wrote kind vocabulary: %d kinds, digest %s, to %s",
            len(self.kinds),
            self.digest,
            path,
        )

    @classmethod
    def load(cls, path: str) -> "KindVocabulary":
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        vocab = cls(
            payload["kinds"],
            abi_version=payload.get("abi_version", 0),
            grammar=payload.get("grammar", "java"),
        )
        stored = payload.get("digest")
        if stored and stored != vocab.digest:
            raise ValueError(
                f"Vocabulary digest mismatch in {path}: file says {stored}, "
                f"recomputed {vocab.digest}. The file has been edited by hand."
            )
        return vocab


@dataclass
class MethodDecl:
    """One method-like scope in a parsed file."""

    name: str
    node: Node
    span: Span
    kind: str
    is_file_scope: bool = False
    # Parameter types, comma separated, for example "int, String...".
    params: str = ""

    @property
    def signature(self) -> str:
        """
        Name plus parameter types, for example `A.bar(int)`.

        The bare name is not unique in Java: overloads share it, and so do all
        of a class's constructors. Anything that has to tell two methods apart
        uses this, not `name`.
        """
        if self.is_file_scope:
            return self.name
        return f"{self.name}({self.params})"


@dataclass
class ParsedFile:
    """A parsed file, plus enough context to judge whether to trust it."""

    path: str
    source: bytes
    tree: object
    parse_ok: bool
    error_count: int = 0
    error_bytes: int = 0
    # parse_ok says the file is usable. has_error says recovery was needed to
    # get there. They differ because a MISSING token is zero-width, so a file
    # can be fully recovered with error_bytes == 0. Both are worth recording.
    # parse_ok gates the `ast` nodes: a file over the error budget emits none,
    # because a tree rebuilt around that much error is mostly recovery
    # artefact. Its `method` nodes are still emitted, carrying parse_ok as a
    # feature, because recovering methods from broken files is the reason
    # tree-sitter was chosen. has_error is a quality signal only.
    has_error: bool = False
    _methods: Optional[List[MethodDecl]] = field(default=None, repr=False)

    @property
    def root(self) -> Node:
        return self.tree.root_node

    @property
    def error_coverage(self) -> float:
        return self.error_bytes / len(self.source) if self.source else 0.0

    def methods(self) -> List[MethodDecl]:
        if self._methods is None:
            self._methods = find_methods(self.root, self.source, self.path)
        return self._methods


class JavaParser:
    """
    One parser plus one vocabulary, reused across files.

    tree-sitter parsers are cheap to call and not cheap to construct, so a caller
    processing a pull request should build one of these and keep it.
    """

    def __init__(
        self,
        vocabulary: Optional[KindVocabulary] = None,
        error_budget: float = DEFAULT_ERROR_BUDGET,
        strict: bool = False,
    ):
        self.language = Language(tree_sitter_java.language())
        self._parser = Parser(self.language)
        self.vocabulary = vocabulary or load_default_vocabulary(self.language, strict=strict)
        if strict and vocabulary is not None:
            problems = check_vocabulary(vocabulary, self.language)
            if problems:
                raise VocabularyMismatch("; ".join(problems))
        self.error_budget = error_budget

    def parse(self, source: Optional[bytes], path: str = "") -> Optional[ParsedFile]:
        """
        Parse one file. Returns None only when there is no source at all.

        A file that fails to parse still returns a ParsedFile with
        ``parse_ok=False``. The caller emits zeroed measurements and a flag
        rather than silently dropping it, so that "no structural signal" and
        "structural signal of zero" stay distinguishable.
        """
        if source is None:
            return None

        tree = self._parser.parse(source)
        error_count, error_bytes = _measure_errors(tree.root_node)
        coverage = error_bytes / len(source) if source else 0.0
        parse_ok = coverage <= self.error_budget

        if not parse_ok:
            logger.debug(
                "%s: ERROR nodes cover %.1f%% of the file, over the %.0f%% budget",
                path or "<unnamed>",
                coverage * 100,
                self.error_budget * 100,
            )

        return ParsedFile(
            path=path,
            source=source,
            tree=tree,
            parse_ok=parse_ok,
            error_count=error_count,
            error_bytes=error_bytes,
            has_error=bool(tree.root_node.has_error),
        )


def _measure_errors(root: Node) -> Tuple[int, int]:
    """
    Count ERROR and MISSING nodes and the bytes they cover.

    Does not descend into an ERROR node, because its children are also flagged
    and counting them would inflate the coverage well past 100 percent.
    """
    count = 0
    total_bytes = 0
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            count += 1
            total_bytes += node.end_byte - node.start_byte
            continue  # do not descend
        stack.extend(node.children)
    return count, total_bytes


def iter_named(node: Node) -> Iterator[Node]:
    """Every named descendant of ``node``, including itself, depth first.

    Anonymous nodes are punctuation and keywords. They carry no information the
    kind of the parent does not already give, and including them would roughly
    triple the node count.
    """
    stack = [node]
    while stack:
        current = stack.pop()
        if current.is_named:
            yield current
        # reversed so children come out in source order
        stack.extend(reversed(current.children))


def _method_name(node: Node, source: bytes) -> str:
    """The declared name, read from the grammar's `name` field."""
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return source[name_node.start_byte : name_node.end_byte].decode(
            "utf-8", "replace"
        )
    return "<anonymous>"


def _parameter_types(node: Node, source: bytes) -> str:
    """
    The declared parameter types, in order.

    Read from the grammar rather than the source text, so parameter names and
    annotations do not leak in. Two shapes need care: varargs has no `type`
    field, and C-style `int a[]` puts its brackets after the name.
    """
    params = node.child_by_field_name("parameters")
    if params is None:
        return ""

    def text(n: Node) -> str:
        return " ".join(source[n.start_byte : n.end_byte].decode("utf-8", "replace").split())

    types: List[str] = []
    for child, kind in _parameter_types_with_owner(params):
        if child.type == "formal_parameter":
            dims = child.child_by_field_name("dimensions")
            types.append(text(kind) + (text(dims) if dims is not None else ""))
        else:
            types.append(text(kind) + "...")
    return ", ".join(types)


def _parameter_types_with_owner(params: Optional[Node]) -> List[Tuple[Node, Node]]:
    """(parameter, its type node) for each formal or varargs parameter, in order."""
    out: List[Tuple[Node, Node]] = []
    if params is None:
        return out
    for child in params.children:
        if child.type == "formal_parameter":
            kind = child.child_by_field_name("type")
        elif child.type == "spread_parameter":
            # varargs has no `type` field: its type is the first named child that is
            # neither the modifiers nor the declarator
            kind = next(
                (
                    c for c in child.children
                    if c.is_named and c.type not in ("modifiers", "variable_declarator")
                ),
                None,
            )
        else:
            continue
        if kind is not None:
            out.append((child, kind))
    return out


def parameter_type_nodes(params: Optional[Node]) -> List[Node]:
    """The type node of each parameter in a `parameters` node, varargs included."""
    return [kind for _, kind in _parameter_types_with_owner(params)]


def _enclosing_type_name(node: Node, source: bytes) -> Optional[str]:
    """Walk up for the class or interface this method sits in, for a readable name."""
    parent = node.parent
    while parent is not None:
        if parent.type in (
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
            "annotation_type_declaration",
        ):
            name_node = parent.child_by_field_name("name")
            if name_node is not None:
                return source[name_node.start_byte : name_node.end_byte].decode(
                    "utf-8", "replace"
                )
            return None
        parent = parent.parent
    return None


def find_methods(root: Node, source: bytes, path: str = "") -> List[MethodDecl]:
    """
    Every method-like scope in the file, in source order.

    A synthetic ``<file-scope>`` entry is always appended. Field declarations,
    imports, annotations and static initialisers have no enclosing method, and
    they still change, so they attach there rather than being discarded.
    """
    methods: List[MethodDecl] = []
    for node in iter_named(root):
        if node.type not in METHOD_KINDS:
            continue
        simple = _method_name(node, source)
        owner = _enclosing_type_name(node, source)
        methods.append(
            MethodDecl(
                name=f"{owner}.{simple}" if owner else simple,
                node=node,
                span=span_of(node),
                kind=node.type,
                params=_parameter_types(node, source),
            )
        )

    methods.sort(key=lambda m: m.span.start_byte)
    methods.append(
        MethodDecl(
            name=FILE_SCOPE_NAME,
            node=root,
            span=span_of(root),
            kind="program",
            is_file_scope=True,
        )
    )
    return methods


def enclosing_method(node: Node, methods: Sequence[MethodDecl]) -> MethodDecl:
    """
    The innermost method containing ``node``, or the file scope.

    ``methods`` must come from ``find_methods`` on the same tree, so the file
    scope is last and is the guaranteed fallback.
    """
    best: Optional[MethodDecl] = None
    for method in methods:
        if method.is_file_scope:
            continue
        if (
            method.span.start_byte <= node.start_byte
            and node.end_byte <= method.span.end_byte
        ):
            # Nested and anonymous classes mean methods can contain methods.
            # The smallest containing span is the right owner.
            if best is None or (
                method.span.end_byte - method.span.start_byte
                < best.span.end_byte - best.span.start_byte
            ):
                best = method
    return best if best is not None else methods[-1]


# The committed vocabulary. Ids come from this file, not from whatever grammar
# happens to be installed.
DEFAULT_VOCABULARY_PATH = os.path.join(os.path.dirname(__file__), "java_kinds.json")


def build_default_vocabulary() -> KindVocabulary:
    """
    The Java vocabulary as the installed grammar defines it.

    For creating or refreshing `java_kinds.json` only. Code that emits nodes
    uses `load_default_vocabulary`, so its ids do not depend on the install.
    """
    return KindVocabulary.from_language(Language(tree_sitter_java.language()))


class VocabularyMismatch(RuntimeError):
    """The committed kind vocabulary does not match the installed grammar."""


def check_vocabulary(vocab: KindVocabulary, language: Language) -> List[str]:
    """
    Problems between the committed vocabulary and the installed grammar, as readable sentences.

    Two things are checked: the grammar's ABI version, and kinds the grammar has that the
    vocabulary lacks (those would all map to the unknown id).
    """
    problems: List[str] = []
    if vocab.abi_version and language.abi_version != vocab.abi_version:
        problems.append(
            f"the installed grammar has ABI {language.abi_version}, the vocabulary was made "
            f"from ABI {vocab.abi_version}"
        )
    missing = vocab.missing_from(language)
    if missing:
        problems.append(
            f"{len(missing)} node kind(s) in the installed grammar are not in "
            f"{os.path.basename(DEFAULT_VOCABULARY_PATH)}: {', '.join(missing[:10])}"
        )
    return problems


def load_default_vocabulary(language: Optional[Language] = None, strict: bool = False) -> KindVocabulary:
    """
    The committed vocabulary, checked against the installed grammar.

    Without ``strict``, a mismatch is logged once: new kinds get id 0 until the file is
    extended, and existing ids never move. With ``strict``, which graph builds use, a mismatch
    raises VocabularyMismatch, because a stored graph's kind ids must mean what the vocabulary
    digest recorded with it says.
    """
    vocab = KindVocabulary.load(DEFAULT_VOCABULARY_PATH)
    if language is not None:
        problems = check_vocabulary(vocab, language)
        if problems and strict:
            raise VocabularyMismatch("; ".join(problems) + ". Extend the file with "
                                     "KindVocabulary.extended() and rebuild, or install the pinned grammar.")
        for problem in problems:
            logger.warning("Kind vocabulary: %s.", problem)
    return vocab
