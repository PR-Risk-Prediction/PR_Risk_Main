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
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="A", choices=["A", "B"])
    parser.add_argument("--setting", default="full")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--graph-dir", type=Path, default=None,
                        help="graph pickles (default: the folder recorded in the run's run.json)")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn", help="trained runs")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s5")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()

    table = load_pr_table()
    device = device_for(args.no_cuda)
    run_dirs = find_runs(args.gnn_dir, args.config, args.setting, [int(s) for s in args.seeds.split(",")])
    graphs = load_graphs(graph_dir_of(run_dirs[0], args.graph_dir))
    train = sorted(n for n in graphs if table.get(n, {}).get("split") == "train")
    first_time_train = [n for n in train if table[n]["first_time"]]
    out_dir = args.out / f"{args.config}_{args.setting}"
    summaries, stats_seen = [], None

    for path in run_dirs:
        run = TrainedRun(path, device)
        seed = run.seed
        if stats_seen is None:
            run.prepare(list(graphs.values()))
            stats_seen = run.stats
        elif run.stats != stats_seen:
            raise SystemExit("Runs of one setting have different normalisation statistics; run them one seed at a time.")
        diff = run.check(graphs)
        print(f"seed {seed}: threshold {run.threshold:.3f}; reloaded model reproduces stored test scores to {diff:.1e}")

        test = [int(p) for p in run.predictions["test"]["pr"]]
        base = dict(zip(test, run.score([graphs[n] for n in test])))
        flagged = [n for n in test if base[n] >= run.threshold]
        unflagged = [n for n in test if base[n] < run.threshold]

        rows = []
        # forward swap on flagged PRs
        for n in flagged:
            donors = nearest_donors(n, train, table, exclude_author=table[n]["author_login"])
            if not donors:
                continue
            probs = run.score([with_author_history(graphs[n], graphs[d]) for d in donors])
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
            probs = run.score([with_author_history(graphs[n], graphs[d]) for d in donors])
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
                probs = run.score([swap_fn(graphs[n], graphs[d]) for d in donors])
                flipped = (probs < run.threshold) if was_flagged else (probs >= run.threshold)
                rows.append({"seed": seed, "swap": kind, "pr_number": n, "label": table[n]["label"],
                             "first_time": table[n]["first_time"], "base_prob": round(float(base[n]), 6),
                             "mean_swapped_prob": round(float(probs.mean()), 6),
                             "mean_abs_change": round(float(np.abs(probs - base[n]).mean()), 6),
                             "flip_share": round(float(flipped.mean()), 4),
                             "donors": " ".join(map(str, donors))})
        write_csv(out_dir / f"seed{seed}" / "swaps.csv", rows, list(rows[0]) if rows else ["seed"])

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
        for node_type in ("author", "commit", "file"):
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
        f"# RQ1 context swap and occlusion: model {args.config}, setting {args.setting}",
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
    lines += [
        "",
        "| Edges cut | Mean absolute score change | Flags that disappear |",
        "|---|---|---|",
    ]
    for node_type in ("author", "commit", "file"):
        lines.append(f"| all {node_type} edges | {ms(f'occlude_{node_type}_mean_abs_delta')} | {ms(f'occlude_{node_type}_flip_of_flagged')} |")
    lines += ["", "Occlusion is descriptive only: the model never saw graphs without these edges in training."]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {out_dir}")


if __name__ == "__main__":
    main()
