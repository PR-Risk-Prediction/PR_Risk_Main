"""
S5: RQ1 (c) context swap and (d) node-type occlusion, on trained GNN runs (design Section 7.3).

For each seed of one trained setting (default: model A, full):

  forward swap   every test PR the model flags: replace only the seven author-history numbers of the
                 PR's author with those of 5 donors, the training PRs closest in churn by a different
                 author. Record how often the flag disappears and how far the score moves.
  reverse swap   every test PR the model does not flag: give its author the history of a first-time
                 author (donors: the 5 training PRs closest in churn whose author had no earlier PR).
                 Record how often the PR becomes flagged.
  any-PR swaps   every test PR, in both directions, with the same churn-matched donors: once with only
                 the author's history swapped, once with every PR-level process input swapped (the
                 author's history and commit count, the PR's commit count, title and description
                 measures and bug-fix flag, and in model B the PR's text vector). The gap between the two
                 shows how much the verdicts rest on process inputs other than the author. Per-commit
                 timing is not swapped, because PRs have different numbers of commits.
  author groups  flag rate, precision and recall for first-time and experienced authors.
  occlusion      cut every edge of the author, commit or file nodes and score again. Descriptive
                 only: the model never saw such graphs in training.

The threshold is the run's validation threshold (best MCC), as in evaluate.py.

    python study/s5_context_swap.py                       # A, full, seeds 42-46
    python study/s5_context_swap.py --config B --setting full
    python study/s5_context_swap.py --config S9 --graph-dir study/graphs/kafka_S9 --no-cuda

S9 defaults to arm D and writes under study/outputs/s11/context_swap. It runs the swaps and author
groups only. Disconnecting edges does not remove a node from S9's per-type readout, so the Stage 1
occlusion diagnostic is not included. S9 scoring bounds both graph count and total nodes per batch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import torch

from common import OUTPUTS, SEEDS, fmt, load_pr_table, write_csv
from trained import (AUTHOR_HISTORY_COLS, TrainedRun, device_for, find_runs, graph_dir_of, load_graphs,
                     pr_author_nodes, remove_node_type_edges)
from feature_groups import GROUPS, NUMERIC_DIMS, PROCESS_GROUPS  # noqa: E402  (path set by trained)

N_DONORS = 5
# PR-level process inputs, from the feature groups: commit count, title and description measures,
# bug-fix flag on the PR node, and the author's history and commit count on the author node.
PR_PROCESS_COLS = sorted(c for g in PROCESS_GROUPS for c in GROUPS[g].get("pr", []))
AUTHOR_PROCESS_COLS = sorted(c for g in PROCESS_GROUPS for c in GROUPS[g].get("author", []))


def nearest_donors(target, candidates, table, n=N_DONORS, exclude_author=None):
    """The n training PRs closest to the target in log churn, ties by PR number."""
    c0 = np.log1p(table[target]["total_churn"])
    ranked = sorted(
        (abs(np.log1p(table[d]["total_churn"]) - c0), d) for d in candidates
        if exclude_author is None or table[d]["author_login"] != exclude_author
    )
    return [d for _, d in ranked[:n]]


def with_author_history(graph, donor_graph):
    g = graph.clone()
    donor_row = donor_graph["author"].x[pr_author_nodes(donor_graph)[0], AUTHOR_HISTORY_COLS]
    for node in pr_author_nodes(g).tolist():
        g["author"].x[node, AUTHOR_HISTORY_COLS] = donor_row
    return g


def with_process_context(graph, donor_graph):
    """Every PR-level process input of the target PR (node 0) and its author, taken from the donor."""
    g = graph.clone()
    g["pr"].x[0, PR_PROCESS_COLS] = donor_graph["pr"].x[0, PR_PROCESS_COLS]
    if g["pr"].x.size(1) > NUMERIC_DIMS["pr"]:   # model B: the vector of the PR's title and description
        g["pr"].x[0, NUMERIC_DIMS["pr"]:] = donor_graph["pr"].x[0, NUMERIC_DIMS["pr"]:]
    donor_row = donor_graph["author"].x[pr_author_nodes(donor_graph)[0], AUTHOR_PROCESS_COLS]
    for node in pr_author_nodes(g).tolist():
        g["author"].x[node, AUTHOR_PROCESS_COLS] = donor_row
    return g


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="A", choices=["A", "B", "S9"])
    parser.add_argument("--setting", default=None, help="default: D for S9, full for Stage 1")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--graph-dir", type=Path, default=None,
                        help="graph pickles (default: the folder recorded in the run's run.json)")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn", help="trained runs")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--no-cuda", action="store_true")
    parser.add_argument("--batch-size", type=int, default=16, help="maximum graphs per S9 inference batch")
    parser.add_argument("--max-batch-nodes", type=int, default=100000, help="S9 inference node budget")
    args = parser.parse_args(argv)
    args.setting = args.setting or ("D" if args.config == "S9" else "full")
    args.out = args.out or (OUTPUTS / "s11" / "context_swap" if args.config == "S9" else OUTPUTS / "s5")
    if args.batch_size < 1 or args.max_batch_nodes < 1:
        parser.error("batch-size and max-batch-nodes must be positive")
    try:
        args.seeds = [int(s) for s in args.seeds.split(",")]
    except ValueError:
        parser.error("seeds must be comma-separated integers")
    if not args.seeds or len(set(args.seeds)) != len(args.seeds):
        parser.error("seeds must be nonempty and unique")
    return args


def requested_runs(args):
    """Do not silently turn a five-seed experiment into a partial one."""
    paths = find_runs(args.gnn_dir, args.config, args.setting, args.seeds)
    missing = sorted(set(args.seeds) - {int(p.name[4:]) for p in paths})
    if missing:
        raise SystemExit(f"Missing requested seeds: {missing}")
    for path in paths:
        files = ["run.json", "predictions.csv", "best_model.pt", "normalisation.json"]
        if args.config == "S9":
            files.append("token_vocabulary.json")
        absent = [name for name in files if not (path / name).is_file()]
        if absent:
            raise SystemExit(f"Incomplete run {path}: missing {', '.join(absent)}")
    return paths


def preparation_key(run):
    """Equal normalisation alone does not imply equal token ids or feature masks."""
    vocab = None if run.vocabulary is None else {"index": run.vocabulary.index, "k": run.vocabulary.k}
    return json.dumps({"stats": run.stats, "dropped": sorted(run.dropped), "vocabulary": vocab}, sort_keys=True)


def bounded_score(run, graphs, batch_size=16, max_nodes=100000):
    """Consume a graph iterator, keeping at most one inference batch of edited graphs alive."""
    batch, nodes, result = [], 0, []
    for graph in graphs:
        n = int(graph.num_nodes)
        if batch and (len(batch) >= batch_size or nodes + n > max_nodes):
            result.append(run.score(batch, batch_size=len(batch)))
            batch, nodes = [], 0
        batch.append(graph)
        nodes += n
    if batch:
        result.append(run.score(batch, batch_size=len(batch)))
    return np.concatenate(result) if result else np.zeros(0)


def verified_scores(run, graphs, score, tolerance=1e-5):
    """Refuse to interpret a swap if the frozen model does not reproduce its stored predictions."""
    test = run.predictions["test"]
    prs = [int(p) for p in test["pr"]]
    missing = sorted(set(prs) - set(graphs))
    if missing:
        raise SystemExit(f"Missing test graphs: {missing[:10]}")
    probs = score(graphs[n] for n in prs)
    diff = float(np.max(np.abs(probs - test["prob"]))) if len(probs) else float("nan")
    if not np.isfinite(diff) or diff > tolerance:
        raise SystemExit(f"Reloaded predictions differ by {diff:.2g}, above {tolerance:.1g}; no swaps written.")
    return dict(zip(prs, probs)), diff


def s9_swap_scores(graphs, test, unflagged, train, first_time_train, table, score):
    """Batch swaps across PRs and reuse the forward scores for the all-PR measurement."""
    ordinary = {n: nearest_donors(n, train, table, exclude_author=table[n]["author_login"]) for n in test}
    reverse = {n: nearest_donors(n, first_time_train, table) for n in unflagged}
    cached = {}
    for kind, donors_by_pr, change in (("author_any", ordinary, with_author_history),
                                      ("process_any", ordinary, with_process_context),
                                      ("reverse", reverse, with_author_history)):
        pairs = [(n, donor) for n, donors in donors_by_pr.items() for donor in donors]
        print(f"  {kind}: scoring {len(pairs)} swaps", flush=True)
        probs = score(change(graphs[n], graphs[d]) for n, d in pairs)
        offset = 0
        for n, donors in donors_by_pr.items():
            cached[(kind, n)] = probs[offset:offset + len(donors)]
            offset += len(donors)
    return cached


def main() -> None:
    args = parse_args()
    if args.config != "S9":
        return run_swaps(args)
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    previous = torch.are_deterministic_algorithms_enabled()
    torch.use_deterministic_algorithms(True)
    try:
        run_swaps(args)
    finally:
        torch.use_deterministic_algorithms(previous)


def run_swaps(args) -> None:

    table = load_pr_table()
    device = device_for(args.no_cuda)
    run_dirs = requested_runs(args)
    graph_dir = graph_dir_of(run_dirs[0], args.graph_dir)
    first_record = json.loads((run_dirs[0] / "run.json").read_text())
    expected_build = first_record.get("build_info") if args.config == "S9" else None
    if args.config == "S9" and (first_record.get("graph_version") != "6.0-code-nodes" or not expected_build):
        raise SystemExit("S9 requires a version 6 run with recorded build information.")
    graphs = load_graphs(graph_dir, expected_build=expected_build)
    train = sorted(n for n in graphs if table.get(n, {}).get("split") == "train")
    first_time_train = [n for n in train if table[n]["first_time"]]
    out_dir = args.out / f"{args.config}_{args.setting}"
    summaries, stats_seen, prepared = [], None, None

    for path in run_dirs:
        run = TrainedRun(path, device)
        seed = run.seed
        if seed != int(path.name[4:]):
            raise SystemExit(f"Run seed does not match its folder: {path}")
        if args.config == "S9":
            if run.record.get("build_info") != expected_build:
                raise SystemExit("S9 runs have different graph builds. Run them separately.")
            key = preparation_key(run)
            if prepared != key:
                if prepared is not None:
                    del graphs
                    graphs = load_graphs(graph_dir, expected_build=expected_build)
                run.prepare(list(graphs.values()))
                prepared = key
        elif stats_seen is None:
            run.prepare(list(graphs.values()))
            stats_seen = run.stats
        elif run.stats != stats_seen:
            raise SystemExit("Runs of one setting have different normalisation statistics; run them one seed at a time.")
        score = (lambda items: bounded_score(run, items, args.batch_size, args.max_batch_nodes)) if args.config == "S9" \
            else (lambda items: run.score(list(items)))
        if args.config == "S9":
            base, diff = verified_scores(run, graphs, score)
        else:
            diff = run.check(graphs)
            base = dict(zip(run.predictions["test"]["pr"].tolist(),
                            score(graphs[int(n)] for n in run.predictions["test"]["pr"])))
        print(f"seed {seed}: threshold {run.threshold:.3f}; reloaded model reproduces stored test scores to {diff:.1e}")

        test = [int(p) for p in run.predictions["test"]["pr"]]
        flagged = [n for n in test if base[n] >= run.threshold]
        unflagged = [n for n in test if base[n] < run.threshold]
        cached = s9_swap_scores(graphs, test, unflagged, train, first_time_train, table, score) \
            if args.config == "S9" else None

        rows = []
        # forward swap on flagged PRs
        for n in flagged:
            donors = nearest_donors(n, train, table, exclude_author=table[n]["author_login"])
            if not donors:
                continue
            probs = cached[("author_any", n)] if cached is not None else \
                score(with_author_history(graphs[n], graphs[d]) for d in donors)
            rows.append({"seed": seed, "swap": "forward", "pr_number": n, "label": table[n]["label"],
                         "first_time": table[n]["first_time"], "base_prob": round(float(base[n]), 6),
                         "mean_swapped_prob": round(float(probs.mean()), 6),
                         "mean_abs_change": round(float(np.abs(probs - base[n]).mean()), 6),
                         "flip_share": round(float((probs < run.threshold).mean()), 4),
                         "donors": " ".join(map(str, donors))})
        # reverse swap on unflagged PRs, from first-time donors
        for n in unflagged:
            donors = nearest_donors(n, first_time_train, table)
            if not donors:
                continue
            probs = cached[("reverse", n)] if cached is not None else \
                score(with_author_history(graphs[n], graphs[d]) for d in donors)
            rows.append({"seed": seed, "swap": "reverse", "pr_number": n, "label": table[n]["label"],
                         "first_time": table[n]["first_time"], "base_prob": round(float(base[n]), 6),
                         "mean_swapped_prob": round(float(probs.mean()), 6),
                         "mean_abs_change": round(float(np.abs(probs - base[n]).mean()), 6),
                         "flip_share": round(float((probs >= run.threshold).mean()), 4),
                         "donors": " ".join(map(str, donors))})
        # any-PR swaps: every test PR, both directions, author history only vs all process inputs
        for n in test:
            donors = nearest_donors(n, train, table, exclude_author=table[n]["author_login"])
            if not donors:
                continue
            was_flagged = base[n] >= run.threshold
            for kind, swap_fn in (("author_any", with_author_history), ("process_any", with_process_context)):
                probs = cached[(kind, n)] if cached is not None else \
                    score(swap_fn(graphs[n], graphs[d]) for d in donors)
                flipped = (probs < run.threshold) if was_flagged else (probs >= run.threshold)
                rows.append({"seed": seed, "swap": kind, "pr_number": n, "label": table[n]["label"],
                             "first_time": table[n]["first_time"], "base_prob": round(float(base[n]), 6),
                             "mean_swapped_prob": round(float(probs.mean()), 6),
                             "mean_abs_change": round(float(np.abs(probs - base[n]).mean()), 6),
                             "flip_share": round(float(flipped.mean()), 4),
                             "donors": " ".join(map(str, donors))})
        write_csv(out_dir / f"seed{seed}" / "swaps.csv", rows, list(rows[0]) if rows else ["seed"])
        if args.config == "S9":
            provenance = {"config": args.config, "setting": args.setting, "seed": seed,
                          "training_git_sha": run.record.get("git_sha"), "graph_version": run.record["graph_version"],
                          "build_info": expected_build, "threshold": run.threshold, "reload_max_abs_diff": diff,
                          "prediction_sha256": hashlib.sha256((path / "predictions.csv").read_bytes()).hexdigest(),
                          "train_prs": train, "test_prs": test, "flagged_prs": flagged,
                          "n_donors": N_DONORS, "batch_size": args.batch_size, "max_batch_nodes": args.max_batch_nodes}
            (out_dir / f"seed{seed}" / "run.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")

        s = {"seed": seed, "threshold": run.threshold, "n_test": len(test), "n_flagged": len(flagged)}
        for swap, group in (("forward", None), ("forward", 1), ("forward", 0), ("reverse", None), ("reverse", 1), ("reverse", 0)):
            part = [r for r in rows if r["swap"] == swap and (group is None or r["first_time"] == group)]
            tag = f"{swap}_{'all' if group is None else ('first' if group else 'experienced')}"
            s[f"{tag}_n"] = len(part)
            s[f"{tag}_flip"] = float(np.mean([r["flip_share"] for r in part])) if part else float("nan")
            s[f"{tag}_delta"] = float(np.mean([r["mean_swapped_prob"] - r["base_prob"] for r in part])) if part else float("nan")
        for kind in ("author_any", "process_any"):
            part = [r for r in rows if r["swap"] == kind]
            s[f"{kind}_n"] = len(part)
            s[f"{kind}_flip"] = float(np.mean([r["flip_share"] for r in part])) if part else float("nan")
            s[f"{kind}_abs_change"] = float(np.mean([r["mean_abs_change"] for r in part])) if part else float("nan")
        for group, name in ((1, "first"), (0, "experienced")):
            part = [n for n in test if table[n]["first_time"] == group]
            flags = np.array([base[n] >= run.threshold for n in part])
            labels = np.array([table[n]["label"] for n in part])
            s[f"{name}_n"] = len(part)
            s[f"{name}_buggy_share"] = float(labels.mean()) if part else float("nan")
            s[f"{name}_flag_rate"] = float(flags.mean()) if part else float("nan")
            s[f"{name}_precision"] = float(labels[flags].mean()) if flags.any() else float("nan")
            s[f"{name}_recall"] = float(flags[labels == 1].mean()) if (labels == 1).any() else float("nan")
        for node_type in (() if args.config == "S9" else ("author", "commit", "file")):
            probs = run.score([remove_node_type_edges(graphs[n], node_type) for n in test])
            before = np.array([base[n] for n in test])
            was = before >= run.threshold
            s[f"occlude_{node_type}_mean_abs_delta"] = float(np.abs(probs - before).mean())
            s[f"occlude_{node_type}_flip_of_flagged"] = float((probs[was] < run.threshold).mean()) if was.any() else float("nan")
        summaries.append(s)

    if not summaries:
        raise SystemExit("No trained runs found.")
    write_csv(out_dir / "summary.csv", summaries, list(summaries[0]))

    def ms(key):
        v = np.array([s[key] for s in summaries], dtype=float)
        return f"{fmt(np.nanmean(v))} ± {fmt(np.nanstd(v))}" if len(v) > 1 else fmt(v[0])

    def n_of(key):
        return f"{np.mean([s[key] for s in summaries]):.0f}"

    lines = [
        (f"# RQ4 context swap: model S9, setting {args.setting}" if args.config == "S9" else
         f"# RQ1 context swap and occlusion: model {args.config}, setting {args.setting}"),
        "",
        f"{len(summaries)} seed(s); values are the mean ± standard deviation over seeds. Test split: "
        f"{summaries[0]['n_test']} PRs; flagged on average {n_of('n_flagged')}. Donors: {N_DONORS} training PRs "
        "closest in churn.",
        "",
        "| Swap | Author group | PRs | Flip rate | Mean score change |",
        "|---|---|---|---|---|",
    ]
    for swap, label in (("forward", "Flagged PR, author history from a typical donor"),
                        ("reverse", "Unflagged PR, author history of a first-time author")):
        for tag, group in (("all", "all"), ("first", "first-time"), ("experienced", "experienced")):
            lines.append(f"| {label} | {group} | {n_of(f'{swap}_{tag}_n')} | {ms(f'{swap}_{tag}_flip')} | {ms(f'{swap}_{tag}_delta')} |")
    lines += [
        "",
        "Flip rate: forward, the share of donor swaps that clear the flag; reverse, the share that create one.",
        "",
        "Every test PR, both directions, same churn-matched donors (a flip is any change of verdict):",
        "",
        "| What is swapped | PRs | Verdicts that change | Mean absolute score change |",
        "|---|---|---|---|",
        f"| author history only | {n_of('author_any_n')} | {ms('author_any_flip')} | {ms('author_any_abs_change')} |",
        f"| every PR-level process input | {n_of('process_any_n')} | {ms('process_any_flip')} | {ms('process_any_abs_change')} |",
        "",
        "| Author group | Test PRs | Buggy share | Flag rate | Precision | Recall |",
        "|---|---|---|---|---|---|",
    ]
    for name, label in (("first", "first-time"), ("experienced", "experienced")):
        lines.append(f"| {label} | {n_of(f'{name}_n')} | {ms(f'{name}_buggy_share')} | {ms(f'{name}_flag_rate')} | "
                     f"{ms(f'{name}_precision')} | {ms(f'{name}_recall')} |")
    if args.config != "S9":
        lines += ["", "| Edges cut | Mean absolute score change | Flags that disappear |", "|---|---|---|"]
        for node_type in ("author", "commit", "file"):
            lines.append(f"| all {node_type} edges | {ms(f'occlude_{node_type}_mean_abs_delta')} | {ms(f'occlude_{node_type}_flip_of_flagged')} |")
        lines += ["", "Occlusion is descriptive only: the model never saw graphs without these edges in training."]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {out_dir}")


if __name__ == "__main__":
    main()
