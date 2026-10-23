# Empirical study: code and runbook

The code for the study designed in
[docs/studies/EMPIRICAL_STUDY_DESIGN.md](../docs/studies/EMPIRICAL_STUDY_DESIGN.md). Step names (S0 to
S12) follow Section 13 of the design.

## What is here

| File | Step | What it does | Needs |
|---|---|---|---|
| `s0_freeze_split.py` | S0 | freezes the time-ordered 70/10/20 Kafka split, writes the PR table | MongoDB |
| `s0_check_author_history.py` | S0 | checks that author history uses only what was known before the PR | MongoDB |
| `s3_damaged_files.py` | S3 | damaged files per buggy PR, and the stricter label | MongoDB |
| `s2_tabular.py` | S2 | logistic regression, XGBoost, size-only and smallest-first; every feature group removed and kept alone | model A graphs |
| `run_gnn.py` | S1, RQ1 | trains the inherited GNN, every setting and seed, resumable | graphs, GPU |
| `evaluate.py` | all | scores every run the same way, writes `outputs/summary.md` | predictions |
| `s5_context_swap.py` | S5 | RQ1 context swap, newcomer swap, author groups, node-type occlusion | trained runs |
| `s7_rq3_rankers.py` | S7 | RQ3 file rankings: GNNExplainer, largest file, random | trained runs, damaged files |
| `common.py`, `trained.py` | | paths, metrics, reloading a trained run | |

Committed data, produced by the S0 and S3 scripts on 19 October 2026:

| File | Content |
|---|---|
| `splits/apache_kafka/{train,val,test}.csv` | the frozen split: 3,079 / 440 / 880 PRs, December 2015 to February 2023 |
| `data/kafka_prs.csv` | one row per PR: split, label, churn, files, commits, first-time author |
| `data/kafka_strict_label.csv` | the three stricter-label rules per PR; 1,432 of 2,340 buggy PRs kept |
| `data/author_history_check.md` | the S0 author-history check (read this before reading any RQ1 author result) |

`data/kafka_pr_files.csv.gz` (damaged files, 2.7 MB) and `outputs/` are not committed.

## The two configurations of the inherited model

| | Graph build | What it adds |
|---|---|---|
| **A** | the builder's defaults | 41 numbers: PR, author, commit and file. Nothing about what the code says |
| **B** | `--use-embeddings --n-similar-prs 1 --similar-pr-mode author_overlap_recent` | as the previous team reported their model: a 768-number CodeBERT vector on each PR (title and description), commit (message) and file (first 128 tokens of the patch), plus one earlier PR by an overlapping author |

Both are trained on our frozen split with our fixes: class weights from the training split only, no
stale checkpoint fallback, fixed seeds with deterministic kernels, normalisation fitted on the
training split only, and per-PR predictions saved for every run.

## Runbook

All commands run from the repository root with the repository venv (`.venv`, Python 3.11, torch
2.10 with CUDA 12.6, PyG 2.7). In PowerShell use `.venv\Scripts\python`; in Git Bash
`.venv/Scripts/python`. Nothing below writes to the `prism_*` databases: the builder is given
`--no-save-to-mongo` and a separate work database.

### Already done (19 October 2026)

```
python study/s0_freeze_split.py
python study/s0_check_author_history.py
python study/s3_damaged_files.py
```

### Before the first run on the laptop

- **MongoDB must be running.** If `Test-NetConnection localhost -Port 27017` fails, start it from an
  administrator PowerShell: `Start-Service MongoDB`.
- **Free disk.** The graphs need about 1 GB (A) and 2.7 GB (B), and C: had 2.4 GB free on
  19 October. `python -m pip cache purge` empties pip's download cache (7.9 GB then).
- **Memory.** The laptop has 8 GB. Never build model B with `--parallel`: three CodeBERT workers ran
  the machine out of memory and stopped MongoDB on 19 October. Do not train on the laptop while model
  B builds.

### 1. Laptop: model A graphs (about 10 minutes, no network)

```
cd HeterogeneousGraphBuilding/graph_building
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_A --no-save-to-mongo --work-db-name prrisk_study --pr-list ../../study/data/kafka_prs.csv
cd ../..
```

### 2. Laptop: tabular baselines (S2, a few minutes)

```
python study/s2_tabular.py --graph-dir study/graphs/kafka_A
```

### 3. Model A training (S1 and RQ1), laptop or server

```
python study/run_gnn.py --config A      # 5 settings x 5 seeds = 25 runs
```

A finished run is skipped, so the command can be stopped and started again. Each run's `train.log`
is in `study/outputs/gnn/<config>/<setting>/seed<N>/`.

### 4. After model A has trained

```
python study/evaluate.py                     # outputs/summary.md: prediction, RQ1 ablations, size bins, stricter label
python study/s5_context_swap.py              # outputs/s5/A_full/summary.md
python study/s7_rq3_rankers.py --seeds 42 --limit 20    # dry run, results not reported
python study/s7_rq3_rankers.py               # outputs/s7/A_full/summary.md
```

### 5. Laptop: model B graphs (about 3.7 hours, sequential, overnight)

CodeBERT encodes every PR, commit and file one at a time. The model is already in the Hugging Face
cache. The build skips graphs that already exist, so an interrupted build resumes.

```
cd HeterogeneousGraphBuilding/graph_building
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_B --no-save-to-mongo --work-db-name prrisk_study --pr-list ../../study/data/kafka_prs.csv --use-embeddings --n-similar-prs 1 --similar-pr-mode author_overlap_recent
cd ../..
```

### 6. Model B training, then its scores

```
python study/run_gnn.py --config B      # 3 settings x 5 seeds = 15 runs
python study/evaluate.py
python study/s5_context_swap.py --config B
```

### Timing

| Step | Where | Time |
|---|---|---|
| Model A build | laptop | measured 0.14 s per PR on 60 PRs: about 10 minutes |
| Model B build | laptop | measured 3.0 s per PR on 60 PRs: about 3.7 hours |
| S2 | laptop | measured 13 s on 60 PRs; a few minutes for all |
| One GNN run | laptop GPU | not yet measured on the full data; estimated 2 to 5 minutes, so 1 to 2 hours for model A's 25 runs |
| S7 | GPU | estimated about 1 second per PR and seed: about 25 minutes for 5 seeds |

### Running on the department server

The server (`ssh cse-fyp`, VPN off campus) has no MongoDB, so graphs are built on the laptop and
copied. Check `nvidia-smi` first: the GPU is shared. Running model A's training there lets the laptop
build model B at the same time.

One-time setup on the server:

```
cd ~/FYP_PR_Risk && python3 -m venv venv && source venv/bin/activate
pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cu126
pip install torch-geometric==2.7.0 numpy pandas scipy scikit-learn xgboost pymongo tqdm matplotlib
```

Copy the code, data and graphs from the laptop (Git Bash, from the repository root):

```
tar czf - --exclude=__pycache__ study/*.py study/README.md study/splits study/data HeterogeneousGraphBuilding/graph_training | ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xzf -"
tar cf - study/graphs/kafka_A | ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xf -"
```

Then, on the server, inside `tmux` so the run survives a dropped connection:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source ../venv/bin/activate
python study/s2_tabular.py --graph-dir study/graphs/kafka_A && python study/run_gnn.py --config A && python study/evaluate.py && python study/s5_context_swap.py && python study/s7_rq3_rankers.py
```

S2 is repeated there (it takes minutes and is deterministic) so that one `summary.md` holds the GNN
and tabular results together.

Copy the results back to the laptop afterwards (Git Bash, from the repository root):

```
ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar cf - --exclude=cache study/outputs" | tar xf -
```

Model B goes the same way once its graphs exist: copy `study/graphs/kafka_B`, then run step 6 on the
server.

## Reading the outputs

- **Thresholds** are chosen on the validation split by the best MCC, never on the test split.
- **Smallest first** ranks small PRs first. Its ROC-AUC is low by construction, because size goes with
  bugs. It is a baseline for Recall@20%Effort only.
- **Author history leaks future labels** (`data/author_history_check.md`). Any RQ1 result about author
  history is reported with that caveat.
- **Determinism**: two runs with the same seed and configuration gave identical predictions
  (checked on the laptop GPU). Across machines, small differences are possible.
- **Not run yet**: S4 (recomputing the inputs of a smaller real PR), and so RQ2, file occlusion and
  the counterfactual file in RQ3; the Camel tabular run; everything in Stage 2.
