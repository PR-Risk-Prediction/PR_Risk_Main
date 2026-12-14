# S11: evaluation of the Stage 2 prediction runs

29 November 2026. This implements the rules already fixed in sections 6 and 10 of
[EMPIRICAL_STUDY_DESIGN.md](EMPIRICAL_STUDY_DESIGN.md). The preliminary arm means were seen before this
plan was written. This plan records how those rules will be applied. It introduces no new selection
rule based on the test results.

Execution update, 29 November 2026: all Kafka runs, the five arm D context swaps and the five
`C_pr_node` runs are complete. The 1,000-resample report applies the rules below without changing
them. Later work completed the architecture revisit and S12 fix replay; the replay returned no-go.
Camel cold start and S12 localisation remain pending.

## Scope and inputs

`study/s11_evaluate.py` reads the saved predictions under `study/outputs`. It writes its own results
under `study/outputs/s11`. Stage 1's evaluator and published results remain separate.

The four arms are A (size), B (process and size), C (code and size) and D (code and process). Each has
five training seeds, 42 to 46. The readout comparisons are C against C_pr_node and D against D_pr_node.
The granularity comparison is D against D_no_ast. The added C_pr_node setting drops process exactly
as C does and changes only the readout to `pr_only`. It completes the comparison specified in design
section 10.4. Its five runs completed on 29 November 2026 with seeds 42 to 46.

D_mean belongs only to the completed D6 validation check. The validation gain did not meet its 0.02
rule, so `in_method` remains `max`. D_mean's three seeds do not enter the main RQ4 tables or select a
model on the test split.

The available Stage 2 graphs cover 4,395 PRs across all splits: 3,076 training, 440 validation and 879
test PRs. The prediction evaluation uses the 879 test PRs. The cross-stage comparison uses those same
879 test PRs. Stage 1 has one additional test PR, 13247, which has no Stage 2 graph. The report records
this exclusion. It does not describe all 4,395 graphs as test observations.

## Validate before scoring

Check the prediction rows against the frozen split and `study/data/kafka_prs.csv`. Reject duplicate
PRs, conflicting labels, invalid probabilities and rows assigned to the wrong split. Validate each
required run's seed and setting against `run.json`. Check the graph version, build digest, training
split counts, deterministic switch and training arguments. Record the training commit and the
evaluation commit separately. The existing runs use training commit `dfa4c54` and graph pipeline
digest `3de2ede25a674fda`.

Align predictions by PR number, never by CSV row order. Missing runs and unexpected missing PRs must
be visible. A silent intersection must not hide a partial copy or an incomplete arm. Neural settings
use matched seed coverage and exactly the same PRs on both sides. Deterministic tabular baselines keep
their recorded runs, without artificial copies to make five seeds. New C_pr_node runs may record
a later commit that adds the setting. Their graph build and other training settings must still match
C's.

## Measures and uncertainty

Use the shared definitions in `study/common.py` so that both stages are scored the same way:

- ROC-AUC.
- PR-AUC as average precision, reported beside the buggy share.
- MCC using a threshold selected by the best validation MCC for that run.
- Recall@20%Effort, ranking by score per changed line and breaking ties by PR number.

Choose the threshold once on the run's full validation predictions. Keep it fixed for test scoring,
size bins, the stricter-label subset and bootstrap resamples. Use PR-level churn from the frozen PR
table. Stored per-file churn is inflated by merge commits and is not a valid size control.

Report the mean and standard deviation of each measure over the five seeds. The reported mean is the
mean of five independently scored models. It is not the score of an ensemble formed by averaging
their probabilities. Use the existing population standard deviation convention from Stage 1.

Every prediction measure receives a 95% percentile interval from 1,000 bootstrap resamples of test
PRs, with a recorded fixed random seed. Each resample supplies the same PR indices to every seed and
both sides of a comparison. Compute each seed's measure on that sample, average across seeds, then
take the paired difference where required. This estimates uncertainty over PRs conditional on these
trained models. Variation across training seeds is reported separately. Undefined measures from
one-class or empty subsets are reported as unavailable, with their sample counts visible.

No p-values are calculated from the five seed AUCs. The design's per-PR Wilcoxon test is unsuitable
for these aggregate ranking measures. If a later analysis uses actual per-PR outcomes, it must state
the comparison family and apply the design's Holm correction to its p-values.

## Subsets and comparisons

Score all arms on the common test set, on each size quartile and on the stricter-label subset. Use
`common.size_quartiles` on the common test PRs and retain these bin assignments when bootstrapping.
Its treatment of tied churn values can produce unequal bin counts. Report the counts and buggy share
for each bin. The stricter-label subset keeps clean PRs and buggy PRs with a qualifying SZZ link under
section 6.6. It does not relabel excluded buggy PRs as clean. Keep the same bins and masks on both
sides of every paired comparison.

The main paired differences are C minus A, D minus A, D minus B and D minus C. Report the comparisons
overall and within size bins. Readout comparisons are C minus C_pr_node and D minus D_pr_node.
Granularity is D minus D_no_ast. Include the stricter-label sensitivity results using the same
metric definitions and thresholds.

For the link to Stage 1, rescore the saved Stage 1 predictions on the same 879 PRs. Compare D with
Stage 1 GNN A/full, D_pr_node with A/full, and C with A/no_process. Include Stage 1's size-only baseline
and smallest-first effort baseline. D_pr_node versus Stage 1 A helps distinguish changed file coverage
from the effect of code nodes. These are paired evaluations of existing trained models. They do not
retrain Stage 1 on the 4,395-graph subset or revise the published Stage 1 tables.

## Reading the fixed rules

Show the point difference and paired interval before stating an interpretation. A gain smaller than
0.02 ROC-AUC is too small to call a win under section 6.4. Evidence of a clear positive gain also
requires its interval to exclude zero. A larger point estimate with an interval crossing zero remains
uncertain.

For the phrase "C matches D" in section 10.4, an absolute point difference below 0.02 and an interval
containing zero are compatible with the stated rule. They do not establish statistical equivalence.
Report this distinction explicitly. Likewise, failure to demonstrate a gain in a size bin does not
prove that code contains no signal. Report the bin intervals before discussing whether AST nodes earn
their cost.

The readout rule names both C and D. The completed comparisons are C minus C_pr_node = 0.005 with a
95% interval of [-0.008, 0.018], and D minus D_pr_node = 0.006 with [-0.001, 0.012]. Both are below
the 0.02 margin and include zero. They are compatible with the matching rule but do not prove
equivalence. Under the prospective result table, neither arm shows that per-type readout makes code
useful, so the architecture must be revisited. C minus A remains a separately supported gain of
0.022 [0.002, 0.043]. The readout result does not erase that overall comparison.

The rule that keeps process when D beats C and explanations point at code remains conditional on
RQ5. Prediction results alone cannot establish where explanations point.

Stored author history uses final labels that were sometimes unknown when a PR was opened. Retain
this timing caveat when interpreting process inputs. An observed test gap alone does not identify
the cause of the gap.

## Context swap and pending work

Arm D also needs the RQ1 context swap on version 6 graphs. Reload each run with its saved
normalisation and token vocabulary, then verify that it reproduces saved test predictions. Use the
same five training donors closest in log churn, with PR-number tie breaks. Ordinary donors have a
different author. Reverse swaps use first-time-author donors.

Report the share of flags cleared by author swaps, reverse swaps that create a flag, mean score
changes, and first-time and experienced author groups. Also retain the author-only and all-PR-process
swap comparison from the amended RQ1 protocol. Commit timing is unchanged in that protocol. Use the
same validation thresholds and resample PRs for uncertainty. Cutting edges is not node removal under
per-type readout, so inherited edge-occlusion results do not stand in for this test.

The evaluator must identify a missing context-swap result as pending. Camel cold start also remains
pending until Camel's file data and predictions exist. RQ5 needs S10 damaged lines, then S12 fix
replay and localisation. S10 is now complete, so RQ5 awaits S12. None of these missing analyses is a
negative result, and a Kafka prediction report does not complete all of Stage 2.

## Outputs and commands

The evaluator accepts `--outputs` for the input root, `--out` for the destination and `--reps` for the
bootstrap count. Defaults are `study/outputs`, `study/outputs/s11` and 1000.

```text
python study/s11_evaluate.py
python study/s11_evaluate.py --outputs study/outputs --out study/outputs/s11 --reps 1000
```

It writes `runs.csv` with each seed, threshold, subset and measure, `summary.json` with the full
precision aggregates, intervals, paired differences, coverage and provenance, and `summary.md` with
the readable tables and qualified decisions. Tests must cover PR alignment, validation-only
thresholds, paired resampling, incomplete coverage, one-class subsets and the decision boundaries.

The completed readout training command is retained below for reproduction. It ran on the department
server with the same graphs and training environment; its run folder was copied back before the
final 1,000-resample evaluation.

```text
python study/run_gnn.py --config S9 --settings C_pr_node --seeds 42-46
```
