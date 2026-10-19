# `Multi-Label-pipeline/` — risk-type labelling

Assigns fine-grained risk types to pull requests that are already known to be buggy, using active
learning to choose which ones to ask about and an LLM committee to answer.

**This is a separate entry point.** `run_pipeline.py` at the repository root does not invoke it. The
two share a CSV schema and nothing else.

**It cannot currently be run.** See [Blockers](#blockers) below.

## Where it plugs in

```
ML_Features_*  ──►  [enrichment]  ──►  ML_Label_Input_*  ──►  ML_Label_Input_*.csv
                                                                       │
                    ┌──────────────────────────────────────────────────┘
                    ▼
        ┌───►  uncertainty_selection  ──►  UncertainPoint/loop_N_selected.csv
        │                                              │
        │                                              ▼
        │                                   llm_oracle_labeling
        │                                              │
        │                              ┌───────────────┴───────────────┐
        │                              ▼                               ▼
        │                  AcceptedLabels/                  HumanEscalation/
        │                              │                     (write-only, lost)
        │                              ▼
        └────  extract_and_assign_labels  ──►  SamplingLoopData/loop_N_data/
```

Fifteen iterations. Each selects 25 pull requests, labels them, folds the accepted ones back into the
training set, and retrains the selector.

## The taxonomy

Five labels: `Bug Risk`, `Security Risk`, `Performance Risk`, `Maintainability Risk`, `Non-risky`.

They are mapped **by positional index** into `RISK_TYPE_LABELS`. Reordering that list silently
relabels the entire dataset, with no name lookup and no assertion. Issue 8 in
[KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

Note the misspelling `code_quality_or_maintenability` is baked into a column name.

## `uncertainty_selection/` — which PRs to ask about

Pool-based active learning with query-by-committee.

| Step | Implementation |
|---|---|
| Filter the pool | Keep only PRs with a non-null `szz_origin_issues` |
| Preprocess | Drop 12 configured columns, `log1p` then standardise 44 numeric ones, fit on train only |
| Committee | 20 bootstraps by 3 model types by 5 labels = 300 models per iteration |
| Uncertainty | Vote entropy plus prediction entropy, averaged. Per-PR score is the sum of the top 3 label entropies |
| Diversity | k-center-greedy over the 100 most uncertain, selecting 25 |

The three model types are XGBoost, L1 logistic regression and a linear SVM whose margins are squashed
to probabilities with the logistic function.

| File | Purpose |
|---|---|
| `run_selection.py` | Stage entry point |
| `config.py` | `SelectionConfig`, plus the label, drop and numeric column lists |
| `data.py` | Per-loop CSV loaders |
| `preprocess.py` | Feature and label split, scaling |
| `ensemble.py` | Bootstrap committee construction and training |
| `uncertainty.py` | Both entropy measures and per-PR aggregation |
| `diversity.py` | k-center-greedy |

The entropy mathematics and the k-center-greedy implementation are clean and correct, and are the
most directly reusable parts of this directory.

## `llm_oracle_labeling/` — how they get labelled

Three local models, queried independently, with a 2-of-3 consensus on the exact label set.

| | |
|---|---|
| **Models** | `gemma2:9b-8k`, `llama3.1:8b-8k`, `mistral:7b-8k` |
| **Serving** | Local Ollama at `http://localhost:11434/api/chat`. No cloud, no API keys |
| **Prompt** | Structured JSON spec with explicit decision rules and anti-hallucination constraints |
| **Parsing** | Three escalating JSON-repair attempts, then label canonicalisation and validation |

| File | Purpose |
|---|---|
| `pipeline.py` | Stage entry point. Holds the **live** `MODELS_CONFIG` |
| `prompt_builder.py` | System instruction spec and prompt assembly |
| `llm_client.py` | Ollama HTTP client |
| `response_handler.py` | JSON repair, canonicalisation, validation |
| `model_processor.py` | Runs one model over a batch, writes a per-model audit CSV |
| `consensus.py` | 2-of-3 majority vote on the exact label set |
| `merger.py` | Splits accepted from escalated |
| `analysis.py` | Oracle agreement statistics |

### The observation that matters most

**The oracle never sees the code.** The prompt is built from `szz_origin_issues`, the PR title and
the PR description. `cleaned_diff` is loaded into the PR dictionary and simply never inserted.

So the labels describe **what a later bug report said went wrong**, not what the change did. That is
a defensible definition, grounded in observed evidence rather than speculation, but it is not the
same target as "this change introduces a security-relevant defect". A model trained on code features
may be learning a different function from the one the labels describe.

Two consequences. Decide explicitly which target the project wants before generating labels at scale.
And measure issue-text-only classification first, because if risk types are inferable from issue text
alone that is a strong, cheap baseline that code features have to beat.

Giving the oracle the diff is a small change to `build_prompt()`, since the data is already loaded.

## Blockers

**No seed set.** Loop 1 reads `SamplingLoopData/loop_0_data/`. **No script in any branch, at any
commit, creates it.** There is no seed-selection or bootstrap step. It was made by hand and never
committed, and the loop cannot start without it. This is the real blocker.

**The enrichment is not on the branch tip.** The pipeline reads `ML_Label_Input_apache_flink.csv`,
and nothing here produces `ML_Label_Input_*`. The script that does, `prepare_labeling.py`, exists in
history and is recovered under [`recovered/attach_issue_ticket_features/`](../recovered/), unreviewed.

**Three output directories are never created.** `AcceptedLabels/`, `HumanEscalation/` and
`ModelIntermediateOutputs/{model}/` are written with a bare `to_csv`. On a clean checkout this raises
`FileNotFoundError`, which is swallowed and surfaces as a confusing crash one loop later. Issue 7.

**The `-8k` model tags are not stock Ollama tags.** They are custom 8K-context Modelfiles that must
already exist locally. Undocumented prerequisite.

## Design flaws to fix before reuse

**`Non-risky` is unreachable through the loop.** The pool is restricted to PRs that have SZZ origin
issues, while the oracle's rules forbid returning `Non-risky` when such issues exist. The class can
only ever enter through the hand-built seed, and its prevalence is frozen at iteration 0. Issue 10.

**Escalated PRs are permanently lost.** They are removed from the pool but never labelled and never
returned. `human_needed_*.csv` is write-only, read by nothing. The loop systematically discards
exactly its hardest and most informative examples. Issue 9.

**There is no evaluation of anything.** No metric, no held-out split, no baseline. Grepping the whole
directory for `f1_score`, `precision_score`, `hamming_loss` and similar returns zero matches. What is
measured is oracle agreement, not model accuracy. Building the labelled set is as far as this goes.

**Two conflicting `MODELS_CONFIG` constants.** The live one is in `pipeline.py`. The one in
`config.py` is unused and names different model tags, so reading `config.py` alone gives the wrong
answer about which models ran. Issue 20.

## A note on `uncertainty_selection/README.txt`

That file is inherited and **stale**. It documents a `labeled_test_data.csv` input that nothing in
the repository produces, and it names the output directory `UncertainPoints` (plural) while the code
actually writes to `UncertainPoint` (singular). It is kept because we mirror the source tree, but
this README supersedes it.

## Full detail

`docs/inherited/MULTI_LABEL_PIPELINE.md` covers all of this with file and line citations, including the full
technique inventory and a gap analysis for our project.
