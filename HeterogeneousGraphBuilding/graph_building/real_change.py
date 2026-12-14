"""
A PR's stored documents, made consistent with its real change. Pure functions, no database or git.

The stored PRs_With_Files document of a PR has two problems for graph building (KNOWN_ISSUES.md
issue 30). Its `files` list is the union of every stored commit's files, so merge commits that brought
the base branch in add files the PR never changed, and a file changed in several commits has its lines
summed over them. `clean_pr_documents` replaces that list with the PR's real change (decision D2 of
docs/studies/S9_BUILD_PLAN.md):

  file rows      one per file of the real change, in git's order, with the line counts GitHub shows
  merge commits  keep only their rows for files of the real change, with totals recomputed
  other commits  unchanged: they are the PR's own work, so a commit's size stays what it was

A file renamed inside the PR appears in some commits under an older name. `names_by_file` collects
every name a real-change file had, from the stored rows and from the renames the clone reports, and
the aliases map those older names to the file's path so the builder can link the commit to it.

The helpers before `file_aliases` were moved here from study/real_pr.py, unchanged except that they
take explicit arguments instead of a study PRRecord.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple


def rename_links(raw: dict, renames: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """(old, new) name pairs inside the PR: renames in the stored rows (previous_filename, which the Kafka
    rows lack, KNOWN_ISSUES.md issue 26) and renames by the PR's own commits, read from the clone."""
    links = {(f.get("previous_filename"), f.get("filename")) for c in raw.get("commits") or []
             for f in c.get("files") or [] if f.get("previous_filename")}
    links.update(renames)
    return sorted(links)


def names_of(moved: Sequence, keep_paths: set, links: Sequence[Tuple[str, str]]) -> set:
    """
    The names the given files have in the PR's commits: their path, their old path, and every name a
    rename inside the PR links to them (a file renamed and then deleted is stored under its new name,
    while the real change lists it under its old one). A path of another file of the real change is
    never taken.
    """
    names = {f.path for f in moved} | {f.old_path for f in moved if f.old_path}
    changed = True
    while changed:
        changed = False
        for old, new in links:
            for have, other in ((new, old), (old, new)):
                if have in names and other and other not in names and other not in keep_paths:
                    names.add(other)
                    changed = True
    return names


def names_by_file(changed: Sequence, raw: dict, renames: Iterable[Tuple[str, str]]) -> Dict[str, set]:
    """For each file of the real change, the names its entries have in the PR's commits."""
    links = rename_links(raw, renames)
    paths = {f.path for f in changed}
    return {f.path: names_of([f], paths - {f.path}, links) for f in changed}


def commit_names(raw: dict, merges: Iterable[str]) -> Tuple[set, set]:
    """File names in the PR's stored commits: (in commits other than merge commits, in merge commits)."""
    merges = set(merges)
    own, merge = set(), set()
    for c in raw.get("commits") or []:
        (merge if c.get("sha") in merges else own).update(f.get("filename") for f in c.get("files") or [])
    return own, merge


def coverage(changed: Sequence, raw: dict, merges: Iterable[str], renames: Iterable[Tuple[str, str]],
             by_file: Optional[Dict[str, set]] = None) -> Dict[str, str]:
    """
    For each file of the real change: "own" if a stored commit other than a merge commit changes it, so it
    can be moved out; "merge only" if only merge commits do; "absent" if no stored commit does, so the
    graph has no node for it.
    """
    by_file = names_by_file(changed, raw, renames) if by_file is None else by_file
    own, merge = commit_names(raw, merges)
    return {path: "own" if names & own else ("merge only" if names & merge else "absent")
            for path, names in by_file.items()}


UNION_FIELDS = ("filename", "status", "additions", "deletions", "changes", "previous_filename")


def aggregate_files(commits: Sequence[dict]) -> List[dict]:
    """
    The PR-level file list of PRs_With_Files from its commits, as the stored one was built: one entry
    per file name in order of first appearance, taken from the first commit that touched the file, with
    the line counts summed over every commit that touched it.

    That is the previous team's prepare_prs_with_files.py (commit df3cc76). The later fix that takes the
    last commit's entry instead (KNOWN_ISSUES.md issue 24, 22 September 2026) came after the Kafka data
    was collected (8 August 2026), so the stored lists, and the graphs the model was trained on, follow
    the original. s4_reproduce.py checks this for every PR (union_matches).
    """
    out: Dict[str, dict] = {}
    for c in commits:
        for f in c.get("files") or []:
            name = f.get("filename")
            if name not in out:
                out[name] = dict(f)
                continue
            entry = out[name]
            for k in ("additions", "deletions", "changes"):
                entry[k] = entry.get(k, 0) + f.get(k, 0)
    return list(out.values())


def union_matches(raw: dict) -> bool:
    """Does aggregate_files() rebuild the stored PR-level file list from the stored commits?"""
    rebuilt, stored = aggregate_files(raw.get("commits") or []), raw.get("files") or []
    return len(rebuilt) == len(stored) and all(
        all(a.get(k) == b.get(k) for k in UNION_FIELDS) for a, b in zip(rebuilt, stored))


def row_lines(f: dict) -> Tuple[int, int, int]:
    a, d = int(f.get("additions") or 0), int(f.get("deletions") or 0)
    return a, d, int(f.get("changes") if f.get("changes") is not None else a + d)


def commit_without(c: dict, keep: List[dict], out: List[dict]) -> dict:
    """The commit as it would be without the moved files: their lines come off its totals."""
    new = dict(c)
    new["files"] = keep
    a, d, t = (sum(x) for x in zip(*(row_lines(f) for f in out))) if out else (0, 0, 0)
    for key, minus in (("additions", a), ("deletions", d), ("total", t)):
        if key in c:
            new[key] = max(0, int(c[key] or 0) - minus)
    return new


def commit_only(c: dict, out: List[dict]) -> dict:
    """The part of the commit that moves: only the given files, with their own line counts."""
    new = dict(c)
    new["files"] = out
    a, d, t = (sum(x) for x in zip(*(row_lines(f) for f in out))) if out else (0, 0, 0)
    new["additions"], new["deletions"], new["total"] = a, d, t
    return new


# ---------------------------------------------------------------------------
# Cleaning, for graphs built from the real change (S9)
# ---------------------------------------------------------------------------

def file_aliases(changed: Sequence, by_file: Dict[str, set]) -> Tuple[Dict[str, str], List[str]]:
    """
    Every older name of a real-change file, mapped to the file's path.

    A name that is itself a path of the real change is never an alias: rows under it belong to that
    file. A name that is a file's own old path belongs to that file. Any other name goes to the first
    file in real-change order that claims it, and a name claimed by several files is reported as
    ambiguous.
    """
    paths = {f.path for f in changed}
    old_owner: Dict[str, str] = {}
    for f in changed:
        if f.old_path and f.old_path not in paths:
            old_owner.setdefault(f.old_path, f.path)
    aliases: Dict[str, str] = {}
    ambiguous: Set[str] = set()
    for f in changed:
        for name in sorted(by_file.get(f.path, ())):
            if not name or name in paths:
                continue
            target = old_owner.get(name, f.path)
            previous = aliases.get(name)
            if previous is None:
                aliases[name] = target
            elif previous != target:
                ambiguous.add(name)
    return aliases, sorted(ambiguous)


@dataclass
class CleanedDocuments:
    raw: dict                                   # the PRs_With_Files document, cleaned
    aliases: Dict[str, str]                     # older name -> real-change path, for the builder
    stats: Dict[str, int] = field(default_factory=dict)


def file_row(f, patch: Optional[str] = None) -> dict:
    """
    A PR-level file row for one real-change file, shaped like the stored rows. It carries a patch only
    when the build embeds code: then `patch` is the PR's own diff of the file (pr_diff.file_diff), not
    one commit's (KNOWN_ISSUES.md issue 29).
    """
    row = {"filename": f.path, "status": f.status, "additions": int(f.additions),
           "deletions": int(f.deletions), "changes": int(f.additions) + int(f.deletions)}
    if f.old_path:
        row["previous_filename"] = f.old_path
    if patch is not None:
        row["patch"] = patch
    return row


def clean_pr_documents(raw: dict, changed: Sequence, merges: Iterable[str],
                       renames: Iterable[Tuple[str, str]],
                       patches: Optional[Dict[str, str]] = None) -> CleanedDocuments:
    """
    The PRs_With_Files document with the file list of the real change and merge commits trimmed to it.
    The input document is not modified. With `patches` (path to the PR's own diff of that file), each
    file row carries its diff for the code embedding.
    """
    merges = set(merges)
    renames = list(renames)
    by_file = names_by_file(changed, raw, renames)
    aliases, ambiguous = file_aliases(changed, by_file)
    real_names = {f.path for f in changed} | set(aliases)

    commits: List[dict] = []
    kept = dropped = merge_commits = 0
    linked: Set[str] = set()
    for c in raw.get("commits") or []:
        rows = c.get("files") or []
        if c.get("sha") in merges:
            merge_commits += 1
            keep = [f for f in rows if f.get("filename") in real_names]
            kept += len(keep)
            dropped += len(rows) - len(keep)
            commits.append(commit_only(c, keep))
            rows = keep
        else:
            commits.append(dict(c))
        for f in rows:
            name = f.get("filename")
            if name in real_names:
                linked.add(aliases.get(name, name))

    cleaned = {**raw, "commits": commits,
               "files": [file_row(f, None if patches is None else patches.get(f.path, "")) for f in changed]}
    stats = {
        "files": len(changed),
        "merge_commits": merge_commits,
        "merge_rows_kept": kept,
        "merge_rows_dropped": dropped,
        "aliases": len(aliases),
        "ambiguous_names": len(ambiguous),
        "files_without_commit": sum(1 for f in changed if f.path not in linked),
    }
    return CleanedDocuments(raw=cleaned, aliases=aliases, stats=stats)
