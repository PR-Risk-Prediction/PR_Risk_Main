"""
S1, RQ1 (a, b) and the S9/S11 runs: train the GNN on the frozen split, for each setting and seed.

Two configurations of the inherited model (design Section 3.3), and three on version 6 graphs:

    A   the default build: 41 numbers, no text or code embeddings, no sibling PRs
    B   as the previous team reported it: CodeBERT embeddings on PR, commit and file, plus one sibling
        PR chosen by author overlap
    S9  graphs from each PR's real change, with method and ast nodes (docs/studies/S9_BUILD_PLAN.md)
    E   Stage 3 CF study: the seniors' code-embedding model (B's encoders) without the new nodes and
        without sibling PRs, on graphs from each PR's real change, each file embedding its own PR diff.
        Six repositories from the prrisk_* corpus, one sub-folder each under study/graphs/prrisk_E/, and
        one split each under study/splits_prrisk/ (s0_freeze_split.py --split-root)
    E_kafka  E on Kafka alone, from the corpus and frozen split of Stages 1 and 2 (study/graphs/kafka_E)

Settings remove feature groups (graph_training/feature_groups.py) before training:

    A: full, no_author_history, no_size, size_only, author_history_only,
       no_process, process_only                                           (7 x 5 seeds = 35 runs)
    B: full, no_embeddings, no_siblings                                     (3 x 5 seeds = 15 runs)
    S9: A (size only), B (process and size), C (no process), D (everything), C_pr_node and D_pr_node
       (C and D read from the PR node alone), D_no_ast (D without ast nodes),
       D_mean (the D6 check, never an arm). The C_arch_* settings are the validation-only
       architecture revisit triggered by S11; they are not confirmatory RQ4 arms.
    E, E_kafka: full (every input of the seniors' model). Method, ast and identifiers are always dropped,
       and a setting's own --drop_groups is added to them.

Every run calls graph_training/train_gnn.py in its own process with the frozen split, train-only
normalisation, early stopping and one seed, and writes to study/outputs/gnn/<config>/<setting>/seed<N>/
(best_model.pt, normalisation.json, predictions.csv, run.json, train.log). A run whose run.json exists
is skipped, so the script can be stopped and started again.

    python study/run_gnn.py --config A
    python study/run_gnn.py --config A --settings full --seeds 42      # one run
    python study/run_gnn.py --config B --graph-dir /path/to/kafka_B
    python study/run_gnn.py --config S9 --settings D --seeds 42 --epochs 2      # smoke and timing
    python study/run_gnn.py --config E_kafka --seeds 42                          # the CF dev model
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from common import GRAPHS, OUTPUTS, PRRISK_SPLIT_ROOT, SEEDS, SPLIT_ROOT, TRAINING

SETTINGS = {
    "A": {
        "full": [],
        "no_author_history": ["--drop_groups", "author_history"],
        "no_size": ["--drop_groups", "size"],
        "size_only": ["--keep_groups", "size"],
        "author_history_only": ["--keep_groups", "author_history"],
        # All process inputs at once (author history, assembly and timing, PR text, bug-fix intent),
        # so that "process" is not reduced to the author.
        "no_process": ["--drop_groups", "process"],
        "process_only": ["--keep_groups", "process"],
    },
    "B": {
        "full": [],
        "no_embeddings": ["--drop_groups", "embeddings"],
        "no_siblings": ["--drop_groups", "siblings"],
    },
    # Arms A to D of RQ4 and their rows (S9_BUILD_PLAN.md section 3). Keeping or dropping groups covers
    # the method and ast nodes too, so A and B hold no code node at all.
    "S9": {
        "A": ["--keep_groups", "size"],
        "B": ["--keep_groups", "process,size"],
        "C": ["--drop_groups", "process"],
        "D": [],
        "C_pr_node": ["--drop_groups", "process", "--readout", "pr_only"],
        "D_pr_node": ["--readout", "pr_only"],
        "D_no_ast": ["--drop_groups", "ast"],
        "D_mean": ["--relation_aggr", "in_method=mean"],
        "C_arch_ast_mean_L2": ["--drop_groups", "process", "--ast_pool", "mean"],
        "C_arch_ast_max_L2": ["--drop_groups", "process", "--ast_pool", "max"],
        "C_arch_both_L3": ["--drop_groups", "process", "--num_layers", "3"],
        "C_arch_ast_mean_L3": ["--drop_groups", "process", "--ast_pool", "mean", "--num_layers", "3"],
        "C_arch_ast_max_L3": ["--drop_groups", "process", "--ast_pool", "max", "--num_layers", "3"],
        "C_arch_no_ast_L2": ["--drop_groups", "process,ast"],
        "C_arch_no_ast_L3": ["--drop_groups", "process,ast", "--num_layers", "3"],
    },
    "E": {
        "full": [],
    },
}
SETTINGS["E_kafka"] = SETTINGS["E"]

# Where each configuration's graphs and split are, and the name of its loaded-dataset cache.
DATA = {
    "A": (GRAPHS / "kafka_A", SPLIT_ROOT, "kafka_A"),
    "B": (GRAPHS / "kafka_B", SPLIT_ROOT, "kafka_B"),
    "S9": (GRAPHS / "kafka_S9", SPLIT_ROOT, "kafka_S9"),
    "E": (GRAPHS / "prrisk_E", PRRISK_SPLIT_ROOT, "prrisk_E"),
    "E_kafka": (GRAPHS / "kafka_E", SPLIT_ROOT, "kafka_E"),
}

# What every run of a configuration gets before its setting. A and B have none, so their commands stay
# exactly what Stage 1 used. A setting that names an option replaces its value here.
# An option with the value None is a switch. S9 runs are deterministic because two seed-42 smoke runs on
# the server's GPU differed without it (27 November 2026).
BASE_ARGS = {
    "S9": {
        "--readout": "per_type", "--max_batch_nodes": "100000", "--ast_hidden_dim": "32",
        "--relation_aggr": "in_method=max", "--token_vocab_size": "5000", "--token_k": "auto",
        "--deterministic": None,
    },
    # The method and ast stores of E graphs are empty. Dropping them, with the method tokens, gives the model
    # the seniors' B shape: PR, commit, file and author nodes only. Their readout is pr_only, which training
    # would not choose by itself for version 6 graphs (model_config.CODE_READOUT).
    "E": {"--drop_groups": "method,ast,identifiers", "--readout": "pr_only", "--deterministic": None},
}
BASE_ARGS["E_kafka"] = BASE_ARGS["E"]
# Options whose values a setting adds to the base value, instead of replacing it.
MERGED = ("--drop_groups",)


def setting_args(name: str) -> list:
    """Named settings above, or drop:<group> / keep:<group> for any other group."""
    for table in SETTINGS.values():
        if name in table:
            return table[name]
    if name.startswith(("drop:", "keep:")):
        kind, group = name.split(":", 1)
        return [f"--{kind}_groups", group]
    raise SystemExit(f"Unknown setting {name}. Use one of {sorted({s for t in SETTINGS.values() for s in t})} "
                     "or drop:<group> / keep:<group>.")


def run_args(config: str, setting: str) -> list:
    """
    The configuration's base options, then the setting's, without repeating an option. A setting's value
    replaces the base value, except for the options in MERGED, whose values are joined.
    """
    extra = list(setting_args(setting))
    base_args = BASE_ARGS.get(config, {})
    for i in range(0, len(extra) - 1, 2):
        if extra[i] in MERGED and base_args.get(extra[i]):
            joined = base_args[extra[i]].split(",") + [g for g in extra[i + 1].split(",") if g]
            extra[i + 1] = ",".join(dict.fromkeys(joined))
    named = set(extra[::2])
    base = [x for option, value in base_args.items() if option not in named
            for x in ((option,) if value is None else (option, value))]
    return base + extra


def parse_seeds(text: str) -> list:
    if "-" in text:
        lo, hi = text.split("-")
        return list(range(int(lo), int(hi) + 1))
    return [int(s) for s in text.split(",")]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", choices=list(DATA), required=True)
    parser.add_argument("--graph-dir", type=Path, default=None,
                        help="graph pickles, or a folder with one sub-folder of them per repository "
                             "(default: the configuration's, see DATA)")
    parser.add_argument("--split-root", type=Path, default=None,
                        help="folder with one <owner>_<repo>/{train,val,test}.csv per repository "
                             "(default: the configuration's)")
    parser.add_argument("--settings", default=None, help="comma-separated (default: all for the config)")
    parser.add_argument("--seeds", default=f"{SEEDS[0]}-{SEEDS[-1]}")
    parser.add_argument("--epochs", type=int, default=None, help="override model_config.EPOCHS (smoke tests)")
    parser.add_argument("--num-workers", type=int, default=0,
                        help="DataLoader workers; 0 is fastest for these small in-memory graphs")
    parser.add_argument("--no-cuda", action="store_true")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--dry-run", action="store_true", help="print the commands only")
    args = parser.parse_args()

    default_graphs, default_split, cache_name = DATA[args.config]
    graph_dir = (args.graph_dir or default_graphs).resolve()
    split_root = (args.split_root or default_split).resolve()
    if not args.dry_run and not (any(graph_dir.glob("PR_*.pkl")) or any(graph_dir.glob("*/PR_*.pkl"))):
        raise SystemExit(f"No PR_*.pkl in {graph_dir} or its sub-folders. Build the graphs first (study/README.md).")
    settings = (args.settings.split(",") if args.settings else
                [name for name in SETTINGS[args.config] if not name.startswith("C_arch_")])
    seeds = parse_seeds(args.seeds)
    # One loaded-dataset cache per configuration, beside the runs that use it.
    cache = (args.out.parent / "cache" / f"{cache_name}.pkl").resolve()

    planned = [(s, seed) for s in settings for seed in seeds]
    print(f"config {args.config}: {len(settings)} settings x {len(seeds)} seeds = {len(planned)} runs; graphs {graph_dir}")
    started = time.time()
    failures = []
    for i, (setting, seed) in enumerate(planned, 1):
        out = (args.out / args.config / setting.replace(":", "_") / f"seed{seed}").resolve()
        if (out / "run.json").is_file():
            print(f"[{i}/{len(planned)}] {setting} seed {seed}: done already, skipped")
            continue
        cmd = [
            sys.executable, str(TRAINING / "train_gnn.py"),
            "--graph_dir", str(graph_dir),
            "--split_strategy", "pr_csv", "--pr_split_dir", str(split_root),
            "--normalize", "train", "--early_stopping", "--seed", str(seed),
            "--checkpoint_dir", str(out),
            "--dataset_cache_file", str(cache),
            "--num_workers", str(args.num_workers),
            *run_args(args.config, setting),
        ]
        if args.epochs is not None:
            cmd += ["--epochs", str(args.epochs)]
        if args.no_cuda:
            cmd.append("--no_cuda")
        if args.dry_run:
            print(" ".join(cmd))
            continue
        out.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        print(f"[{i}/{len(planned)}] {setting} seed {seed} ...", end="", flush=True)
        with open(out / "train.log", "w", encoding="utf-8") as log:
            code = subprocess.run(cmd, cwd=TRAINING, stdout=log, stderr=subprocess.STDOUT).returncode
        if code != 0 or not (out / "run.json").is_file():
            failures.append((setting, seed))
            print(f" FAILED (exit {code}), see {out / 'train.log'}")
        else:
            print(f" {time.time() - t0:.0f}s")
    print(f"finished in {(time.time() - started) / 60:.1f} min; failed runs: {failures or 'none'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
