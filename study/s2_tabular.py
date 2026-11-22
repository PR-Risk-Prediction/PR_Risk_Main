"""
S2: tabular baselines and feature-group ablations, RQ1 (a, b) (design Sections 3.3 and 7.3).

Flattens the same 41 numbers the GNN reads into one row per PR, from the model A graph pickles:
the 13 PR numbers, the 8 numbers of the PR's author, and the commit and file numbers summed over the
PR (commit timing averaged, file extension as the most common one). Each flattened column keeps the
feature group of the number it came from (graph_training/feature_groups.py).

Models, trained on the frozen train split, early-stopped or thresholded on validation, scored on test:

    lr              logistic regression on log-scaled, standardised columns (deterministic: one seed)
    xgb             gradient-boosted trees, 5 seeds
    size_floor      logistic regression on churn, files and commits only: the floor any model must beat
    smallest_first  no model: smaller PRs ranked as riskier per line (Yang et al. 2016)

Settings for lr and xgb: full, every group removed (no_<group>), every group alone (<group>_only), and the
four process groups removed or kept together (no_process, process_only). Predictions go to
study/outputs/tabular/<model>/<setting>/seed<N>/predictions.csv, in the same format as the GNN runs,
so evaluate.py scores both the same way.

    python study/s2_tabular.py --graph-dir study/graphs/kafka_A
"""

from __future__ import annotations

import argparse
import pickle
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from common import GRAPHS, OUTPUTS, SEEDS, load_pr_table, use_training_modules, write_csv, write_predictions

use_training_modules()
from feature_groups import GROUPS, PROCESS_GROUPS  # noqa: E402

NAMES = {
    "pr": ["total_churn", "num_commits", "test_inclusion", "test_churn", "test_files_count",
           "test_to_src_ratio", "src_churn", "src_files_count", "title_word_count",
           "description_word_count", "readability_cli", "technical_keyword_count", "bug_fix"],
    "author": ["prior_prs", "prior_buggy_prs", "prior_clean_prs", "prior_bug_rate", "prior_avg_pr_size",
               "is_core_contributor", "is_first_pr", "commit_count_in_pr"],
    "commit": ["additions", "deletions", "total", "position_ratio", "hours_since_open", "files",
               "files_added", "files_deleted", "files_modified", "files_renamed"],
    "file": ["additions", "deletions", "is_test", "is_config", "is_source", "is_added", "is_modified",
             "is_deleted", "is_renamed", "extension"],
}
COMMIT_MEAN = {3, 4}      # timing: averaged over commits; everything else summed
FILE_MODE = {9}           # extension: most common over files; everything else summed


def group_of(node_type: str, col: int) -> str:
    for group, where in GROUPS.items():
        if col in where.get(node_type, []):
            return group
    raise KeyError((node_type, col))


COLUMNS = [(nt, c, f"{nt}_{'sum_' if nt in ('commit', 'file') and c not in COMMIT_MEAN | FILE_MODE else ''}{name}")
           for nt in ("pr", "author", "commit", "file") for c, name in enumerate(NAMES[nt])]
COLUMN_GROUP = [group_of(nt, c) for nt, c, _ in COLUMNS]


def flatten(graph: dict) -> np.ndarray:
    def main_rows(nt):
        x = np.asarray(graph[nt]["x"], dtype=float).reshape(-1, len(NAMES[nt])) if graph[nt]["num_nodes"] else np.zeros((0, len(NAMES[nt])))
        owner = graph[nt].get("owner_pr")
        return x[np.asarray(owner) == 0] if owner is not None and len(owner) == len(x) else x

    values = list(np.asarray(graph["pr"]["x"], dtype=float).reshape(-1, 13)[0])
    authors = main_rows("author")
    flags = graph["author"].get("is_pr_author")
    if flags is not None and len(flags) == len(np.asarray(graph["author"]["x"]).reshape(-1, 8)) and any(flags):
        values += list(np.asarray(graph["author"]["x"], dtype=float).reshape(-1, 8)[list(flags).index(1)])
    else:
        values += list(authors[0] if len(authors) else np.zeros(8))
    commits = main_rows("commit")
    values += [(commits[:, c].mean() if c in COMMIT_MEAN else commits[:, c].sum()) if len(commits) else 0.0
               for c in range(10)]
    files = main_rows("file")
    values += [(Counter(files[:, c]).most_common(1)[0][0] if c in FILE_MODE else files[:, c].sum()) if len(files) else 0.0
               for c in range(10)]
    return np.array(values, dtype=float)


def signed_log(x: np.ndarray) -> np.ndarray:
    return np.sign(x) * np.log1p(np.abs(x))


def lr_model():
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=5000, class_weight="balanced"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--graph-dir", type=Path, default=GRAPHS / "kafka_A")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "tabular")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    args = parser.parse_args()

    table = load_pr_table()
    prs, rows = [], []
    for n in sorted(table):
        path = args.graph_dir / f"PR_{n}.pkl"
        if not path.is_file():
            continue
        with open(path, "rb") as f:
            g = pickle.load(f)
        if not g["file"]["num_nodes"]:
            continue
        prs.append(n)
        rows.append(flatten(g))
    if not prs:
        raise SystemExit(f"No graph pickles for the split in {args.graph_dir}. Build model A's graphs first.")
    X = np.vstack(rows)
    prs = np.array(prs)
    y = np.array([table[n]["label"] for n in prs])
    split = np.array([table[n]["split"] for n in prs])
    parts = {s: split == s for s in ("train", "val", "test")}
    missing = len(table) - len(prs)
    print(f"{len(prs)} PRs flattened to {X.shape[1]} columns ({missing} split PRs without a usable graph)")
    write_csv(args.out / "columns.csv",
              ({"column": name, "node_type": nt, "index": c, "group": grp} for (nt, c, name), grp in zip(COLUMNS, COLUMN_GROUP)),
              ["column", "node_type", "index", "group"])

    def save(model_name, setting, seed, probs):
        write_predictions(args.out / model_name / setting / f"seed{seed}" / "predictions.csv",
                          {s: (prs[m], y[m], probs[m]) for s, m in (("val", parts["val"]), ("test", parts["test"]))})

    groups = list(GROUPS)
    settings = {"full": list(range(X.shape[1]))}
    for grp in groups:
        settings[f"no_{grp}"] = [i for i, g in enumerate(COLUMN_GROUP) if g != grp]
        settings[f"{grp}_only"] = [i for i, g in enumerate(COLUMN_GROUP) if g == grp]
    # All process groups at once, so that process is tested as a whole and not only through the author.
    settings["no_process"] = [i for i, g in enumerate(COLUMN_GROUP) if g not in PROCESS_GROUPS]
    settings["process_only"] = [i for i, g in enumerate(COLUMN_GROUP) if g in PROCESS_GROUPS]
    seeds = [int(s) for s in args.seeds.split(",")]
    importance = []

    for setting, cols in settings.items():
        Xs = X[:, cols]
        lr = lr_model().fit(signed_log(Xs[parts["train"]]), y[parts["train"]])
        save("lr", setting, seeds[0], lr.predict_proba(signed_log(Xs))[:, 1])
        for seed in seeds:
            xgb = XGBClassifier(n_estimators=1000, learning_rate=0.05, max_depth=4, subsample=0.8,
                                colsample_bytree=0.8, eval_metric="logloss", early_stopping_rounds=50,
                                random_state=seed, n_jobs=4, tree_method="hist")
            xgb.fit(Xs[parts["train"]], y[parts["train"]], eval_set=[(Xs[parts["val"]], y[parts["val"]])], verbose=False)
            save("xgb", setting, seed, xgb.predict_proba(Xs)[:, 1])
            if setting == "full":
                gain = xgb.get_booster().get_score(importance_type="total_gain")
                for i, c in enumerate(cols):
                    importance.append({"seed": seed, "column": COLUMNS[c][2], "group": COLUMN_GROUP[c],
                                       "total_gain": gain.get(f"f{i}", 0.0)})
        print(f"  {setting}: {len(cols)} columns")

    churn = np.array([table[n]["total_churn"] for n in prs], dtype=float)
    files = np.array([table[n]["n_files"] for n in prs], dtype=float)
    commits = np.array([table[n]["num_commits"] for n in prs], dtype=float)
    size = signed_log(np.column_stack([churn, files, commits]))
    floor = lr_model().fit(size[parts["train"]], y[parts["train"]])
    save("size_floor", "full", seeds[0], floor.predict_proba(size)[:, 1])
    save("smallest_first", "full", seeds[0], 1.0 / (1.0 + np.maximum(churn, 0.0)))

    by_group = {}
    for row in importance:
        by_group[row["group"]] = by_group.get(row["group"], 0.0) + row["total_gain"]
    total = sum(by_group.values()) or 1.0
    write_csv(args.out / "xgb_importance.csv", importance, ["seed", "column", "group", "total_gain"])
    write_csv(args.out / "xgb_group_gain.csv",
              ({"group": g, "share_of_gain": round(v / total, 4)} for g, v in sorted(by_group.items(), key=lambda kv: -kv[1])),
              ["group", "share_of_gain"])
    print("XGBoost share of total gain by group (full, all seeds): " +
          ", ".join(f"{g} {v / total:.2f}" for g, v in sorted(by_group.items(), key=lambda kv: -kv[1])))
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
