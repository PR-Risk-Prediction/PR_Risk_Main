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
| `s10_damaged_lines.py` | S10 | maps the later fixes to exact one-based lines in each frozen PR head | MongoDB SZZ rows, clone, S3 and S4 |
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
| `s11_architecture.py` | S11 | validation-only AST-pool and depth revisit triggered by the completed readout rule | architecture-grid predictions |
| `s12_replay.py`, `s12_controls.py`, `s12_fix_replay.py` | S12 | exact real-fix replay, matched controls and the completed no-go decision | clone, version 6 graphs, C runs, S10 |
| `s12_localisation.py` | S12 | method/line GNNExplainer, largest-location and deterministic-random rankings | version 6 graphs, C runs, S10, GPU |
| `s12_candidates.py` | S12 | deterministic G1 undo and G2 mutation candidates plus the fixed tiered search | clone and candidate graph builder |
| `common.py`, `trained.py` | | paths, metrics, reloading a trained run | |

Committed data, produced by the S0 and S3 scripts on 19 October 2026:

| File | Content |
|---|---|
| `splits/apache_kafka/{train,val,test}.csv` | the frozen split: 3,079 / 440 / 880 PRs, December 2015 to February 2023 |
| `data/kafka_prs.csv` | one row per PR: split, label, churn, files, commits, first-time author |
| `data/kafka_strict_label.csv` | the three stricter-label rules per PR; 1,432 of 2,340 buggy PRs kept |
| `data/author_history_check.md` | the S0 author-history check (read this before reading any RQ1 author result) |

`data/kafka_pr_files.csv.gz` (damaged files, 2.7 MB), `data/kafka_real_change.csv.gz` (each PR's real
change, from S4), S10's generated line/link tables and `outputs/` are not committed.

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

Training runs on the server, in this order (the routine is under "Running on the department server"):

```
python study/run_gnn.py --config S9 --settings D --seeds 42 --epochs 2 --out study/outputs/gnn_smoke   # smoke run
python study/run_gnn.py --config S9 --settings D,D_mean --seeds 42-44                                   # the D6 check
python study/run_gnn.py --config S9 --settings A,B,C,D,D_pr_node,D_no_ast                               # RQ4 (S11), 5 seeds each
```

The D6 check is read on the laptop, after the runs are copied back:

```
python study/s9_checks.py d6
```

- **The smoke run** writes `peak_gpu_mb` and `epoch_seconds` to its `run.json`. If it runs out of GPU
  memory, lower `--max_batch_nodes` from 100000 to 50000 in the S9 `BASE_ARGS` of `run_gnn.py`. On
  27 November 2026 it peaked at 362 MB of GPU memory, with 8.3 s per epoch (4.5 s without
  `--deterministic`), so a full run takes at most about 14 minutes. Run it a second time with
  `--out study/outputs/gnn_smoke2` (a finished run is skipped). The two `predictions.csv` must be
  identical, because S9 runs pass `--deterministic`. They were, on the server.
- **The D6 check** decides how a method sums up its ast nodes. If it says `mean`, change `in_method=max`
  to `in_method=mean` in the S9 `BASE_ARGS` of `run_gnn.py`, and move `study/outputs/gnn/S9/D` aside
  before the RQ4 runs. Otherwise those runs reuse D's seeds 42 to 44, because a run with a `run.json`
  is skipped.
- **The S12 model is not chosen automatically.** The completed readout rule triggered the
  validation-only architecture revisit below. It selects a candidate or records C as a qualified
  fallback before S12 starts.

One PR can be scored with a trained run, on the laptop, where MongoDB and the clone are:

```
python HeterogeneousGraphBuilding/graph_training/score_pr.py --pr 4455 --db-name prism_kafka_test --repo-owner apache --repo-name kafka --repo-path repos/kafka_repo --run-dir study/outputs/gnn/S9/D/seed42
```

### S11: evaluate the Stage 2 runs

The plan is [S11_EVALUATION_PLAN.md](../docs/studies/S11_EVALUATION_PLAN.md). The evaluator reads saved
predictions, checks the complete seed coverage and frozen PR cohorts, and writes separate S11 tables.
It uses the same metrics and validation threshold rule as Stage 1. Its 1,000 paired PR bootstrap
resamples cover all prediction measures, size quartiles, the stricter label and the cross-stage
comparisons on 879 shared test PRs. D_mean stays in the validation-only D6 check.

On the laptop, generate arm D's context swaps first, then evaluate:

```text
python study/s5_context_swap.py --config S9 --graph-dir study/graphs/kafka_S9 --no-cuda
python study/s11_evaluate.py
```

S9 context swaps use the saved normalisation and token vocabulary, verify restored predictions, and
keep method and AST nodes intact. They write per-PR rows and provenance under
`study/outputs/s11/context_swap/S9_D`. Scoring batches are bounded by graph and node counts. On a CPU,
setting `OMP_NUM_THREADS=8` and `MKL_NUM_THREADS=8` avoids excessive thread overhead. Edge occlusion is
omitted because the per-type readout still pools nodes after their edges are cut.

The evaluator writes `study/outputs/s11/runs.csv`, `summary.json` and `summary.md`. It can run before
context swaps exist and will mark them pending. Partial or inconsistent swap artifacts are an error.
Use `--outputs` to select the prediction root, `--out` to select a separate report directory, and
`--context-dir` to select the directory containing `S9_D`. Fewer resamples with `--reps` are exploratory.
The Stage 1 evaluator and reports are unchanged.

The readout rule is complete. Five `C_pr_node` runs finished on the department server on 29 November
2026. This setting has C's inputs and changes only the readout to `pr_only`. The paired overall
ROC-AUC differences are:

- C minus C_pr_node: +0.005, 95% interval [-0.008, 0.018].
- D minus D_pr_node: +0.006, 95% interval [-0.001, 0.012].

Both are below the fixed 0.02 margin and include zero. This is compatible with the matching rule,
not proof of equivalence. The prospective table therefore triggers its architecture action: neither
C nor D shows a supported gain from per-type readout, so revisit the architecture. C's separate gain
over A remains supported at +0.022 [0.002, 0.043].

To reproduce it, run it on the server from git, as "Running on the department server" below
describes. Never copy code files onto the server: every `run.json` records the commit it ran from
(`git_sha`), and a copied file makes that record wrong. The code is on `study-stage-2-interim`:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && git status && git fetch origin && git checkout study-stage-2-interim && git pull
nvidia-smi && df -h ~
tmux new -A -s study
```

Then, inside the tmux session:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source .venv/bin/activate
python study/run_gnn.py --config S9 --settings C_pr_node --seeds 42-46
```

Copy back only that setting (laptop, Git Bash, repository root), then rerun S11 on the laptop:

```
ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar cf - study/outputs/gnn/S9/C_pr_node" | tar xf -
python study/s11_evaluate.py
```

The report keeps Camel cold start and RQ5 explicitly pending until their evidence exists. Unadjusted
intervals do not establish equivalence or a corrected family of significance tests.

### S11 architecture revisit before S12 (complete)

The fixed plan is
[S11_ARCHITECTURE_REVISIT.md](../docs/studies/S11_ARCHITECTURE_REVISIT.md). It completes the AST
mean, max or both pool and two versus three layer grid already named in the design. Every candidate
uses C's inputs, with process removed. The graphs do not change.

The grid needs the `--ast_pool` option of `train_gnn.py` and `model_definition.py`, which is on
`study-stage-2-interim`. Check out that branch on the server as for `C_pr_node` above, then run the
grid inside the tmux session:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source .venv/bin/activate
python study/run_gnn.py --config S9 --settings C_arch_ast_mean_L2,C_arch_ast_max_L2,C_arch_both_L3,C_arch_ast_mean_L3,C_arch_ast_max_L3,C_arch_no_ast_L2,C_arch_no_ast_L3 --seeds 42-44
```

Copy only those seven folders back (laptop, Git Bash, repository root), then apply the frozen
validation rule on the laptop:

```
for s in C_arch_ast_mean_L2 C_arch_ast_max_L2 C_arch_both_L3 C_arch_ast_mean_L3 C_arch_ast_max_L3 C_arch_no_ast_L2 C_arch_no_ast_L3; do ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar cf - study/outputs/gnn/S9/$s" | tar xf -; done
python study/s11_architecture.py
```

The evaluator read validation rows only. None of the seven candidates beat both C and C_pr_node by
the required 0.02 mean validation ROC-AUC. The strongest candidate was
`C_arch_no_ast_L2` at 0.755, only +0.012 over C and +0.015 over C_pr_node. The fixed rule therefore
keeps C as S12's qualified fallback. Candidate seeds 45 and 46 are not run. This is not a claim that
method or AST nodes carry signal; S12's real-fix replay is the separate go or no-go test.

### S10: extract the damaged lines

Run S10 on the laptop, where MongoDB and `repos/kafka_repo` are available. It reads both sources and
does not modify either. This restored MongoDB copy is named `prrisk_kafka`:

```text
python study/s10_damaged_lines.py --db-name prrisk_kafka
```

The SZZ introducing commit is commonly Kafka's squash-merge commit, not an ancestor of the fetched
GitHub PR head. S10 therefore blames the deleted lines at each later fix, then maps unchanged lines
from the squash commit into `refs/prrisk/pr/<n>` using zero-context Git hunks. It excludes blank and
comment-only lines with PyDriller SZZ's filter. Read-only Git work uses up to eight workers; use
`--workers 1` for a serial diagnostic, and `--prs 11508` to probe one PR.

It writes generated `data/kafka_damaged_lines.csv.gz`, the audit table
`data/kafka_damaged_line_links.csv.gz`, and the committed summary
`data/S10_damaged_lines_check.md`. The summary records any difference between the cached S3
file-level artifact and the selected database instead of assuming that two restored data copies are
identical.

### S12 fix replay (complete: no-go)

The fixed protocol is [S12_RQ5_PLAN.md](../docs/studies/S12_RQ5_PLAN.md). It uses C as the qualified
fallback chosen by the completed architecture revisit. Patch extraction and graph rebuilding run on
the laptop because they need `repos/kafka_repo` and `study/graphs/kafka_S9`; the department server is
not needed.

The non-reportable plumbing check scores original, real, five random, and all held-size counterparts,
then discards their probabilities:

```powershell
.venv\Scripts\python.exe study\s12_dry_run.py --prs 20
```

It passed 20/20 PRs and 1,300 model checks, reproducing saved scores within 5.50e-7. The final command
is resumable through one cache record per PR:

```powershell
.venv\Scripts\python.exe study\s12_fix_replay.py
```

The final cohort contains 638 PR/fix pairs from 272 test PRs. Exact patches and matched controls were
available for 84 replays in 77 PRs. Mean real-fix drop was -0.00441, versus -0.00146 for matched
random edits; the PR-level difference was -0.00295 (95% bootstrap interval [-0.00553, -0.00033]),
Holm p = 4.92e-7 and A12 = 0.326. The required direction failed, and the held-size sensitivity also
favoured neither repair wording nor real fixes. The fixed result is **no-go**: subsequent work may
localise concern, but must not say what to change or call a candidate a repair. Outputs are under
`outputs/s12/`; every excluded replay retains its reason in `cohort.csv`.

### S12 localisation (baselines complete; counterfactual engine next)

The operational rules are frozen in
[S12_LOCALISATION_PROTOCOL.md](../docs/studies/S12_LOCALISATION_PROTOCOL.md). A `(PR, seed)` enters
when C flags the buggy test PR, S10 supplies a Java target line and the stored probability reproduces.
The PR remains the inferential unit. Uncovered ranker rows remain in the denominator with zero hits
and zero reciprocal rank.

The first full attempt exposed and was invalidated by explainer/model state sharing; its three-PR
summary is not a result. [S12_LOCALISATION_RUN_AUDIT.md](../docs/studies/S12_LOCALISATION_RUN_AUDIT.md)
records the defect, correction and checks. The corrected 200-epoch replacement run admitted all
1,044 starting pairs across 238 PRs. Its descriptive PR-level MRRs were 0.415 method and 0.129 line
for GNNExplainer, 0.471 and 0.200 for largest-location, and 0.347 and 0.092 for deterministic random.
These are baseline results, not confirmatory comparisons.

The next GPU job generates the frozen G3 fill-in-the-middle cache. G1 undo, G2 mutation generation,
G3 placement and the greedy engine are implemented and unit-tested. G3 uses the pinned
`Qwen/Qwen2.5-Coder-1.5B` revision
`df3ce67c0e24480f20468b6ef2894622d69eb73b`, greedy decoding and the fixed limits in the protocol.
The source cache avoids copying the Kafka Git checkout to the server. A fresh plan from the
corrected baseline contains 18,346 unique gaps for 1,043 pairs; one pair remains in the denominator
as uncovered because its stored size feature could not be reproduced. Generate or resume it with:

```bash
export HF_HOME="$PWD/study/outputs/huggingface"
python study/s12_fim.py --batch-size 4 2>&1 | tee study/outputs/s12/fim_cache.log
```

The command needs no MongoDB or Kafka checkout. It checkpoints every gap and is safe to rerun. Do
not start `s12_engine.py` until `outputs/s12/fim_cache/manifest.json` says `"status": "complete"`.
The engine then evaluates G1--G3, writes the fourth ranker, and preserves every failed or uncovered
pair in the denominator. Only after that output exists are the fixed six paired tests, process
profile, cost table and attrition audit run.

### Stage 2 delivery gate

S13 is not part of this runbook's active Stage 2 path. Although it can read S10 without waiting for
S12, it answers Stage 3's fix-size and generator-budget question. Finish localisation first, then
deliver `docs/studies/STAGE2_RESULTS.md`, `Stage2_Results_Report.pdf`,
`study/results/Stage2_Results.xlsx` and `docs/studies/STAGE2_ARTIFACT_INDEX.md`. Only after that package
is frozen does S13 begin. A later fix-size appendix may add context, but it may not revise Stage 2's
cohorts, tests or conclusions.

`docs/studies/STAGE2_INTERIM_RESULTS.md` and `Stage2_Interim_Results_Report.pdf` are the evidence pack
for the 1 December 2026 supervisor meeting. They include completed Kafka RQ4, architecture, fix-replay
and three-ranker baseline results. They clearly mark the counterfactual ranker, six tests, cost and
attrition tables, Camel confirmation and final package as pending. The interim report is not the
Stage 2 completion artifact.

### Stage 3: the code-embedding model without the new nodes (config E)

The CF study explains the seniors' code-embedding model (configuration B's encoders) without the Stage 2
method and ast nodes and without sibling PRs. Its graphs come from each PR's real change, and each file
embeds the PR's own diff from base to head, so the corrections of S4 and KNOWN_ISSUES issue 29 hold.
`E` is the whole dataset: six repositories of the `prrisk_*` corpus. `E_kafka` is Kafka alone, from the
corpus and frozen split of Stages 1 and 2, used to develop the CF methods.

The build needs CodeBERT (`microsoft/codebert-base`, downloaded once into the Hugging Face cache) and
about 3.3 GB of free memory with a GPU. `E_kafka` on the laptop, from `HeterogeneousGraphBuilding/graph_building`:

```
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_E --no-save-to-mongo --work-db-name prrisk_study --pr-list ../../study/data/kafka_prs.csv --code-nodes --text-embeddings --skip-code-nodes --repo-path ../../repos/kafka_repo
```

Then `python study/run_gnn.py --config E_kafka --seeds 42` from the repository root.

`E` on the server needs, for each repository, the PR refs in its clone, its split and its graphs. The
work database is separate from the laptop corpus's, because it caches an author index per repository.
From the repository root, for `r` in `kafka camel flink beam hbase hadoop`:

```
python tools/fetch_pr_refs.py --repo-path repos/${r}_repo --db-name prrisk_$r --collection PRs_With_Files_apache_$r
python study/s0_freeze_split.py --db-name prrisk_$r --repo-owner apache --repo-name $r --split-root study/splits_prrisk
cd HeterogeneousGraphBuilding/graph_building
python build_all_graphs.py --db-name prrisk_$r --repo-owner apache --repo-name $r --output-dir ../../study/graphs/prrisk_E/apache_$r --no-save-to-mongo --work-db-name prrisk_e_work --pr-list ../../study/splits_prrisk/apache_$r/prs.csv --code-nodes --text-embeddings --skip-code-nodes --repo-path ../../repos/${r}_repo
cd ../..
```

Then `python study/run_gnn.py --config E`. One run trains on all six repositories. PR numbers repeat
across repositories, so `predictions.csv` names each row's repository in a `repo` column, and `run.json`
gives the test results of each repository under `test_by_repo`.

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

The server (`ssh cse-fyp`) answers directly on the campus Wi-Fi and needs the university VPN elsewhere.
It ignores ping, so test it with `ssh -o ConnectTimeout=8 cse-fyp hostname`. Its GPU and disk are
shared with other groups.

The server trains and runs GPU-only GNNExplainer jobs. Graphs are built on the laptop from `prism_kafka_test`, the database
Stage 1 used, and copied over. The code comes from git, and so do `study/splits` and `study/data`.
Checks and evaluation run on the laptop, after the runs are copied back.

**The environment.** The server's is `~/FYP_PR_Risk/PR_Risk_Main/.venv` (Python 3.12, made on
22 November 2026 with the graph requirements: torch 2.10.0+cu128, torch-geometric 2.7.0, lizard and
tree-sitter). Outside it the server has only `python3`, not `python`. Check it with:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source .venv/bin/activate
python -c "import torch, torch_geometric; print(torch.__version__, torch_geometric.__version__, torch.cuda.is_available())"
```

It should print `2.10.0+cu128 2.7.0 True`. Only if the environment is gone, make it again, inside tmux
because the download is long (several GB, and `--no-cache-dir` keeps a second copy off the nearly full
disk):

```
cd ~/FYP_PR_Risk/PR_Risk_Main && python3 -m venv .venv && source .venv/bin/activate
pip install --no-cache-dir torch==2.10.0 torch-geometric==2.7.0 numpy pandas scipy scikit-learn pymongo tqdm matplotlib
```

**Once: the code.** `~/FYP_PR_Risk/PR_Risk_Main` is a clone of the team repository. To run a branch
that is not merged yet, add the fork that holds it (on the server):

```
cd ~/FYP_PR_Risk/PR_Risk_Main && git remote add fork https://github.com/<github-user>/PR_Risk_Main.git
```

Before the first checkout, `git status` should be clean. Code that was copied there with tar shows up
as local changes.

**Once per build: the graphs** (laptop, Git Bash, repository root). 0.8 GB for `kafka_S9`, which takes
a while over the VPN:

```
tar cf - study/graphs/kafka_S9 | ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xf -"
```

Start no run before the copy has finished. Then `ls study/graphs/kafka_S9 | grep -c '^PR_'` on the
server gives 4395. The graphs need copying again only after a rebuild.

**Each run** (on the server). Use `main`, or a branch from the fork with `git fetch fork && git
checkout <branch> && git pull`:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && git status && git checkout main && git pull
nvidia-smi && df -h ~
tmux new -A -s study
```

Then, inside the tmux session:

```
cd ~/FYP_PR_Risk/PR_Risk_Main && source .venv/bin/activate
python study/run_gnn.py --config S9 ...      # the run, from step 7
```

Paste the two blocks separately, because lines pasted after `tmux new` do not reliably run inside the
session. `-A` joins the session when it exists already. Ctrl-b then d leaves the run going after you
disconnect, and `tmux attach -t study` returns to it. Every
`run.json` records the commit it ran from (`git_sha`). In a VS Code Remote-SSH window, start runs
inside tmux as well, and close the window when you are done, because the editor's server process takes
a lot of the shared memory.

**Results back** (laptop, Git Bash, repository root). Copy only the training folders:

```
ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar cf - study/outputs/gnn/S9 study/outputs/gnn_smoke*" | tar xf -
```

Never copy back the whole `study/outputs`. On the laptop it also holds the check results
(`s9/checks.json`) and the evaluation files (`summary.md`, `runs.csv`), which the server's copies would
overwrite. Results stay out of git. The workbooks and reports made from them are committed.

Stage 1's models run there the same way: copy `study/graphs/kafka_A` or `kafka_B`, then
`python study/run_gnn.py --config A` (or `B`).

## Reading the outputs

- **The workbook** `results/Stage1_Results.xlsx` (built by `export_workbook.py --recalc`) starts with an
  About sheet that explains the study in plain words and links to every other sheet. Start there.
- **Thresholds** are chosen on the validation split by the best MCC, never on the test split.
- **Smallest first** ranks small PRs first. Its ROC-AUC is low by construction, because size goes with
  bugs. It is a baseline for Recall@20%Effort only.
- **Author history leaks future labels** (`data/author_history_check.md`). Any RQ1 result about author
  history is reported with that caveat.
- **Determinism**: two runs with the same seed and configuration gave identical predictions
  (checked on the laptop GPU for Stage 1). S9's model needs `--deterministic` for that, which
  `run_gnn.py --config S9` passes: without it, two seed-42 runs on the server's GPU differed by up to
  0.011 in probability (27 November 2026). Across machines, small differences are possible.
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
