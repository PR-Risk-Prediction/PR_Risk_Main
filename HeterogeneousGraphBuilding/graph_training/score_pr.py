"""
Score one pull request with a trained run.

    python HeterogeneousGraphBuilding/graph_training/score_pr.py --pr 4455 --db-name prism_kafka_test \
        --repo-owner apache --repo-name kafka --repo-path repos/kafka_repo \
        --run-dir study/outputs/gnn/S9/D/seed42

The PR must be in MongoDB (collected as for training) and have its head under refs/prrisk/pr/<n> in the
clone (tools/fetch_pr_refs.py). Its graph is built exactly as the corpus was, with build_pr_graph, and
gets the run's normalisation, token ids and dropped groups, so the score is the one the run would have
written for it. For a PR in the run's validation or test split, the stored probability is shown next to
it as a check.

`--graph-file` scores an already built graph (build_all_graphs.py --code-nodes writes one per PR), which
needs neither MongoDB nor the clone. `--out` writes the result as JSON and `--save-graph` the graph.

Exit codes: 0 scored, 1 the run and the graph do not match, 2 the PR cannot be scored.
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent
for folder in (PACKAGE, PACKAGE / "graph_building"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))                    # appended: never shadows a module of this folder

from code_graph_data import build_info_of, code_graph_to_hetero_data, shared_config_digest  # noqa: E402
from graph_schema import CODE_GRAPH_VERSION, NODE_TYPES, extras_digest, is_code_graph  # noqa: E402
from run_files import repo_label  # noqa: E402
from trained_run import TrainedRun, device_for  # noqa: E402

# Things about a graph's build that must equal the run's, because they change what the features mean.
# text_embeddings: a run trained with the text embedding columns cannot read graphs without them, and back.
MUST_MATCH = ("graph_version", "schema_digest", "kind_vocabulary_digest", "kind_vocabulary_size", "text_embeddings")
# The code that shapes graphs may have moved on since the run: worth knowing, and a real risk only if it
# changed the features. The configuration is compared without the entries that name the repository, since a
# run may have trained on several repositories.
SHOULD_MATCH = ("pipeline_digest", "git_version")


class Mismatch(Exception):
    """The run and the graph were not built the same way."""


def added_files_flag(info: dict):
    return (info.get("config") or {}).get("ast_nodes_for_added_files")


def compare_builds(run_info: dict, graph_info: dict) -> List[str]:
    """Raise Mismatch when the two builds differ in a way that changes the features. Returns warnings."""
    problems = [f"{k}: run {run_info.get(k)!r}, graph {graph_info.get(k)!r}"
                for k in MUST_MATCH if run_info.get(k) != graph_info.get(k)]
    if added_files_flag(run_info) != added_files_flag(graph_info):
        problems.append(f"ast nodes in added files: run {added_files_flag(run_info)!r}, "
                        f"graph {added_files_flag(graph_info)!r}")
    ours, theirs = run_info.get("versions") or {}, graph_info.get("versions") or {}
    for package in sorted(set(ours) | set(theirs)):
        if ours.get(package) != theirs.get(package):
            problems.append(f"{package}: run {ours.get(package)!r}, graph {theirs.get(package)!r}")
    ours, theirs = extras_digest(run_info), extras_digest(graph_info)
    if ours != theirs:
        problems.append(f"extra inputs (graph_schema.extras): run {ours or 'none'}, graph {theirs or 'none'}. The "
                        "model study builds them, not this script; score such a run with --graph-file")
    if problems:
        raise Mismatch("the run's graphs were built differently: " + "; ".join(problems))
    warnings = [f"{k} differs from the run's (run {run_info.get(k)!r}, graph {graph_info.get(k)!r})"
                for k in SHOULD_MATCH if run_info.get(k) != graph_info.get(k)]
    ours, theirs = shared_config_digest(run_info), shared_config_digest(graph_info)
    if ours != theirs:
        warnings.append(f"the build configuration differs from the run's (run {ours!r}, graph {theirs!r})")
    return warnings


def build_graph(args, run_info: dict):
    """The PR's graph from MongoDB and the clone, with the run's build settings. (graph, reason, warnings)"""
    from pymongo import MongoClient

    from pr_graph import build_pr_graph, make_context

    if args.work_db_name:
        os.environ["PRISM_WORK_DB"] = args.work_db_name      # read by the inherited builder
    client = MongoClient(args.mongo_uri)
    try:
        db = client[args.db_name]
        added = added_files_flag(run_info)
        kwargs = {} if added is None else {"ast_nodes_for_added_files": bool(added)}
        # A run on the code-embedding graphs (Stage 3) is scored on a graph built the same way.
        kwargs["text_embeddings"] = bool(run_info.get("text_embeddings"))
        kwargs["code_nodes"] = (run_info.get("config") or {}).get("code_nodes", True)
        ctx = make_context(db, args.repo_path, args.repo_owner, args.repo_name,
                           allow_version_mismatch=args.allow_version_mismatch, **kwargs)
        try:
            warnings = compare_builds(run_info, ctx.identity)
            result = build_pr_graph(args.pr, ctx)
        finally:
            ctx.close()
    finally:
        client.close()
    return result.graph, result.reason, warnings


def score(args) -> tuple:
    """(result dict, exit code)."""
    run = TrainedRun(args.run_dir, device_for(args.no_cuda))
    run_info = run.record.get("build_info") or {}
    if run.record.get("graph_version") != CODE_GRAPH_VERSION:
        raise Mismatch(f"{args.run_dir} was not trained on version 6 graphs. Runs of Stage 1 are scored by the "
                       "study's own scripts.")

    if args.graph_file:
        with open(args.graph_file, "rb") as f:
            graph = pickle.load(f)
        if not is_code_graph(graph):
            raise Mismatch(f"{args.graph_file} is not a version 6 graph")
        warnings = compare_builds(run_info, build_info_of(graph))
        reason = ""
    else:
        graph, reason, warnings = build_graph(args, run_info)

    base = {"pr_number": int(args.pr if args.pr is not None else graph["pr_number"]),
            "run": {"dir": str(args.run_dir), "seed": run.seed, "code_commit": run_info.get("code_commit"),
                    "dropped_groups": run.dropped},
            "warnings": warnings}
    if graph is None:
        return {**base, "status": "not scored", "reason": reason}, 2
    if args.pr is not None and int(graph["pr_number"]) != int(args.pr):
        raise Mismatch(f"{args.graph_file} holds PR {graph['pr_number']}, not {args.pr}")
    data = code_graph_to_hetero_data(graph)
    if data is None:
        return {**base, "status": "not scored", "reason": "the PR has no changed files"}, 2
    run.prepare([data])
    probability = float(run.score([data])[0])

    stored = {}
    for split in ("val", "test"):
        prediction = run.predictions.get(split)
        repo = repo_label(graph.get("repo_owner"), graph.get("repo_name"))
        keys = [] if prediction is None else run.keys(split)
        key = (repo, base["pr_number"]) if run.multi_repo else base["pr_number"]
        where = [i for i, k in enumerate(keys) if k == key]
        if where:
            value = float(prediction["prob"][where[0]])
            stored = {"split": split, "stored_probability": value, "difference": abs(probability - value)}
            break
    if args.save_graph:
        with open(args.save_graph, "wb") as f:
            pickle.dump(graph, f, protocol=4)
    build = graph["build"]
    change = build.get("real_change") or {}
    result = {
        **base, "status": "scored", "probability": probability, "threshold": run.threshold,
        "flagged": bool(probability >= run.threshold),
        "base": build.get("base"), "head": build.get("head"),
        "changed_files": change.get("files", graph["file"]["num_nodes"]), "java_files": change.get("java_files"),
        "nodes": {t: int(graph[t]["num_nodes"]) for t in NODE_TYPES},
        # Only shown so a person can look up the PR. The score does not use it.
        "recorded_label": graph.get("label"),
        "reproduction": stored or "not in the run's validation or test split",
    }
    return result, 0


def report(result: dict, args) -> str:
    if result["status"] != "scored":
        return f"PR {result['pr_number']}: not scored ({result['reason']})"
    short = [str(result[k])[:10] if result[k] else "?" for k in ("base", "head")]
    lines = [f"PR {result['pr_number']}  base {short[0]}  head {short[1]}",
             f"  files {result['changed_files']} (Java {result['java_files']}), nodes: " +
             ", ".join(f"{t} {n}" for t, n in result["nodes"].items()),
             f"  probability {result['probability']:.4f}, threshold {result['threshold']:.4f}: " +
             ("flagged as risky" if result["flagged"] else "not flagged"),
             f"  recorded label (reference only): {result['recorded_label']}"]
    r = result["reproduction"]
    lines.append(f"  run's {r['split']} split: stored {r['stored_probability']:.6f}, difference {r['difference']:.1e}"
                 if isinstance(r, dict) else f"  {r}")
    lines += [f"  warning: {w}" for w in result["warnings"]]
    return "\n".join(lines)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run-dir", type=Path, required=True, help="a trained version 6 run (run.json, best_model.pt)")
    parser.add_argument("--pr", type=int, default=None, help="PR number (required unless --graph-file is given)")
    parser.add_argument("--graph-file", type=Path, default=None, help="score this graph instead of building one")
    parser.add_argument("--db-name", default=None, help="MongoDB database with the PR")
    parser.add_argument("--repo-owner", default=None)
    parser.add_argument("--repo-name", default=None)
    parser.add_argument("--repo-path", type=Path, default=None, help="local clone with the PR head refs")
    parser.add_argument("--work-db-name", default=None, help="database for the author index cache (source stays read-only)")
    parser.add_argument("--mongo-uri", default=os.getenv("MONGO_URI", "mongodb://localhost:27017/"))
    parser.add_argument("--allow-version-mismatch", action="store_true",
                        help="build although lizard or tree-sitter differ from their pins; the run's versions still must match")
    parser.add_argument("--out", type=Path, default=None, help="write the result as JSON")
    parser.add_argument("--save-graph", type=Path, default=None, help="write the built graph as a pickle")
    parser.add_argument("--no-cuda", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if not args.graph_file:
        needed = {"--pr": args.pr, "--db-name": args.db_name, "--repo-owner": args.repo_owner,
                  "--repo-name": args.repo_name, "--repo-path": args.repo_path}
        missing = [name for name, value in needed.items() if value is None]
        if missing:
            parser.error(f"without --graph-file these are needed: {', '.join(missing)}")
    try:
        result, code = score(args)
    except Mismatch as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(report(result, args))
    return code


if __name__ == "__main__":
    sys.exit(main())
