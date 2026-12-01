"""S11: paired RQ4 evaluation, without changing the locked Stage 1 report.

    python study/s11_evaluate.py
    python study/s11_evaluate.py --reps 200  # exploratory intervals only

Thresholds and point metrics use common.py. The vectorised bootstrap implements the
same metrics for many seeds at once and is checked against metric_set in the tests.
All seeds and arms share each resample of PRs. Seeds are not resampled.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import subprocess
import sys
import warnings
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

from common import (OUTPUTS, SEEDS, choose_threshold, fmt, load_pr_table, metric_set,
                    read_predictions, size_quartiles, write_csv, REPO, DATA, KAFKA_SPLIT, load_split)
from s11_context import summarize_context

ARMS = ("A", "B", "C", "D", "D_pr_node", "D_no_ast")
# Four documented S9 build exclusions, all with a commit list truncated at 100.
# Keep these explicit so a partial copy shared by all runs cannot shrink the experiment.
S9_EXCLUSIONS = {4955, 7997, 8039, 13247}
TRAINING_OPTIONS = {
    "hidden_dim": 128, "num_layers": 2, "dropout": 0.3, "conv_type": "sage", "sage_aggr": "mean",
    "ast_hidden_dim": 32, "max_batch_nodes": 100000, "token_vocab_size": 5000, "token_k": "auto",
    "token_dim": 32, "kind_dim": 32, "lr": .0002, "batch_size": 16, "weight_decay": .0005,
    "epochs": 100, "patience": 15, "no_early_stopping": False, "use_focal_loss": True,
    "focal_gamma": 2.0, "class_weight": False,
}
METRICS = ("roc_auc", "pr_auc", "mcc", "recall_at_20_effort", "flag_rate", "precision", "recall")
REFERENCES = {
    "stage1_A": ("gnn/A/full", SEEDS),
    "stage1_no_process": ("gnn/A/no_process", SEEDS),
    "size_floor": ("tabular/size_floor/full", SEEDS),
    "smallest_first": ("tabular/smallest_first/full", SEEDS),
    "lr": ("tabular/lr/full", SEEDS),
}
PAIRS = [("D", "C"), ("D", "B"), ("C", "A"), ("D", "A"),
         ("D", "D_pr_node"), ("D", "D_no_ast"), ("C", "C_pr_node"),
         ("D", "stage1_A"), ("D_pr_node", "stage1_A"),
         ("C", "stage1_no_process"), ("A", "size_floor"),
         ("C", "size_floor"), ("D", "size_floor"), ("D", "lr")]


def mean(values, axis=None):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(values, axis=axis)


def interval(values):
    values = np.asarray(values)
    values = values[np.isfinite(values)]
    return np.percentile(values, [2.5, 97.5]).tolist() if len(values) else [None, None]


def json_safe(value):
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    return value


def bootstrap_metrics(y, p, churn, thresholds, prs):
    """One resample, all seed rows. Same tie and effort rules as common.metric_set."""
    n_models, n = p.shape
    result = np.full((n_models, len(METRICS)), np.nan)
    if not n:
        return result
    positive = float(y.sum())
    negative = n - positive
    if positive and negative:
        ranks = rankdata(p, axis=1, method="average")
        result[:, 0] = ((ranks * y).sum(axis=1) - positive * (positive + 1) / 2) / (positive * negative)
        order = np.argsort(-p, axis=1, kind="stable")
        sorted_p = np.take_along_axis(p, order, axis=1)
        sorted_y = y[order]
        tp = np.cumsum(sorted_y, axis=1)
        # Precision is measured only at the end of each tied score group, as in sklearn AP.
        ends = np.concatenate((sorted_p[:, 1:] != sorted_p[:, :-1], np.ones((n_models, 1), bool)), axis=1)
        last_tp = np.maximum.accumulate(np.where(ends, tp, 0), axis=1)
        previous = np.concatenate((np.zeros((n_models, 1)), last_tp[:, :-1]), axis=1)
        result[:, 1] = np.sum(np.where(ends, (tp - previous) * tp / np.arange(1, n + 1), 0), axis=1) / positive
    flags = p >= thresholds[:, None]
    tp = (flags * y).sum(axis=1)
    fp = flags.sum(axis=1) - tp
    fn, tn = positive - tp, negative - fp
    denominator = np.sqrt((tp + fp) * (tp + fn) * (tn + fp) * (tn + fn))
    result[:, 2] = np.divide(tp * tn - fp * fn, denominator, out=np.zeros(n_models), where=denominator != 0)
    cost = np.maximum(churn.astype(float), 1.0)
    order = np.lexsort((np.broadcast_to(prs, p.shape), -p / cost), axis=1)
    reviewed = np.cumsum(cost[order], axis=1) <= 0.2 * cost.sum()
    if positive:
        result[:, 3] = (y[order] * reviewed).sum(axis=1) / positive
        result[:, 6] = tp / positive
    result[:, 4] = flags.mean(axis=1)
    result[:, 5] = np.divide(tp, flags.sum(axis=1), out=np.full(n_models, np.nan), where=flags.sum(axis=1) != 0)
    return result


def checked_predictions(path, table):
    predictions = read_predictions(path)
    if set(predictions) != {"val", "test"}:
        raise ValueError(f"{path}: expected exactly val and test predictions")
    for split, data in predictions.items():
        ids = data["pr"].tolist()
        if not ids or len(set(ids)) != len(ids):
            raise ValueError(f"{path}: empty split or duplicate PR in {split}")
        if not np.all(np.isfinite(data["prob"])) or np.any((data["prob"] < 0) | (data["prob"] > 1)):
            raise ValueError(f"{path}: invalid probability")
        for pr, label in zip(ids, data["label"]):
            if pr not in table or table[pr]["split"] != split or table[pr]["label"] != label:
                raise ValueError(f"{path}: PR {pr} does not match the frozen split and label")
    return predictions


def load_runs(root, table):
    """Reject partial settings and mismatched cohorts instead of silently intersecting."""
    specifications = {a: (f"gnn/S9/{a}", SEEDS) for a in ARMS}
    if (root / "gnn/S9/C_pr_node").is_dir():
        specifications["C_pr_node"] = ("gnn/S9/C_pr_node", SEEDS)
    specifications.update(REFERENCES)
    runs, provenance, cohort, pipeline, build = {}, [], None, None, None
    expected = {part: {n for n, row in table.items() if row["split"] == part and n not in S9_EXCLUSIONS}
                for part in ("train", "val", "test")}
    for name, (folder, seeds) in specifications.items():
        paths = sorted((root / folder).glob("seed*/predictions.csv"))
        # The deterministic non-GNN baselines were written once, not as artificial replicas.
        if name in ("size_floor", "smallest_first", "lr"):
            seeds = (42,)  # These baselines have one deterministic fit in Stage 1.
        found_seeds = {int(p.parent.name[4:]) for p in paths}
        if found_seeds != set(seeds):
            raise ValueError(f"{root / folder}: expected seeds {list(seeds)}, found {sorted(found_seeds)}")
        runs[name] = []
        for seed in seeds:
            path = root / folder / f"seed{seed}" / "predictions.csv"
            if not path.is_file():
                raise ValueError(f"Missing run: {path}")
            pred = checked_predictions(path, table)
            is_s9 = name in ARMS or name == "C_pr_node"
            meta_path = path.with_name("run.json")
            meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
            sets = {part: set(data["pr"].tolist()) for part, data in pred.items()}
            if is_s9:
                args = meta.get("args", {})
                expected_groups = {"A": ("", "size"), "B": ("", "process,size"),
                                   "C": ("process", ""), "C_pr_node": ("process", ""),
                                   "D_no_ast": ("ast", "")}.get(name, ("", ""))
                valid = (meta.get("seed") == seed and args.get("seed") == seed
                         and meta.get("graph_version") == "6.0-code-nodes"
                         and args.get("deterministic") is True and args.get("normalize") == "train"
                         and args.get("split_strategy") == "pr_csv"
                         and args.get("readout") == ("pr_only" if name.endswith("pr_node") else "per_type")
                         and args.get("relation_aggr") == "in_method=max"
                         and all(args.get(k) == v for k, v in TRAINING_OPTIONS.items())
                         and (args.get("drop_groups", ""), args.get("keep_groups", "")) == expected_groups)
                if not valid or any(meta.get(f"n_{part}") != len(ids) for part, ids in expected.items()):
                    raise ValueError(f"{meta_path}: inconsistent S9 setting, seed or cohort metadata")
                if any(sets[part] != expected[part] for part in sets):
                    raise ValueError(f"{path}: S9 cohort differs from the frozen split minus the four recorded build exclusions")
                digest = meta.get("build_info", {}).get("pipeline_digest")
                if not digest or (pipeline is not None and digest != pipeline):
                    raise ValueError(f"{meta_path}: missing or inconsistent graph pipeline digest")
                pipeline = digest
                if build is not None and meta["build_info"] != build:
                    raise ValueError(f"{meta_path}: inconsistent graph build provenance")
                build = meta["build_info"]
                if cohort is None:
                    cohort = sets
                elif sets != cohort:
                    raise ValueError(f"{path}: S9 runs have different PR cohorts")
            elif any(not cohort[part] <= sets[part] for part in cohort):
                raise ValueError(f"{path}: Stage 1 reference lacks shared PRs")
            if not is_s9 and folder.startswith("gnn/") and meta.get("seed") != seed:
                raise ValueError(f"{meta_path}: Stage 1 seed does not match its folder")
            threshold = choose_threshold(pred["val"]["label"], pred["val"]["prob"])
            runs[name].append({"seed": seed, "pred": pred, "threshold": threshold,
                               "best_epoch": meta.get("best_epoch")})
            provenance.append({"arm": name, "seed": seed, "path": path.relative_to(root).as_posix(),
                               "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                               "run_sha256": hashlib.sha256(meta_path.read_bytes()).hexdigest() if meta_path.is_file() else None,
                               "git_sha": meta.get("git_sha"), "pipeline_digest": meta.get("build_info", {}).get("pipeline_digest"),
                               "n_train": meta.get("n_train"), "n_val": len(sets["val"]), "n_test": len(sets["test"]),
                               "excluded_test_prs": sorted(sets["test"] - cohort["test"])})
    return runs, provenance, np.array(sorted(cohort["test"]))


def evaluate(runs, table, test, reps):
    y = np.array([table[n]["label"] for n in test])
    churn = np.array([table[n]["total_churn"] for n in test])
    quartiles = size_quartiles(churn)
    subsets = {"all": np.ones(len(test), bool), **{f"Q{q}": quartiles == q for q in range(1, 5)}}
    if all(table[n]["strict_keep"] is not None for n in test):
        subsets["strict"] = np.array([table[n]["strict_keep"] == 1 for n in test])
    matrices, thresholds, slices, offset = [], [], {}, 0
    rows, summaries, paired = [], [], []
    for name, seeds in runs.items():
        slices[name] = slice(offset, offset + len(seeds))
        offset += len(seeds)
        for run in seeds:
            pred = run["pred"]["test"]
            probs = dict(zip(pred["pr"], pred["prob"]))
            matrices.append([probs[n] for n in test])
            thresholds.append(run["threshold"])
    p, thresholds = np.array(matrices), np.array(thresholds)
    for subset, mask in subsets.items():
        print(f"S11: {subset}, {int(mask.sum())} PRs, {reps} paired resamples", flush=True)
        idx = np.flatnonzero(mask)
        point = {}
        for name, seeds in runs.items():
            values = []
            for i, run in enumerate(seeds):
                metrics = metric_set(y[mask], p[slices[name].start + i, mask], churn[mask], run["threshold"], prs=test[mask])
                rows.append({"arm": name, "seed": run["seed"], "subset": subset, "threshold": run["threshold"],
                             "best_epoch": run["best_epoch"], **metrics})
                values.append([metrics[m] for m in METRICS])
            point[name] = np.asarray(values)
        samples = {name: np.empty((reps, len(METRICS))) for name in runs}
        rng = np.random.default_rng(0)
        for rep in range(reps):
            draw = idx[rng.integers(0, len(idx), len(idx))] if len(idx) else idx
            values = bootstrap_metrics(y[draw], p[:, draw], churn[draw], thresholds, test[draw])
            for name, group in slices.items():
                samples[name][rep] = mean(values[group], axis=0)
        for name in runs:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                sd = np.nanstd(point[name], axis=0)
            means = mean(point[name], axis=0)
            summaries.append({"arm": name, "subset": subset, "n": int(mask.sum()),
                              "buggy_share": float(y[mask].mean()) if mask.any() else None,
                              "seeds": [s["seed"] for s in runs[name]],
                              "metrics": {m: {"mean": means[j], "sd": sd[j], "ci": interval(samples[name][:, j]),
                                               "valid_resamples": int(np.isfinite(samples[name][:, j]).sum())}
                                          for j, m in enumerate(METRICS)}})
        for model, reference in PAIRS:
            if model not in runs or reference not in runs:
                continue
            change = mean(point[model], axis=0) - mean(point[reference], axis=0)
            paired.append({"model": model, "reference": reference, "subset": subset, "n": int(mask.sum()),
                           "metrics": {m: {"difference": change[j], "ci": interval(samples[model][:, j] - samples[reference][:, j])}
                                       for j, m in enumerate(METRICS)}})
    return rows, summaries, paired


def decisions(paired):
    lookup = {(p["model"], p["reference"], p["subset"]): p["metrics"]["roc_auc"] for p in paired}

    def assessment(a, b, subset="all"):
        value = lookup.get((a, b, subset))
        if value is None:
            return "pending"
        diff, (lo, hi) = value["difference"], value["ci"]
        if lo is None or hi is None or not np.isfinite(diff):
            return "undefined"
        if diff >= .02 and lo > 0:
            return "gain supported"
        if diff <= -.02 and hi < 0:
            return "loss supported"
        if abs(diff) < .02 and lo <= 0 <= hi:
            return "compatible with the design's matching rule, not proof of equivalence"
        return "inconclusive under the 0.02 rule"

    d_readout = assessment("D", "D_pr_node")
    c_readout = assessment("C", "C_pr_node")
    if c_readout == d_readout == "compatible with the design's matching rule, not proof of equivalence":
        readout_rule = ("prospective rule triggered: neither C nor D shows a supported per-type readout gain; "
                        "revisit the architecture")
    elif "pending" in (c_readout, d_readout):
        readout_rule = "pending"
    else:
        readout_rule = "prospective revisit rule not triggered"
    return {
        "C_minus_A": assessment("C", "A"),
        "D_minus_C": assessment("D", "C"),
        "D_minus_B": assessment("D", "B"),
        "C_minus_A_size_bins": {f"Q{q}": assessment("C", "A", f"Q{q}") for q in range(1, 5)},
        "D_readout": d_readout,
        "C_readout": c_readout,
        "readout_rule": readout_rule,
        "AST_increment": assessment("D", "D_no_ast"),
        "interpretation": "No supported gain is not evidence of no signal. Removing process inputs is a design decision, not an automatic change. Keeping process inputs as context also needs RQ5 localisation evidence.",
    }


def report(record):
    lines = ["# S11: RQ4 evaluation", "", f"{record['test']['n']} shared test PRs. "
             f"{record['bootstrap_reps']} paired PR bootstrap resamples, random seed 0. "
             "Cells show seed mean, population SD and 95% percentile interval. Thresholds maximise validation MCC.", "",
             "Each run keeps its full validation threshold when test PRs are paired or restricted. "
             "These are means of seed metrics, not metrics of an ensemble. Intervals describe test-PR sampling, not training-seed uncertainty.", "",
             "Churn and size quartiles use the frozen Stage 1 PR table so both stages use the same effort definition. "
             "Quartile cutoffs can leave unequal bins when churn values tie.", ""]
    for subset in dict.fromkeys(row["subset"] for row in record["prediction"]):
        example = next(row for row in record["prediction"] if row["subset"] == subset)
        prevalence = example["buggy_share"]
        lines += [f"## Prediction: {subset}", "", f"Buggy share: {fmt(prevalence)}. This is the PR-AUC reference level.", "",
                  "| Arm | PRs | Seeds | ROC-AUC | PR-AUC | MCC | Recall@20%Effort |", "|---|---:|---:|---|---|---|---|"]
        for row in record["prediction"]:
            if row["subset"] != subset:
                continue
            cells = []
            for name in METRICS[:4]:
                m = row["metrics"][name]
                cells.append(f"{fmt(m['mean'])} +/- {fmt(m['sd'])} [{fmt(m['ci'][0])}, {fmt(m['ci'][1])}]")
            lines.append(f"| {row['arm']} | {row['n']} | {len(row['seeds'])} | " + " | ".join(cells) + " |")
    lines += ["", "## Paired ROC-AUC differences", "", "| Model | Reference | Subset | Difference | 95% interval |", "|---|---|---|---:|---|"]
    for row in record["paired"]:
        m = row["metrics"]["roc_auc"]
        lines.append(f"| {row['model']} | {row['reference']} | {row['subset']} | {fmt(m['difference'])} | [{fmt(m['ci'][0])}, {fmt(m['ci'][1])}] |")
    lines += ["", "Differences for every prediction measure are in summary.json. "
              "No Wilcoxon test is applied to seed AUCs. The design reserves it for paired per-PR outcomes. "
              "Intervals are unadjusted descriptive intervals. No p-values or Holm-corrected significance claims are produced here.",
              "", "## Design rules", ""]
    for key, value in record["decisions"].items():
        lines.append(f"- {key}: {value}")
    context = record.get("context", {})
    if context.get("status") == "complete":
        lines += ["", "## Arm D context swaps", "",
                  "Five churn-matched training donors per PR. Each cell is a mean over seeds with its paired PR bootstrap interval. "
                  "Forward swaps can clear a flag. Reverse swaps can create a flag. Other rows count either change of verdict.", "",
                  "| Swap | Author group | PRs per seed | Flip share | Mean score change | Mean absolute change |",
                  "|---|---|---|---|---|---|"]
        for row in context["swaps"]:
            cells = []
            for metric in ("flip_share", "delta", "abs_change"):
                m = row["metrics"][metric]
                cells.append(f"{fmt(m['mean'])} [{fmt(m['ci'][0])}, {fmt(m['ci'][1])}]")
            counts = ", ".join(str(n) for n in row["n_by_seed"].values())
            lines.append(f"| {row['swap']} | {row['group']} | {counts} | " + " | ".join(cells) + " |")
        lines += ["", "Author-group rates and seed variation are in summary.json. "
                  "Empty conditional groups are undefined. Donor swaps are clustered by PR when resampled. "
                  "Per-commit timing is unchanged, following the original context-swap protocol.", ""]
    lines += ["", "## Scope and limitations", "", "D_mean remains the validation-only D6 check and is excluded from the RQ4 arms. "
              "The chosen in_method aggregation stays max.", "", "Author history uses final labels of earlier PRs, including bugs discovered later. "
              "The process arms inherit this timing caveat.", ""]
    lines += [f"- {item}" for item in record["pending"]]
    lines += ["", "Stage 1 scores above were recomputed on the shared test PRs. The original Stage 1 report is unchanged.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--outputs", type=Path, default=OUTPUTS)
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s11")
    parser.add_argument("--context-dir", type=Path, default=None,
                        help="context_swap directory containing S9_D (default: <outputs>/s11/context_swap)")
    parser.add_argument("--reps", type=int, default=1000)
    args = parser.parse_args()
    if args.reps < 1:
        parser.error("--reps must be positive")
    if args.out.resolve() == args.outputs.resolve():
        parser.error("--out must differ from --outputs to preserve Stage 1 files")
    table = load_pr_table()
    if {n: row["split"] for n, row in table.items()} != load_split():
        raise SystemExit("PR table does not match the frozen split files")
    try:
        runs, provenance, test = load_runs(args.outputs, table)
        context = summarize_context(args.context_dir or args.outputs / "s11/context_swap", runs, table, test,
                                    reps=args.reps, prediction_root=args.outputs)
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    rows, predictions, paired = evaluate(runs, table, test, args.reps)
    pending = ["Camel cold start awaits Camel per-commit file data and runs.",
               "S10 damaged lines are complete; RQ5 fix replay and line localisation await S12."]
    if "C_pr_node" not in runs:
        pending.append("C_pr_node has no predictions yet. The combined C and D readout rule remains incomplete.")
    pending.extend(context["pending"])
    if not all(table[n]["strict_keep"] is not None for n in test):
        pending.append("The stricter-label analysis awaits complete strict_keep values for the test cohort.")
    if args.reps != 1000:
        pending.append(f"Exploratory run: {args.reps} resamples instead of the design's 1000.")
    def git(*command):
        return subprocess.run(["git", *command], cwd=REPO, capture_output=True, text=True).stdout.strip()

    sources = [Path(__file__), Path(__file__).with_name("common.py"), Path(__file__).with_name("s11_context.py"),
               Path(__file__).with_name("s5_context_swap.py"), Path(__file__).with_name("trained.py"),
               REPO / "HeterogeneousGraphBuilding/graph_training/run_files.py"]
    inputs = [DATA / "kafka_prs.csv", DATA / "kafka_strict_label.csv",
              *(KAFKA_SPLIT / f"{split}.csv" for split in ("train", "val", "test"))]
    record = json_safe({"evaluation": {"git_sha": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
                                      "python": sys.version,
                                      "packages": {name: importlib.metadata.version(name) for name in ("numpy", "scipy", "scikit-learn")},
                                      "source_sha256": {p.relative_to(REPO).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}},
                        "test": {"n": len(test), "prs": test.tolist(),
                                "excluded_from_frozen_test": sorted(n for n, row in table.items() if row["split"] == "test" and n not in test)},
                        "bootstrap_reps": args.reps, "bootstrap_seed": 0,
                        "input_sha256": {p.relative_to(REPO).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                         for p in inputs if p.is_file()},
                        "provenance": provenance, "prediction": predictions, "paired": paired,
                        "decisions": decisions(paired), "context": context, "pending": pending})
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "runs.csv", rows, list(rows[0]))
    (args.out / "summary.json").write_text(json.dumps(record, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (args.out / "summary.md").write_text(report(record), encoding="utf-8")
    print(f"Wrote {args.out / 'summary.md'}", flush=True)


if __name__ == "__main__":
    main()
