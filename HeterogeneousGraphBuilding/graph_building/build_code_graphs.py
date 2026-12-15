"""
Batch build of version 6 graphs (method and AST nodes from each PR's real change).

Called by build_all_graphs.py when --code-nodes or --summarise is given. Every PR goes through
pr_graph.build_pr_graph, the same function the score-one-PR command and the explainer use.

What it writes in the output folder:
  PR_<n>.pkl            one graph per PR, written to a .tmp file first and then renamed
  build_config.json     the build's identity: versions, digests, configuration and command line
  build_summary.jsonl   one row per PR and attempt, appended and flushed as the build goes
  build_summary.json    the summary, with --summarise
  build_summary.md      the same, readable

MongoDB gets only a small index row per built PR (when saving to MongoDB), never the graph itself.
The build can be stopped and started again: a PR counts as done when its latest summary row says it
was built by the same graph version, pipeline digest and configuration digest, and its pickle exists.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import pickle
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from multiprocessing import Pool
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("build_code_graphs")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CODE_GRAPHS_DIR = REPO_ROOT / "graphs"
SUMMARY = "build_summary.jsonl"
UNSUPPORTED = ("--code-nodes builds the inherited part as model A does: no text or code embeddings, "
               "no sibling PRs and no import edges. Leave out {flag}.")
EMBEDDINGS_HINT = ("--use-embeddings embeds each commit's stored patch. With --code-nodes use --text-embeddings, "
                   "which embeds each file's own PR diff from the clone.")
LARGE_GRAPH_NODES = 100_000
PICKLE_PROTOCOL = 4          # readable by every Python 3 the training server may run
# A PR's graph is reused only if it was built with the same version, code, configuration and tools.
DONE_KEYS = ("graph_version", "pipeline_digest", "config_digest", "versions_digest")
# What a worker's own identity must share with the parent's, so one build never mixes graphs.
SAME_BUILD = DONE_KEYS + ("schema_digest", "kind_vocabulary_digest")


def _quiet_logs() -> None:
    for name in ("build_hetero_graph_bottom_up", "author_extractor", "node_encoders", "edge_builders",
                 "node_encoders_with_embedding", "ast_pipeline", "utils"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- summary rows

def read_summary(output_dir: Path) -> Dict[int, dict]:
    """The latest summary row of each PR."""
    path = output_dir / SUMMARY
    rows: Dict[int, dict] = {}
    if not path.is_file():
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                row = json.loads(line)
                rows[int(row["pr_number"])] = row
    return rows


def _is_done(row: Optional[dict], identity: dict, output_dir: Path) -> bool:
    if not row or row.get("status") != "built":
        return False
    same = all(row.get(k) == identity.get(k) for k in DONE_KEYS)
    return same and (output_dir / f"PR_{row['pr_number']}.pkl").is_file()


# --------------------------------------------------------------------------- one PR, in a worker

_WORKER: Dict[str, object] = {}


def _init_worker(config: dict) -> None:
    """Each worker gets its own MongoDB client, clone reader and parser: tree-sitter objects cannot be pickled."""
    from pymongo import MongoClient

    from pr_documents import CollectionNames
    from pr_graph import make_context

    _quiet_logs()
    client = MongoClient(config["mongo_uri"])
    db = client[config["db_name"]]
    _WORKER["client"] = client
    _WORKER["ctx"] = make_context(db, config["repo_path"], config["repo_owner"], config["repo_name"],
                                  allow_version_mismatch=config["allow_version_mismatch"],
                                  names=CollectionNames(**config["names"]),
                                  use_file_file_edges=config["use_file_file_edges"],
                                  text_embeddings=config.get("text_embeddings", False),
                                  code_nodes=config.get("code_nodes", True))
    _WORKER["output_dir"] = Path(config["output_dir"])
    _WORKER["expected"] = config["expected"]


def _write_pickle(graph: dict, path: Path) -> Tuple[int, str]:
    data = pickle.dumps(graph, protocol=PICKLE_PROTOCOL)
    tmp = path.with_suffix(".pkl.tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)
    return len(data), hashlib.sha256(data).hexdigest()


def _set_aside(path: Path) -> bool:
    """
    A PR that was built before but not this time keeps its old graph as PR_<n>.pkl.stale, out of the
    loader's PR_*.pkl pattern, so the folder holds only graphs of the current build.
    """
    if not path.is_file():
        return False
    os.replace(path, path.with_suffix(".pkl.stale"))
    return True


def _build_task(task) -> dict:
    from pr_graph import build_pr_graph

    pr_number, docs = task
    ctx = _WORKER["ctx"]
    output_dir: Path = _WORKER["output_dir"]
    identity = ctx.identity
    row = {"pr_number": int(pr_number), **{k: identity[k] for k in DONE_KEYS}, "built_at": _now()}
    expected = _WORKER.get("expected")
    if expected and any(identity.get(k) != expected.get(k) for k in SAME_BUILD):
        # A worker started after a graph-shaping file was edited. Its graphs would not match the others.
        row.update(status="error", reason="the pipeline files changed during the build; restart it")
        return row
    try:
        result = build_pr_graph(pr_number, ctx, docs)
    except Exception as exc:  # one PR must not end a multi-hour build
        row.update(status="error", reason=f"{type(exc).__name__}: {exc}"[:500],
                   traceback=traceback.format_exc(limit=6)[-2000:],
                   stale_pickle=_set_aside(output_dir / f"PR_{pr_number}.pkl"))
        return row
    row.update(status=result.status, reason=result.reason, **result.summary)
    path = output_dir / f"PR_{pr_number}.pkl"
    if result.graph is None:
        row["stale_pickle"] = _set_aside(path)
    else:
        size, digest = _write_pickle(result.graph, path)
        label = result.graph.get("label")
        row.update(pickle=path.name, pickle_bytes=size, pickle_sha256=digest,
                   label=int(label) if label is not None else None)
    return row


# --------------------------------------------------------------------------- the build

def _check_output_dir(output_dir: Path, summary: Dict[int, dict]) -> None:
    """
    Refuse a folder that already holds graphs of another version (the loader refuses mixed folders),
    and remove the half-written files of an interrupted build.
    """
    for tmp in output_dir.glob("PR_*.pkl.tmp"):
        tmp.unlink()
    if summary:
        return
    existing = sorted(output_dir.glob("PR_*.pkl"))
    if not existing:
        return
    from graph_schema import is_code_graph
    with open(existing[0], "rb") as handle:
        graph = pickle.load(handle)
    if not is_code_graph(graph):
        raise SystemExit(f"{output_dir} already holds graphs of version {graph.get('graph_version')}. "
                         "Write version 6 graphs to a separate --output-dir.")


def _index_collection(client, args):
    from utils import resolve_collection_names
    db = client[args.work_db_name or args.db_name]
    _, _, graph_name = resolve_collection_names(client[args.db_name], args.repo_owner, args.repo_name)
    coll = db[graph_name]
    if coll.find_one({"pr.x": {"$exists": True}}, {"pr_number": 1}) is not None:
        raise SystemExit(f"{db.name}.{graph_name} holds full graph documents of the inherited version. Pass "
                         "--work-db-name with another database, or --no-save-to-mongo, to keep the two apart.")
    return coll


def _index_row(row: dict, identity: dict, args, output_dir: Path) -> dict:
    return {
        "pr_number": row["pr_number"], "repo_owner": args.repo_owner, "repo_name": args.repo_name,
        "label": row.get("label"), "graph_version": identity["graph_version"],
        "schema_digest": identity["schema_digest"], "pipeline_digest": identity["pipeline_digest"],
        "config_digest": identity["config_digest"], "versions_digest": identity["versions_digest"],
        "versions": identity["versions"], "kind_vocabulary_digest": identity["kind_vocabulary_digest"],
        "nodes": row.get("nodes"), "edges": row.get("edges"), "base": row.get("base"), "head": row.get("head"),
        "pickle_path": str((output_dir / row["pickle"]).resolve()), "pickle_sha256": row.get("pickle_sha256"),
        "pickle_bytes": row.get("pickle_bytes"), "built_at": row.get("built_at"),
    }


def _pr_numbers(db, names, pr_list: Optional[List[int]], limit: Optional[int]) -> List[int]:
    if pr_list is not None:
        numbers = sorted(dict.fromkeys(int(n) for n in pr_list))
    else:
        numbers = sorted({int(d["pr_number"]) for d in db[names.files].find({}, {"pr_number": 1, "_id": 0})})
    return numbers[:limit] if limit else numbers


def _document_batches(db, names, todo: List[int], size: int = 200):
    """
    The PRs still to build, 200 at a time: ([(pr_number, documents)], [summary rows of PRs without
    documents]). One batch is read and built before the next is read, so memory stays bounded.
    """
    from pr_documents import iter_pr_documents
    for i in range(0, len(todo), size):
        tasks, missing = [], []
        for n, docs, reason in iter_pr_documents(db, todo[i:i + size], names, batch=size):
            if docs is None:
                missing.append({"pr_number": n, "status": "skipped", "reason": reason, "built_at": _now()})
            else:
                tasks.append((n, docs))
        yield tasks, missing


def run_code_build(args, pr_list: Optional[List[int]], client=None) -> int:
    """The --code-nodes build (or only --summarise). `client` replaces the MongoDB connection in tests."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True)
    _quiet_logs()
    output_dir = Path(args.output_dir) if args.output_dir else \
        DEFAULT_CODE_GRAPHS_DIR / f"{args.repo_owner}_{args.repo_name}_code"

    if not args.code_nodes:
        return summarise(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.use_embeddings:
        raise SystemExit(EMBEDDINGS_HINT)
    text_embeddings = bool(getattr(args, "text_embeddings", False))
    code_nodes = not getattr(args, "skip_code_nodes", False)
    for flag, used in (("--use-imports", args.use_imports),
                       ("--disable-file-code-embedding", args.disable_file_code_embedding),
                       ("--n-similar-prs", args.n_similar_prs > 0)):
        if used:
            raise SystemExit(UNSUPPORTED.format(flag=flag))
    if not args.repo_path:
        raise SystemExit("--code-nodes needs --repo-path: a local clone with the PR heads under refs/prrisk/pr/<n> "
                         "(tools/fetch_pr_refs.py).")
    if text_embeddings:
        # CodeBERT is published with .bin weights only. After loading them, transformers starts a thread that
        # downloads a converted copy for next time. The thread is not a daemon, so when that download stalls the
        # finished build never exits (seen on the laptop: 25 minutes at 0 bytes). The .bin weights are used
        # either way. Workers inherit the setting.
        os.environ.setdefault("DISABLE_SAFETENSORS_CONVERSION", "1")

    from pr_graph import make_context

    own_client = client is None
    if own_client:
        from pymongo import MongoClient
        client = MongoClient(args.mongo_uri)
        try:
            client.admin.command("ping")
        except Exception as exc:
            raise SystemExit(f"Cannot connect to MongoDB at {args.mongo_uri}: {exc}")
    db = client[args.db_name]
    ctx = make_context(db, args.repo_path, args.repo_owner, args.repo_name,
                       allow_version_mismatch=args.allow_version_mismatch,
                       use_file_file_edges=args.use_file_file_edges,
                       text_embeddings=text_embeddings, code_nodes=code_nodes)
    identity = ctx.identity
    index = _index_collection(client, args) if args.save_to_mongo else None

    summary_rows = read_summary(output_dir)
    _check_output_dir(output_dir, summary_rows)
    (output_dir / "build_config.json").write_text(json.dumps(
        {**identity, "command": sys.argv, "output_dir": str(output_dir), "started_at": _now()},
        indent=1, default=str) + "\n", encoding="utf-8")

    numbers = _pr_numbers(db, ctx.names, pr_list, args.limit)
    todo = [n for n in numbers if not (args.skip_existing and _is_done(summary_rows.get(n), identity, output_dir))]
    logger.info("version 6 build: %d PRs, %d already done, output %s", len(numbers), len(numbers) - len(todo),
                output_dir)
    logger.info("text embeddings: %s, method and ast nodes: %s", "yes" if text_embeddings else "no",
                "yes" if code_nodes else "no (empty stores)")
    logger.info("pipeline %s, configuration %s, versions %s", identity["pipeline_digest"],
                identity["config_digest"], identity["versions"])

    config = {"mongo_uri": args.mongo_uri, "db_name": args.db_name, "repo_path": args.repo_path,
              "repo_owner": args.repo_owner, "repo_name": args.repo_name,
              "allow_version_mismatch": args.allow_version_mismatch, "names": ctx.names.as_dict(),
              "use_file_file_edges": args.use_file_file_edges, "output_dir": str(output_dir),
              "text_embeddings": text_embeddings, "code_nodes": code_nodes,
              "expected": {k: identity.get(k) for k in SAME_BUILD}}
    counts: Counter = Counter()
    started = time.time()
    done = 0
    with open(output_dir / SUMMARY, "a", encoding="utf-8") as sink:
        def record(row: dict) -> None:
            nonlocal done
            sink.write(json.dumps(row, default=str) + "\n")
            sink.flush()
            counts[row["status"]] += 1
            done += 1
            if index is not None and row["status"] == "built":
                index.replace_one({"pr_number": row["pr_number"]}, _index_row(row, identity, args, output_dir),
                                  upsert=True)
            if done % 25 == 0 or done == len(todo):
                rate = done / max(time.time() - started, 1e-9)
                logger.info("%d of %d PRs (%s), %.2f PR/s", done, len(todo), dict(counts), rate)

        batches = _document_batches(db, ctx.names, todo)
        if args.parallel and (args.workers or 1) > 1:
            ctx.close()
            with Pool(args.workers, initializer=_init_worker, initargs=(config,), maxtasksperchild=200) as pool:
                for tasks, missing in batches:
                    for row in missing:
                        record(row)
                    for row in pool.imap_unordered(_build_task, tasks):
                        record(row)
        else:
            _WORKER.update(ctx=ctx, output_dir=output_dir)
            try:
                for tasks, missing in batches:
                    for row in missing:
                        record(row)
                    for task in tasks:
                        record(_build_task(task))
            finally:
                ctx.close()
                _WORKER.clear()

    logger.info("finished: %s in %.1f min", dict(counts), (time.time() - started) / 60)
    if own_client:
        client.close()
    if args.summarise:
        summarise(output_dir)
    return 1 if counts.get("error") else 0


# --------------------------------------------------------------------------- summary report

def _percentiles(values) -> Dict[str, float]:
    if not len(values):
        return {"n": 0}
    arr = np.asarray(values, dtype=float)
    return {"n": int(arr.size), "p50": float(np.percentile(arr, 50)), "p90": float(np.percentile(arr, 90)),
            "p99": float(np.percentile(arr, 99)), "max": float(arr.max()), "mean": round(float(arr.mean()), 2)}


def _token_report(hist: Counter) -> Dict[str, float]:
    """The 99th percentile of tokens per node, and what a cap at that value would cut."""
    total_nodes = sum(hist.values())
    if not total_nodes:
        return {"nodes": 0}
    running, p99 = 0, 0
    for count in sorted(hist):
        running += hist[count]
        if running >= 0.99 * total_nodes:
            p99 = count
            break
    tokens = sum(c * n for c, n in hist.items())
    over = sum(n for c, n in hist.items() if c > p99)
    cut = sum((c - p99) * n for c, n in hist.items() if c > p99)
    return {"nodes": total_nodes, "tokens": tokens, "p99_tokens_per_node": p99,
            "nodes_over_p99": over, "share_nodes_truncated": round(over / total_nodes, 5),
            "share_tokens_cut": round(cut / max(tokens, 1), 5), "max_tokens_per_node": max(hist)}


def summarise(output_dir: Path) -> int:
    rows = read_summary(output_dir)
    if not rows:
        raise SystemExit(f"No {SUMMARY} in {output_dir}")
    statuses = Counter(r["status"] for r in rows.values())
    reasons = Counter(r.get("reason", "") for r in rows.values() if r["status"] != "built")
    built = [r for r in rows.values() if r["status"] == "built"]
    total_nodes = [sum(r["nodes"].values()) for r in built]
    per_type = {t: [r["nodes"][t] for r in built] for t in ("pr", "commit", "file", "author", "method", "ast")}
    hist = {"method": Counter(), "ast": Counter()}
    for r in built:
        for t in hist:
            for count, n in r.get("tokens_per_node", {}).get(t, {}).items():
                hist[t][int(count)] += int(n)
    java = sum(1 for r in built if r.get("java_files", 0) > 0)
    sums = Counter()
    for r in built:
        for key in ("missing_sides", "parse_failed_files", "degraded_files", "cleaning_merge_rows_dropped",
                    "cleaning_merge_rows_kept", "cleaning_ambiguous_names", "cleaning_files_without_commit",
                    "pickle_bytes", "seconds", "files", "java_files"):
            sums[key] += r.get(key, 0) or 0
    report = {
        "output_dir": str(output_dir), "summarised_at": _now(),
        "statuses": dict(statuses), "skip_and_error_reasons": dict(reasons.most_common()),
        "stale_pickles": len(list(output_dir.glob("PR_*.pkl.stale"))),
        "graphs": len(built), "with_java": java, "without_java": len(built) - java,
        "nodes_per_graph": _percentiles(total_nodes),
        "nodes_per_type": {t: _percentiles(v) for t, v in per_type.items()},
        "graphs_over_100k_nodes": sum(1 for n in total_nodes if n > LARGE_GRAPH_NODES),
        "tokens": {t: _token_report(h) for t, h in hist.items()},
        "totals": dict(sums),
        "seconds_per_pr": round(sums["seconds"] / max(len(built), 1), 3),
    }
    (output_dir / "build_summary.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    (output_dir / "build_summary.md").write_text(_markdown(report), encoding="utf-8")
    print(_markdown(report))
    return 0


def _markdown(r: dict) -> str:
    def line(name, p):
        if not p.get("n"):
            return f"| {name} | 0 | | | | |\n"
        return f"| {name} | {p['n']:,} | {p['p50']:,.0f} | {p['p90']:,.0f} | {p['p99']:,.0f} | {p['max']:,.0f} |\n"

    out = ["# Version 6 build summary\n\n",
           f"Folder `{r['output_dir']}`, summarised {r['summarised_at']}.\n\n",
           "| Status | PRs |\n|---|---:|\n"]
    out += [f"| {k} | {v:,} |\n" for k, v in sorted(r["statuses"].items())]
    if r["skip_and_error_reasons"]:
        out.append("\n| Reason a PR was not built | PRs |\n|---|---:|\n")
        out += [f"| {k} | {v:,} |\n" for k, v in r["skip_and_error_reasons"].items()]
    if r["stale_pickles"]:
        out.append(f"\n{r['stale_pickles']} graphs of earlier builds were set aside as PR_<n>.pkl.stale, because "
                   "the latest attempt did not build them.\n")
    out.append(f"\n{r['graphs']:,} graphs: {r['with_java']:,} with a Java change and {r['without_java']:,} without. "
               f"{r['graphs_over_100k_nodes']} graphs have more than 100,000 nodes.\n\n")
    out.append("| Nodes | graphs | median | p90 | p99 | max |\n|---|---:|---:|---:|---:|---:|\n")
    out.append(line("all types", r["nodes_per_graph"]))
    for t, p in r["nodes_per_type"].items():
        out.append(line(t, p))
    out.append("\n| Sub-tokens per node | nodes | p99 | nodes over p99 | tokens cut at p99 | max |\n"
               "|---|---:|---:|---:|---:|---:|\n")
    for t, p in r["tokens"].items():
        if p.get("nodes"):
            out.append(f"| {t} | {p['nodes']:,} | {p['p99_tokens_per_node']} | {p['share_nodes_truncated']:.2%} | "
                       f"{p['share_tokens_cut']:.2%} | {p['max_tokens_per_node']} |\n")
    t = r["totals"]
    out.append(f"\nFiles {t.get('files', 0):,}, of them Java {t.get('java_files', 0):,}. Java files with a missing "
               f"side {t.get('missing_sides', 0)}, over the parse error budget {t.get('parse_failed_files', 0)}, "
               f"diffed without the bottom-up phase {t.get('degraded_files', 0)}.\n\n")
    out.append(f"Merge-commit rows dropped {t.get('cleaning_merge_rows_dropped', 0):,}, kept "
               f"{t.get('cleaning_merge_rows_kept', 0):,}. Files without a commit edge "
               f"{t.get('cleaning_files_without_commit', 0):,}. Ambiguous older names "
               f"{t.get('cleaning_ambiguous_names', 0)}.\n\n")
    out.append(f"Pickles {t.get('pickle_bytes', 0) / 1e6:,.0f} MB. Build time {t.get('seconds', 0) / 60:,.1f} min "
               f"of worker time, {r['seconds_per_pr']} s per PR.\n")
    return "".join(out)
