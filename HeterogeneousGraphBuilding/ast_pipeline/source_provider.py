"""
Resolve a pull request to two commits, and serve the content of each changed file.

Graph builds use `PRClone`: the PR's real change, from the base its own commits build on to its head
(see the section at the end of this module). `GitSourceProvider` and `versions_for_pr` take the base
from `merge-base(default_branch, pr_head)` and the files from the stored file list. They were used
for the first AST corpus measurement and are kept for tools/measure_ast_corpus.py.

The anchor is never the merge commit. The merge commit does not exist when a pull request opens,
which is when the model has to run, so training on it would be train and serve skew. Measured
on Kafka, 40 percent of pull requests have no merge commit at all.

Everything here reads the local clone. There are no API calls and no rate limits,
but the clone must have the PR head, which `tools/fetch_pr_refs.py` provides.

See docs/impl/AST/AST_DATA_AVAILABILITY.md sections 2.3 and 7.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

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


class _BlobReader:
    """
    Read access to one local clone: git commands, and file content through a long-lived
    `git cat-file --batch` process. Shared by GitSourceProvider and PRClone.
    """

    def __init__(self, repo_path: str):
        if not os.path.isdir(os.path.join(repo_path, ".git")):
            raise SourceUnavailable(f"Not a git clone: {repo_path}")
        self.repo_path = os.path.abspath(repo_path)
        self._batch: Optional[subprocess.Popen] = None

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

    def __enter__(self):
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



class GitSourceProvider(_BlobReader):
    """
    Serves file content at arbitrary commits from a local clone.

    One instance per repository. Commit lookups are cached because a pull request
    asks for the same two commits once per changed file.
    """

    def __init__(self, repo_path: str, default_branch: Optional[str] = None):
        super().__init__(repo_path)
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


# ---------------------------------------------------------------------------
# The real change of a pull request
#
# Moved here from study/real_pr.py (class Clone), unchanged, so the main pipeline and the
# empirical study use one definition. The base comes from the PR's own commits rather than from
# merge-base with the default branch: the commits the PR builds on that are not part of it. A
# branch that merged its base branch in builds on several, and the latest one is the base, which
# is also what GitHub compares against. This needs no base-branch name, so it also works for PRs
# opened against a release branch. Checked on Kafka: it reproduces the stored PR-level numbers for
# 4,393 of 4,395 PRs (study/data/reproduce_check.md).
# ---------------------------------------------------------------------------

PR_REF = PR_REF_NAMESPACE

# git's status letters in GitHub's words
STATUS = {"A": "added", "D": "removed", "M": "modified", "R": "renamed", "C": "copied", "T": "modified"}

# The collector stored at most 100 commits per PR, so longer PRs have a cut-off commit list (and a stored
# commit count of 100).
RECORDED_COMMITS_CAP = 100


class Unresolved(SourceUnavailable):
    """The PR's real change cannot be read from the clone."""


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str                 # added, modified, removed, renamed, copied
    additions: int
    deletions: int
    old_path: Optional[str] = None

    @property
    def churn(self) -> int:
        return self.additions + self.deletions


@dataclass(frozen=True)
class RealChange:
    """A PR's real change: its base and head, and what changed between them."""

    pr_number: int
    base: str
    head: str
    files: Tuple[ChangedFile, ...]
    merges: frozenset = frozenset()                 # merge commits in the PR branch
    renames: Tuple[Tuple[str, str], ...] = ()       # (old, new) renames by the PR's own commits


class PRClone(_BlobReader):
    """Read-only access to a local clone with the PR heads under refs/prrisk/pr/<n>."""

    def __init__(self, path):
        self.path = str(path)
        if not os.path.isdir(os.path.join(self.path, ".git")):
            raise Unresolved(f"No git clone at {self.path}. See tools/fetch_pr_refs.py.")
        super().__init__(self.path)

    def git(self, *args: str, timeout: int = 300) -> Optional[str]:
        proc = subprocess.run(["git", "-C", self.path, *args], capture_output=True, timeout=timeout)
        return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None

    def anchors(self, pr_number: int, commit_shas: Sequence[str]) -> Tuple[str, str]:
        """(base, head) of the PR's real change, or Unresolved with the reason."""
        head = (self.git("rev-parse", "--verify", "--quiet", f"{PR_REF}/{pr_number}^{{commit}}") or "").strip()
        if not head:
            raise Unresolved("no head ref in the clone")
        own = [s for s in dict.fromkeys(commit_shas) if s]
        if not own:
            raise Unresolved("no commits recorded")
        parents = set()
        for i in range(0, len(own), 400):                 # Windows limits the command-line length
            out = self.git("rev-list", "--parents", "--no-walk", *own[i:i + 400])
            if out is None:
                raise Unresolved("recorded commits are not in the clone")
            parents.update(p for line in out.splitlines() for p in line.split()[1:])
        outside = sorted(parents - set(own))
        if not outside:
            raise Unresolved("no commit outside the PR")
        tips = outside if len(outside) == 1 else (self.git("merge-base", "--independent", *outside) or "").split()
        if len(tips) != 1:
            raise Unresolved(f"{len(tips)} unrelated base commits")
        base = tips[0]
        count = int((self.git("rev-list", "--count", f"{base}..{head}") or "-1").strip())
        if count != len(own):
            if len(own) == RECORDED_COMMITS_CAP and count > len(own):
                raise Unresolved("the recorded commit list stops at 100")
            raise Unresolved(f"head has {count} commits on top of the base, the record {len(own)}")
        return base, head

    def real_change(self, base: str, head: str) -> List[ChangedFile]:
        """The PR's changed files in git's order (GitHub lists them the same way). Binary files count 0 lines."""
        status = self._fields(self.git("diff", "--name-status", "-M", "-z", base, head))
        counts = self._fields(self.git("diff", "--numstat", "-M", "-z", base, head))
        files, i, j = [], 0, 0
        while i < len(status):
            letter = status[i][0]
            if letter in "RC":
                old, path, i = status[i + 1], status[i + 2], i + 3
            else:
                old, path, i = None, status[i + 1], i + 2
            add, dele, rest = counts[j].split("\t", 2)
            if rest == "":                                  # renames list the old and new path next
                j += 3
            else:
                j += 1
            files.append(ChangedFile(path=path, status=STATUS.get(letter, "modified"),
                                     additions=0 if add == "-" else int(add),
                                     deletions=0 if dele == "-" else int(dele), old_path=old))
        return files

    def merge_commits(self, base: str, head: str) -> frozenset:
        """Merge commits in the PR branch, such as merges of the base branch into it."""
        return frozenset((self.git("rev-list", "--merges", f"{base}..{head}") or "").split())

    def renames(self, base: str, head: str) -> Tuple[Tuple[str, str], ...]:
        """(old path, new path) of every rename made by the PR's own commits (merge commits left out)."""
        fields = self._fields(self.git("log", "--no-merges", "-M", "--diff-filter=R", "--name-status", "-z",
                                       "--format=", f"{base}..{head}"))
        pairs, i = [], 0
        while i < len(fields):
            if re.fullmatch(r"R\d*", fields[i].strip()) and i + 2 < len(fields):
                pairs.append((fields[i + 1], fields[i + 2]))
                i += 3
            else:
                i += 1
        return tuple(dict.fromkeys(pairs))

    def changes_files(self, sha: str) -> bool:
        """Does the commit change any file against its first parent?"""
        return bool((self.git("diff", "--name-only", f"{sha}^", sha) or "").strip())

    def resolve(self, pr_number: int, commit_shas: Sequence[str]) -> RealChange:
        """The PR's real change in one call, or Unresolved with the reason."""
        base, head = self.anchors(pr_number, commit_shas)
        return RealChange(pr_number=int(pr_number), base=base, head=head,
                          files=tuple(self.real_change(base, head)),
                          merges=self.merge_commits(base, head), renames=self.renames(base, head))

    @staticmethod
    def _fields(out: Optional[str]) -> List[str]:
        if out is None:
            raise Unresolved("git diff failed")
        return [f for f in out.split("\0") if f != ""]
