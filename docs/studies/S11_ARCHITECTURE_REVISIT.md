# S11 architecture revisit

**Fixed and completed on 30 November 2026.** The grid and decision rule were recorded before any
candidate run. This is a validation-only development step triggered by S11's prospective readout
rule. It is not another confirmatory RQ4 comparison.

## Why this step comes before S12

The completed Kafka comparisons are:

- C minus C_pr_node: +0.005 ROC-AUC, 95% interval [-0.008, 0.018].
- D minus D_pr_node: +0.006 ROC-AUC, 95% interval [-0.001, 0.012].

Neither arm shows the fixed 0.02 readout gain. The prospective result table therefore says to revisit
the architecture. S12 must not treat arm D as a settled code-sensitive model while that instruction
is unresolved.

The revisit uses C's inputs, with process features removed. D minus C matched under the fixed rule,
although that is not proof of equivalence. Removing process inputs is the design choice taken here,
consistent with the prospective table and the supervisors' concern that process context must not
become a code explanation.

## The frozen grid

The grid completes two ablations already named in `EXTENDING_THE_GNN.md` before the Kafka result:

- AST pooling: mean, max, or both.
- Message-passing depth: two or three layers.

Method nodes retain both mean and max pools. Only the AST pool varies. The no-AST rows check whether
method measurements are the more useful and cheaper representation.

| Setting | Process | AST input | AST pool | Layers |
|---|---|---|---|---:|
| C | removed | yes | mean and max | 2 |
| C_pr_node | removed | unreachable at 2 layers | PR node only | 2 |
| C_arch_ast_mean_L2 | removed | yes | mean | 2 |
| C_arch_ast_max_L2 | removed | yes | max | 2 |
| C_arch_both_L3 | removed | yes | mean and max | 3 |
| C_arch_ast_mean_L3 | removed | yes | mean | 3 |
| C_arch_ast_max_L3 | removed | yes | max | 3 |
| C_arch_no_ast_L2 | removed | no | not applicable | 2 |
| C_arch_no_ast_L3 | removed | no | not applicable | 3 |

The version 6 graphs do not change. No graph rebuild is needed.

## Selection rule

Seeds 42 to 44 are development runs. `study/s11_architecture.py` reads only their validation rows.
It does not read Kafka test rows.

A candidate is selected only if its mean validation ROC-AUC beats both C and C_pr_node by at least
0.02. Among candidates that clear both margins, select the highest mean validation ROC-AUC. An exact
tie prefers, in order, fewer layers, then fewer node types, mean, max, and both pools. The exact
order is recorded in `study/s11_architecture.py` rather than inferred after the runs.

If a candidate is selected, run only that setting for seeds 45 and 46. Freeze it before inspecting
its Kafka test result. The resulting Kafka test comparison is exploratory because the architecture
revisit was triggered by an earlier Kafka test result. Camel remains the external confirmation.

If no candidate clears both margins, retain C only as a qualified fallback for S12. That allows fix
replay to test whether the frozen model reacts to real fixes, but it does not claim that method or AST
nodes carry predictive signal. Repair-direction wording still depends on S12's separate go or no-go
rule.

## Result

All 21 candidate runs (seven settings, seeds 42 to 44) finished without a failed run. The evaluator
read validation rows only.

| Setting | Validation seeds | Mean ROC-AUC | Gain over C | Gain over C_pr_node |
|---|---|---:|---:|---:|
| C | 42, 43, 44 | 0.743 | +0.000 | +0.003 |
| C_pr_node | 42, 43, 44 | 0.740 | -0.003 | +0.000 |
| C_arch_ast_mean_L2 | 42, 43, 44 | 0.736 | -0.008 | -0.004 |
| C_arch_ast_max_L2 | 42, 43, 44 | 0.736 | -0.007 | -0.004 |
| C_arch_both_L3 | 42, 43, 44 | 0.733 | -0.010 | -0.006 |
| C_arch_ast_mean_L3 | 42, 43, 44 | 0.745 | +0.002 | +0.005 |
| C_arch_ast_max_L3 | 42, 43, 44 | 0.745 | +0.001 | +0.005 |
| C_arch_no_ast_L2 | 42, 43, 44 | 0.755 | +0.012 | +0.015 |
| C_arch_no_ast_L3 | 42, 43, 44 | 0.750 | +0.007 | +0.010 |

No candidate beat both references by the required 0.02. `C_arch_no_ast_L2` was the highest candidate,
but the frozen rule does not select the highest row without the required margins. C is therefore the
qualified fallback for S12. Candidate seeds 45 and 46 are not run. This result does not establish
that C's method or AST nodes carry signal; S12's fix-replay test remains the separate go or no-go
test for repair-direction wording.

## Commands

On the department server, after the updated training files are present:

```text
python study/run_gnn.py --config S9 --settings C_arch_ast_mean_L2,C_arch_ast_max_L2,C_arch_both_L3,C_arch_ast_mean_L3,C_arch_ast_max_L3,C_arch_no_ast_L2,C_arch_no_ast_L3 --seeds 42-44
```

Copy the seven setting folders back to the laptop and run:

```text
python study/s11_architecture.py
```

The completed grid selected no setting, so the conditional seeds 45 and 46 are not required.

## Outputs and audit rules

The evaluator writes `study/outputs/s11_architecture/summary.md` and `summary.json`. It refuses a run
with the wrong drop groups, readout, AST pool, layer count, seed, deterministic flag, validation
cohort, labels, or graph-build provenance. A partial grid is pending, not a negative result.

The S12 plan names C as the qualified fallback. Its replay and localisation results are not mixed
with the original confirmatory S11 tables.
