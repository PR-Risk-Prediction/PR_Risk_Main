"""
Score every run the same way and write the tables for the Stage 1 report (design Sections 6.3 to 6.6).

Reads every predictions.csv under study/outputs/gnn/<config>/<setting>/seed<N>/ and
study/outputs/tabular/<model>/<setting>/seed<N>/. For each run the decision threshold is chosen on the
validation split (best MCC) and the test split is scored. Writes:

    study/outputs/runs.csv      one row per run and test subset (all, stricter label, size quartiles)
    study/outputs/summary.md    the tables: prediction, RQ1 ablations, size quartiles, stricter label,
                                paired comparisons, and flags by author group
    study/outputs/summary.json  the same numbers, with every interval, for export_workbook.py

Values are the mean over seeds. Intervals are 95% bootstrap intervals over the test PRs, resampled
the same way for every seed (paired), so differences between settings are paired too.

    python study/evaluate.py
    python study/evaluate.py --reps 200     # faster, rougher intervals
"""

from __future__ import annotations

import argparse
import json
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np

# A small subset (a size quartile, a bootstrap resample) can hold one class only; those cells are
# reported as n/a, so the warnings add nothing.
warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")

from common import (OUTPUTS, bootstrap, choose_threshold, fmt, load_pr_table, metric_set, read_predictions,
                    recall_at_effort, safe_auc, size_quartiles, write_csv)

LABELS = {
    ("gnn", "A"): "GNN A (41 numbers)",
    ("gnn", "B"): "GNN B (CodeBERT, 1 sibling PR)",
    ("tabular", "xgb"): "XGBoost",
    ("tabular", "lr"): "Logistic regression",
    ("tabular", "size_floor"): "Size only (churn, files, commits)",
    ("tabular", "smallest_first"): "Smallest first (no model)",
}
ORDER = list(LABELS)

# Paired ROC-AUC comparisons reported for every run of the study: (model, reference).
PAIRS = [
    (("gnn", "A", "full"), ("tabular", "size_floor", "full")),
    (("gnn", "B", "full"), ("tabular", "size_floor", "full")),
    (("gnn", "B", "full"), ("gnn", "A", "full")),
    (("tabular", "lr", "full"), ("gnn", "A", "full")),
    (("tabular", "xgb", "full"), ("gnn", "A", "full")),
    (("tabular", "lr", "full"), ("tabular", "size_floor", "full")),
    (("tabular", "xgb", "full"), ("tabular", "size_floor", "full")),
    # Without any process input (amendment of 23 October 2026, Section 1.5): does the rest beat size alone?
    (("gnn", "A", "no_process"), ("tabular", "size_floor", "full")),
    (("tabular", "xgb", "no_process"), ("tabular", "size_floor", "full")),
    (("tabular", "lr", "no_process"), ("tabular", "size_floor", "full")),
]


def best_epoch(pred_path: Path):
    run = pred_path.parent / "run.json"
    return json.loads(run.read_text()).get("best_epoch") if run.is_file() else None


# The GNN configurations of Stage 1. Runs on version 6 graphs (config S9, Stage 2) sit beside them, but one
# test PR has no version 6 graph, and every row below is scored on the PRs all runs share. Letting them in
# would change Stage 1's numbers. S11 compares the two stages on their shared PRs instead.
STAGE1_CONFIGS = ("A", "B")


def discover(root: Path):
    for family in ("gnn", "tabular"):
        for path in sorted((root / family).glob("*/*/seed*/predictions.csv")):
            model, setting, seed = path.parts[-4], path.parts[-3], int(path.parts[-2][4:])
            if family == "gnn" and model not in STAGE1_CONFIGS:
                continue
            yield family, model, setting, seed, path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--outputs", type=Path, default=OUTPUTS)
    parser.add_argument("--reps", type=int, default=1000, help="bootstrap resamples")
    args = parser.parse_args()

    table = load_pr_table()
    runs = defaultdict(dict)        # (family, model, setting) -> seed -> {pr: prob}, threshold
    epochs = {}                     # (family, model, setting, seed) -> epoch kept by early stopping
    for family, model, setting, seed, path in discover(args.outputs):
        preds = read_predictions(path)
        if "val" not in preds or "test" not in preds:
            continue
        t = choose_threshold(preds["val"]["label"], preds["val"]["prob"])
        runs[(family, model, setting)][seed] = (dict(zip(preds["test"]["pr"].tolist(), preds["test"]["prob"].tolist())), t)
        epochs[(family, model, setting, seed)] = best_epoch(path) if family == "gnn" else None
    if not runs:
        raise SystemExit(f"No predictions under {args.outputs}. Train something first (study/README.md).")

    # One common test set, so every row is scored on the same PRs.
    common = None
    for seeds in runs.values():
        for probs, _ in seeds.values():
            common = set(probs) if common is None else common & set(probs)
    test = np.array(sorted(common))
    labels = np.array([table[n]["label"] for n in test])
    churn = np.array([table[n]["total_churn"] for n in test], dtype=float)
    strict = np.array([table[n]["strict_keep"] for n in test], dtype=object)
    quart = size_quartiles(churn)
    subsets = {"all": np.ones(len(test), bool)}
    if all(v is not None for v in strict):
        subsets["strict"] = strict.astype(int) == 1
    for q in range(1, 5):
        subsets[f"Q{q}"] = quart == q

    def matrix(key):
        seeds = sorted(runs[key])
        P = np.array([[runs[key][s][0][n] for n in test] for s in seeds])
        T = np.array([runs[key][s][1] for s in seeds])
        return P, T

    run_rows = []
    agg = {}
    for key in sorted(runs, key=lambda k: (ORDER.index(k[:2]) if k[:2] in ORDER else 99, k[2] != "full", k[2])):
        P, T = matrix(key)
        for name, mask in subsets.items():
            per_seed = [metric_set(labels[mask], P[i][mask], churn[mask], T[i], prs=test[mask]) for i in range(len(P))]
            for i, m in enumerate(per_seed):
                seed = sorted(runs[key])[i]
                run_rows.append({"family": key[0], "model": key[1], "setting": key[2], "seed": seed,
                                 "subset": name, "threshold": round(float(T[i]), 4),
                                 "best_epoch": epochs.get((*key, seed)),
                                 **{k: round(v, 4) if isinstance(v, float) else v for k, v in m.items()}})
            agg[(key, name)] = {k: (float(np.nanmean([m[k] for m in per_seed])), float(np.nanstd([m[k] for m in per_seed])))
                                for k in per_seed[0]}
        agg[(key, "n_seeds")] = len(P)
    write_csv(args.outputs / "runs.csv", run_rows, list(run_rows[0]))

    first = np.array([table[n]["first_time"] for n in test]) == 1
    cache = {}

    def ci(key, metric, subset="all", reference=None):
        """Bootstrap interval of the seed-averaged metric, or of its difference from `reference`."""
        if (key, metric, subset, reference) in cache:
            return cache[(key, metric, subset, reference)]
        idx_all = np.flatnonzero(subsets[subset])
        P, _ = matrix(key)
        R = matrix(reference)[0] if reference else None

        def value(M, idx):
            if metric == "roc_auc":
                return np.nanmean([safe_auc(labels[idx], M[i][idx]) for i in range(len(M))])
            return np.nanmean([recall_at_effort(labels[idx], M[i][idx], churn[idx], prs=test[idx]) for i in range(len(M))])

        def stat(sample):
            idx = idx_all[sample]
            v = value(P, idx)
            return v - value(R, idx) if R is not None else v

        cache[(key, metric, subset, reference)] = bootstrap(stat, len(idx_all), reps=args.reps)
        return cache[(key, metric, subset, reference)]

    def cell(key, subset, metric, with_ci=False):
        mean, sd = agg[(key, subset)][metric]
        text = fmt(mean) + (f" ± {fmt(sd)}" if agg[(key, "n_seeds")] > 1 else "")
        if with_ci:
            lo, hi = ci(key, metric, subset)
            text += f" [{fmt(lo)}, {fmt(hi)}]"
        return text

    def stats(key, subset):
        return {m: {"mean": v[0], "sd": v[1]} for m, v in agg[(key, subset)].items()}

    def group_metric(flags, y, metric):
        if metric == "flag_rate":
            return flags.mean() if len(flags) else np.nan
        if metric == "precision":
            return y[flags].mean() if flags.any() else np.nan
        if metric == "fpr":   # clean PRs that are flagged
            return flags[y == 0].mean() if (y == 0).any() else np.nan
        return flags[y == 1].mean() if (y == 1).any() else np.nan   # tpr: buggy PRs that are flagged

    # Process profiles: each splits the test PRs by one process input (never by the code), with
    # cut-offs taken from the training split. The first side is the profile a process-reliant model
    # would treat as riskier. PRs outside both sides (e.g. no labelled history) are left out.
    train_rows = [r for r in table.values() if r["split"] == "train"]
    q = lambda field, p: float(np.percentile([r[field] for r in train_rows], p))
    col = lambda field: np.array([table[n][field] for n in test], dtype=float)
    labelled = col("author_prior_labelled") > 0
    bug_rate = col("author_prior_bug_rate")
    rate_cut = float(np.median([r["author_prior_bug_rate"] for r in train_rows if r["author_prior_labelled"] > 0]))
    commits_cut, words_cut = q("num_commits", 75), q("description_words", 25)
    profiles = [
        ("first_time", "First-time author", first, ~first, "first-time", "experienced"),
        ("prior_bug_rate", f"Author's prior bug rate at or above {rate_cut:.2f}", labelled & (bug_rate >= rate_cut),
         labelled & (bug_rate < rate_cut), "high", "low"),
        ("core", "Not a core contributor", col("core_contributor") == 0, col("core_contributor") == 1,
         "not core", "core"),
        ("commits", f"{commits_cut:.0f} or more commits", col("num_commits") >= commits_cut,
         col("num_commits") < commits_cut, "many", "fewer"),
        ("description", f"Description of {words_cut:.0f} words or fewer", col("description_words") <= words_cut,
         col("description_words") > words_cut, "short", "longer"),
        ("bug_fix", "Marked as a bug fix", col("bug_fix") == 1, col("bug_fix") == 0, "bug fix", "not a bug fix"),
    ]

    def profile_rates(key, mask_a, mask_b):
        """Flag rate, false and true positive rates and precision on both sides, with gap intervals."""
        P, T = matrix(key)
        out = {}
        for side, mask in (("group", mask_a), ("other", mask_b)):
            out[side] = {"n": int(mask.sum()), "buggy_share": float(labels[mask].mean()) if mask.any() else float("nan")}
            for metric in ("flag_rate", "fpr", "tpr", "precision"):
                out[side][metric] = float(np.nanmean(
                    [group_metric(P[i][mask] >= T[i], labels[mask], metric) for i in range(len(P))]))
        for metric in ("flag_rate", "fpr", "tpr"):
            def stat(sample, metric=metric):
                a, b, y = mask_a[sample], mask_b[sample], labels[sample]
                gaps = [group_metric(P[i][sample][a] >= T[i], y[a], metric)
                        - group_metric(P[i][sample][b] >= T[i], y[b], metric) for i in range(len(P))]
                return float(np.nanmean(gaps))
            out[f"{metric}_gap"] = {"value": out["group"][metric] - out["other"][metric],
                                    "ci": bootstrap(stat, len(test), reps=args.reps)}
        return out

    record = {
        "test": {"n": int(len(test)), "buggy_share": float(labels.mean()), "n_first_time": int(first.sum()),
                 "n_strict": int(subsets["strict"].sum()) if "strict" in subsets else None},
        "bootstrap_reps": args.reps,
        "prediction": [], "ablation": [], "quartiles": [], "strict": [], "paired": [], "process_profiles": [],
    }

    fulls = [k for k in runs if k[2] == "full"]
    fulls.sort(key=lambda k: ORDER.index(k[:2]) if k[:2] in ORDER else 99)
    name = lambda k: LABELS.get(k[:2], f"{k[0]} {k[1]}") + ("" if k[2] == "full" else f", setting {k[2]}")
    lines = [
        "# Stage 1 results",
        "",
        f"Generated by `study/evaluate.py`. Test split: {len(test)} PRs, {100 * labels.mean():.1f}% buggy "
        "(a model that guesses gets about this PR-AUC). Thresholds are chosen on validation by MCC. Mean ± "
        "standard deviation over seeds, then the 95% bootstrap interval in brackets. Differences in ROC-AUC "
        "below 0.02 are too small to call (Section 6.4).",
        "",
        "## Prediction on the test split",
        "",
        "| Model | Seeds | ROC-AUC | PR-AUC | MCC | Recall@20%Effort | Flag rate |",
        "|---|---|---|---|---|---|---|",
    ]
    for k in fulls:
        lines.append(f"| {name(k)} | {agg[(k, 'n_seeds')]} | {cell(k, 'all', 'roc_auc', True)} | {cell(k, 'all', 'pr_auc')} | "
                     f"{cell(k, 'all', 'mcc')} | {cell(k, 'all', 'recall_at_20_effort', True)} | {cell(k, 'all', 'flag_rate')} |")
        record["prediction"].append({"label": name(k), "key": list(k), "seeds": agg[(k, "n_seeds")],
                                     "metrics": stats(k, "all"),
                                     "ci": {"roc_auc": ci(k, "roc_auc"),
                                            "recall_at_20_effort": ci(k, "recall_at_20_effort")}})

    lines += ["", "## RQ1: removing or keeping feature groups", "",
              "Change against the same model with all inputs, paired over the same test PRs.", ""]
    for base in fulls:
        others = sorted(k for k in runs if k[:2] == base[:2] and k[2] != "full")
        if not others:
            continue
        lines += [f"**{name(base)}**", "",
                  "| Setting | ROC-AUC | Change in ROC-AUC | Recall@20%Effort | Change in Recall@20%Effort |",
                  "|---|---|---|---|---|"]
        for k in sorted(others, key=lambda k: (not k[2].startswith("no_"), k[2])):
            d_auc = agg[(k, "all")]["roc_auc"][0] - agg[(base, "all")]["roc_auc"][0]
            d_eff = agg[(k, "all")]["recall_at_20_effort"][0] - agg[(base, "all")]["recall_at_20_effort"][0]
            lo1, hi1 = ci(k, "roc_auc", reference=base)
            lo2, hi2 = ci(k, "recall_at_20_effort", reference=base)
            lines.append(f"| {k[2]} | {cell(k, 'all', 'roc_auc')} | {d_auc:+.3f} [{lo1:+.3f}, {hi1:+.3f}] | "
                         f"{cell(k, 'all', 'recall_at_20_effort')} | {d_eff:+.3f} [{lo2:+.3f}, {hi2:+.3f}] |")
            record["ablation"].append({"label": name(base), "key": list(k), "setting": k[2],
                                       "metrics": stats(k, "all"), "full": stats(base, "all"),
                                       "change": {"roc_auc": d_auc, "recall_at_20_effort": d_eff},
                                       "change_ci": {"roc_auc": [lo1, hi1], "recall_at_20_effort": [lo2, hi2]}})
        lines.append("")

    lines += ["## Within size quartiles (ROC-AUC)", "",
              "PRs grouped into four equal bins by churn (Q1 smallest). A gain only in Q4 is probably size.", "",
              "| Model | Q1 | Q2 | Q3 | Q4 |", "|---|---|---|---|---|"]
    for k in fulls:
        lines.append(f"| {name(k)} | " + " | ".join(cell(k, f"Q{q}", "roc_auc") for q in range(1, 5)) + " |")
        record["quartiles"].append({"label": name(k), "key": list(k),
                                    "q": {f"Q{q}": stats(k, f"Q{q}")["roc_auc"] for q in range(1, 5)},
                                    "n": {f"Q{q}": int(subsets[f"Q{q}"].sum()) for q in range(1, 5)}})
    if "strict" in subsets:
        n_strict = int(subsets["strict"].sum())
        lines += ["", "## Stricter label (Section 6.6)", "",
                  f"Test PRs kept: {n_strict} of {len(test)} (clean PRs, and buggy PRs with one SZZ link passing all three rules).", "",
                  "| Model | ROC-AUC | PR-AUC | Recall@20%Effort |", "|---|---|---|---|"]
        for k in fulls:
            lines.append(f"| {name(k)} | {cell(k, 'strict', 'roc_auc')} | {cell(k, 'strict', 'pr_auc')} | "
                         f"{cell(k, 'strict', 'recall_at_20_effort')} |")
            record["strict"].append({"label": name(k), "key": list(k), "metrics": stats(k, "strict")})

    lines += ["", "## Paired comparisons (ROC-AUC)", "",
              "Difference between two models on the same test PRs, with the paired 95% bootstrap interval.", "",
              "| Model | Against | Difference | 95% interval |", "|---|---|---|---|"]
    for a, b in PAIRS:
        if a not in runs or b not in runs:
            continue
        diff = agg[(a, "all")]["roc_auc"][0] - agg[(b, "all")]["roc_auc"][0]
        lo, hi = ci(a, "roc_auc", reference=b)
        lines.append(f"| {name(a)} | {name(b)} | {diff:+.3f} | [{lo:+.3f}, {hi:+.3f}] |")
        record["paired"].append({"model": name(a), "against": name(b), "difference": diff, "ci": [lo, hi]})

    lines += ["", "## Error rates by process profile (RQ1 c)", "",
              "Each profile splits the test PRs by one process input, with cut-offs from the training split. FPR: share "
              "of clean PRs flagged. TPR: share of buggy PRs flagged. Gaps are the profile minus the rest, with a 95% "
              "bootstrap interval over test PRs. A model that flags a profile only because of process inputs shows an "
              "FPR gap larger than the size-only model's.", ""]
    for pid, title, mask_a, mask_b, side_a, side_b in profiles:
        lines += [f"**{title}** ({side_a}: {int(mask_a.sum())} PRs, {100 * labels[mask_a].mean():.1f}% buggy. "
                  f"{side_b}: {int(mask_b.sum())} PRs, {100 * labels[mask_b].mean():.1f}% buggy)", "",
                  f"| Model | Flag rate, {side_a} | Flag rate, {side_b} | FPR gap | TPR gap |", "|---|---|---|---|---|"]
        for k in fulls:
            if k[1] == "smallest_first":
                continue  # a ranking rule with no threshold: it flags nothing
            g = profile_rates(k, mask_a, mask_b)
            fg, tg = g["fpr_gap"], g["tpr_gap"]
            lines.append(f"| {name(k)} | {fmt(g['group']['flag_rate'])} | {fmt(g['other']['flag_rate'])} | "
                         f"{fg['value']:+.3f} [{fg['ci'][0]:+.3f}, {fg['ci'][1]:+.3f}] | "
                         f"{tg['value']:+.3f} [{tg['ci'][0]:+.3f}, {tg['ci'][1]:+.3f}] |")
            record["process_profiles"].append({"profile": pid, "title": title, "side_group": side_a, "side_other": side_b,
                                               "label": name(k), "key": list(k), **g})
        lines.append("")

    (args.outputs / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (args.outputs / "summary.json").write_text(json.dumps(record, indent=1, default=float), encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {args.outputs / 'summary.md'}, summary.json and runs.csv")


if __name__ == "__main__":
    main()
