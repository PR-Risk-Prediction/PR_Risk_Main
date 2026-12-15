# Stage 2 interim results

**Prepared on 30 November 2026 for the supervisor meeting on 1 December 2026.**

**Status:** interim evidence report. RQ4 is complete for Kafka. RQ5 fix replay and three factual
localisation baselines are complete. The counterfactual ranker, its six fixed comparisons, the Camel
cold-start confirmation and the final Stage 2 artifact package remain pending. Stage 3 is outside
this report.

## Executive answer

The Stage 2 evidence does not support a strong claim that the new method and AST graph is learning
code semantics. Arm C, which sees code and size but no process history, reached 0.757 ROC-AUC on 879
Kafka test PRs. It beat the size-only floor by 0.024, with a paired 95% interval of 0.002 to 0.046.
However, it matched both the Stage 1 no-process model and logistic regression. Removing AST nodes
from arm D changed ROC-AUC by only -0.001, and reading from all node types instead of only the PR node
did not clear the fixed 0.02 gain rule.

The validation-only architecture revisit also selected no candidate. The best candidate removed AST
nodes and gained 0.012 over C and 0.015 over `C_pr_node`, below the required 0.02 against both.
Therefore C is retained only as a qualified fallback for RQ5. This is not evidence that its method or
AST nodes carry signal.

RQ5's fix-replay gate returned **no-go**. On 77 eligible PRs, real fixes changed the risk score by
-0.004 on average, compared with -0.001 for matched random edits. The PR-level difference was -0.003,
the Holm-adjusted Wilcoxon p-value was 4.92e-7, and A12 was 0.326. The required direction failed.
Stage 2 may therefore localise model concern, but it must not say what a developer should change or
describe a candidate as a repair.

The completed localisation baselines cover 238 PRs and all 1,044 eligible PR and seed pairs. The
simple largest-location baseline currently leads: method MRR 0.471 and line MRR 0.200, compared with
0.415 and 0.129 for GNNExplainer. These are descriptive results. The counterfactual ranker has not
run, so no confirmatory ranking claim is made.

## 1. Scope and study status

Stage 2 asks two questions:

- **RQ4, code evidence:** once the model sees changed code, does that add anything beyond size and
  author history?
- **RQ5, explanations that reach the code:** does the extended model react to real fixes, and do its
  counterfactuals point at the damaged lines across process profiles?

| Component | Status on 30 November 2026 | What can be reported |
|---|---|---|
| S9 method and AST graphs | Complete | Build validity and model inputs |
| S10 damaged-line corpus | Complete | 47,395 unique PR-head lines in 2,296 PRs |
| S11 Kafka prediction | Complete | RQ4 results on 879 test PRs |
| S11 architecture revisit | Complete | No candidate selected |
| S12 fix replay | Complete | Fixed no-go decision |
| S12 factual localisation baselines | Complete | Descriptive method and line results |
| S12 counterfactual ranker | Pending | No result yet; GPU occupied by another group |
| Six fixed localisation comparisons | Pending | Cannot run before the fourth ranker |
| Camel cold start | Pending | Camel per-commit file data is not available |
| Final Stage 2 package | Pending | Produced after the remaining Stage 2 analyses |

The invalid first localisation attempt is excluded. Its explainer shared model state with cohort
admission and returned the model to training mode. The corrected run used an independent evaluation
copy and admitted every starting pair. The invalid three-PR table must never be quoted.

## 2. RQ4: does code add predictive value?

### 2.1 Main Kafka comparison

The test set contains 879 shared PRs. Each GNN arm has five deterministic runs, seeds 42 to 46.
Intervals are from 1,000 paired PR bootstrap resamples. Validation thresholds maximise MCC and remain
fixed on test data.

| Arm | Inputs | ROC-AUC | 95% interval | PR-AUC | MCC |
|---|---|---:|---:|---:|---:|
| A | size only in the graph model | 0.735 | 0.702 to 0.768 | 0.727 | 0.351 |
| B | process and size | 0.719 | 0.685 to 0.751 | 0.704 | 0.292 |
| C | code and size, no process | **0.757** | 0.727 to 0.787 | **0.750** | 0.370 |
| D | code, process and size | 0.747 | 0.714 to 0.777 | 0.737 | 0.366 |
| D without AST nodes | methods, process and size | 0.748 | 0.715 to 0.779 | 0.737 | **0.376** |
| Stage 1 without process | legacy file graph, no process | **0.758** | 0.727 to 0.790 | **0.750** | 0.370 |
| Size-only logistic floor | churn, files and commits | 0.734 | 0.700 to 0.765 | 0.712 | 0.367 |
| Logistic regression | flattened Stage 1 inputs | **0.757** | 0.728 to 0.788 | 0.743 | **0.373** |

The fixed paired comparisons give the cautious interpretation:

- C minus A was +0.022, interval 0.002 to 0.043. The code arm improves on the GNN size arm overall.
- C minus the size-only logistic floor was +0.024, interval 0.002 to 0.046.
- C minus Stage 1 without process was -0.001, interval -0.013 to 0.009. The new graph does not
  improve on the earlier no-process model.
- D minus C was -0.011, interval -0.030 to 0.008. Process inputs do not add supported predictive gain.
- D minus D without AST was -0.001, interval -0.005 to 0.003. AST nodes add no supported increment.
- D minus B was +0.027, interval 0.015 to 0.041. Adding code improves on process and size alone.

Within size quartiles, the C minus A gain was inconclusive in Q1, matched the fixed rule in Q2, and
was supported in Q3 and Q4. Under the stricter label, C scored 0.780 and the Stage 1 no-process model
also scored 0.780. These checks support a small code-associated gain over size but do not isolate it
to the new method or AST representation.

### 2.2 Process context changes decisions without improving prediction

Arm D's churn-matched context swaps show sensitivity to process inputs. Swapping author history
changed 14.2% of verdicts, with a 95% interval of 13.0% to 15.3%. Swapping every PR-level process
input changed 21.1%, interval 19.7% to 22.4%. The mean absolute score changes were 0.028 and 0.044.

This matters because D did not beat C. Process context can change who is flagged without a supported
gain over the code-and-size arm. C was therefore the appropriate fallback for the RQ5 gate.

### 2.3 Architecture revisit

The prospective readout rule triggered because C minus `C_pr_node` was +0.005 and D minus
`D_pr_node` was +0.006, both below 0.02. Seven candidates varied AST pooling, message-passing depth
and AST inclusion. The grid was fixed before any candidate run, and the evaluator read validation
rows only.

| Candidate | Validation ROC-AUC | Gain over C | Gain over `C_pr_node` |
|---|---:|---:|---:|
| AST mean, 2 layers | 0.736 | -0.008 | -0.004 |
| AST max, 2 layers | 0.736 | -0.007 | -0.004 |
| AST mean and max, 3 layers | 0.733 | -0.010 | -0.006 |
| AST mean, 3 layers | 0.745 | +0.002 | +0.005 |
| AST max, 3 layers | 0.745 | +0.001 | +0.005 |
| No AST, 2 layers | **0.755** | **+0.012** | **+0.015** |
| No AST, 3 layers | 0.750 | +0.007 | +0.010 |

No candidate beat both references by the required 0.02. C remains only a qualified fallback. Seeds
45 and 46 were not run for any candidate because the selection condition failed.

## 3. Ground truth for RQ5

S10 maps later fixes back to one-based lines in the frozen PR head. It produced 47,996 evidence rows,
47,395 unique lines and 2,296 PRs with at least one mapped line. Of 10,769 SZZ links, 10,218 mapped
to a real changed line and 551 did not represent a real content change. Blank and comment-only
deleted lines were excluded.

This corpus supplies the independent answer key for localisation. The model does not see the later
fix when it produces a ranking.

## 4. RQ5 gate: does the model react to real fixes?

### 4.1 Cohort and fixed test

The replay stage began with 638 PR and fix pairs from 272 PRs. Exact patches and matched controls
were available for 84 replays in 77 PRs. The largest loss was 454 patch-check failures. A further 48
replays lacked enough random statement units, 38 were non-content operations, and the remaining
exclusions were smaller categories.

The inferential unit is the PR. Seeds are averaged within a replay and multiple replays are averaged
within a PR.

| PRs | Mean real-fix drop | Mean random drop | Difference | Holm p | A12 | Decision |
|---:|---:|---:|---:|---:|---:|---|
| 77 | -0.004 | -0.001 | -0.003 | 4.92e-7 | 0.326 | **No-go** |

The held-size sensitivity produced the same difference of -0.003. The real fix did not lower the
model score more than a matched random edit. The result therefore withdraws repair-direction
wording. Later S12 results may identify locations associated with model concern, but may not advise
what to change.

### 4.2 Process profiles

C contains no process inputs, so profile rows are descriptive population splits rather than learned
process effects. The real-minus-random difference was -0.010 for five first-time-author PRs and
-0.002 for the other 72. Other profile differences ranged from -0.001 to -0.008. Small groups,
especially first-time authors, prevent a strong subgroup conclusion.

## 5. Descriptive localisation results

The corrected baseline run retained all 1,044 starting PR and seed pairs across 238 PRs.
GNNExplainer used 200 epochs. Coverage remains in the denominator, and an uncovered item receives
zero hit and reciprocal-rank credit.

| Ranker | Level | Coverage | hit@1 | hit@3 | MRR | Target-universe coverage |
|---|---|---:|---:|---:|---:|---:|
| GNNExplainer | Method | 0.992 | 0.280 | 0.466 | 0.415 | 0.941 |
| Largest location | Method | 0.992 | **0.328** | **0.555** | **0.471** | 0.941 |
| Random | Method | 0.992 | 0.190 | 0.416 | 0.347 | 0.941 |
| GNNExplainer | Line | 1.000 | 0.058 | 0.133 | 0.129 | 0.964 |
| Largest location | Line | 1.000 | **0.120** | **0.204** | **0.200** | 0.964 |
| Random | Line | 1.000 | 0.030 | 0.082 | 0.092 | 0.964 |

The largest-location baseline leads at both levels. GNNExplainer is above deterministic random but
below largest-location. These are descriptive comparisons only. The fixed six-test family is locked
until the counterfactual ranker is complete.

## 6. What is still missing before Stage 2 is complete

The fourth ranker uses a frozen G1 to G3 counterfactual search. Its G3 plan contains 18,346 unique
fill-in-the-middle gaps for 1,043 pairs. One remaining pair stays in the denominator as uncovered.
The pinned model is Qwen2.5-Coder-1.5B at revision
`df3ce67c0e24480f20468b6ef2894622d69eb73b`, with greedy decoding. The first server launch stopped
before generating a completion because another group's long-running process reserved 90% of the
shared 16 GB GPU. This is an infrastructure delay, not a study result.

After GPU access is available, the remaining Stage 2 sequence is:

1. Generate and validate the G3 cache.
2. Run the G1 to G3 engine and preserve failures as uncovered cases.
3. Run the six fixed paired comparisons at method and line level.
4. Produce the final process-profile, cost, coverage and attrition tables.
5. Freeze `STAGE2_RESULTS.md`, the final PDF, workbook and artifact index.

The Camel cold-start test also remains pending because the required per-commit file data is not in
the available database. The final report must either include that external confirmation or record
its omission and resulting limit explicitly.

## 7. Conclusions available for the supervisor meeting

1. **Code-associated evidence adds a small gain over size**, particularly for larger PRs, but the
   new method and AST representation does not improve on the Stage 1 no-process model or logistic
   regression.
2. **Process inputs are unnecessary for the best GNN arm** and change verdicts despite no supported
   gain. Keeping them out of the selected RQ5 model is justified.
3. **AST nodes have no supported incremental prediction value.** The architecture revisit selected
   no alternative, and its best validation candidate removed AST nodes.
4. **The model fails the real-fix gate.** Explanations may localise concern only. They must not be
   presented as repairs or recommendations.
5. **Current localisation is dominated by a size baseline.** Largest location beats GNNExplainer at
   method and line level. The counterfactual ranker is required before the confirmatory conclusion.
6. **Stage 2 is substantially complete but not closed.** RQ4 and the RQ5 wording decision are ready
   to discuss. Final RQ5 localisation inference waits for shared-GPU access.

## 8. Questions for the meeting

- Is the cautious RQ4 conclusion acceptable: a small code-associated gain, but no demonstrated gain
  from the new method or AST representation?
- Should the final report keep C as the qualified RQ5 model, given that the architecture revisit
  selected no candidate and fix replay returned no-go?
- Can the project obtain an uninterrupted department-GPU window for the remaining G3 job?
- If Camel per-commit files cannot be obtained in time, is a documented Kafka-only Stage 2 result
  acceptable, with external validity stated as a limitation?

## Evidence sources

- `study/outputs/s11/summary.md` and `summary.json`: Kafka prediction results and fixed rules.
- `study/outputs/s11/context_swap/S9_D/summary.md`: context-swap results.
- `docs/studies/S11_ARCHITECTURE_REVISIT.md`: frozen validation grid and decision.
- `study/data/S10_damaged_lines_check.md`: damaged-line corpus audit.
- `study/outputs/s12/summary.md` and `summary.json`: fix replay and no-go gate.
- `study/outputs/s12/localisation_baselines/summary_baselines.md`: corrected localisation baselines.
- `docs/studies/S12_LOCALISATION_RUN_AUDIT.md`: invalid attempt, defect and correction.
- `docs/studies/S12_LOCALISATION_PROTOCOL.md`: frozen localisation protocol.

