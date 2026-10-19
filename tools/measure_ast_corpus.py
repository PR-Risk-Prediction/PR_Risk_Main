"""
Run the AST pipeline over a whole project and report what it produces.

This exists to produce one number that the design documents require before any
size bound can be chosen: the distribution of retained node counts per pull
request. `docs/design/EXTENDING_THE_GNN.md` section 5.4.3 is explicit that a threshold
has to be anchored to a measurement rather than picked, and section 5.4.2
records that an earlier draft's caps were invented and removed.

It also gives the cost figures the experiment plan needs: parse failure rate,
per-PR timing, and how much of the corpus produces no Java at all.

Nothing here writes to the graph. It measures and reports.

Usage
-----
    python tools/measure_ast_corpus.py \\
        --repo-path repos/kafka_repo \\
        --db-name prism_kafka_test \\
        --collection PRs_With_Files_apache_kafka \\
        --out artifacts/ast_corpus_kafka

Add --limit for a smoke run. Results land as a JSONL of per-PR records plus a
JSON summary, so the distribution can be re-analysed without re-running.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import statistics
import subprocess
import sys
import time
from collections import Counter
from typing import Dict, List, Optional, Sequence

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "HeterogeneousGraphBuilding")
)

from ast_pipeline.diff import diff_trees  # noqa: E402
from ast_pipeline.nodes import build_file_nodes  # noqa: E402
from ast_pipeline.parse import JavaParser  # noqa: E402
from ast_pipeline.prune import prune_file  # noqa: E402
from ast_pipeline.source_provider import (  # noqa: E402
    GitSourceProvider,
    SourceUnavailable,
    versions_for_pr,
)

logger = logging.getLogger("measure_ast")

PR_REF_NAMESPACE = "refs/prrisk/pr"

# At the measured 0.39 PR/s, every 200 PRs was one line every eight minutes,
# which reads as a hang. 25 gives a line roughly every minute.
PROGRESS_EVERY = 25


def fetched_pr_numbers(repo_path: str) -> set:
    """Only PRs whose head is local can be processed."""
    out = subprocess.run(
        ["git", "-C", repo_path, "for-each-ref", "--format=%(refname)", PR_REF_NAMESPACE],
        capture_output=True,
        text=True,
    ).stdout
    found = set()
    for line in out.splitlines():
        tail = line.rsplit("/", 1)[-1]
        if tail.isdigit():
            found.add(int(tail))
    return found


def percentiles(values: Sequence[float]) -> Dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    n = len(ordered)

    def at(fraction: float) -> float:
        return ordered[min(n - 1, int(fraction * n))]

    return {
        "n": n,
        "min": ordered[0],
        "p50": at(0.50),
        "p90": at(0.90),
        "p95": at(0.95),
        "p99": at(0.99),
        "max": ordered[-1],
        "mean": round(statistics.mean(ordered), 1),
        "total": sum(ordered),
    }


def measure(
    repo_path: str,
    mongo_uri: str,
    db_name: str,
    collection: str,
    out_dir: str,
    limit: Optional[int] = None,
) -> Dict:
    from pymongo import MongoClient

    os.makedirs(out_dir, exist_ok=True)
    records_path = os.path.join(out_dir, "per_pr.jsonl")
    summary_path = os.path.join(out_dir, "summary.json")

    provider = GitSourceProvider(repo_path)
    parser = JavaParser()

    client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
    source = client[db_name][collection]

    available = fetched_pr_numbers(repo_path)
    logger.info("%d PR heads are local in %s", len(available), repo_path)

    query = {"files.0": {"$exists": True}}
    candidates = sorted(
        int(doc["pr_number"])
        for doc in source.find(query, {"pr_number": 1})
        if doc.get("pr_number") is not None
    )
    todo = [n for n in candidates if n in available]
    logger.info(
        "%d PRs have file data, %d of those have a local head", len(candidates), len(todo)
    )
    if limit:
        todo = todo[:limit]
        logger.info("Limited to %d PRs", len(todo))

    per_pr_nodes: List[int] = []
    per_method_nodes: List[int] = []
    per_pr_methods: List[int] = []
    per_pr_seconds: List[float] = []
    actions: Counter = Counter()
    change_kinds: Counter = Counter()

    files_seen = files_parse_failed = 0
    files_degraded = files_before_unknown = 0
    prs_with_java = prs_without_java = 0
    prs_failed = 0
    # A PR that raised something other than SourceUnavailable. Counted and
    # logged instead of ending the run: at 0.39 PR/s one bad PR could otherwise
    # throw away hours of work before summary.json is written.
    prs_errored = 0
    errored_prs: List[int] = []
    started = time.time()

    with open(records_path, "w", encoding="utf-8") as sink:
        for position, pr_number in enumerate(todo, 1):
            doc = source.find_one({"pr_number": pr_number})
            if not doc:
                continue

            t0 = time.time()
            ast_total = method_total = 0
            file_count = 0
            pr_actions: Counter = Counter()
            pr_kinds: Counter = Counter()
            pr_method_sizes: List[int] = []
            pr_degraded = pr_before_unknown = pr_parse_failed = 0
            try:
                versions = versions_for_pr(provider, doc, java_only=True)

                for path, pair in versions.items():
                    if pair.before_unknown:
                        # The file existed before but its old version is lost.
                        # Parsing only the after side would report every method
                        # as new, so it is left out and counted.
                        pr_before_unknown += 1
                        continue
                    before = parser.parse(pair.before, path) if pair.before else None
                    after = parser.parse(pair.after, path) if pair.after else None
                    if before is None and after is None:
                        continue
                    file_count += 1
                    if (before is not None and not before.parse_ok) or (
                        after is not None and not after.parse_ok
                    ):
                        pr_parse_failed += 1

                    diff = diff_trees(before, after, path)
                    pruned = prune_file(diff)
                    if pruned.degraded:
                        pr_degraded += 1
                    nodes = build_file_nodes(pruned, parser.vocabulary, after, before, {})

                    ast_total += len(nodes.ast_nodes)
                    method_total += len(nodes.methods)
                    for node in nodes.ast_nodes:
                        pr_actions[node.action.value] += 1
                    for method in nodes.methods:
                        pr_kinds[method.change_kind] += 1
                    for method in pruned.methods:
                        if method.nodes:
                            pr_method_sizes.append(len(method.nodes))
            except SourceUnavailable as exc:
                prs_failed += 1
                logger.debug("PR #%s unavailable: %s", pr_number, exc)
                continue
            except Exception:
                prs_errored += 1
                errored_prs.append(pr_number)
                logger.exception("PR #%s failed; counted and skipped", pr_number)
                continue

            # Only a PR that completed contributes, so a failure half way
            # through cannot leave a partial count in the totals.
            files_seen += file_count
            files_parse_failed += pr_parse_failed
            files_degraded += pr_degraded
            files_before_unknown += pr_before_unknown
            actions.update(pr_actions)
            change_kinds.update(pr_kinds)
            per_method_nodes.extend(pr_method_sizes)

            if not versions:
                prs_without_java += 1
                sink.write(
                    json.dumps(
                        {"pr": pr_number, "java_files": 0, "ast": 0, "methods": 0,
                         "before_unknown": pr_before_unknown}
                    )
                    + "\n"
                )
                sink.flush()
                continue

            elapsed = time.time() - t0
            prs_with_java += 1
            per_pr_nodes.append(ast_total)
            per_pr_methods.append(method_total)
            per_pr_seconds.append(elapsed)
            sink.write(
                json.dumps(
                    {
                        "pr": pr_number,
                        "java_files": file_count,
                        "ast": ast_total,
                        "methods": method_total,
                        "seconds": round(elapsed, 3),
                        "degraded_files": pr_degraded,
                        "before_unknown_files": pr_before_unknown,
                    }
                )
                + "\n"
            )
            # Flushed per record so the file is a live progress indicator.
            # Buffered, it wrote in bursts of ~100 PRs and looked stalled.
            sink.flush()

            if position % PROGRESS_EVERY == 0:
                rate = position / (time.time() - started)
                remaining = (len(todo) - position) / rate if rate else 0
                logger.info(
                    "%d/%d PRs, %.1f PR/s, about %.0f min left",
                    position,
                    len(todo),
                    rate,
                    remaining / 60,
                )

    wall = time.time() - started
    summary = {
        "repo_path": repo_path,
        "db_name": db_name,
        "collection": collection,
        "prs_attempted": len(todo),
        "prs_with_java": prs_with_java,
        "prs_without_java": prs_without_java,
        "prs_failed": prs_failed,
        "prs_errored": prs_errored,
        "errored_prs": errored_prs,
        "files_seen": files_seen,
        "files_parse_failed": files_parse_failed,
        "files_degraded": files_degraded,
        "files_before_unknown": files_before_unknown,
        "parse_failure_rate": round(files_parse_failed / files_seen, 5)
        if files_seen
        else 0.0,
        "wall_seconds": round(wall, 1),
        "prs_per_second": round(len(todo) / wall, 2) if wall else 0.0,
        "ast_nodes_per_pr": percentiles(per_pr_nodes),
        "ast_nodes_per_method": percentiles(per_method_nodes),
        "method_nodes_per_pr": percentiles(per_pr_methods),
        "seconds_per_pr": percentiles(per_pr_seconds),
        "edit_actions": dict(actions),
        "change_kinds": dict(change_kinds),
    }
    with open(summary_path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)

    return summary


def report(summary: Dict) -> None:
    print()
    print("=" * 66)
    print("AST corpus measurement")
    print("=" * 66)
    print(f"  PRs attempted        : {summary['prs_attempted']:,}")
    print(f"  with Java files      : {summary['prs_with_java']:,}")
    print(f"  no Java files        : {summary['prs_without_java']:,}")
    print(f"  head unavailable     : {summary['prs_failed']:,}")
    print(f"  errored, skipped     : {summary.get('prs_errored', 0):,}")
    print(f"  file versions parsed : {summary['files_seen']:,}")
    print(
        f"  parse failures       : {summary['files_parse_failed']:,} "
        f"({summary['parse_failure_rate']:.3%})"
    )
    print(f"  degraded (too large) : {summary.get('files_degraded', 0):,} files")
    print(f"  old version unknown  : {summary.get('files_before_unknown', 0):,} files")
    print(
        f"  wall time            : {summary['wall_seconds']/60:.1f} min "
        f"({summary['prs_per_second']:.2f} PR/s)"
    )

    for title, key in (
        ("ast nodes per PR", "ast_nodes_per_pr"),
        ("ast nodes per method", "ast_nodes_per_method"),
        ("method nodes per PR", "method_nodes_per_pr"),
    ):
        stats = summary.get(key) or {}
        if not stats:
            continue
        print(f"\n  {title}")
        print(
            f"    n={stats['n']:,}  median={stats['p50']:,}  p90={stats['p90']:,}  "
            f"p95={stats['p95']:,}  p99={stats['p99']:,}  max={stats['max']:,}"
        )
        print(f"    mean={stats['mean']:,}  total={stats['total']:,}")

    print(f"\n  edit actions : {summary['edit_actions']}")
    print(f"  change kinds : {summary['change_kinds']}")
    print()
    print("  This is the distribution EXTENDING_THE_GNN 5.4.3 requires before")
    print("  any size bound is chosen. Handle the tail with node-budget")
    print("  batching, not a cap on the mean.")
    print()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--repo-path", required=True)
    parser.add_argument("--db-name", required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument(
        "--mongo-uri", default=os.getenv("MONGO_URI", "mongodb://localhost:27017/")
    )
    parser.add_argument("--out", default="artifacts/ast_corpus")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    summary = measure(
        repo_path=args.repo_path,
        mongo_uri=args.mongo_uri,
        db_name=args.db_name,
        collection=args.collection,
        out_dir=args.out,
        limit=args.limit,
    )
    report(summary)
    print(f"  wrote {os.path.join(args.out, 'summary.json')}")
    print(f"  wrote {os.path.join(args.out, 'per_pr.jsonl')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
