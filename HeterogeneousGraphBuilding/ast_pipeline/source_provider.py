"""
Resolve a pull request to two commits, and serve the content of each changed file.

The anchor is `merge-base(default_branch, pr_head)` to `pr_head`, not the merge
commit. The merge commit does not exist when a pull request opens, which is when
the model has to run, so training on it would be train and serve skew. Measured
on Kafka, 40 percent of pull requests have no merge commit at all.

Everything here reads the local clone. There are no API calls and no rate limits,
but the clone must have the PR head, which `tools/fetch_pr_refs.py` provides.

See docs/impl/AST/AST_DATA_AVAILABILITY.md sections 2.3 and 7.
"""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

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
    # The file existed before the PR but its old version could not be found,
    # typically a rename whose old path was neither stored nor recoverable.
    # `before` is None here, but this is NOT an addition, and a caller that
    # treats it as one reports every method in the file as new. Skip it or
    # count it separately.
    before_unknown: bool = False

    @property
    def is_added(self) -> bool:
        return self.before is None and self.after is not None and not self.before_unknown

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
        self._batch: Optional[subprocess.Popen] = None
        # Per instance, not functools.lru_cache: a cache on the method lives on
        # the class and holds every provider alive, so __del__ never ran and the
        # cat-file process was never closed.
        self._merge_bases: Dict[str, str] = {}
        self._renames: Dict[Tuple[str, str], Dict[str, str]] = {}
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
        """
        Run git. Returns None on a non-zero exit, which callers treat as "not
        found". A timeout is different, since the answer is unknown rather than
        negative, so it raises SourceUnavailable, which callers already handle
        per pull request. Left alone it was a `TimeoutExpired` that nothing
        caught, which could end a multi-hour run.

        `binary` is kept for callers; output is always bytes.
        """
        try:
            proc = subprocess.run(
                ["git", "-C", self.repo_path, *args],
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise SourceUnavailable(
                f"git {args[0]} timed out after {timeout}s in {self.repo_path}"
            ) from exc
        if proc.returncode != 0:
            return None
        return proc.stdout

    def _detect_default_branch(self) -> str:
        """
        The default branch as the remote has it, for example `origin/trunk`.

        The remote-tracking ref, not the local branch of the same name. A fetch
        updates `origin/trunk`, but the local `trunk` moves only when someone
        pulls, so it goes stale. A merge base taken against a stale branch
        sweeps other people's commits into a newer PR's diff. The local branch
        is used only when the clone has no remote at all.
        """
        out = self._git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"])
        if out:
            name = out.decode("utf-8", "replace").strip()
            if name.startswith("refs/remotes/"):
                return name[len("refs/remotes/"):]

        for candidate in DEFAULT_BRANCH_CANDIDATES:
            remote_ref = f"origin/{candidate}"
            if self._git(["rev-parse", "--verify", "--quiet", remote_ref]):
                return remote_ref
        for candidate in DEFAULT_BRANCH_CANDIDATES:
            if self._git(["rev-parse", "--verify", "--quiet", candidate]):
                return candidate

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

    def merge_base(self, head_sha: str) -> str:
        """
        Where the pull request branched from the default branch.

        This is the `before` anchor. Not the parent of the first commit, which for
        a long-lived branch can sit far behind and would sweep in other people's
        work.

        A PR merged with a real merge commit needs care. Its head is then part
        of the default branch, so git's merge base of today's branch and the
        head is the head itself, and before would equal after. So in that case
        the branch is taken as it stood just before the merge: the first parent
        of the merge commit that brought the head in.
        """
        cached = self._merge_bases.get(head_sha)
        if cached is not None:
            return cached

        branch = self._default_branch
        head = self._rev_parse(head_sha)
        out = self._git(["merge-base", branch, head])
        if not out:
            raise SourceUnavailable(f"No merge base between {branch} and {head[:10]}")
        base = out.decode().strip()

        if base == head:
            base = self._base_before_merge(head, branch)

        self._merge_bases[head_sha] = base
        return base

    def _base_before_merge(self, head: str, branch: str) -> str:
        """
        The fork point of a PR whose head is already on the default branch.

        Walking the branch's first-parent history back from its tip, the oldest
        commit that contains the head is the merge commit M. Its first parent is
        the branch just before the merge, and the merge base of that with the
        head is where the PR branched off.
        """
        out = self._git(
            ["rev-list", "--first-parent", "--ancestry-path", "--reverse", f"{head}..{branch}"]
        )
        commits = out.decode().split() if out else []
        if not commits:
            raise SourceUnavailable(
                f"{head[:10]} is the tip of {branch}, so there is no merge commit "
                f"to recover the base from"
            )
        before_merge = self._rev_parse(f"{commits[0]}^1")
        out = self._git(["merge-base", before_merge, head])
        base = out.decode().strip() if out else ""
        if not base or base == head:
            # The head sits on the first-parent line itself, as after a
            # fast-forward. Where it branched cannot be told from history, and
            # an empty diff would read as "no changes", so fail instead.
            raise SourceUnavailable(
                f"{head[:10]} landed on {branch} without a merge commit; "
                f"its base cannot be recovered"
            )
        return base

    def _rev_parse(self, rev: str) -> str:
        out = self._git(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
        if not out:
            raise SourceUnavailable(f"Unknown commit {rev}")
        return out.decode().strip()

    # ---------------------------------------------------------------- content

    def _batch_reader(self):
        """
        A long-lived `git cat-file --batch` process.

        One `git show` per blob means one process spawn per blob, which is
        expensive everywhere and particularly on Windows. Profiling the pipeline
        showed 42 percent of its runtime going to process spawning. This keeps a
        single process open and streams requests through it.

        Started lazily, so a caller that never reads a blob never pays for it.
        """
        if self._batch is None:
            self._batch = subprocess.Popen(
                ["git", "-C", self.repo_path, "cat-file", "--batch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        return self._batch

    def file_at(self, sha: str, path: str) -> Optional[bytes]:
        """
        File content at a commit, or None when the path does not exist there.

        None is an expected answer, not an error: an added file has no before-side
        and a removed file has no after-side.
        """
        proc = self._batch_reader()
        if proc.poll() is not None:  # died, fall back and let it restart later
            self._discard_batch()
            return self._git(["show", f"{sha}:{path}"], binary=True)

        try:
            proc.stdin.write(f"{sha}:{path}\n".encode("utf-8", "surrogateescape"))
            proc.stdin.flush()

            header = proc.stdout.readline()
            if not header:
                self._discard_batch()
                return self._git(["show", f"{sha}:{path}"], binary=True)

            parts = header.split()
            # "<input> missing" for anything git cannot resolve, which is the
            # normal answer for an added or removed file.
            if len(parts) < 3 or parts[-1] in (b"missing", b"ambiguous"):
                return None

            size = int(parts[2])
            # readline is not enough: the payload is binary and may contain
            # newlines, so read exactly the advertised length.
            chunks = []
            remaining = size
            while remaining > 0:
                chunk = proc.stdout.read(remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            proc.stdout.read(1)  # the trailing newline git appends
            return b"".join(chunks)
        except (BrokenPipeError, ValueError, OSError) as exc:
            logger.debug("cat-file batch failed for %s:%s (%s)", sha[:10], path, exc)
            self._discard_batch()
            return self._git(["show", f"{sha}:{path}"], binary=True)

    def _discard_batch(self) -> None:
        """
        Kill and reap a batch process that is being replaced.

        Only dropping the reference left the old process running until the
        interpreter exited, once per failure.
        """
        proc, self._batch = self._batch, None
        if proc is None:
            return
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:  # already gone, or not ours to wait on
            pass
        _close_pipes(proc)

    def close(self) -> None:
        """
        Shut the batch process down. Safe to call more than once.

        Closing stdin lets git exit on its own; it is killed only if it does
        not. Both pipes are then closed, since waiting on the process does not
        close them.
        """
        proc, self._batch = self._batch, None
        if proc is None:
            return
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        _close_pipes(proc)

    def __enter__(self) -> "GitSourceProvider":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def line_count(self, sha: str, path: str) -> int:
        """
        Lines in the file before the change. This is Kamei's `LT`.

        Computed here because the blob is already being fetched, so it costs
        nothing extra. See docs/impl/Feature/FEATURE_EXPANSION_AND_EXPERIMENT.md section 2.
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

        if status == "renamed" and before_path is None:
            # The old path was never collected, which is true of every rename in
            # the data gathered before KNOWN_ISSUES issue 26 was fixed. Both
            # commits are local, so ask git for it.
            before_path = self.rename_source(base_sha, head_sha, path)

        before_unknown = False
        if status != "added":
            if before_path is None:
                # Neither stored nor recoverable. Flagged rather than left to
                # look like an addition. See FileVersions.before_unknown.
                logger.debug("Renamed file %s: old path not found", path)
                before_unknown = True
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
            before_unknown=before_unknown,
        )

    def rename_source(self, base_sha: str, head_sha: str, path: str) -> Optional[str]:
        """
        The old path of a file renamed between two commits, from git's own rename
        detection. None when git does not see it as a rename.

        One `git diff` per commit pair, cached, because a PR asks once per renamed
        file. `-z` keeps paths with spaces or tabs intact.
        """
        key = (base_sha, head_sha)
        renames = self._renames.get(key)
        if renames is None:
            renames = {}
            out = self._git(["diff", "--name-status", "-M", "-z", base_sha, head_sha])
            fields = out.decode("utf-8", "surrogateescape").split("\0") if out else []
            i = 0
            while i < len(fields):
                status = fields[i]
                if status.startswith(("R", "C")) and i + 2 < len(fields):
                    if status.startswith("R"):
                        renames[fields[i + 2]] = fields[i + 1]
                    i += 3
                else:
                    i += 2
            self._renames[key] = renames
        return renames.get(path)


def _close_pipes(proc: subprocess.Popen) -> None:
    for pipe in (proc.stdin, proc.stdout):
        try:
            if pipe is not None:
                pipe.close()
        except Exception:
            pass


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
