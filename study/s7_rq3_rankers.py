"""
S7: RQ3, do the current model's explanations reach the damaged files? (design Section 9)

For every buggy test PR that the model flags, that has damaged-file ground truth (S3) and that S4 found
eligible, each ranker orders the files of the PR's real change (S4) from most to least suspicious:

  gnnexplainer   the node mask GNNExplainer learns for the file nodes, explaining the buggy class
  occlusion      how far the model's score drops when the file's whole change is moved out of the PR,
                 with every input of the remaining PR rebuilt (real_pr.split, as in RQ2's edit space E3)
  largest        churn in the real change, biggest first
  random         a random order; its expected hit@1, hit@3 and MRR are computed exactly

Ties are broken at random (20 draws, fixed seed) and averaged, so no ranker gains from file order. A file
counts as damaged, and a file node counts for a file, under every name the file had in the PR.
Also recorded: how GNNExplainer's mask weight divides between PR, author, commit and file nodes.

The counterfactual file needs RQ2's E3 search (S6) and is not run here. PRs with one changed file are
left out, because every ranker trivially hits. S4 leaves out PRs whose files cannot all be moved out.

Every seed flags its own set of PRs, so one PR gives up to five (PR, seed) rows. Means are over these
rows. Intervals resample PRs, each with all its rows, and the paired tests compare per-PR means, so a PR
flagged by five seeds does not count as five independent PRs (design Section 6.4).

Needs MongoDB and the clone (to rebuild the smaller PRs), model A's trained runs and S3's damaged files.

    python study/s7_rq3_rankers.py --seeds 42 --limit 10 --out study/outputs/s7_dry    # dry run
    python study/s7_rq3_rankers.py                                                   # A, full, seeds 42-46
"""

from __future__ import annotations

import argparse
import copy
import time
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

import numpy as np
import torch
from scipy.stats import wilcoxon

from common import DATA, OUTPUTS, SEEDS, a12, bootstrap, fmt, holm, load_pr_table, read_csv, write_csv
from real_pr import Clone, GraphBuilder, load_records, mongo_db, names_by_file, split, to_data
from trained import TrainedRun, device_for, find_runs, graph_dir_of, load_graphs, raw_graph
from torch_geometric.explain import Explainer
from torch_geometric.explain.algorithm import GNNExplainer

TIE_DRAWS = 20
SIZE_BINS = ((2, 3), (4, 8), (9, 20), (21, 10 ** 9))
RANKERS = ("gnnexplainer", "occlusion", "largest", "random")
LABEL = {"gnnexplainer": "GNNExplainer", "occlusion": "file occlusion", "largest": "largest file", "random": "random"}
COMPARISONS = (("gnnexplainer", "largest"), ("occlusion", "largest"), ("gnnexplainer", "random"),
               ("occlusion", "random"), ("largest", "random"))
NODE_TYPES = ("pr", "author", "commit", "file")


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


def per_pr(rows, key):
    """Per-PR sums and row counts of a per-row value, PRs in a fixed order."""
    sums, counts = defaultdict(float), defaultdict(int)
    for r in rows:
        sums[r["pr_number"]] += r[key]
        counts[r["pr_number"]] += 1
    prs = sorted(sums)
    return np.array([sums[p] for p in prs]), np.array([counts[p] for p in prs], dtype=float)


def mean_ci(rows, key):
    """Mean over (PR, seed) rows, with a 95% interval from resampling PRs."""
    s, c = per_pr(rows, key)
    lo, hi = bootstrap(lambda idx: float(s[idx].sum() / c[idx].sum()), len(s))
    return float(s.sum() / c.sum()), lo, hi


def pr_means(rows, key):
    s, c = per_pr(rows, key)
    return s / c


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="A", choices=["A"], help="model A (model B's graphs need CodeBERT)")
    parser.add_argument("--setting", default="full")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--epochs", type=int, default=200, help="GNNExplainer optimisation steps per PR")
    parser.add_argument("--limit", type=int, default=None, help="rank only the first N PRs (dry run)")
    parser.add_argument("--prs", default=None, help="comma-separated PR numbers (dry run)")
    parser.add_argument("--graph-dir", type=Path, default=None,
                        help="graph pickles (default: the folder recorded in the run's run.json)")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s7")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()
    started = time.time()

    table = load_pr_table()
    damaged_names = defaultdict(set)
    for row in read_csv(DATA / "kafka_pr_files.csv.gz"):
        if row["damaged"] == "1":
            damaged_names[int(row["pr_number"])].add(row["filename"])
    reproduce = {int(r["pr_number"]): r for r in read_csv(DATA / "kafka_reproduce.csv")}
    if "not_eligible" not in next(iter(reproduce.values())):
        print("warning: study/data/kafka_reproduce.csv predates the commit and move checks; rerun s4_reproduce.py")

    device = device_for(args.no_cuda)
    run_dirs = find_runs(args.gnn_dir, args.config, args.setting, [int(s) for s in args.seeds.split(",")])
    runs = [TrainedRun(p, device) for p in run_dirs]
    if any(r.stats != runs[0].stats or r.dropped != runs[0].dropped for r in runs):
        raise SystemExit("The runs were normalised differently; S7 normalises every graph once for all of them.")
    graph_dir = graph_dir_of(run_dirs[0], args.graph_dir)

    # Which PRs: flagged buggy test PRs with damaged files, per seed
    test_buggy = [n for n, r in table.items() if r["split"] == "test" and r["label"] == 1 and damaged_names[n]]
    flagged = {}
    for run in runs:
        probs = dict(zip(run.predictions["test"]["pr"].tolist(), run.predictions["test"]["prob"].tolist()))
        flagged[run.seed] = {n: probs[n] for n in test_buggy if probs.get(n, 0.0) >= run.threshold}
    candidates = sorted(set().union(*flagged.values()))
    funnel = Counter()
    funnel["buggy test PRs with damaged files"] = len(test_buggy)
    funnel["flagged by at least one seed"] = len(candidates)
    excluded = Counter(reproduce.get(n, {}).get("not_eligible") or "not in S4" for n in candidates
                       if reproduce.get(n, {}).get("eligible") != "1")
    prs = [n for n in candidates if reproduce.get(n, {}).get("eligible") == "1"]
    if args.prs:
        wanted = {int(p) for p in args.prs.split(",")}
        prs = [n for n in prs if n in wanted]
    prs = prs[: args.limit]
    print(f"{len(candidates)} flagged buggy test PRs with damaged files; {len(prs)} to rank "
          f"({sum(excluded.values())} not eligible in S4: {dict(excluded)})", flush=True)

    graphs = load_graphs(graph_dir, set(prs))
    runs[0].prepare(list(graphs.values()))
    db, clone = mongo_db(), Clone()
    builder = GraphBuilder(db)
    explainers = {run.seed: Explainer(
        model=_OnData(run.model), algorithm=GNNExplainer(epochs=args.epochs, lr=0.01).to(device),
        explanation_type="phenomenon", node_mask_type="object", edge_mask_type=None,
        model_config=dict(mode="multiclass_classification", task_level="graph", return_type="raw"),
    ) for run in runs}
    rngs = {run.seed: np.random.default_rng(run.seed) for run in runs}

    rows, file_rows, shares = [], [], []
    skipped = Counter()
    damaged_outside = no_node = 0
    for i, (n, rec, why) in enumerate(load_records(db, clone, prs), 1):
        if rec is None or n not in graphs:
            skipped["no real change or no graph"] += 1
            continue
        paths = [f.path for f in rec.changed]
        by_file = names_by_file(rec)
        damaged = np.array([float(bool(by_file[p] & damaged_names[n])) for p in paths])
        damaged_outside += len(damaged_names[n] - set().union(*by_file.values()))
        if len(paths) < 2 or not damaged.any():
            skipped["one changed file" if len(paths) < 2 else "no damaged file in the real change"] += 1
            continue
        churn = np.array([f.churn for f in rec.changed], dtype=float)

        # File occlusion: the PR without each file in turn, built once and scored by every seed
        try:
            parts = [to_data(builder.build(split(rec, [p])[0])) for p in paths]
        except ValueError as e:
            skipped[f"cannot split ({str(e).split(':')[0]})"] += 1
            continue
        if any(d is None for d in parts):
            skipped["a smaller PR does not build"] += 1
            continue
        runs[0].prepare(parts)

        # GNNExplainer's file nodes, each counted for the real file it belongs to
        raw = raw_graph(graph_dir, n)
        owner_of = {}
        for p in paths:
            for name in by_file[p]:
                owner_of.setdefault(name, p)
        node_file = [owner_of.get(name.replace("\\", "/")) if own == 0 else None
                     for name, own in zip(raw["file"]["filenames"], raw["file"].get("owner_pr", [0] * len(raw["file"]["filenames"])))]
        no_node += bool(set(paths) - set(f for f in node_file if f))

        g = graphs[n].to(device)
        edges = {et: ei for et, ei in g.edge_index_dict.items() if ei.numel() > 0}
        for run in runs:
            if n not in flagged[run.seed]:
                continue
            prob = flagged[run.seed][n]
            drop = prob - run.score(parts)

            torch.manual_seed(run.seed)
            # The wrapper reads edges from `data`; PyG uses this dict only to size masks and fails on an
            # empty edge type (e.g. similar_to in model A), so pass the non-empty ones.
            explanation = explainers[run.seed](g.x_dict, edges, target=torch.tensor([1], device=device), data=g)
            masks = {nt: m.detach().cpu().numpy().reshape(-1) for nt, m in explanation.node_mask_dict.items()}
            total = sum(m.sum() for m in masks.values()) or 1.0
            shares.append({"seed": run.seed, "pr_number": n,
                           **{f"share_{nt}": float(masks[nt].sum() / total) if nt in masks else 0.0 for nt in NODE_TYPES},
                           **{f"per_node_{nt}": float(masks[nt].mean()) if nt in masks and masks[nt].size else 0.0
                              for nt in NODE_TYPES}})
            mask_of = dict.fromkeys(paths, 0.0)
            for idx, p in enumerate(node_file):
                if p is not None:
                    mask_of[p] = max(mask_of[p], float(masks["file"][idx]))
            mask = np.array([mask_of[p] for p in paths])

            row = {"seed": run.seed, "pr_number": n, "n_files": len(paths), "n_damaged": int(damaged.sum()),
                   "prob": round(prob, 6)}
            for name, scores in (("gnnexplainer", mask), ("occlusion", drop), ("largest", churn)):
                h1, h3, rr = rank_scores(scores, damaged, rngs[run.seed])
                row.update({f"{name}_hit1": h1, f"{name}_hit3": h3, f"{name}_rr": rr})
            row["random_hit1"], row["random_hit3"], row["random_rr"] = random_expectation(len(paths), int(damaged.sum()))
            row["occlusion_top_drop"] = round(float(drop.max()), 6)
            row["occlusion_clears"] = int(float((prob - drop).min()) < run.threshold)
            rows.append(row)
            file_rows += [{"seed": run.seed, "pr_number": n, "path": p, "churn": int(c), "damaged": int(d),
                           "mask": round(float(m), 6), "prob_without": round(float(prob - dr), 6), "drop": round(float(dr), 6)}
                          for p, c, d, m, dr in zip(paths, churn, damaged, mask, drop)]
        if i % 10 == 0:
            print(f"  {i}/{len(prs)} PRs, {time.time() - started:.0f}s", flush=True)

    if not rows:
        raise SystemExit("No PRs to rank.")
    out_dir = args.out / f"{args.config}_{args.setting}"
    write_csv(out_dir / "per_pr.csv", rows, list(rows[0]))
    write_csv(out_dir / "per_file.csv", file_rows, list(file_rows[0]))
    write_csv(out_dir / "mask_share.csv", shares, list(shares[0]))
    summary = summarise(rows, shares, args, funnel, excluded, skipped, (damaged_outside, no_node), time.time() - started)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Wrote {out_dir}")


def summarise(rows, shares, args, funnel, excluded, skipped, checks, seconds) -> str:
    damaged_outside, no_node = checks
    n_prs = len({r["pr_number"] for r in rows})
    lines = [f"# RQ3 file rankings: model {args.config}, setting {args.setting}", "",
             f"Generated by `study/s7_rq3_rankers.py` in {seconds / 60:.1f} minutes. {n_prs} flagged buggy test PRs with "
             f"damaged files, ranked over the files of their real change, {len({r['seed'] for r in rows})} seed(s), "
             f"{len(rows)} (PR, seed) rows. Means are over the rows. 95% intervals resample PRs (1,000 resamples). Lift "
             "is hit@1 divided by the random hit@1 of the same rows.", "",
             "## Which PRs", "", "| Step | PRs |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in funnel.items()]
    lines += [f"| left out by S4: {k} | {v} |" for k, v in excluded.most_common()]
    lines += [f"| left out here: {k} | {v} |" for k, v in skipped.most_common()]
    lines += [f"| **ranked** | **{n_prs}** |", "",
              f"Checks: damaged files (S3) outside the real change of the PRs considered: {damaged_outside}. Ranked PRs "
              f"with a real file that has no file node (its mask counts as 0): {no_node}.", ""]

    def bin_rows(lo, hi):
        return [r for r in rows if lo <= r["n_files"] <= hi]

    groups = [("all", rows)] + [(f"{lo} to {hi if hi < 10 ** 9 else 'more'} files", bin_rows(lo, hi))
                                for lo, hi in SIZE_BINS if bin_rows(lo, hi)]
    head = ["Changed files", "PRs", "(PR, seed) rows"] + [f"hit@1 {LABEL[k]}" for k in RANKERS] + \
           [f"lift {LABEL[k]}" for k in RANKERS[:3]]
    lines += ["## hit@1", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for label, part in groups:
        cells = [label, str(len({r["pr_number"] for r in part})), str(len(part))]
        rnd = np.mean([r["random_hit1"] for r in part])
        for k in RANKERS:
            m, lo, hi = mean_ci(part, f"{k}_hit1")
            cells.append(f"{fmt(m)} [{fmt(lo)}, {fmt(hi)}]")
        cells += [fmt(np.mean([r[f"{k}_hit1"] for r in part]) / rnd if rnd else float("nan"), 2) for k in RANKERS[:3]]
        lines.append("| " + " | ".join(cells) + " |")
    head = ["Changed files"] + [f"hit@3 {LABEL[k]}" for k in RANKERS] + [f"MRR {LABEL[k]}" for k in RANKERS]
    lines += ["", "## hit@3 and MRR", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for label, part in groups:
        cells = [label] + [fmt(np.mean([r[f"{k}_hit3"] for r in part])) for k in RANKERS] + \
                [fmt(np.mean([r[f"{k}_rr"] for r in part])) for k in RANKERS]
        lines.append("| " + " | ".join(cells) + " |")

    tests = {}
    for x, y in COMPARISONS:
        a, b = pr_means(rows, f"{x}_rr"), pr_means(rows, f"{y}_rr")
        p = wilcoxon(a, b).pvalue if np.any(a != b) else 1.0
        tests[f"{LABEL[x]} vs {LABEL[y]}"] = (p, a12(a, b), float(np.mean(a - b)))
    adjusted = holm({k: v[0] for k, v in tests.items()})
    lines += ["", "## Paired comparisons of reciprocal ranks", "",
              "Per-PR mean reciprocal rank over the seeds that flag the PR. Wilcoxon signed-rank test, Holm-corrected "
              "over the five comparisons. A12 is the chance that a PR's value under the first ranker beats a PR's value "
              "under the second (0.5 means no difference).", "",
              "| Comparison | Mean difference | Wilcoxon p (Holm) | A12 |", "|---|---|---|---|"]
    for name, (p, eff, diff) in tests.items():
        lines.append(f"| {name} | {diff:+.3f} | {adjusted[name]:.2g} | {fmt(eff, 2)} |")

    lines += ["", "## Where GNNExplainer puts its mask weight", "",
              "| Node type | Share of all mask weight | Mean mask per node |", "|---|---|---|"]
    for nt in NODE_TYPES:
        lines.append(f"| {nt} nodes | {fmt(np.mean([s[f'share_{nt}'] for s in shares]))} | "
                     f"{fmt(np.mean([s[f'per_node_{nt}'] for s in shares]))} |")
    lines += ["", "The share grows with the number of nodes of a type (a PR has many files and usually one author); "
              "the mean per node compares one author node with one file node.", "",
              "## Occlusion and the flag", "",
              f"Moving the top occlusion file out lowers the score by {fmt(np.mean([r['occlusion_top_drop'] for r in rows]))} "
              f"on average, and clears the flag in {fmt(np.mean([r['occlusion_clears'] for r in rows]))} of the rows. "
              "This is a single move only. RQ2's E3 search (S6) tries up to three, and gives the counterfactual file."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
