"""
Build one PR's version 6 graph: the inherited part as model A builds it, from documents made consistent
with the PR's real change, plus method and AST nodes from the changed Java files.

`build_pr_graph` is the one entry point. The batch driver (build_code_graphs.py), the score-one-PR
command (graph_training/score_pr.py) and later the counterfactual explainer all call it, so every
graph of this version is made the same way.

    ctx = make_context(db, "repos/kafka_repo", "apache", "kafka")
    result = build_pr_graph(4455, ctx)
    result.graph, result.status, result.reason, result.summary

With `text_embeddings=True` the inherited part is built as model B builds it: the seniors' CodeBERT
encoders embed the PR text, the commit messages and each file's own PR diff (pr_diff.file_diff, base to
head), so the embedded code follows the real change. With `code_nodes=False` the method and ast stores
are left empty (Stage 3 CF study, the model without the new nodes).
"""

from __future__ import annotations

import hashlib
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from ast_pipeline import diff as ast_diff
from ast_pipeline.parse import JavaParser
from ast_pipeline.prune import AST_NODES_FOR_ADDED_FILES
from ast_pipeline.source_provider import PRClone, Unresolved
from ast_pipeline.versions import check_pinned_versions
from author_extractor import AuthorFeatureExtractor
from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up
from code_nodes import MissingSide, assemble_code_nodes, attach_code_nodes, code_nodes_for_file, flags_from_file_node
from graph_schema import CODE_EDGE_TYPES, CODE_GRAPH_VERSION, EDGE_TYPES, NODE_TYPES, TEXT_EMBEDDING_DIM, schema_digest
from pr_diff import DIFF_ID, decode, embeddable, file_diff
from pr_documents import CollectionNames, PRDocuments, iter_pr_documents
from real_change import clean_pr_documents

PACKAGE_ROOT = Path(__file__).resolve().parents[1]          # HeterogeneousGraphBuilding
REPO_ROOT = PACKAGE_ROOT.parent

# Every source file whose code shapes a version 6 graph. Their digest is stored in each graph, and a
# build skips a PR only when its graph was made by the same code.
PIPELINE_FILES = (
    "HeterogeneousGraphBuilding/ast_pipeline/parse.py",
    "HeterogeneousGraphBuilding/ast_pipeline/diff.py",
    "HeterogeneousGraphBuilding/ast_pipeline/prune.py",
    "HeterogeneousGraphBuilding/ast_pipeline/nodes.py",
    "HeterogeneousGraphBuilding/ast_pipeline/source_provider.py",
    "HeterogeneousGraphBuilding/ast_pipeline/java_kinds.json",
    "HeterogeneousGraphBuilding/graph_building/code_nodes.py",
    "HeterogeneousGraphBuilding/graph_building/real_change.py",
    "HeterogeneousGraphBuilding/graph_building/pr_documents.py",
    "HeterogeneousGraphBuilding/graph_building/pr_graph.py",
    "HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py",
    "HeterogeneousGraphBuilding/graph_building/node_encoders.py",
    "HeterogeneousGraphBuilding/graph_building/edge_builders.py",
    "HeterogeneousGraphBuilding/graph_building/author_extractor.py",
    "HeterogeneousGraphBuilding/utils.py",
    "HeterogeneousGraphBuilding/graph_schema.py",
)
# Files that shape the text embeddings. Only builds that embed text add them to the pipeline digest.
EMBEDDING_FILES = (
    "HeterogeneousGraphBuilding/graph_building/pr_diff.py",
    "HeterogeneousGraphBuilding/graph_building/node_encoders_with_embedding.py",
    "HeterogeneousGraphBuilding/graph_building/text_embedding/clean_text.py",
    "HeterogeneousGraphBuilding/graph_building/text_embedding/codebert_embedding.py",
)
# What a text-embedding build embeds, and how. The encoders are the seniors' own (model B); only the code
# text differs from theirs: each file's own PR diff instead of one commit's stored patch.
TEXT_EMBEDDINGS = {
    "model": "microsoft/codebert-base", "dim": TEXT_EMBEDDING_DIM, "max_length": 128, "pooling": "mean",
    "cleaning": "clean_code_patch", "diff": DIFF_ID,
    "texts": "PR title and body, commit messages, each real-change file's own PR diff",
}


def is_java(path: str) -> bool:
    return path.endswith(".java")


def _short_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def pipeline_digest(extra_files=()) -> str:
    """Hash of the graph-shaping source files, with line endings normalised so Windows and Linux agree."""
    h = hashlib.sha256()
    for rel in PIPELINE_FILES + tuple(extra_files):
        h.update(rel.encode() + b"\0")
        h.update((REPO_ROOT / rel).read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def _git_out(*args: str) -> Optional[str]:
    try:
        proc = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def code_identity() -> Dict[str, object]:
    """Which commit of this repository built the graph, and whether the pipeline files had local edits."""
    dirty = _git_out("status", "--porcelain", "--", *PIPELINE_FILES)
    return {"code_commit": _git_out("rev-parse", "HEAD"), "code_dirty": bool(dirty) if dirty is not None else None,
            "git_version": _git_out("--version")}


@dataclass
class BuildContext:
    db: object
    clone: PRClone
    parser: JavaParser
    repo_owner: str
    repo_name: str
    names: CollectionNames
    author_extractor: AuthorFeatureExtractor
    identity: Dict[str, object]
    ast_nodes_for_added_files: bool = AST_NODES_FOR_ADDED_FILES
    use_file_file_edges: bool = True
    text_embeddings: bool = False
    code_nodes: bool = True

    def close(self) -> None:
        self.clone.close()


def make_context(db, repo_path, repo_owner: str, repo_name: str, *, allow_version_mismatch: bool = False,
                 names: Optional[CollectionNames] = None, ast_nodes_for_added_files: bool = AST_NODES_FOR_ADDED_FILES,
                 use_file_file_edges: bool = True, text_embeddings: bool = False,
                 code_nodes: bool = True) -> BuildContext:
    """
    Everything a build needs, checked once: pinned package versions, the kind vocabulary against the
    grammar, the clone and the collection names. Without code nodes the pinned lizard and tree-sitter
    versions shape nothing, so they are recorded but not enforced.
    """
    versions = check_pinned_versions(strict=not allow_version_mismatch and code_nodes)
    parser = JavaParser(strict=True)
    clone = PRClone(repo_path)
    names = names or CollectionNames.for_repo(db, repo_owner, repo_name)
    config = {
        "repo": f"{repo_owner}/{repo_name}", "collections": names.as_dict(),
        "ast_nodes_for_added_files": bool(ast_nodes_for_added_files),
        "use_file_file_edges": bool(use_file_file_edges), "error_budget": parser.error_budget,
        "max_nodes_for_bottom_up": ast_diff.MAX_NODES_FOR_BOTTOM_UP,
        "inherited_build": "model A: no text or code embeddings, no sibling PRs, no import edges",
    }
    # Added only when used, so a build without them keeps the configuration it always had.
    if text_embeddings:
        config["text_embeddings"] = TEXT_EMBEDDINGS
        config["inherited_build"] = ("model B encoders: text and code embeddings, the code text being each "
                                     "file's own PR diff; no sibling PRs, no import edges")
    if not code_nodes:
        config["code_nodes"] = False
    code = code_identity()
    identity = {
        "graph_version": CODE_GRAPH_VERSION,
        "schema_digest": schema_digest(),
        "pipeline_digest": pipeline_digest(EMBEDDING_FILES if text_embeddings else ()),
        "config": config,
        "config_digest": _short_hash(repr(sorted(config.items())).encode()),
        "kind_vocabulary_digest": parser.vocabulary.digest,
        "kind_vocabulary_size": len(parser.vocabulary),
        "grammar_abi": parser.language.abi_version,
        "versions": versions,
        # lizard, tree-sitter and git (rename detection) shape the graphs as much as the code does
        "versions_digest": _short_hash(repr((sorted(versions.items()), code["git_version"])).encode()),
        **code,
    }
    if text_embeddings:
        identity["text_embeddings"] = TEXT_EMBEDDINGS          # graph_schema.node_widths reads this
    return BuildContext(db=db, clone=clone, parser=parser, repo_owner=repo_owner, repo_name=repo_name, names=names,
                        author_extractor=AuthorFeatureExtractor(db, repo_owner, repo_name), identity=identity,
                        ast_nodes_for_added_files=ast_nodes_for_added_files, use_file_file_edges=use_file_file_edges,
                        text_embeddings=text_embeddings, code_nodes=code_nodes)


@dataclass
class PRBuild:
    pr_number: int
    graph: Optional[dict]
    status: str                      # built or skipped
    reason: str = ""
    summary: Dict[str, object] = field(default_factory=dict)


def _token_counts(store: dict) -> Dict[str, int]:
    ptr = store["tok_ptr"]
    counts = Counter(int(ptr[i + 1] - ptr[i]) for i in range(len(ptr) - 1))
    return {str(k): v for k, v in sorted(counts.items())}


def graph_summary(graph: dict) -> Dict[str, object]:
    """Node and edge counts of a version 6 graph, for the build summary and the index row."""
    return {
        "nodes": {t: int(graph[t]["num_nodes"]) for t in NODE_TYPES},
        "edges": {"|".join(e): int(graph[e]["edge_index"].shape[1]) for e in EDGE_TYPES if e in graph},
        "code_edges": sum(int(graph[e]["edge_index"].shape[1]) for e in CODE_EDGE_TYPES),
        "tokens_per_node": {"method": _token_counts(graph["method"]), "ast": _token_counts(graph["ast"])},
    }


def build_pr_graph(pr_number: int, ctx: BuildContext, docs: Optional[PRDocuments] = None) -> PRBuild:
    """One PR's version 6 graph, or a skip with its reason. Reads MongoDB only when `docs` is not given."""
    started = time.perf_counter()
    pr_number = int(pr_number)
    if docs is None:
        found = next(iter_pr_documents(ctx.db, [pr_number], ctx.names), None)
        docs = found[1] if found else None
        if docs is None:
            return PRBuild(pr_number, None, "skipped", found[2] if found else "missing document")

    try:
        change = ctx.clone.resolve(pr_number, docs.commit_shas)
    except Unresolved as exc:
        return PRBuild(pr_number, None, "skipped", str(exc))
    if not change.files:
        return PRBuild(pr_number, None, "skipped", "empty real change")

    blobs: Dict[tuple, Optional[bytes]] = {}

    def blob(sha: str, path: str) -> Optional[bytes]:
        if (sha, path) not in blobs:
            blobs[(sha, path)] = ctx.clone.file_at(sha, path)
        return blobs[(sha, path)]

    patches, missing_text = None, []
    if ctx.text_embeddings:
        patches = {}
        for f in change.files:
            base = blob(change.base, f.old_path or f.path) if f.status != "added" else None
            head = blob(change.head, f.path) if f.status != "removed" else None
            if (f.status != "added" and base is None) or (f.status != "removed" and head is None):
                missing_text.append(f.path)               # a side git should have: embedded as no text
                patches[f.path] = ""
                continue
            patches[f.path] = embeddable(file_diff(decode(base), decode(head)))

    cleaned = clean_pr_documents(docs.raw, change.files, change.merges, change.renames, patches=patches)
    graph = build_heterogeneous_graph_bottom_up(
        pr_number=pr_number, repo_owner=ctx.repo_owner, repo_name=ctx.repo_name, db=ctx.db,
        use_file_file_edges=ctx.use_file_file_edges, use_embeddings=ctx.text_embeddings, use_imports=False,
        n_similar_prs=0,
        pr_features_doc=docs.ml, pr_raw_doc=cleaned.raw, author_extractor=ctx.author_extractor,
        file_name_aliases=cleaned.aliases)
    if graph is None:
        return PRBuild(pr_number, None, "skipped", "the inherited builder returned no graph")

    files, missing, parse_failed, degraded, java = [], [], 0, 0, 0
    for index, f in enumerate(change.files):
        if not is_java(f.path):
            continue
        java += 1
        if not ctx.code_nodes:
            continue
        # A file that git calls renamed from another language (a Scala class ported to Java, matched through
        # its licence header) has no Java version to compare with. Its code is new, whatever its file node says.
        ported = bool(f.old_path) and not is_java(f.old_path)
        status = "added" if ported and f.status not in ("added", "removed") else f.status
        base = blob(change.base, f.old_path or f.path) if status != "added" else None
        head = blob(change.head, f.path) if status != "removed" else None
        try:
            nodes = code_nodes_for_file(base, head, f.path, status, flags_from_file_node(graph["file"]["x"][index]),
                                        ctx.parser, old_path=None if ported else f.old_path,
                                        ast_nodes_for_added_files=ctx.ast_nodes_for_added_files)
        except MissingSide:
            missing.append(f.path)
            continue
        files.append((index, nodes))
        parse_failed += 0 if nodes.info["parse_ok"] else 1
        degraded += 1 if nodes.info["degraded"] else 0

    build = {
        **ctx.identity,
        "pr_number": pr_number, "base": change.base, "head": change.head,
        "real_change": {"files": len(change.files), "java_files": java, "merge_commits": len(change.merges),
                        "renames": len(change.renames)},
        "cleaning": dict(cleaned.stats),
        "missing_sides": missing,
    }
    if ctx.text_embeddings:
        build["missing_text"] = missing_text
    commit_shas = [c.get("sha") or "" for c in cleaned.raw.get("commits") or []]
    graph = attach_code_nodes(graph, assemble_code_nodes(files), change.files, commit_shas, build)

    summary = {
        "base": change.base, "head": change.head, "files": len(change.files), "java_files": java,
        "missing_sides": len(missing), "parse_failed_files": parse_failed, "degraded_files": degraded,
        **({"missing_text": len(missing_text)} if ctx.text_embeddings else {}),
        **{f"cleaning_{k}": v for k, v in cleaned.stats.items()},
        **graph_summary(graph),
        "seconds": round(time.perf_counter() - started, 3),
    }
    return PRBuild(pr_number, graph, "built", "", summary)
