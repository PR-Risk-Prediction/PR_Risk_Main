"""
Fetch pull request head commits into a local clone.

A pull request is opened from a fork, and a normal `git clone` fetches only the
project's own branches and tags. So a PR's commits are not in the clone while the
PR is open, and for a squash-merged or rebase-merged PR they never arrive at all.
GitHub keeps them on the base repository under `refs/pull/N/head`, so one fetch
per repository makes them local.

Measured cost on apache/kafka: about 30 KiB per pull request after repacking.
Roughly 210 MB for a 7,000 PR working set. Unpacked it looks about four times
worse, which is why this runs `git gc` at the end unless told not to.

See docs/impl/AST/AST_DATA_AVAILABILITY.md section 7.

Usage
-----
    # every PR ref the remote advertises
    python tools/fetch_pr_refs.py --repo-path ../repos/kafka_repo

    # only the PRs we actually need, read from MongoDB
    python tools/fetch_pr_refs.py --repo-path ../repos/kafka_repo \\
        --db-name prrisk_kafka --collection PRs_With_Files_apache_kafka

    # only the PRs listed in a file, one number per line
    python tools/fetch_pr_refs.py --repo-path ../repos/kafka_repo --pr-file prs.txt
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from typing import Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

# Namespaced so these never collide with the project's own refs and can be
# removed in one command if the fetch turns out to be unwanted.
REF_NAMESPACE = "refs/prrisk/pr"

# Git accepts many refspecs per invocation but Windows has a command-line length
# limit, so the fetch is chunked.
REFS_PER_FETCH = 400


class GitError(RuntimeError):
    """A git command exited non-zero."""


def run_git(repo_path: str, args: Sequence[str], timeout: int = 1800) -> str:
    """Run one git command in ``repo_path`` and return stdout."""
    proc = subprocess.run(
        ["git", "-C", repo_path, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise GitError(
            f"git {' '.join(args[:3])} failed ({proc.returncode}): "
            f"{proc.stderr.strip()[:400]}"
        )
    return proc.stdout


def pack_size_mib(repo_path: str) -> float:
    """Current pack size, so the caller can report what the fetch actually cost."""
    out = run_git(repo_path, ["count-objects", "-v"])
    for line in out.splitlines():
        if line.startswith("size-pack:"):
            return int(line.split()[1]) / 1024.0  # KiB -> MiB
    return 0.0


def existing_pr_refs(repo_path: str) -> set[int]:
    """PR numbers already fetched into our namespace, so re-runs are cheap."""
    out = run_git(
        repo_path, ["for-each-ref", "--format=%(refname)", REF_NAMESPACE]
    )
    found: set[int] = set()
    for line in out.splitlines():
        tail = line.rsplit("/", 1)[-1]
        if tail.isdigit():
            found.add(int(tail))
    return found


def advertised_pr_numbers(repo_path: str, remote: str = "origin") -> List[int]:
    """Every PR number the remote advertises. One network round trip."""
    out = run_git(repo_path, ["ls-remote", remote, "refs/pull/*/head"], timeout=600)
    numbers: List[int] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        segments = parts[1].split("/")
        if len(segments) == 4 and segments[2].isdigit():
            numbers.append(int(segments[2]))
    return sorted(set(numbers))


def pr_numbers_from_mongo(
    mongo_uri: str, db_name: str, collection: str
) -> List[int]:
    """PR numbers in our working set, so we fetch only what we need."""
    from pymongo import MongoClient

    client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
    try:
        cursor = client[db_name][collection].find({}, {"pr_number": 1})
        numbers = {
            int(doc["pr_number"])
            for doc in cursor
            if doc.get("pr_number") is not None
        }
    finally:
        client.close()
    return sorted(numbers)


def pr_numbers_from_file(path: str) -> List[int]:
    numbers: set[int] = set()
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            token = line.strip()
            if token.isdigit():
                numbers.add(int(token))
    return sorted(numbers)


def _chunks(items: Sequence[int], size: int) -> Iterable[Sequence[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def fetch_refs(
    repo_path: str,
    pr_numbers: Sequence[int],
    remote: str = "origin",
    refs_per_fetch: int = REFS_PER_FETCH,
) -> int:
    """Fetch the given PR heads. Returns how many refs were requested."""
    if not pr_numbers:
        logger.info("Nothing to fetch")
        return 0

    total = len(pr_numbers)
    done = 0
    for batch in _chunks(list(pr_numbers), refs_per_fetch):
        refspecs = [f"+refs/pull/{n}/head:{REF_NAMESPACE}/{n}" for n in batch]
        try:
            run_git(repo_path, ["fetch", "--quiet", remote, *refspecs])
        except GitError as exc:
            # A deleted or spam-flagged PR has no ref. One bad number must not
            # take the whole batch down, so fall back to fetching individually.
            logger.warning("Batch fetch failed, retrying individually: %s", exc)
            for number in batch:
                try:
                    run_git(
                        repo_path,
                        [
                            "fetch",
                            "--quiet",
                            remote,
                            f"+refs/pull/{number}/head:{REF_NAMESPACE}/{number}",
                        ],
                        timeout=120,
                    )
                except GitError:
                    logger.debug("PR #%s has no head ref, skipping", number)
        done += len(batch)
        logger.info("Fetched %d/%d refs", done, total)
    return total


def delete_refs(repo_path: str) -> int:
    """Remove everything this tool fetched. Makes the operation reversible."""
    out = run_git(
        repo_path, ["for-each-ref", "--format=%(refname)", REF_NAMESPACE]
    )
    refnames = [line.strip() for line in out.splitlines() if line.strip()]
    if not refnames:
        return 0
    payload = "".join(f"delete {name}\n" for name in refnames)
    proc = subprocess.run(
        ["git", "-C", repo_path, "update-ref", "--stdin"],
        input=payload,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise GitError(f"update-ref failed: {proc.stderr.strip()[:400]}")
    return len(refnames)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch pull request head commits into a local clone."
    )
    parser.add_argument("--repo-path", required=True, help="Path to the local clone.")
    parser.add_argument("--remote", default="origin")

    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--all-refs",
        action="store_true",
        help="Fetch every PR ref the remote advertises.",
    )
    source.add_argument("--pr-file", help="File with one PR number per line.")
    source.add_argument(
        "--db-name", help="MongoDB database holding the working set."
    )

    parser.add_argument(
        "--collection",
        help="Collection to read pr_number from. Required with --db-name.",
    )
    parser.add_argument(
        "--mongo-uri",
        default=os.getenv("MONGO_URI", "mongodb://localhost:27017/"),
    )
    parser.add_argument(
        "--limit", type=int, help="Fetch at most this many refs. For testing."
    )
    parser.add_argument(
        "--no-gc",
        action="store_true",
        help="Skip the repack. Leaves the clone about four times larger.",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Remove every ref this tool fetched, then exit.",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    if not os.path.isdir(os.path.join(args.repo_path, ".git")):
        logger.error("Not a git clone: %s", args.repo_path)
        return 2

    if args.delete:
        removed = delete_refs(args.repo_path)
        logger.info("Deleted %d refs. Run 'git gc --prune=now' to reclaim space.", removed)
        return 0

    if args.db_name and not args.collection:
        parser.error("--db-name requires --collection")

    size_before = pack_size_mib(args.repo_path)

    if args.db_name:
        wanted = pr_numbers_from_mongo(args.mongo_uri, args.db_name, args.collection)
        logger.info("%d PR numbers from %s.%s", len(wanted), args.db_name, args.collection)
    elif args.pr_file:
        wanted = pr_numbers_from_file(args.pr_file)
        logger.info("%d PR numbers from %s", len(wanted), args.pr_file)
    elif args.all_refs:
        wanted = advertised_pr_numbers(args.repo_path, args.remote)
        logger.info("%d PR refs advertised by %s", len(wanted), args.remote)
    else:
        parser.error("One of --all-refs, --pr-file or --db-name is required")

    already = existing_pr_refs(args.repo_path)
    todo = [n for n in wanted if n not in already]
    logger.info("%d already present, %d to fetch", len(wanted) - len(todo), len(todo))

    if args.limit:
        todo = todo[: args.limit]
        logger.info("Limited to %d refs", len(todo))

    fetch_refs(args.repo_path, todo, args.remote)

    if not args.no_gc and todo:
        logger.info("Repacking, this is what keeps the fetch small")
        run_git(args.repo_path, ["gc", "--quiet"], timeout=3600)

    size_after = pack_size_mib(args.repo_path)
    present = len(existing_pr_refs(args.repo_path))
    logger.info(
        "Done. %d PR refs present. Pack %.1f -> %.1f MiB (+%.1f MiB)",
        present,
        size_before,
        size_after,
        size_after - size_before,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
