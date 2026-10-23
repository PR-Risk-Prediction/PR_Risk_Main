"""
S7: RQ3, do the current model's explanations reach the damaged files? (design Section 9)

For every buggy test PR that the model flags and that has damaged-file ground truth (S3), each ranker
orders the PR's changed files from most to least suspicious:

  gnnexplainer   the node mask GNNExplainer learns for the file nodes, explaining the buggy class
  largest        churn, biggest first
  random         a random order; its expected hit@1, hit@3 and MRR are computed exactly

Ties are broken at random (20 draws, fixed seed) and averaged, so no ranker gains from file order.
Also recorded: how GNNExplainer's mask weight divides between PR, author, commit and file nodes.

File occlusion and the counterfactual file need S4 (recomputing the inputs of a smaller real PR) and
are not run yet. PRs with one changed file are left out, because every ranker trivially hits.

    python study/s7_rq3_rankers.py                 # A, full, seeds 42-46
    python study/s7_rq3_rankers.py --seeds 42 --epochs 100
"""

from __future__ import annotations

import argparse
import copy
from collections import defaultdict
from math import comb
from pathlib import Path

import numpy as np
import torch
from scipy.stats import wilcoxon

from common import DATA, OUTPUTS, SEEDS, a12, bootstrap, fmt, holm, load_pr_table, read_csv, write_csv
from trained import TrainedRun, device_for, find_runs, graph_dir_of, load_graphs, raw_graph
from torch_geometric.explain import Explainer
from torch_geometric.explain.algorithm import GNNExplainer

TIE_DRAWS = 20
SIZE_BINS = ((2, 3), (4, 8), (9, 20), (21, 10 ** 9))


class _OnData(torch.nn.Module):
    """Lets PyG's Explainer, which passes feature and edge dictionaries, call our model on HeteroData."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, x_dict, edge_index_dict, data):
        d = copy.copy(data)
        for node_type, x in x_dict.items():
            d[node_type].x = x
        return self.model(d)


def rank_scores(scores: np.ndarray, damaged: np.ndarray, rng: np.random.Generator) -> tuple:
    """Expected hit@1, hit@3 and reciprocal rank of the first damaged file, ties broken at random."""
    h1 = h3 = rr = 0.0
    for _ in range(TIE_DRAWS):
        order = np.lexsort((rng.random(len(scores)), -scores))
        hits = damaged[order]
        first = int(np.argmax(hits)) + 1
        h1 += hits[0]
        h3 += hits[:3].any()
        rr += 1.0 / first
    return h1 / TIE_DRAWS, h3 / TIE_DRAWS, rr / TIE_DRAWS


def random_expectation(n: int, d: int) -> tuple:
    """Exact hit@1, hit@3 and MRR of a uniformly random order with d damaged files among n."""
    h1 = d / n
    h3 = 1.0 - comb(n - d, min(3, n)) / comb(n, min(3, n))
    mrr = sum(comb(n - k, d - 1) / comb(n, d) / k for k in range(1, n - d + 2))
    return h1, h3, mrr


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="A", choices=["A", "B"])
    parser.add_argument("--setting", default="full")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--epochs", type=int, default=200, help="GNNExplainer optimisation steps per PR")
    parser.add_argument("--limit", type=int, default=None, help="explain only the first N PRs (dry run)")
    parser.add_argument("--graph-dir", type=Path, default=None,
                        help="graph pickles (default: the folder recorded in the run's run.json)")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s7")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()

    table = load_pr_table()
    files = defaultdict(dict)
    for row in read_csv(DATA / "kafka_pr_files.csv.gz"):
        files[int(row["pr_number"])][row["filename"]] = (int(row["churn"]), int(row["damaged"]))
    device = device_for(args.no_cuda)
    run_dirs = find_runs(args.gnn_dir, args.config, args.setting, [int(s) for s in args.seeds.split(",")])
    graph_dir = graph_dir_of(run_dirs[0], args.graph_dir)
    test_prs = {n for n, r in table.items() if r["split"] == "test"}
    graphs = load_graphs(graph_dir, test_prs)
    out_dir = args.out / f"{args.config}_{args.setting}"
    rows, shares = [], []
    prepared = False

    for path in run_dirs:
        run = TrainedRun(path, device)
        if not prepared:
            run.prepare(list(graphs.values()))
            prepared = True
        probs = dict(zip(run.predictions["test"]["pr"].tolist(), run.predictions["test"]["prob"].tolist()))
        chosen = sorted(n for n in graphs if table[n]["label"] == 1 and probs.get(n, 0) >= run.threshold
                        and any(dmg for _, dmg in files[n].values()))
        skipped_single = [n for n in chosen if len(files[n]) < 2]
        chosen = [n for n in chosen if len(files[n]) >= 2][: args.limit]
        print(f"seed {run.seed}: explaining {len(chosen)} flagged buggy test PRs with damaged files "
              f"({len(skipped_single)} with a single file left out)")
        explainer = Explainer(
            model=_OnData(run.model), algorithm=GNNExplainer(epochs=args.epochs, lr=0.01).to(device),
            explanation_type="phenomenon", node_mask_type="object", edge_mask_type=None,
            model_config=dict(mode="multiclass_classification", task_level="graph", return_type="raw"),
        )
        rng = np.random.default_rng(run.seed)
        for i, n in enumerate(chosen, 1):
            g = graphs[n].to(device)
            torch.manual_seed(run.seed)
            # The wrapper reads edges from `data`; PyG uses this dict only to size masks and fails on
            # an empty edge type (e.g. similar_to in model A), so pass the non-empty ones.
            edges = {et: ei for et, ei in g.edge_index_dict.items() if ei.numel() > 0}
            explanation = explainer(g.x_dict, edges, target=torch.tensor([1], device=device), data=g)
            masks = {nt: m.detach().cpu().numpy().reshape(-1) for nt, m in explanation.node_mask_dict.items()}
            total = sum(m.sum() for m in masks.values()) or 1.0
            shares.append({"seed": run.seed, "pr_number": n,
                           **{f"share_{nt}": float(masks[nt].sum() / total) if nt in masks else 0.0
                              for nt in ("pr", "author", "commit", "file")},
                           **{f"per_node_{nt}": float(masks[nt].mean()) if nt in masks and masks[nt].size else 0.0
                              for nt in ("pr", "author", "commit", "file")}})

            raw = raw_graph(graph_dir, n)
            names = [f.replace("\\", "/") for f in raw["file"]["filenames"]]
            owner = raw["file"].get("owner_pr", [0] * len(names))
            per_file = {}
            for idx, (name, own) in enumerate(zip(names, owner)):
                if own == 0 and name in files[n]:
                    per_file[name] = max(per_file.get(name, 0.0), float(masks["file"][idx]))
            names = sorted(per_file)
            damaged = np.array([files[n][f][1] for f in names], dtype=float)
            if len(names) < 2 or not damaged.any():
                continue
            churn = np.array([files[n][f][0] for f in names], dtype=float)
            row = {"seed": run.seed, "pr_number": n, "n_files": len(names), "n_damaged": int(damaged.sum()),
                   "prob": round(probs[n], 6)}
            for name, scores in (("gnnexplainer", np.array([per_file[f] for f in names])), ("largest", churn)):
                h1, h3, rr = rank_scores(scores, damaged, rng)
                row.update({f"{name}_hit1": h1, f"{name}_hit3": h3, f"{name}_rr": rr})
            row["random_hit1"], row["random_hit3"], row["random_rr"] = random_expectation(len(names), int(damaged.sum()))
            rows.append(row)
            if i % 25 == 0:
                print(f"  {i}/{len(chosen)}")

    if not rows:
        raise SystemExit("No PRs to rank.")
    write_csv(out_dir / "per_pr.csv", rows, list(rows[0]))
    write_csv(out_dir / "mask_share.csv", shares, list(shares[0]))

    rankers = ("gnnexplainer", "largest", "random")

    def summary_line(part, label):
        cells = [label, str(len(part))]
        rnd = np.mean([r["random_hit1"] for r in part])
        for name in rankers:
            v = np.array([r[f"{name}_hit1"] for r in part])
            lo, hi = bootstrap(lambda idx: float(v[idx].mean()), len(v))
            cells.append(f"{fmt(v.mean())} [{fmt(lo)}, {fmt(hi)}]")
        for name in rankers:
            cells.append(fmt(np.mean([r[f"{name}_hit3"] for r in part])))
        for name in rankers:
            cells.append(fmt(np.mean([r[f"{name}_rr"] for r in part])))
        cells.append(fmt(np.mean([r["gnnexplainer_hit1"] for r in part]) / rnd if rnd else float("nan"), 2))
        cells.append(fmt(np.mean([r["largest_hit1"] for r in part]) / rnd if rnd else float("nan"), 2))
        return "| " + " | ".join(cells) + " |"

    header = ("| PRs | (PR, seed) pairs | hit@1 GNNExplainer | hit@1 largest | hit@1 random | hit@3 GNNExpl. | hit@3 largest | "
              "hit@3 random | MRR GNNExpl. | MRR largest | MRR random | lift GNNExpl. | lift largest |")
    lines = [
        f"# RQ3 file rankings: model {args.config}, setting {args.setting}",
        "",
        f"{len({r['pr_number'] for r in rows})} flagged buggy test PRs with damaged files and at least two changed files, "
        f"over {len({r['seed'] for r in rows})} seed(s). hit@1 with a 95% bootstrap interval. Lift is hit@1 divided "
        "by the random hit@1.",
        "",
        header,
        "|" + "---|" * (header.count("|") - 1),
        summary_line(rows, "all"),
    ]
    for lo, hi in SIZE_BINS:
        part = [r for r in rows if lo <= r["n_files"] <= hi]
        if part:
            lines.append(summary_line(part, f"{lo} to {hi if hi < 10 ** 9 else 'more'} files"))

    gx = np.array([r["gnnexplainer_rr"] for r in rows])
    lg = np.array([r["largest_rr"] for r in rows])
    rd = np.array([r["random_rr"] for r in rows])
    tests = {}
    for name, (x, y) in {"GNNExplainer vs largest": (gx, lg), "GNNExplainer vs random": (gx, rd),
                         "largest vs random": (lg, rd)}.items():
        diff = x - y
        p = wilcoxon(x, y).pvalue if np.any(diff != 0) else 1.0
        tests[name] = (p, a12(x, y))
    adjusted = holm({k: v[0] for k, v in tests.items()})
    lines += ["", "| Comparison of reciprocal ranks | Wilcoxon p (Holm) | A12 |", "|---|---|---|"]
    for name, (p, eff) in tests.items():
        lines.append(f"| {name} | {adjusted[name]:.2g} | {fmt(eff, 2)} |")

    lines += ["", "| Where GNNExplainer puts its mask weight | Share of all mask weight | Mean mask per node |",
              "|---|---|---|"]
    for nt in ("pr", "author", "commit", "file"):
        lines.append(f"| {nt} nodes | {fmt(np.mean([s[f'share_{nt}'] for s in shares]))} | "
                     f"{fmt(np.mean([s[f'per_node_{nt}'] for s in shares]))} |")
    lines += ["", "The share grows with the number of nodes of a type (a PR has many files and usually one "
              "author); the mean per node compares one author node with one file node."]
    lines += ["", "File occlusion and the counterfactual file need S4 and are not reported yet."]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {out_dir}")


if __name__ == "__main__":
    main()
