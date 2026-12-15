# The Multi-Label Risk-Type Pipeline — Implementation & Techniques

> Companion to [PIPELINE.md](PIPELINE.md) and [FEATURE_EXTRACTION.md](FEATURE_EXTRACTION.md).
> Covers [Multi-Label-pipeline/](../../Multi-Label-pipeline/) — 1,864 lines across 22 files.
>
> This is **separate extra work** by the original team. Where the main pipeline predicts a binary
> buggy / non-buggy label, this one assigns **five risk types** using active learning with an LLM
> oracle. It is the closest existing analogue to fine-grained risk classification, so it is
> documented in full — including the parts that do not currently work.

---

## Contents

1. [Purpose & relation to the main pipeline](#1-purpose--relation-to-the-main-pipeline)
2. [Directory structure & file roles](#2-directory-structure--file-roles)
3. [Orchestration](#3-orchestration)
4. [The label taxonomy](#4-the-label-taxonomy)
5. [Active learning in detail](#5-active-learning-in-detail)
6. [The LLM oracle](#6-the-llm-oracle)
7. [Consensus & human-in-the-loop](#7-consensus--human-in-the-loop)
8. [Folding labels back in](#8-folding-labels-back-in)
9. [Evaluation — what exists and what doesn't](#9-evaluation--what-exists-and-what-doesnt)
10. [Techniques inventory](#10-techniques-inventory)
11. [Discrepancies & known gaps](#11-discrepancies--known-gaps)
12. [Gap analysis for our project](#12-gap-analysis-for-our-project)

---

## 1. Purpose & relation to the main pipeline

The goal: instead of "will this PR turn out to be buggy?", answer "**what kind of risk** does this
PR carry?" — across five classes, with multiple classes allowed per PR.

Labels do not exist for that task, and hand-labelling thousands of PRs is infeasible. The design
response is **active learning with an LLM oracle**: train a committee on a small labelled seed,
find the PRs the committee is most uncertain about, ask three local LLMs to label just those, keep
only the labels the models agree on, add them to the training set, repeat.

**Architecturally it is disjoint from the main pipeline.** It contains no `pymongo`, imports nothing
from the parent project, and reads and writes only CSV files. The coupling is by *schema*, not by
code: its expected columns mirror what
[comprehensive_feature_extractor.py](../../FeatureExtraction/comprehensive_feature_extractor.py)
produces. Its own [requirements.txt](../../Multi-Label-pipeline/requirements.txt) lists just pandas,
numpy, requests, scikit-learn, scipy, xgboost, tqdm.

No data artefacts are committed — the repo's `.gitignore` excludes `*.csv` and `*.ipynb`, so every
input, intermediate, and output file is runtime-only.

---

## 2. Directory structure & file roles

```
Multi-Label-pipeline/
├── run_pipeline.py                  (66)   top-level loop; all config hardcoded
├── extract_and_assign_labels.py     (100)  accepted labels → next loop's training CSV
├── requirements.txt                 (7)
│
├── uncertainty_selection/                  which PRs to ask about
│   ├── README.txt                          stale: documents a test CSV nothing produces
│   ├── config.py                    (113)  label/drop/numeric column lists + SelectionConfig
│   ├── data.py                      (70)   per-loop CSV loaders
│   ├── preprocess.py                (90)   feature/label split, log1p + StandardScaler
│   ├── ensemble.py                  (162)  bootstrap committee construction & training
│   ├── uncertainty.py               (106)  voting entropy, prediction entropy, per-PR score
│   ├── diversity.py                 (55)   k-center-greedy subset selection
│   └── run_selection.py             (179)  stage entry point
│
└── llm_oracle_labeling/                    how those PRs get labelled
    ├── __init__.py                  (10)   re-exports the public surface
    ├── config.py                    (45)   labels, thresholds, Ollama URL, file patterns
    ├── data_loader.py               (53)   CSV load, PR lookup, save
    ├── prompt_builder.py            (155)  SYSTEM_INSTRUCTIONS spec + build_prompt()
    ├── llm_client.py                (63)   Ollama HTTP client + 3 model wrappers
    ├── response_handler.py          (91)   JSON repair, label normalisation, validation
    ├── model_processor.py           (94)   run one model over the batch
    ├── consensus.py                 (33)   majority-vote agreement
    ├── merger.py                    (103)  merge 3 models, split accepted / escalated
    ├── analysis.py                  (102)  oracle-agreement statistics
    └── pipeline.py                  (154)  stage entry point
```

Runtime directories created on the fly: `SamplingLoopData/loop_N_data/`, `UncertainPoint/`,
`AcceptedLabels/`, `HumanEscalation/`, `ModelIntermediateOutputs/{model}/`.

---

## 3. Orchestration

[run_pipeline.py](../../Multi-Label-pipeline/run_pipeline.py) — **no CLI at all**. Everything is
hardcoded in `main()`:

```python
num_of_loops   = 15
ml_features_csv = 'ML_Label_Input_apache_flink.csv'   # Apache Flink only
uncertain_output_dir = Path("UncertainPoint")
max_items = None                                       # cap for testing
```

`loop_number` starts at 1 and runs while `loop_number < 1 + 15` — **exactly 15 iterations**.

Per iteration, four stages:

| # | Call | Entry point | Purpose |
|---|---|---|---|
| 1 | `run_uncertainty_selection(...)` | [run_selection.py:31](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L31) | Pick 25 uncertain + diverse PRs |
| 2 | `run_labeling_pipeline(...)` | [pipeline.py:30](../../Multi-Label-pipeline/llm_oracle_labeling/pipeline.py#L30) | Query 3 LLMs, apply consensus |
| 3 | `analyze_labeling_quality(...)` | [analysis.py:7](../../Multi-Label-pipeline/llm_oracle_labeling/analysis.py#L7) | Print agreement statistics |
| 4 | `extract_and_assign_labels(...)` | [extract_and_assign_labels.py:7](../../Multi-Label-pipeline/extract_and_assign_labels.py#L7) | Write next loop's training CSV |

**The error handling is asymmetric and load-bearing.** Stages 2–4 sit inside a `try/except` that
catches `FileNotFoundError` and bare `Exception`, prints a traceback, and **still advances the loop
counter** ([:35-62](../../Multi-Label-pipeline/run_pipeline.py#L35-L62)). Stage 1 sits **outside** it.
So:

- A failure in selection (e.g. a missing seed file) kills the entire 15-loop run immediately.
- A failure in labelling is swallowed. The loop advances without producing
  `accepted_labels_{n}.csv`, so the next iteration's `labeled_train_data.csv` is missing — and stage
  1 of the *following* loop raises `FileNotFoundError`, which is fatal because it is outside the
  guard. The net effect is a delayed, confusing crash one iteration after the real fault.

A leftover commented-out `extract_and_assign_labels(loop_number)` sits at
[:32](../../Multi-Label-pipeline/run_pipeline.py#L32), immediately above the live call at
[:48](../../Multi-Label-pipeline/run_pipeline.py#L48) — residue of an incomplete edit.

---

## 4. The label taxonomy

Canonical definition — [llm_oracle_labeling/config.py:4-10](../../Multi-Label-pipeline/llm_oracle_labeling/config.py#L4-L10):

```python
RISK_TYPE_LABELS = ['Bug Risk', 'Security Risk', 'Performance Risk',
                    'Maintainability Risk', 'Non-risky']
```

Full definitions live in `SYSTEM_INSTRUCTIONS["risk_type_labels"]`
([prompt_builder.py:55-75](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L55-L75)):

| Label | Definition (as given to the LLM) |
|---|---|
| **Bug Risk** | Observable functional or logical failures: incorrect behaviour, wrong outputs, crashes, exceptions, test failures, deadlocks, race conditions, broken features |
| **Security Risk** | Observable failures tied to vulnerabilities: authentication flaws, authorisation bypasses, data leaks, privilege escalation, policy violations |
| **Performance Risk** | Observable performance degradation: latency, resource exhaustion, throughput reduction, scalability regressions |
| **Maintainability Risk** | Failures caused by design or maintainability problems that *later* resulted in regressions, fragile behaviour, or difficulty fixing bugs |
| **Non-risky** | No SZZ origin issues and no observable failures attributed to the PR |

**Multi-label, not multi-class.** `label_selection_rules`
([:85-90](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L85-L90)) permits multiple
simultaneous labels "ONLY if the failures are independent and observable", and instructs the model
to pick only the primary symptom when one risk is downstream of another. `Non-risky` is mutually
exclusive with everything else, enforced both in the prompt and in code
([response_handler.py:55-91](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py#L55-L91)).

Note the definitions are **symptom-level and retrospective**: risk is defined as failures *already
observed* in SZZ-linked follow-up issues, not as properties of the code change. That is a
deliberate anti-hallucination stance, and it shapes everything — see
[§12](#12-gap-analysis-for-our-project).

### The taxonomy is duplicated in three places

Kept in sync **by hand**, with no shared constant:

| Site | Form |
|---|---|
| [llm_oracle_labeling/config.py:4](../../Multi-Label-pipeline/llm_oracle_labeling/config.py#L4) | Display names: `'Bug Risk'`, `'Security Risk'`, … |
| [uncertainty_selection/config.py:8-14](../../Multi-Label-pipeline/uncertainty_selection/config.py#L8-L14) | Column names: `bug`, `security`, `performance`, `code_quality_or_maintenability`, `non_risky` |
| [extract_and_assign_labels.py:63-91](../../Multi-Label-pipeline/extract_and_assign_labels.py#L63-L91) | The mapping between them — by **positional index** into `RISK_TYPE_LABELS` |

The third is the fragile one: it maps `RISK_TYPE_LABELS[0]` → `bug`, `[1]` → `security`, `[2]` →
`performance`, `[3]` → `code_quality_or_maintenability`, `[4]` → `non_risky`. **Reordering
`RISK_TYPE_LABELS` would silently relabel the entire dataset** — no name lookup, no assertion.
(Note also the misspelling `maintenability` is baked into the column name.)

---

## 5. Active learning in detail

Orchestrated by `run_uncertainty_selection()`
([run_selection.py:31-178](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L31-L178)).

### 5.1 Data layout and the missing seed

Per-loop directories `SamplingLoopData/loop_N_data/` holding `labeled_train_data.csv` and
`unlabeled_data.csv` ([data.py](../../Multi-Label-pipeline/uncertainty_selection/data.py)).

Loop 1 reads `loop_0_data/`. **No script in the repository creates `loop_0_data/`.** There is no
seed-selection, bootstrapping, or random-sampling step — the initial labelled set must be supplied
by hand before anything can run. This is the first hard blocker on reproducing the experiment.

Training data accumulates: each loop concatenates the labelled CSVs from loops `0 … n-1`
([:91-97](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L91-L97)).

### 5.2 Candidate pool restriction

Before scoring, the pool is filtered to PRs that have SZZ-traced follow-up issues
([:80-88](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L80-L88)):

```python
pr_with_szz = szz_origin_check.loc[~szz_origin_check["szz_origin_issues"].isna(), "pr_number"]
unlabeled  = unlabeled[unlabeled["pr_number"].isin(pr_with_szz)]
```

Only PRs with at least one SZZ origin issue are ever candidates. This has a serious consequence for
class coverage — see [§11](#11-discrepancies--known-gaps).

### 5.3 Preprocessing

[preprocess.py](../../Multi-Label-pipeline/uncertainty_selection/preprocess.py):

- `drop_columns_safe()` removes the 12 configured drop columns — 4 categorical `linked_issue_*`
  fields, 7 `linked_issue_*` boolean/count fields, and `pr_number`. Missing names are ignored.
- Feature columns are then **inferred as "everything left that is not a label"**
  ([:43](../../Multi-Label-pipeline/uncertainty_selection/preprocess.py#L43)).
- `log1p_and_standardize_numeric()` applies `log1p` then `StandardScaler` (fit on train only) to the
  **44** names in `DEFAULT_NUMERIC_COLS` — intersected with columns actually present.

Two problems follow from that combination, both silent:

1. **Stale column names.** `DEFAULT_NUMERIC_COLS` lists `author_avg_pr_size`,
   `author_total_buggy_prs` and `author_total_prs_in_project`
   ([config.py:37-43](../../Multi-Label-pipeline/uncertainty_selection/config.py#L37-L43)) — the
   **pre-rename** feature names. The current extractor emits `author_prior_avg_pr_size`,
   `author_prior_buggy_prs`, `author_prior_prs_in_project` (its own comments say "Renamed from…").
   Because the numeric list is intersected with present columns, the three stale names are quietly
   skipped, while the three real `author_prior_*` columns **still become features via the
   infer-everything rule — just never log-transformed or standardised**. Raw unscaled counts
   alongside standardised ones will distort the L1-penalised logistic regression and the
   distance-based diversity step in particular.
2. **Free-text columns are not dropped.** `pr_title`, `pr_description`, `cleaned_diff`,
   `szz_origin_issues` and the hashed `author_login` are not in the drop list, so they would be
   inferred as features and break `.fit()`, which requires numeric input. The input CSV must
   therefore have been hand-trimmed before use — which is consistent with `ML_Label_Input_*` being a
   manually prepared collection ([§11](#11-discrepancies--known-gaps)).

### 5.4 The committee

[ensemble.py](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py) — **binary relevance**, one
independent set of classifiers per label, hand-rolled rather than via an sklearn multi-output
wrapper.

- `create_bootstrap_samples()` ([:21](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py#L21))
  draws **20** bootstrap resamples with replacement, `random_state=i` per set, stratified on
  `y.iloc[:, 0]` — i.e. **only the first label (`bug`)**. The other four labels are not stratified,
  so a rare class such as `security` can be absent from a resample. `train_all_models()` raises
  `ValueError` if a label is not binary within a bootstrap
  ([:110-114](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py#L110-L114)) — so a resample
  that happens to contain zero positives for a rare label **crashes the run** rather than skipping.
- Three model families per (bootstrap, label):

| Model | Configuration |
|---|---|
| `XGBClassifier` | `n_estimators=300, max_depth=4, learning_rate=0.1, subsample=0.8, colsample_bytree=0.8, objective=binary:logistic, random_state=42`, plus per-label `scale_pos_weight = neg/pos` |
| `LogisticRegression` | `C=0.1, penalty='l1', solver='liblinear', max_iter=1000` |
| `LinearSVC` | `C=0.001, loss='squared_hinge', dual=False, max_iter=5000` |

**Committee size: 20 × 3 = 60 members per label; 5 labels ⇒ 300 models trained per iteration; ~4,500
across a full 15-loop run.** Deliberate diversity — a boosted tree, a sparse linear model, and a
margin model disagree in different ways, which is what makes vote-based uncertainty informative.

### 5.5 Uncertainty scoring

[uncertainty.py](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py) — this is
**query-by-committee with entropy**, not margin or least-confidence sampling.

**Voting entropy** ([:12](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L12)) — binary
Shannon entropy of the committee's *hard* votes. With `p` = fraction of the 60 members predicting
positive:

```
H_vote = −(p·log₂p + (1−p)·log₂(1−p))
```

Zero when unanimous, 1.0 at a 30–30 split. Values where `p ∈ {0, 1}` are masked to 0 to avoid
`log(0)`.

**Prediction entropy** ([:41](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L41)) —
the same formula applied to the committee's *mean predicted probability*. `predict_proba` for
XGBoost and logistic regression; `expit(decision_function(·))` for `LinearSVC`, which has no native
probability output — a sigmoid squash of the margin, not a calibrated probability, so the SVM's
contribution is a monotone transform of distance-to-hyperplane rather than a true likelihood.

The two capture different things: voting entropy measures *disagreement between models*, prediction
entropy measures *confidence within models*. A committee can be unanimous yet uncertain (all
members output ≈0.5 → `H_vote = 0`, `H_pred ≈ 1`), or split yet individually confident. Averaging
them ([:86](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L86)) covers both failure
modes.

**Per-PR score** ([:93](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L93)) — the
**sum of the top-3 label entropies** for that PR, via `np.partition`. Summing the top-k rather than
all 5 avoids letting three confidently-predicted labels dilute genuine uncertainty on two.

### 5.6 Diversity

Pure uncertainty sampling tends to pick 25 near-identical PRs from one confusing region. So:

1. Take the **top 100** PRs by uncertainty score
   ([:142](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L142)).
2. Run **k-center-greedy** (Core-Set / farthest-point) over that pool in standardised feature space
   to choose **25** ([diversity.py:9](../../Multi-Label-pipeline/uncertainty_selection/diversity.py#L9)):
   start from one random point, then repeatedly add the candidate whose minimum distance to the
   already-selected set is largest, updating `min_d` with `np.minimum` each round. Euclidean metric.

Seeded with `random_state=42` from `SelectionConfig`
([:105](../../Multi-Label-pipeline/uncertainty_selection/config.py#L105)), passed through at
[:150](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L150) — **the same seed every
loop**. Since the candidate pool changes each iteration the starting point is not literally the same
PR, but the run is fully deterministic and unseeded variance is never explored.

### 5.7 Batch, iterations, bookkeeping

- **Batch size 25** per iteration, from a pool of 100, so at most 375 PRs get oracle-labelled across
  the whole run.
- **Fixed 15 iterations. No early stopping** — no uncertainty threshold, no convergence check, no
  performance plateau test.
- Selected PRs are removed from the pool and the remainder written as the next loop's
  `unlabeled_data.csv`
  ([:160-170](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L160-L170)), so nothing
  is re-selected. **This is also where escalated PRs are lost** —
  see [§7](#7-consensus--human-in-the-loop).

---

## 6. The LLM oracle

### 6.1 Three local models, no cloud, no keys

[llm_client.py](../../Multi-Label-pipeline/llm_oracle_labeling/llm_client.py) posts to a **local Ollama
server**, `http://localhost:11434/api/chat`
([config.py:29](../../Multi-Label-pipeline/llm_oracle_labeling/config.py#L29)):

| Wrapper | Model tag |
|---|---|
| `query_gemma` | `gemma2:9b-8k` |
| `query_llama` | `llama3.1:8b-8k` |
| `query_mistral` | `mistral:7b-8k` |

The `-8k` suffixes indicate custom Ollama models with an extended 8 K context — these are **not
stock tags** and must exist in the local Ollama registry, which is an undocumented setup
prerequisite.

Request: `temperature 0.1`, `format: "json"` (Ollama's constrained JSON mode), `stream: False`,
180 s timeout. No API keys anywhere; nothing in the sub-pipeline references one. Rate limiting is a
flat `time.sleep(0.5)` between requests
([model_processor.py:79](../../Multi-Label-pipeline/llm_oracle_labeling/model_processor.py#L79)); no
retry or backoff.

Models run **sequentially over the whole batch** — all 25 PRs through Gemma, then all through Llama,
then Mistral ([pipeline.py:122-126](../../Multi-Label-pipeline/llm_oracle_labeling/pipeline.py#L122-L126)).
Each writes its own `ModelIntermediateOutputs/{model}/{model}_predictions_{loop}.csv`, which makes
per-model behaviour auditable after the fact.

### 6.2 Prompt construction

**System message** = `json.dumps(SYSTEM_INSTRUCTIONS, indent=2)`
([llm_client.py:12-13](../../Multi-Label-pipeline/llm_oracle_labeling/llm_client.py#L12-L13)) — the
whole spec is serialised JSON rather than prose. Contents
([prompt_builder.py:5-104](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L5-L104)):

| Section | Content |
|---|---|
| `task` | Determine symptom-level risk types from SZZ-linked origin issues |
| `expected_output_schema` | `risk_type_labels[]` + `explanations[{label, confidence, rationale}]`, with an explicit note that `confidence` must be numeric, not a string |
| `core_principle` | Base all decisions on empirically observed failures; do not speculate |
| `context_definition` | Explains what a PR is, what SZZ origin issues are, and that risk means *real observed* failures only |
| `risk_type_labels` | The five definitions in [§4](#4-the-label-taxonomy) |
| `mandatory_decision_process` | 5 steps: check whether SZZ issues exist → if none, return `['Non-risky']` → if any, assign ≥1 real risk label → identify each issue's primary symptom → map to the most direct label |
| `label_selection_rules` | Never `Non-risky` when SZZ issues exist; `Performance Risk` only on explicit latency/throughput/memory/CPU/scalability evidence; multiple labels only for independent failures; primary symptom only |
| `anti_hallucination_rules` | Do not invent failure types, do not infer intent, do not use "might/could/possibly/likely" |
| `evidence_requirement` | Every label must cite concrete failure evidence from the origin issues |

**User message** = `build_prompt(pr)`
([:107-155](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L107-L155)) — a JSON object
with `szz_origin_issues` (each issue reduced to `issue_key`, `key`, `title`, `summary`,
`description`, `priority`) and `risky_pull_request_details` (`pr_title`, `pr_description` only).
Capped at `MAX_PROMPT_CHARS = 80000`.

> **The oracle never sees the code.** `data_loader.py` loads `cleaned_diff` into the PR dict
> ([:45](../../Multi-Label-pipeline/llm_oracle_labeling/data_loader.py#L45)) and `config.py` even
> defines `MAX_DIFF_CHARS = 10000` for it — but `build_prompt()` never reads it. Risk types are
> assigned from the PR title, the PR description, and the linked issue text. Nothing else.
>
> Note also the truncation guard is ineffective: when the prompt exceeds 80 K chars it **adds** a
> `truncation_notice` key and re-serialises, making the payload *longer*. Nothing is actually cut.

### 6.3 Response handling

[response_handler.py](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py) — defensive,
in three escalating attempts:

1. `parse_llm_json()` ([:6](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py#L6)):
   raw `json.loads` → strip ``` fences → slice between the first `{` and last `}`. Raises
   `ValueError` if all three fail.
2. `normalize_labels()` ([:39](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py#L39)):
   case-insensitive canonicalisation against `RISK_TYPE_LABELS`.
3. `validate_llm_response()` ([:55](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py#L55)):
   accepts `labels` as an alias for `risk_type_labels`; drops unknown labels with a warning; if
   `Non-risky` co-occurs with other labels, keeps only `Non-risky`. String confidences are coerced
   to float in [model_processor.py:29-35](../../Multi-Label-pipeline/llm_oracle_labeling/model_processor.py#L29-L35).

Per-PR failures are recorded as `success=False, error=str(e)`
([model_processor.py:18-61](../../Multi-Label-pipeline/llm_oracle_labeling/model_processor.py#L18-L61))
and **never retried** — a single transient timeout permanently costs that model's vote on that PR,
which can drop the PR below the consensus threshold.

---

## 7. Consensus & human-in-the-loop

`responses_agree()` ([consensus.py:6](../../Multi-Label-pipeline/llm_oracle_labeling/consensus.py#L6)):

1. Discard responses carrying an `error`.
2. If fewer than `CONSENSUS_THRESHOLD = 2` valid responses remain, no consensus.
3. Normalise each response's labels to a tuple and count identical tuples.
4. Take the most common tuple; accept if its count ≥ 2.

Agreement is on the **exact label set**, not per-label. `['Bug Risk']` and
`['Bug Risk', 'Performance Risk']` do not agree at all — a deliberately strict rule that trades
recall for precision. With 5 labels there are many possible sets, so the achievable consensus rate
is bounded well below what per-label voting would give.

`merge_model_results_and_apply_consensus()`
([merger.py:10](../../Multi-Label-pipeline/llm_oracle_labeling/merger.py#L10)) writes one row per PR
with `pr_number`, `accepted`, `vote_count`, `agreed_labels` (semicolon-joined), a
`model_responses_summary` JSON blob, and — for accepted rows — an `explanations` dict keyed by label,
taken from the **first** winning response only (the others' rationales are discarded).

Output split:

| Directory | File | Consumed by |
|---|---|---|
| `AcceptedLabels/` | `accepted_labels_{loop}.csv` | `extract_and_assign_labels.py` ✅ |
| `HumanEscalation/` | `human_needed_{loop}.csv` | **nothing** ❌ |
| `ModelIntermediateOutputs/{model}/` | `{model}_predictions_{loop}.csv` | nothing (audit trail) |

> ### ⚠️ Escalated PRs are silently dropped from the dataset
>
> The human-in-the-loop step is a dead end in code. `human_needed_{loop}.csv` is written, and the
> only reference to it anywhere else is a printed suggestion in
> [analysis.py:91](../../Multi-Label-pipeline/llm_oracle_labeling/analysis.py#L91) ("Process
> human_needed.csv through manual labeling"). No script reads it back.
>
> Worse, those PRs are **also gone from the unlabelled pool**: stage 1 removes *all 25* selected PRs
> from the pool ([run_selection.py:161](../../Multi-Label-pipeline/uncertainty_selection/run_selection.py#L161)),
> while stage 4 adds back only the *accepted* ones
> ([extract_and_assign_labels.py:53-57](../../Multi-Label-pipeline/extract_and_assign_labels.py#L53-L57)).
> So every non-consensus PR is neither labelled nor available for future selection — it is
> permanently lost from the loop.
>
> Since these are by construction the PRs the models found *hardest*, the active-learning loop
> systematically discards its most informative examples. Whatever the consensus failure rate is,
> that fraction of the oracle budget is spent and thrown away each iteration.

---

## 8. Folding labels back in

[extract_and_assign_labels.py](../../Multi-Label-pipeline/extract_and_assign_labels.py):

1. Read `AcceptedLabels/accepted_labels_{n}.csv`, keeping `pr_number` and `agreed_labels`.
2. Read `SamplingLoopData/loop_{n-1}_data/unlabeled_data.csv` — the pool *before* removal, so the
   selected rows with their full feature vectors are still present.
3. Inner-join on `pr_number`, then `assert len(joined) == len(accepted)` — a hard crash if any
   accepted PR is missing from that pool.
4. Initialise the five label columns to 0 and set each to 1 by splitting `agreed_labels` on `;` and
   matching against `RISK_TYPE_LABELS` **by positional index**
   ([:78-91](../../Multi-Label-pipeline/extract_and_assign_labels.py#L78-L91)).
5. Write `SamplingLoopData/loop_{n}_data/labeled_train_data.csv`.

`non_risky` is not derived defensively — it is set to 1 only when the oracle explicitly returned
`Non-risky`, matching the prompt's exclusivity rule. The docstring's description ("1 if all risky
categories are 0") describes the intent, and the two coincide only because the prompt and
`validate_llm_response()` both enforce exclusivity. If either changed, the column would disagree
with its documented meaning.

---

## 9. Evaluation — what exists and what doesn't

**There is no predictive evaluation of the classifier anywhere in this sub-pipeline.** Verified by
grep across the whole directory for `f1_score`, `precision_score`, `recall_score`, `hamming_loss`,
`classification_report`, `accuracy_score`, `roc_auc` — **zero matches**.

There is also no held-out test set in use. All test-set plumbing is commented-out dead code:
`split_features_labels()` still type-hints a 5-tuple `(X_train, y_train, X_test, y_test,
X_unlabeled)` but returns 3 values
([preprocess.py:22-54](../../Multi-Label-pipeline/uncertainty_selection/preprocess.py#L22-L54)), and
`data.py`'s `load_loop_data()` is fully commented out
([:47-71](../../Multi-Label-pipeline/uncertainty_selection/data.py#L47-L71)).

What *is* measured is **oracle agreement**, not model accuracy —
`analyze_labeling_quality()` ([analysis.py:7](../../Multi-Label-pipeline/llm_oracle_labeling/analysis.py#L7)):

- Consensus rate (accepted ÷ total).
- Vote-count breakdown (3/3 versus 2/3 agreement).
- Per-label distribution among accepted PRs.
- Confidence statistics from the LLMs' **self-reported** `confidence` fields — mean, median, min,
  max, and a count below 0.7. Self-reported LLM confidence is not calibrated and should not be read
  as label reliability.
- Hardcoded textual recommendations (e.g. "Consider lowering consensus threshold").

The committee is therefore only ever used as an *acquisition function*. Nothing in this
sub-pipeline trains or evaluates a deliverable risk-type classifier — building the labelled dataset
is as far as it goes.

---

## 10. Techniques inventory

| Technique | Where |
|---|---|
| Pool-based active learning | [run_pipeline.py](../../Multi-Label-pipeline/run_pipeline.py) loop |
| Query-by-committee (QBC) | [ensemble.py](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py) + [uncertainty.py](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py) |
| Bootstrap ensembling (bagging), 20 resamples | `create_bootstrap_samples` [:21](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py#L21) |
| Heterogeneous ensemble (tree + L1 linear + margin) | `create_bootstrap_classifiers` [:45](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py#L45) |
| Binary relevance for multi-label | per-label loops throughout `ensemble.py` |
| Class-imbalance handling (`scale_pos_weight`) | [:119](../../Multi-Label-pipeline/uncertainty_selection/ensemble.py#L119) |
| Vote-entropy uncertainty | `calculate_voting_entropy` [:12](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L12) |
| Prediction-entropy uncertainty | `calculate_prediction_entropy` [:41](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L41) |
| Margin→probability squashing for SVM | `expit(decision_function)` [:64](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L64) |
| Top-k label aggregation to a per-PR score | `pr_uncertainty_score` [:93](../../Multi-Label-pipeline/uncertainty_selection/uncertainty.py#L93) |
| Core-Set / k-center-greedy diversity | `k_center_greedy_from_uncertain` [:9](../../Multi-Label-pipeline/uncertainty_selection/diversity.py#L9) |
| `log1p` + standardisation | `log1p_and_standardize_numeric` [:57](../../Multi-Label-pipeline/uncertainty_selection/preprocess.py#L57) |
| LLM-as-oracle / -annotator | [llm_oracle_labeling/](../../Multi-Label-pipeline/llm_oracle_labeling/) |
| Local model serving (Ollama), constrained JSON output | [llm_client.py](../../Multi-Label-pipeline/llm_oracle_labeling/llm_client.py) |
| Structured prompt spec + anti-hallucination rules | [prompt_builder.py](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py) |
| Multi-model majority-vote consensus (2 of 3) | [consensus.py](../../Multi-Label-pipeline/llm_oracle_labeling/consensus.py) |
| Human-in-the-loop escalation | [merger.py](../../Multi-Label-pipeline/llm_oracle_labeling/merger.py) — write-only, see [§7](#7-consensus--human-in-the-loop) |
| JSON repair for LLM output | `parse_llm_json` [:6](../../Multi-Label-pipeline/llm_oracle_labeling/response_handler.py#L6) |

The technique selection is sound and matches current active-learning practice. The entropy and
k-center-greedy implementations are clean and correct. The weaknesses are in plumbing and data
provenance, not in method choice.

---

## 11. Discrepancies & known gaps

### Blocking — the sub-pipeline cannot be re-run from the branch tip

| Gap | Detail |
|---|---|
| **The enrichment step is not on the branch tip** | The pipeline reads `ML_Label_Input_apache_flink.csv`. Nothing on the `DataCollection` tip produces an `ML_Label_Input_*` collection; the main pipeline only ever creates `Issues_*`, `PRs_*`, `Buggy_PRs_*`, `NonBuggy_PRs_*`, `Features_*`, `ML_Features_*`. **The script that does produce it exists in history** — see the correction below |
| **No seed set** | `SamplingLoopData/loop_0_data/` must be created by hand ([§5.1](#51-data-layout-and-the-missing-seed)). This one really is missing: no script in any branch, at any commit, creates it |

> **Correction, 2026-09-06.** An earlier version of this section claimed that `szz_origin_issues` was
> "produced by nothing" and called reconstructing it the single largest piece of missing work. **That
> was wrong.** `attach_issue_ticket_features/prepare_labeling.py` exists at commit `f90b51d` and does
> exactly this join. Its `build_szz_origin_mapping()` walks
> `PR → Buggy_PRs.bug_introducing_commit → SZZ.issue_key → Issues`, attaches a Jira URL, extracts
> comments from `raw_data`, and writes `szz_origin_issues` into a destination collection.
>
> The error came from grepping the working tree rather than the history. The file was deleted from
> the `DataCollection` tip, not never written. It is recovered in
> [`recovered/attach_issue_ticket_features/`](../../recovered/attach_issue_ticket_features/), unreviewed
> and not wired in.
>
> What remains true is that the enrichment is not runnable *as the branch stands*, and that the
> companion exporter `tools/export_collection_to_csv_flatten.py` has a real defect: for PRs with no
> SZZ issues it emits `szz_issues_json` rather than `szz_origin_issues`, so the column is simply
> absent for those rows and the downstream `.isna()` filter works by accident.

The genuinely blocking gap is therefore the **seed set**, not the enrichment.

### Design flaws

| Flaw | Effect |
|---|---|
| **`Non-risky` is unreachable through the loop** | The candidate pool is restricted to PRs *with* SZZ origin issues ([§5.2](#52-candidate-pool-restriction)), while the oracle's rules forbid returning `Non-risky` when such issues exist ([§4](#4-the-label-taxonomy)). The class can therefore only enter via the hand-built seed set, and its prevalence is fixed at iteration 0 — the loop can never add a negative example |
| **Escalated PRs are permanently lost** | Removed from the pool but never labelled or returned ([§7](#7-consensus--human-in-the-loop)). The loop discards exactly its hardest, most informative examples |
| **Taxonomy mapped by positional index** | Reordering `RISK_TYPE_LABELS` silently relabels everything ([§4](#the-taxonomy-is-duplicated-in-three-places)) |
| **Stale numeric column names** | Three `author_*` features pass through unscaled while their renamed originals are skipped ([§5.3](#53-preprocessing)) |
| **Stratification on one label only** | Rare labels can vanish from a bootstrap, and `train_all_models` then **raises** rather than skipping ([§5.4](#54-the-committee)) |
| **No early stopping** | Always 15 iterations regardless of convergence ([§5.7](#57-batch-iterations-bookkeeping)) |
| **Ineffective truncation guard** | Over-long prompts get *longer*, not shorter ([§6.2](#62-prompt-construction)) |
| **No retry on LLM failure** | One transient timeout can cost a PR its consensus ([§6.3](#63-response-handling)) |
| **Error-handling asymmetry** | Selection failures are fatal; labelling failures cause a delayed crash one loop later ([§3](#3-orchestration)) |

### Dead and inconsistent code

| Item | Detail |
|---|---|
| **Two `MODELS_CONFIG` constants** | The live one is [pipeline.py:23-27](../../Multi-Label-pipeline/llm_oracle_labeling/pipeline.py#L23-L27) (name + function). The one in [config.py:32-36](../../Multi-Label-pipeline/llm_oracle_labeling/config.py#L32-L36) is unused **and** its tags disagree with what actually runs — `gemma2:9b`, `llama3.1:8b`, `mistral:7b-instruct` versus the real `gemma2:9b-8k`, `llama3.1:8b-8k`, `mistral:7b-8k`. Reading config.py alone gives the wrong answer about which models were used |
| Six dead config constants | `MAX_ITEMS`, `FLUSH_EVERY`, `LLM_TIMEOUT`, `MAX_DIFF_CHARS`, `MAX_COMMENTS_PER_ISSUE`, `MAX_COMMENT_CHARS` — defined, never referenced ([config.py:13-26](../../Multi-Label-pipeline/llm_oracle_labeling/config.py#L13-L26)) |
| Stale type hint | `split_features_labels` hints a 5-tuple, returns 3 |
| Stale README | `uncertainty_selection/README.txt` documents a `labeled_test_data.csv` input nothing produces |
| Unused import | `import argparse` in `run_selection.py` with no parser and no `__main__` |
| Commented-out duplicate call | [run_pipeline.py:32](../../Multi-Label-pipeline/run_pipeline.py#L32) |
| Hardcoded single project | `ML_Label_Input_apache_flink.csv` — Flink only, no CLI |
| Undocumented model prerequisite | The `-8k` Ollama tags must pre-exist locally |

### What is solid

Worth stating, since the list above is long: the entropy mathematics, the k-center-greedy
implementation, the JSON-repair and consensus logic, and the per-model audit trail are all clean and
correct. `requirements.txt` is accurate and minimal. The problems are in data provenance, loop
bookkeeping, and dead configuration — not in the core method.

---

## 12. Gap analysis for our project

### Reusable as-is

- **The taxonomy.** Five risk types with written definitions and decision rules — a reasonable
  starting point, though `Maintainability Risk` is defined circularly ("problems that later resulted
  in regressions"), which makes it hard to distinguish from `Bug Risk` on evidence alone. Expect it
  to be the hardest class.
- **The active-learning machinery.** `uncertainty.py` and `diversity.py` are correct, self-contained,
  and dependency-light. They can be lifted with minimal change.
- **The oracle scaffolding.** Structured JSON prompt spec, defensive parsing, multi-model consensus,
  per-model audit CSVs. The prompt-engineering discipline in particular (explicit decision process,
  anti-hallucination rules, evidence requirement) is worth keeping.

### Must be rebuilt

- **The input data path** — the `szz_origin_issues` enrichment and the `ML_Label_Input_*` collection.
  Less work than it first appeared: the join is already written and recovered, so this is a review
  and a re-run rather than a rebuild ([§11](#blocking--the-sub-pipeline-cannot-be-re-run-from-the-branch-tip)).
- **The seed set**, with deliberate `Non-risky` representation.
- **Evaluation** — no metric, no split, no baseline exists ([§9](#9-evaluation--what-exists-and-what-doesnt)).
- **The escalation return path**, so hard PRs are not discarded ([§7](#7-consensus--human-in-the-loop)).
- **Class construction**, so `Non-risky` is reachable.

### The observation that matters most for us

**The oracle assigns risk types while never seeing the code change.** It reads the PR title, the PR
description, and the text of linked issues
([§6.2](#62-prompt-construction)) — and it classifies risk by *what symptom the follow-up bug report
described*, not by *what the change did*.

That has two consequences worth being explicit about:

1. **The labels are symptom labels, not code-risk labels.** A PR is `Security Risk` because a later
   Jira issue described an authorisation bypass. This is a defensible definition — it is grounded in
   observed evidence rather than speculation — but it is not the same target as "this change
   introduces a security-relevant defect", and a code-feature model may be learning a different
   function than the labels describe. Worth deciding explicitly which target the project wants
   before generating labels at scale.
2. **It leaves an obvious gap for our contribution.** If risk types are inferable from issue text
   alone, that is a strong baseline to beat — and a cheap one. Before investing in AST or
   code-embedding features, it is worth measuring how far issue-text-only classification gets,
   including the five keyword-based `linked_issue_*` severity features the main extractor already
   produces
   ([FEATURE_EXTRACTION.md §6.6](FEATURE_EXTRACTION.md#66-group-5--linked-jira-issue-39)), which map
   onto four of these five classes at essentially zero cost. That baseline defines what code-aware
   features actually have to add.

One practical note in the same direction: because `cleaned_diff` is already loaded into the PR dict
and merely never inserted into the prompt, giving the oracle the diff is a small change to
`build_prompt()` — a cheap experiment to run before committing to a code-feature pipeline, since it
directly tests whether code context changes the oracle's labels at all.
