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
| `real_pr.py` | S4 | a PR's real change from the local clone, and the inputs of a smaller real PR (files moved out) | MongoDB, clone |
| `s4_reproduce.py` | S4 | the reproduce-the-original test for every PR, and how far the stored file lists stray from the real change | MongoDB, clone, model A runs |
| `s5_context_swap.py` | S5 | RQ1 context swap, newcomer swap, author groups, node-type occlusion | trained runs |
| `s6_rq2_search.py` | S6 | RQ2 counterfactual searches: edit spaces E1, E2 and E3, greedy and random, on 200 flagged test PRs | MongoDB, clone, trained runs, S4 |
| `s7_rq3_rankers.py` | S7 | RQ3 rankings of each PR's real change: GNNExplainer, file occlusion, largest file, random | MongoDB, clone, trained runs, damaged files, S4 |
| `s7_counterfactual_file.py` | S7 | RQ3's counterfactual file: E3's greedy search on S7's rows, ranked against the damaged files | MongoDB, clone, trained runs, S7 |
| `s8_rating.py` | S8 | blind rating of 60 counterfactuals: one workbook per rater, then Cohen's kappa | S6, MongoDB (titles) |
| `common.py`, `trained.py` | | paths, metrics, reloading a trained run | |

Committed data, produced by the S0 and S3 scripts on 19 October 2026:

| File | Content |
|---|---|
| `splits/apache_kafka/{train,val,test}.csv` | the frozen split: 3,079 / 440 / 880 PRs, December 2015 to February 2023 |
| `data/kafka_prs.csv` | one row per PR: split, label, churn, files, commits, first-time author |
| `data/kafka_strict_label.csv` | the three stricter-label rules per PR; 1,432 of 2,340 buggy PRs kept |
| `data/author_history_check.md` | the S0 author-history check (read this before reading any RQ1 author result) |

`data/kafka_pr_files.csv.gz` (damaged files, 2.7 MB), `data/kafka_real_change.csv.gz` (each PR's real
change, from S4) and `outputs/` are not committed.

## The stored file lists are not the PR's change (S4)

The graph's file and commit nodes come from `PRs_With_Files`, which collects each commit's files. Merge
commits that bring the base branch into a PR add files the PR never changed, and a file changed in
several commits has its lines counted once per commit (KNOWN_ISSUES.md issue 30). The PR-level size and
test inputs are fine: the extractor took them from GitHub's list of the PR's changed files.

So S4 reads each PR's **real change** from the local clone `repos/kafka_repo` (PR heads fetched by
`tools/fetch_pr_refs.py`): the diff from the PR's base to its head, as GitHub shows it. The base is
found from the PR's own commits in MongoDB, which also works for PRs opened against a release branch.
A smaller real PR moves files of the real change out; `real_pr.py` explains how both parts' inputs
are rebuilt. A PR is used only if its unedited rebuild reproduces its stored inputs, graph and scores
exactly, and if every file of its real change can be moved out (`data/kafka_reproduce.csv`, column
`eligible`; column `not_eligible` gives the reason otherwise). PRs whose recorded commit list stops at
100 commits cannot be checked. PRs with a commit missing from `PRs_With_Files` cannot be split: the
collector drops a commit whose file fetch failed, and with it the files it changed (KNOWN_ISSUES.md
issue 31). Renames are read from the clone, because the stored rows lack the old path (issue 26).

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
```

### 4b. Laptop: S4, the reproduce-the-original test (about 20 minutes), then S7 (about 2 hours)

Both need MongoDB, the clone in `repos/kafka_repo` and model A's trained runs (setting full), so they
run on the laptop. S7 rebuilds a smaller PR for every file it ranks (file occlusion), and reads which
PRs S4 found eligible. Close large programs first: the laptop has 8 GB.

```
python study/s4_reproduce.py --limit 20     # dry run, writes study/outputs/s4_dry
python study/s4_reproduce.py                # all PRs: study/data/kafka_reproduce.csv, reproduce_check.md
python study/s7_rq3_rankers.py --seeds 42 --limit 10 --out study/outputs/s7_dry    # dry run
python study/s7_rq3_rankers.py              # outputs/s7/A_full/summary.md, per_pr.csv, per_file.csv
```

### 4c. Laptop: S6, the RQ2 counterfactual searches

Needs the same as S4 and S7. One frozen run of model A (seed 42) explains 200 flagged test PRs, under
edit spaces E1, E2 and E3, each with a greedy and a random search of 2,000 model calls. The dry run's
results are never reported (design Section 13).

```
python study/s6_rq2_search.py --limit 20 --out study/outputs/s6_dry      # dry run
python study/s6_rq2_search.py               # outputs/s6/A_full_seed42/summary.md, results.csv, edits.csv
python study/s7_counterfactual_file.py      # RQ3's counterfactual file: outputs/s7/A_full/counterfactual_file.md
```

The counterfactual file reuses S7's single moves (`per_file.csv`), so it runs after S7.

### 4d. S8, the blind rating (two team members, by hand)

```
python study/s8_rating.py make --raters A,B     # results/S8_Rating_A.xlsx and S8_Rating_B.xlsx, outputs/s8/key.csv
python study/s8_rating.py score --raters A,B    # Cohen's kappa; disagreements go to results/S8_Disagreements.xlsx
```

Each rater fills in their own workbook alone, before looking at the RQ2 results (design Section 8.5).
`outputs/s8/key.csv` (not committed) says which search made each item: keep it away from the raters.

`score` reports Cohen's kappa and the plain agreement per question, compares question 1 with S6's
consistency rules, and writes `outputs/s8/ratings.csv` (one row per item, read by `export_workbook.py`)
and `outputs/s8/summary.md`. The first time, it also writes `results/S8_Disagreements.xlsx`: one row
per item and question where the answers differ, with both raters' notes. Settle them together:

1. Agree first how to read each question. Most differences come from two readings of a question.
2. Write the agreed answer (Yes or No) and a few words on why in every row.
3. Run `score` again, then `export_workbook.py --recalc`. Kappa stays as it was. The shares per edit
   space use the agreed answers, as a range while differences remain.

`score` never overwrites `S8_Disagreements.xlsx` once it exists.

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

### 7. Stage 2, S9: graphs with method and AST nodes

Version 6 graphs add `method` and `ast` nodes from each PR's real change. The plan, the decisions and the
checks are in [S9_BUILD_PLAN.md](../docs/studies/S9_BUILD_PLAN.md). Nothing below writes to `prism_*`.

Once, on the laptop:

```
python -m pip install lizard==1.21.0
```

The build reads MongoDB and the clone in `repos/kafka_repo`, which needs the PR heads under
`refs/prrisk/pr/<n>` (`tools/fetch_pr_refs.py`). It can be stopped and started again, and it refuses
packages that differ from `requirements-graph.txt`. From `HeterogeneousGraphBuilding/graph_building`:

```
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_S9 --no-save-to-mongo --work-db-name prrisk_study --pr-list ../../study/data/kafka_prs.csv --code-nodes --repo-path ../../repos/kafka_repo
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_S9 --summarise
```

Then, from the repository root:

```
python study/s9_checks.py rebuild --n 50     # a fixed sample built again in a fresh process
python study/s9_checks.py inherited          # PRs with one stored commit equal Stage 1
python study/s9_checks.py unseen             # no changed Java file is left out
python study/s9_checks.py methods            # no changed method is left out, about 4 minutes
python study/s9_checks.py legacy --n 50      # Stage 1 graphs built again
python study/s9_checks.py summary            # study/data/S9_build_check.md
```

Training (on the server, after updating the code there and a look at `nvidia-smi`):

```
python study/run_gnn.py --config S9 --settings D --seeds 42 --epochs 2 --out study/outputs/gnn_smoke   # timing
python study/run_gnn.py --config S9 --settings D,D_mean --seeds 42-44    # the D6 check
python study/s9_checks.py d6
python study/run_gnn.py --config S9 --settings D                          # the extended model, 5 seeds
```

One PR can be scored with a trained run, on the laptop, where MongoDB and the clone are:

```
python HeterogeneousGraphBuilding/graph_training/score_pr.py --pr 4455 --db-name prism_kafka_test --repo-owner apache --repo-name kafka --repo-path repos/kafka_repo --run-dir study/outputs/gnn/S9/D/seed42
```

### Timing

| Step | Where | Time |
|---|---|---|
| Model A build | laptop | measured 0.14 s per PR on 60 PRs: about 10 minutes |
| Model B build | laptop | measured 3.0 s per PR on 60 PRs: about 3.7 hours |
| S9 build | laptop, one process | measured 68, 73 and 58 minutes for 4,399 PRs. The third build measured lizard per method, and its largest PR took 18 s |
| S2 | laptop | measured 13 s on 60 PRs; a few minutes for all |
| One GNN run | laptop GPU | not yet measured on the full data; estimated 2 to 5 minutes, so 1 to 2 hours for model A's 25 runs |
| S4 | laptop | measured 18 minutes for all 4,399 PRs (20 November 2026) |
| S7 | laptop GPU | measured 105 minutes for 305 PRs and 5 seeds (20 November 2026), mostly GNNExplainer |
| S6 | laptop GPU | measured 64 minutes for 200 PRs (20 November 2026); a few PRs with very large graphs take most of it |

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

Copy the code, data and graphs from the laptop (Git Bash, from the repository root). `graph_schema.py` is
needed by the training code, and `study/graphs/kafka_S9` goes the same way as `kafka_A`:

```
tar czf - --exclude=__pycache__ study/*.py study/README.md study/splits study/data HeterogeneousGraphBuilding/graph_schema.py HeterogeneousGraphBuilding/graph_training | ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xzf -"
tar cf - study/graphs/kafka_A | ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xf -"
```

Then, on the server, inside `tmux` so the run survives a dropped connection:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source ../venv/bin/activate
python study/s2_tabular.py --graph-dir study/graphs/kafka_A && python study/run_gnn.py --config A && python study/evaluate.py && python study/s5_context_swap.py
```

S2 is repeated there (it takes minutes and is deterministic) so that one `summary.md` holds the GNN
and tabular results together. S4 and S7 cannot run there: they need MongoDB and the clone.

Copy the results back to the laptop afterwards (Git Bash, from the repository root):

```
ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar cf - --exclude=cache study/outputs" | tar xf -
```

Model B goes the same way once its graphs exist: copy `study/graphs/kafka_B`, then run step 6 on the
server.

## Reading the outputs

- **The workbook** `results/Stage1_Results.xlsx` (built by `export_workbook.py --recalc`) starts with an
  About sheet that explains the study in plain words and links to every other sheet. Start there.
- **Thresholds** are chosen on the validation split by the best MCC, never on the test split.
- **Smallest first** ranks small PRs first. Its ROC-AUC is low by construction, because size goes with
  bugs. It is a baseline for Recall@20%Effort only.
- **Author history leaks future labels** (`data/author_history_check.md`). Any RQ1 result about author
  history is reported with that caveat.
- **Determinism**: two runs with the same seed and configuration gave identical predictions
  (checked on the laptop GPU). Across machines, small differences are possible.
- **RQ3 ranks each PR's real change.** The first S7 run (October 2026) ranked the stored file lists,
  which include files the PR did not change, and resampled (PR, seed) rows as if they were
  independent PRs. The rerun with the current script replaces it: it ranks the real change, adds file
  occlusion, and resamples PRs.
- **RQ2's blind rating (S8) is done by hand**, by two team members. Both rated on 23 November 2026,
  each item blind to the search and to whether the flag was correct. Rater A had seen the S6 summary
  before rating, which the design ruled out (recorded as a caveat of F19).
- **S6 lets a count take a fraction.** E1 and E2 take new values from training percentiles, which can fall
  between whole numbers (21.8 description words), and S6's rules do not check that a count is whole. The
  raters caught it. The workbook gives the realisable shares without such counterfactuals: they fall by at
  most 3 points. S6 is not rerun, because S8 rated this run.
- **Not run yet**: the Camel tabular run, and every run of Stage 2. The full version 6 build ran on
  26 November 2026 (`data/S9_build_check.md`).
