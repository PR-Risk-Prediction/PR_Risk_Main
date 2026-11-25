"""
S4: the real change of a PR, and the inputs of a real smaller PR (design Sections 8.3 and 9.3).

A real smaller PR is the same PR with the whole change to some of its files moved into a separate PR
(edit space E3 in RQ2, file occlusion in RQ3). Both parts must get the inputs the inherited pipeline
would have computed for them, so they are rebuilt the way that pipeline builds every PR:

  PR-level size and test inputs   The feature extractor took these from GitHub's list of the PR's
                                  changed files (FeatureExtraction/comprehensive_feature_extractor.py).
                                  Here they come from the same list, the PR's real change, read from
                                  the local clone. For an unedited PR this reproduces the stored values
                                  (s4_reproduce.py checks every PR).
  commit and file nodes           The graph builder makes these from the PR's commits as stored in
                                  PRs_With_Files. Each part keeps its share of every commit: the moved
                                  files' entries are taken out of each commit, its line counts are
                                  reduced by theirs, and a commit left with no files is dropped.
  text, intent, author history    unchanged for both parts: same author, same time, same title and
                                  description.

The real change is the diff from the PR's base to its head, as GitHub shows it. The head is the PR's
last commit (refs/prrisk/pr/N, fetched by tools/fetch_pr_refs.py). The base is found from the PR's own
commits (PRs_apache_kafka): the commits they build on that are not part of the PR. A branch that merged
its base branch in builds on several, and the latest one is the base, which is also what GitHub
compares against. This needs no base-branch name, and so also works for PRs opened against a release
branch, which the clone does not have.

Why not the stored file list: PRs_With_Files.files is the union of every commit's files. Merge commits
that bring the base branch into a PR add files the PR never changed, and a file changed in several
commits has its lines counted once per commit (KNOWN_ISSUES.md issue 30). Only files of the real change
can be moved out.

Two more gaps in the stored commits:

  missing commits   prepare_prs_with_files.py keeps a commit only if its file fetch returned files, so
                    a commit whose fetch failed is not in PRs_With_Files, and neither are its files.
                    Such a PR cannot be split, because that commit's share cannot be assigned to either
                    part (PRRecord.lost; KNOWN_ISSUES.md issue 31). A missing merge commit does no harm,
                    since a split keeps merge commits whole.
  renames           the stored rows never carry a renamed file's old path (KNOWN_ISSUES.md issue 26).
                    The names a file had inside the PR are read from the PR's own commits in the clone
                    instead (PRRecord.renames), so a file renamed and then edited or deleted moves out
                    with all its entries.

Nothing here writes to the database. Used by s4_reproduce.py, s7_rq3_rankers.py and the RQ2 searches.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

import numpy as np

from common import KAFKA_DB, MONGO_URI, REPO, use_training_modules

CLONE = REPO / "repos" / "kafka_repo"
PR_REF = "refs/prrisk/pr"
BUILDING = REPO / "HeterogeneousGraphBuilding"
for _p in (BUILDING / "graph_building", BUILDING):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from author_extractor import AuthorFeatureExtractor  # noqa: E402
from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up  # noqa: E402
# The real change and the document helpers live in the main pipeline since S9, so that graph builds
# and the study share one implementation. These names are re-exported for the study scripts.
from ast_pipeline.source_provider import (  # noqa: E402,F401
    RECORDED_COMMITS_CAP, STATUS, ChangedFile, PRClone, Unresolved)
from pr_documents import CollectionNames, iter_pr_documents  # noqa: E402
from real_change import (  # noqa: E402,F401
    UNION_FIELDS, aggregate_files, commit_names, commit_only as _commit_only,
    commit_without as _commit_without, coverage as _coverage, names_by_file as _names_by_file,
    names_of as _names_of, rename_links, row_lines as _lines, union_matches)

use_training_modules()
from data_utils import PRGraphDataset  # noqa: E402

# The extractor read the PR's files with GraphQL `files(first: 100)`, so its test and source inputs
# describe the first 100 files only. Total churn came from the PR's own totals, over all files.
GRAPHQL_FILES = 100

# The eight PR-level inputs that are recomputed. The other five PR inputs are text and intent.
PR_NUMBERS = ("total_churn", "num_commits", "test_inclusion", "test_churn", "test_files_count",
              "test_to_src_ratio", "src_churn", "src_files_count")

KAFKA_COLLECTIONS = CollectionNames(ml="ML_Features_apache_kafka", files="PRs_With_Files_apache_kafka",
                                    prs="PRs_apache_kafka")


def is_test_file(filename: str) -> bool:
    """
    The feature extractor's test-file rule, copied from
    FeatureExtraction/comprehensive_feature_extractor.py (is_test_file). That module is not imported
    because it loads GitHub tokens when imported. The graph builder's file nodes use a different rule
    (HeterogeneousGraphBuilding/utils.py), which the builder applies itself.
    """
    if not filename:
        return False
    path = filename.replace("\\", "/").lower()
    for part in (p for p in path.split("/") if p):
        if part in ("test", "tests", "spec", "specs", "__tests__"):
            return True
    base = os.path.basename(path)
    exts = r"(?:py|js|ts|java|kt|scala)"
    for pattern in (rf"^test[_\-.].+\.{exts}$", rf"^.+[_\-.]test\.{exts}$", rf"^.+\.test\.{exts}$",
                    rf"^.+\.spec\.{exts}$", rf"^(?:testcase|testsuite)\.{exts}$"):
        if re.match(pattern, base, re.IGNORECASE):
            return True
    # Applied to the lower-cased name, as in the original, so it matches only names already ending in "Test".
    return bool(re.match(r"^.+Test\.(?:java|kt|scala)$", base))


# ---------------------------------------------------------------------------
# The real change, from the local clone
# ---------------------------------------------------------------------------

class Clone(PRClone):
    """Read-only access to the local Kafka clone. The git logic is ast_pipeline.source_provider.PRClone."""

    def __init__(self, path=CLONE):
        super().__init__(path)


def pr_numbers(files: Sequence[ChangedFile], n_commits: int) -> Dict[str, object]:
    """The eight PR-level inputs, computed the way the feature extractor computed them."""
    test_churn = src_churn = test_n = src_n = 0
    for f in files[:GRAPHQL_FILES]:
        if is_test_file(f.path):
            test_churn, test_n = test_churn + f.churn, test_n + 1
        else:
            src_churn, src_n = src_churn + f.churn, src_n + 1
    additions = sum(f.additions for f in files)
    deletions = sum(f.deletions for f in files)
    return {
        "total_churn": additions + deletions, "num_commits": int(n_commits),
        "test_inclusion": test_n > 0, "test_churn": test_churn, "test_files_count": test_n,
        "test_to_src_ratio": round(test_churn / src_churn, 3) if src_churn > 0 else 0.0,
        "src_churn": src_churn, "src_files_count": src_n,
        # bookkeeping fields of the extractor that go with them (not model inputs)
        "additions": additions, "deletions": deletions, "files_changed": len(files),
    }


def numbers_match(computed: Dict[str, object], stored: Dict[str, object]) -> Dict[str, bool]:
    out = {}
    for k in PR_NUMBERS:
        a, b = computed.get(k), stored.get(k)
        try:
            out[k] = b is not None and abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
        except (TypeError, ValueError):
            out[k] = False
    return out


# ---------------------------------------------------------------------------
# A PR record, and splitting it
# ---------------------------------------------------------------------------

@dataclass
class PRRecord:
    """What the graph builder needs for one PR, plus its real change."""
    pr_number: int
    ml: dict                            # ML_Features document (the PR-level and author inputs)
    raw: dict                           # PRs_With_Files document (commits with their files)
    changed: List[ChangedFile]          # the real change, in GitHub's order
    n_commits: int                      # the PR's commits on GitHub (PRs collection), as the extractor counted
    base: str = ""
    head: str = ""
    merges: frozenset = frozenset()     # merge commits in the PR branch
    renames: Tuple[Tuple[str, str], ...] = ()   # (old, new) renames by the PR's own commits, from the clone
    unrecorded: Tuple[str, ...] = ()    # the PR's commits that PRs_With_Files does not hold
    lost: Tuple[str, ...] = ()          # those of them, merges aside, that changed files: their files are
                                        # not in the graph
    part: str = "original"              # original, remaining or moved
    moved: Tuple[str, ...] = field(default_factory=tuple)


ML_PROJECTION = {"raw_diff": 0, "cleaned_diff": 0}
RAW_PROJECTION = {"files.patch": 0, "commits.files.patch": 0}


def load_records(db, clone: Clone, prs: Iterable[int], batch: int = 200,
                 patches: bool = False) -> Iterator[Tuple[int, Optional[PRRecord], str]]:
    """
    Yields (pr_number, record or None, reason). Documents are read in batches, because PRs_With_Files
    and ML_Features have no index on pr_number. Patches are left out unless asked for (model A does
    not use them).
    """
    for n, docs, reason in iter_pr_documents(db, prs, KAFKA_COLLECTIONS, batch=batch, patches=patches):
        if docs is None:
            yield n, None, reason
            continue
        shas = docs.commit_shas
        try:
            base, head = clone.anchors(n, shas)
            changed = clone.real_change(base, head)
            merges = clone.merge_commits(base, head)
            renames = clone.renames(base, head)
        except Unresolved as e:
            yield n, None, str(e)
            continue
        if not changed:
            yield n, None, "empty real change"
            continue
        recorded = {c.get("sha") for c in docs.raw.get("commits") or []}
        unrecorded = tuple(s for s in dict.fromkeys(shas) if s and s not in recorded)
        # A missing merge commit only leaves base-branch files out of the graph, and a split keeps
        # merge commits whole, so only the PR's own commits count as lost.
        lost = tuple(s for s in unrecorded if s not in merges and clone.changes_files(s))
        yield n, PRRecord(pr_number=n, ml=docs.ml, raw=docs.raw, changed=changed, n_commits=len(shas),
                          base=base, head=head, merges=merges, renames=renames, unrecorded=unrecorded,
                          lost=lost), "ok"


def _links(rec: PRRecord) -> List[Tuple[str, str]]:
    """(old, new) name pairs inside the PR (graph_building/real_change.py, rename_links)."""
    return rename_links(rec.raw, rec.renames)


def names_by_file(rec: PRRecord) -> Dict[str, set]:
    """For each file of the real change, the names its entries have in the PR's commits."""
    return _names_by_file(rec.changed, rec.raw, rec.renames)


def _commit_names(rec: PRRecord) -> Tuple[set, set]:
    """File names in the PR's stored commits: (in commits other than merge commits, in merge commits)."""
    return commit_names(rec.raw, rec.merges)


def coverage(rec: PRRecord, by_file: Optional[Dict[str, set]] = None) -> Dict[str, str]:
    """For each file of the real change: "own", "merge only" or "absent" (graph_building/real_change.py)."""
    return _coverage(rec.changed, rec.raw, rec.merges, rec.renames, by_file)


def _with_numbers(ml: dict, files: Sequence[ChangedFile], n_commits: int) -> dict:
    new = dict(ml)
    new.update(pr_numbers(files, n_commits))
    return new


def split(rec: PRRecord, moved_paths: Sequence[str]) -> Tuple[PRRecord, PRRecord]:
    """
    (remaining, moved): the PR without the given files of its real change, and those files as a PR
    of their own. Both keep the PR's number, author, time, title and description.

    Commits: each moved file's entries leave every commit. A commit left with no files is dropped from
    the remaining PR, and the commits that touched moved files form the moved PR. Merge commits stay
    whole with the remaining PR: their stored files are the base branch's changes, which the remaining
    branch would still merge in, while the moved PR is a fresh branch without them. Commits the PR has
    on GitHub that change no file also stay. Each part's file list is then rebuilt from its commits the
    way prepare_prs_with_files.py built the stored one (aggregate_files).

    Raises ValueError, with a reason that starts with a fixed phrase, when the split is not possible:
    "commits missing" (rec.lost), "merge only" (only merge commits change a moved file) or "not
    recorded" (no stored commit does).
    """
    moved_paths = list(dict.fromkeys(moved_paths))
    paths = [f.path for f in rec.changed]
    unknown = [p for p in moved_paths if p not in paths]
    if unknown:
        raise ValueError(f"not in the real change of PR {rec.pr_number}: {unknown}")
    if not moved_paths or len(moved_paths) >= len(paths):
        raise ValueError("move at least one file and keep at least one")
    if rec.lost:
        raise ValueError(f"commits missing: {len(rec.lost)} commit(s) of PR {rec.pr_number} that changed files "
                         "are not in PRs_With_Files")
    keep = [f for f in rec.changed if f.path not in moved_paths]
    gone = [f for f in rec.changed if f.path in moved_paths]
    links = _links(rec)
    own, merge = _commit_names(rec)
    names = set()
    for f in gone:
        mine = _names_of([f], set(paths) - {f.path}, links)
        if not mine & own:
            reason = "merge only" if mine & merge else "not recorded"
            raise ValueError(f"{reason}: no commit of PR {rec.pr_number} other than a merge commit changes {f.path}")
        names |= mine

    remaining_commits, moved_commits, emptied = [], [], 0
    for c in rec.raw.get("commits") or []:
        files = c.get("files") or []
        out = [f for f in files if f.get("filename") in names]
        if not out or c.get("sha") in rec.merges:
            remaining_commits.append(c)
            continue
        stay = [f for f in files if f.get("filename") not in names]
        if stay:
            remaining_commits.append(_commit_without(c, stay, out))
        else:
            emptied += 1
        moved_commits.append(_commit_only(c, out))
    if not moved_commits:                               # cannot happen after the check above
        raise ValueError(f"not recorded: no commit of PR {rec.pr_number} changes {moved_paths}")

    remaining_raw = {**rec.raw, "commits": remaining_commits, "files": aggregate_files(remaining_commits)}
    moved_raw = {**rec.raw, "commits": moved_commits, "files": aggregate_files(moved_commits)}
    n_remaining = rec.n_commits - emptied
    remaining = replace(rec, ml=_with_numbers(rec.ml, keep, n_remaining), raw=remaining_raw, changed=keep,
                        n_commits=n_remaining, part="remaining", moved=tuple(moved_paths))
    moved = replace(rec, ml=_with_numbers(rec.ml, gone, len(moved_commits)), raw=moved_raw, changed=gone,
                    n_commits=len(moved_commits), part="moved", moved=tuple(moved_paths))
    return remaining, moved


def recomputed(rec: PRRecord) -> PRRecord:
    """The unedited PR with its eight PR-level inputs recomputed from the real change (for the check)."""
    return replace(rec, ml=_with_numbers(rec.ml, rec.changed, rec.n_commits))


# ---------------------------------------------------------------------------
# Building and comparing graphs
# ---------------------------------------------------------------------------

def quiet_builder_logs() -> None:
    for name in ("build_hetero_graph_bottom_up", "author_extractor", "node_encoders", "edge_builders",
                 "node_encoders_with_embedding"):
        logging.getLogger(name).setLevel(logging.WARNING)


class GraphBuilder:
    """Model A's graph build (the builder's defaults), on given documents, with one shared author cache."""

    def __init__(self, db, repo_owner: str = "apache", repo_name: str = "kafka"):
        quiet_builder_logs()
        self.db = db
        self.repo_owner, self.repo_name = repo_owner, repo_name
        self.extractor = AuthorFeatureExtractor(db, repo_owner, repo_name)

    def build(self, rec: PRRecord) -> Optional[dict]:
        return build_heterogeneous_graph_bottom_up(
            pr_number=rec.pr_number, repo_owner=self.repo_owner, repo_name=self.repo_name, db=self.db,
            use_file_file_edges=True, use_embeddings=False, use_imports=False, n_similar_prs=0,
            pr_features_doc=rec.ml, pr_raw_doc=rec.raw, author_extractor=self.extractor)


_LOADER = PRGraphDataset.__new__(PRGraphDataset)


def to_data(graph: dict):
    """The graph as the training loader makes it (None if it has no file nodes)."""
    return _LOADER._dict_to_hetero_data(graph)


NODE_TYPES = ("pr", "commit", "file", "author")
LISTS = {"file": ("filenames", "owner_pr"), "author": ("identifiers", "owner_pr", "is_pr_author"),
         "commit": ("owner_pr",), "pr": ("pr_numbers",)}


def graph_differences(a: dict, b: dict) -> List[str]:
    """What differs between two graph dicts, ignoring patch texts and build metadata."""
    out = []
    for key in ("pr_number", "label", "pr_created_at"):
        if a.get(key) != b.get(key):
            out.append(key)
    for nt in NODE_TYPES:
        xa, xb = np.asarray(a[nt]["x"], dtype=np.float32), np.asarray(b[nt]["x"], dtype=np.float32)
        if a[nt]["num_nodes"] != b[nt]["num_nodes"] or xa.size != xb.size or \
                (xa.size and not np.array_equal(xa.reshape(len(xa), -1), xb.reshape(len(xb), -1))):
            out.append(f"{nt}.x")
        for name in LISTS[nt]:
            if list(a[nt].get(name, [])) != list(b[nt].get(name, [])):
                out.append(f"{nt}.{name}")
    for key in a:
        if isinstance(key, tuple):
            ea, eb = np.asarray(a[key]["edge_index"]), np.asarray(b.get(key, {}).get("edge_index", []))
            if ea.size != eb.size or (ea.size and not np.array_equal(ea, eb)):
                out.append("edges " + key[1])
    return out


def mongo_db():
    from pymongo import MongoClient
    return MongoClient(MONGO_URI)[KAFKA_DB]
