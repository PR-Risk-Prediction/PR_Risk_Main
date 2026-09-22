"""
Resolve a pull request to two commits, and serve the content of each changed file.

The anchor is `merge-base(default_branch, pr_head)` to `pr_head`, not the merge
commit. The merge commit does not exist when a pull request opens, which is when
the model has to run, so training on it would be train and serve skew. Measured
on Kafka, 40 percent of pull requests have no merge commit at all.

Everything here reads the local clone. There are no API calls and no rate limits,
but the clone must have the PR head, which `tools/fetch_pr_refs.py` provides.

See docs/impl/AST_DATA_AVAILABILITY.md sections 2.3 and 7.
"""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Optional, Sequence

logger = logging.getLogger(__name__)

# Tried in order when the caller does not name a branch. Projects differ:
# Kafka uses trunk, most others use main or master.
DEFAULT_BRANCH_CANDIDATES = ("trunk", "main", "master", "develop")

# Where tools/fetch_pr_refs.py puts PR heads.
PR_REF_NAMESPACE = "refs/prrisk/pr"


class SourceUnavailable(RuntimeError):
    """The requested content could not be resolved from the clone."""


@dataclass(frozen=True)
class FileVersions:
    """Both sides of one changed file. Either side may be absent."""

    path: str
    before: Optional[bytes]
    after: Optional[bytes]
    before_path: Optional[str] = None
    after_path: Optional[str] = None

    @property
    def is_added(self) -> bool:
        return self.before is None and self.after is not None

    @property
    def is_removed(self) -> bool:
        return self.before is not None and self.after is None

    @property
    def is_renamed(self) -> bool:
        return (
            self.before_path is not None
            and self.after_path is not None
            and self.before_path != self.after_path
        )


class GitSourceProvider:
    """
    Serves file content at arbitrary commits from a local clone.

    One instance per repository. Commit lookups are cached because a pull request
    asks for the same two commits once per changed file.
    """

    def __init__(self, repo_path: str, default_branch: Optional[str] = None):
        if not os.path.isdir(os.path.join(repo_path, ".git")):
            raise SourceUnavailable(f"Not a git clone: {repo_path}")
        self.repo_path = os.path.abspath(repo_path)
        self._default_branch = default_branch or self._detect_default_branch()
        logger.debug(
            "GitSourceProvider on %s, default branch %s",
            self.repo_path,
            self._default_branch,
        )

    # ---------------------------------------------------------------- internals

    def _git(
        self, args: Sequence[str], binary: bool = False, timeout: int = 120
    ) -> Optional[bytes]:
        """Run git. Returns None on a non-zero exit rather than raising."""
        proc = subprocess.run(
            ["git", "-C", self.repo_path, *args],
            capture_output=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout if binary else proc.stdout

    def _detect_default_branch(self) -> str:
        """Ask the clone which branch is default, then fall back to a known list."""
        out = self._git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"])
        if out:
            name = out.decode("utf-8", "replace").strip()
            if name:
                return name.rsplit("/", 1)[-1]

        for candidate in DEFAULT_BRANCH_CANDIDATES:
            if self._git(["rev-parse", "--verify", "--quiet", candidate]):
                return candidate
            remote_ref = f"origin/{candidate}"
            if self._git(["rev-parse", "--verify", "--quiet", remote_ref]):
                return remote_ref

        raise SourceUnavailable(
            f"Could not determine the default branch of {self.repo_path}. "
            "Pass default_branch explicitly."
        )

    @property
    def default_branch(self) -> str:
        return self._default_branch

    # ---------------------------------------------------------------- commits

    def has_commit(self, sha: str) -> bool:
        """True when the object exists locally. False means fetch_pr_refs is needed."""
        return self._git(["cat-file", "-e", f"{sha}^{{commit}}"]) is not None

    def resolve_pr_head(self, pr_number: int, stored_sha: Optional[str] = None) -> str:
        """
        The commit the pull request proposes.

        Prefers the fetched ref, because a force-push moves the head and the ref
        follows while a stored sha does not. Falls back to the stored sha.
        """
        ref = f"{PR_REF_NAMESPACE}/{pr_number}"
        out = self._git(["rev-parse", "--verify", "--quiet", ref])
        if out:
            return out.decode().strip()

        if stored_sha and self.has_commit(stored_sha):
            logger.debug("PR #%s: no fetched ref, using stored sha", pr_number)
            return stored_sha

        raise SourceUnavailable(
            f"PR #{pr_number} head is not in the clone. "
            f"Run tools/fetch_pr_refs.py for this repository."
        )

    @lru_cache(maxsize=4096)
    def merge_base(self, head_sha: str) -> str:
        """
        Where the pull request branched from the default branch.

        This is the `before` anchor. Not the parent of the first commit, which for
        a long-lived branch can sit far behind and would sweep in other people's
        work.
        """
        out = self._git(["merge-base", self._default_branch, head_sha])
        if not out:
            raise SourceUnavailable(
                f"No merge base between {self._default_branch} and {head_sha[:10]}"
            )
        return out.decode().strip()

    # ---------------------------------------------------------------- content

    def file_at(self, sha: str, path: str) -> Optional[bytes]:
        """
        File content at a commit, or None when the path does not exist there.

        None is an expected answer, not an error: an added file has no before-side
        and a removed file has no after-side.
        """
        return self._git(["show", f"{sha}:{path}"], binary=True)

    def line_count(self, sha: str, path: str) -> int:
        """
        Lines in the file before the change. This is Kamei's `LT`.

        Computed here because the blob is already being fetched, so it costs
        nothing extra. See docs/impl/FEATURE_EXPANSION_AND_EXPERIMENT.md section 2.
        """
        content = self.file_at(sha, path)
        if content is None:
            return 0
        return content.count(b"\n") + (0 if content.endswith(b"\n") else 1)

    def versions_for_file(
        self,
        base_sha: str,
        head_sha: str,
        path: str,
        status: str,
        previous_filename: Optional[str] = None,
    ) -> FileVersions:
        """
        Both sides of one changed file.

        `status` is GitHub's value. Note it emits `removed`, not `deleted`; the
        inherited file encoder tests for `deleted` and so has never fired. See
        KNOWN_ISSUES.md issue 24.
        """
        status = (status or "").lower()
        before_path = previous_filename if status == "renamed" else path
        after_path = path

        before: Optional[bytes] = None
        after: Optional[bytes] = None

        if status != "added":
            if before_path is None:
                # A rename whose previous_filename was never collected. Treating
                # it as an addition fabricates a large false edit script, so the
                # honest move is to record the gap and let the caller decide.
                logger.debug(
                    "Renamed file %s has no previous_filename, before side unknown", path
                )
            else:
                before = self.file_at(base_sha, before_path)

        if status != "removed":
            after = self.file_at(head_sha, after_path)

        return FileVersions(
            path=path,
            before=before,
            after=after,
            before_path=before_path if before is not None else None,
            after_path=after_path if after is not None else None,
        )


def versions_for_pr(
    provider: GitSourceProvider,
    pr_doc: Dict,
    java_only: bool = True,
) -> Dict[str, FileVersions]:
    """
    Every changed file of one pull request, both sides.

    `pr_doc` is a document from `PRs_With_Files_*`. Returns a mapping from path to
    versions, skipping files that resolve to nothing on either side.
    """
    commits = pr_doc.get("commits") or []
    if not commits:
        raise SourceUnavailable(f"PR #{pr_doc.get('pr_number')} has no commits")

    # GraphQL returns commits in topological order, so the last one is the head.
    # Author dates are not reliable here: rebases rewrite them, and 4 percent of
    # sampled PRs have a commit list that is not date-ascending.
    stored_head = commits[-1].get("sha")
    head_sha = provider.resolve_pr_head(int(pr_doc["pr_number"]), stored_head)
    base_sha = provider.merge_base(head_sha)

    out: Dict[str, FileVersions] = {}
    for file_entry in pr_doc.get("files") or []:
        path = file_entry.get("filename")
        if not path:
            continue
        if java_only and not path.endswith(".java"):
            continue
        versions = provider.versions_for_file(
            base_sha=base_sha,
            head_sha=head_sha,
            path=path,
            status=file_entry.get("status", ""),
            previous_filename=file_entry.get("previous_filename"),
        )
        if versions.before is None and versions.after is None:
            logger.debug("Neither side resolved for %s, skipping", path)
            continue
        out[path] = versions
    return out
