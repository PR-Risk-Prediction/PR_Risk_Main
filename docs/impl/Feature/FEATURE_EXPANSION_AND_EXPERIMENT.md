# Feature expansion: the full catalogue, the fixed setup, and the protocol

> **Status: specification.** This is what we are building and how we will decide what stays. Every
> feature below has a definition precise enough to implement from, a named source, and a node it
> lands on.
>
> Companions: [FEATURE_INVENTORY.md](FEATURE_INVENTORY.md) is what exists today.
> [NODE_FEATURE_DESIGN.md](../Graph/NODE_FEATURE_DESIGN.md) is the design reasoning for the new node types.
> [AST_DATA_AVAILABILITY.md](../AST/AST_DATA_AVAILABILITY.md) is where the source code comes from.
> This document is the thing to review before code lands.
>
> Written 2026-09-22.

---

## Contents

1. [What we are adding, in one table](#1-what-we-are-adding-in-one-table)
2. [Block K1: Kamei diffusion and size](#2-block-k1-kamei-diffusion-and-size)
3. [Block K2: Kamei history and experience](#3-block-k2-kamei-history-and-experience)
4. [Block U: already collected, never used](#4-block-u-already-collected-never-used)
5. [Block I: linked issue, and its leakage risk](#5-block-i-linked-issue-and-its-leakage-risk)
6. [Block E: the PR text embedding](#6-block-e-the-pr-text-embedding)
7. [Blocks M and A: the new node types](#7-blocks-m-and-a-the-new-node-types)
8. [Corrections that are not features](#8-corrections-that-are-not-features)
9. [What is fixed in the experimental setup](#9-what-is-fixed-in-the-experimental-setup)
10. [How the experiment is conducted](#10-how-the-experiment-is-conducted)
11. [Threats to validity we are managing](#11-threats-to-validity-we-are-managing)

---

## 1. What we are adding, in one table

Today: **41 numeric features** across `pr`, `author`, `commit`, `file`. None describe code
structure.

| Block | What | Lands on | Source | New network calls |
|---|---|---|---|---|
| **F0** | the existing 41 | all four | unchanged | none |
| **K1** | Kamei diffusion and size, 10 features | `pr`, `file` | stored `files[]`, clone for `LT` | **none** |
| **K2** | Kamei history and experience, 6 features | `pr`, `author` | local clone via PyDriller | **none** |
| **U** | 28 PR-level fields already stored and unused | `pr` | `Features_*` | none |
| **I** | 38 linked-issue fields | `pr` | `Features_*` | none |
| **E** | CodeBERT text embedding, currently off | `pr`, `commit`, `file` | existing code | none |
| **M** | the `method` node, about 30 features | new type | lizard + parser | none |
| **A** | the `ast` node, about 42 features | new type | parser + tree diff | none |
| **C** | broadcast PR context vector | `method`, `ast` | copied from `pr` | none |

**Nothing in this half needs a new GitHub API call.** Everything is either already stored,
recomputable, or derivable from the local clone. The one exception is re-fetching file data for
renamed PRs and for the 37% that came back empty, which is repair rather than expansion.

Deferred to the second half: the `comment` node, which does need new collection.

---

## 2. Block K1: Kamei diffusion and size

The classic just-in-time feature set, used by every paper in the survey. We have none of it.

Definitions follow Kamei et al. as reported in
[Feature_Explanations.md](Feature_Explanations.md) §5. For a path `a/b/c/File.java`, the
**subsystem** is the first path segment `a`, the **directory** is `a/b/c`, the **file** is the whole
path.

| Feature | Definition | Computed from |
|---|---|---|
| `ns` | number of distinct subsystems touched | `files[].filename` |
| `nd` | number of distinct directories touched | `files[].filename` |
| `nf` | number of distinct files touched | `files[]` |
| `entropy` | spread of the change across files | see below |
| `la` | lines added across the PR | `files[].additions` |
| `ld` | lines deleted across the PR | `files[].deletions` |
| `lt` | lines in each file **before** the change | `git show base:path`, count lines |
| `churn` | `la + ld` | derived |
| `rel_churn` | `(la + ld) / lt` | derived, the form Fukushima kept after dropping raw LA and LD |
| `lt_per_nf` | `lt / nf`, average file size | derived |
| `entropy_norm` | `entropy / log2(nf)` when `nf > 1`, else 0 | derived |

**Entropy**, spelled out because it is the one that is easy to get wrong:

```
for each changed file i:
    p_i = (additions_i + deletions_i) / total_churn
entropy = - sum( p_i * log2(p_i) )   over files where p_i > 0
```

A PR that changes 100 lines in one file has entropy 0. A PR that changes 10 lines in each of 10
files has entropy `log2(10)`. High entropy means the change is scattered, which the literature
consistently associates with defects.

**Where each lands.** `ns`, `nd`, `nf`, `entropy`, `entropy_norm`, `la`, `ld`, `churn`, `rel_churn`
and `lt_per_nf` go on the **`pr` node**. `lt` per file goes on the **`file` node**, and the PR-level
`lt` is the sum.

**Note on `lt`.** This is the only K1 feature that needs the clone rather than stored data. It is
the file's line count at the merge base, so it comes from the same `git show` the AST pipeline
already performs. Compute it there and reuse.

---

## 3. Block K2: Kamei history and experience

**The most valuable block, and we have nothing like it.** The author node today carries
project-level priors (`author_prior_bug_rate` and four others). It has no notion of who has touched
*these specific files* before.

All six come from the local clone. All are computed **as of the PR's creation date**, never later,
so there is no leakage.

| Feature | Definition | Lands on |
|---|---|---|
| `ndev` | number of distinct developers who previously changed the touched files | `pr` |
| `age` | average time, in days, since the last change to each touched file | `pr` |
| `nuc` | number of distinct prior commits that touched these files | `pr` |
| `exp` | the author's total prior commits in the project | `author` |
| `rexp` | recency-weighted experience, `sum(1 / (age_in_years + 1))` over prior commits | `author` |
| `sexp` | the author's prior commits in the same subsystems this PR touches | `author` |

**Implementation note.** A naive implementation walks history per PR and is O(PRs x history). Build
one pass over the clone instead: for each commit in chronological order, record `(path, author,
timestamp)`. Then each PR's features are a lookup against everything strictly before its creation
date. One pass, then constant-time queries.

**The cutoff is the PR creation date, not the merge date.** `rexp` and `exp` are author properties
that grow over time, and using the merge date would leak review-period activity.

**One caveat from the survey worth recording.** Fukushima dropped `ndev`, `age`, `nuc`, `exp`,
`rexp` and `sexp` in the **cross-project** setting because they did not transfer. We train
within-project, so they should apply, but if we later attempt cross-project generalisation this
block is the first suspect.

---

## 4. Block U: already collected, never used

28 PR-level fields sit in `Features_*` and never reach the graph. Zero cost to add.

Representative members: `files_changed`, `files_added`, `files_deleted`, `files_modified`,
`files_renamed`, `is_small_pr`, `is_medium_pr`, `is_large_pr`, `has_description`, `has_checklist`,
`has_screenshots`, `has_urls`, `has_linked_issue`, `has_merge_conflicts`, `description_length`,
`description_unique_words`, `title_length`, `title_unique_words`, `pr_created_hour`,
`pr_created_day_of_week`, `pr_created_is_weekend`, `pr_created_is_business_hours`.

**Excluded from this block on leakage grounds**, and they must stay excluded:
`pr_lifespan_days`, `pr_lifespan_hours`, `pr_time_to_merge_days`, `pr_was_merged_quickly`,
`pr_was_merged_slowly`. None of them can be known when a PR opens. The report's §3.4 claims every
feature is computable at submission time; for these five that is not true.

`pr_created_day_of_week` gives us Zhang's `friday_effect` for free.

---

## 5. Block I: linked issue, and its leakage risk

38 fields already stored, already free, and **not obviously safe**.

The attraction: `linked_issue_has_security_keywords`, `linked_issue_has_performance_keywords` and
`linked_issue_is_bug` name three of our four risk types directly.

The problem, and it is why this block is flagged rather than simply included: **the seniors' own
selection step drops exactly that subset.** `Multi-Label-pipeline/uncertainty_selection/config.py`
puts `linked_issue_has_security_keywords`, `has_performance_keywords`, `has_data_loss_keywords`,
`has_error_keywords`, `has_exception_keywords` and `has_stack_trace` in `DEFAULT_DROP_COLS`. That
looks deliberate.

**Two questions to answer before this block is used, both cheap:**

1. **Does the linked issue predate the PR?** If the linked issue is the one the PR *fixes*, it
   predates the PR and is fair game. If it is the issue that later traced back to the PR as
   bug-inducing, using it is circular. Check `linked_issue_age_days` against PR creation and compare
   the linked issue key against `szz_origin_issues`.
2. **Did the oracle read the same text?** The risk-type labels came from annotators reading
   follow-up issue reports. If the same issue text feeds both the label and the feature, that block
   is not a predictor.

Until both are answered, block I runs as its own arm and its result is reported with the caveat
attached. It is never folded silently into a combined arm.

---

## 6. Block E: the PR text embedding

Already implemented, off by default (`build_all_graphs.py:285`, `use_embeddings=False`). Turning it
on takes the `pr` node from 13 to 781 dimensions, `commit` and `file` from 10 to 778.

**Known limitation to state alongside any result:** all three embeddings truncate at **128 tokens**,
roughly 400 characters. Fine for a PR title. Severe for `embedded_cleaned_diff` on the file node,
which therefore sees the first few lines of a diff and nothing more. That limitation is part of the
argument that `ast` nodes add something new rather than duplicating this channel.

---

## 7. Blocks M and A: the new node types

Full specification in [NODE_FEATURE_DESIGN.md](../Graph/NODE_FEATURE_DESIGN.md) §3 and §4. Summarised here so
this document is self-contained.

**`method` node**, one per changed method, about 30 numbers plus text:

complexity before/after/delta; nloc, token count and parameter count before and after; nesting
depth; edit-script counts (`n_inserted`, `n_deleted`, `n_updated`, `n_moved`); `subtree_size`; a
short histogram of risk-relevant syntax kinds; `change_kind`; `parse_ok`; `is_test` and `is_config`
inherited from the file node; and a bag-of-words or embedding of the method name, return type and
parameter types.

**`ast` node**, one per retained node, about 42 dimensions:

`type_id` into a learned embedding; `edit_action` one-hot over five values; `depth`, `n_children`,
`sibling_index`, `subtree_size`, `is_leaf`; identifier sub-tokens; static-type sub-tokens.

**`before_span` and `after_span` are bookkeeping, never features.** Both nullable, at least one
non-null, each carrying line numbers and byte offsets. A raw line number as a model input would let
the model learn that defects cluster around line 200, which is an artefact of this corpus.

**Block C**, the broadcast context vector, concatenates the PR node's text embedding onto every
`method` and `ast` node. This is Xu's mechanism and it exists because with `num_layers = 2` an `ast`
node is four hops from the `pr` node and never receives its context through message passing.

---

## 8. Corrections that are not features

These change existing feature **values**, so they are applied once, before any arm runs, and every
arm shares them. They are not ablated.

| Correction | Effect |
|---|---|
| `is_deleted` tests `'deleted'`, GitHub emits `'removed'` | the flag has always been zero; 1,846 Kafka rows get an invalid all-zero one-hot |
| PR-level `blob_url` keeps the **first** commit's version | file embeddings describe an intermediate state, not what the PR proposes |
| `previous_filename` dropped for renames | 1,419 rows cannot be paired with their before-version |
| 37% of PRs have empty `files` | re-running the fetch retries them, potentially raising usable Kafka PRs from 4,399 to 6,993 |

**Comparability warning.** These fix real bugs and they also mean our numbers are no longer directly
comparable with the seniors' reported figures. Both baselines get run: the inherited configuration
as-is, and the corrected one.

---

## 9. What is fixed in the experimental setup

Everything in this section is identical across every arm and recorded in the run registry. If any of
it varies, the comparison is void.

| Held fixed | Value |
|---|---|
| Project | Kafka. Camel only as a final check on the winning configuration |
| Split | frozen PR-ID lists, generated once from a time-based split, then reused via `--split_strategy pr_csv` |
| Seeds | 5 runs, seeds 42 to 46, reported as mean and standard deviation |
| Architecture | `hidden_dim 128`, `num_layers 2`, `conv_type sage`, `sage_aggr mean`, `dropout 0.3` |
| Readout | per-node-type mean and max pooling with presence flags, identical in every arm |
| Optimisation | Adam, `lr 2e-4`, `weight_decay 5e-4`, `batch_size 16`, `epochs 100`, `patience 15` |
| Loss | focal, gamma 2.0, alpha computed **from the training split only** |
| Threshold | one policy chosen before the study and applied unchanged |
| Normaliser | statistics fitted once on the baseline training split and reused by every arm without refitting |

**Why the split must be frozen to a file.** The time-based split slices by position, so it moves
whenever the dataset changes size. Repairing the 37% changes the size. Without frozen PR-ID lists,
arms run before and after that repair would be tested on different PRs.

**Why the normaliser must not be refitted per arm.** Refitting changes the scale of features shared
between arms, so a difference could come from the scaling rather than the added block.

**Hyperparameter tuning is out of scope for this study.** Tuning and feature selection together make
neither result interpretable. Tuning happens after the feature set is settled, if at all.

---

## 10. How the experiment is conducted

Two stages, because a GNN run per arm on a shared GPU is not affordable.

### Stage A: tabular screen, CPU, minutes per arm

XGBoost on the flattened `ML_Features` rows. No graphs needed. Screens the flat blocks only: **K1,
K2, U, I**. This mirrors what the seniors already did with XGBoost and Random Forest, so it is a
familiar baseline rather than a new method.

A block advances to Stage B if it improves held-out AUC or F1 beyond the seed noise band on the same
frozen split.

Stage A **cannot** evaluate M, A, C or E, because those exist only in the graph. They go straight to
Stage B.

### Stage B: GNN confirmation, incremental add

Presented the way IVDetect presents its ablation, so each row answers whether the addition earns its
place on top of everything above it.

| Arm | Adds | Question it answers |
|---|---|---|
| **B0a** | nothing, original readout | reproduces the inherited result |
| **B0b** | nothing, new readout | **the real baseline.** Everything below compares to this |
| **B1** | Stage A survivors | do the flat literature features help |
| **B2** | E, text embedding | does PR text help |
| **B3** | `method`, lizard measurements only | does any structural signal help. No parser needed |
| **B4** | `method` + identity text | does identifier semantics help |
| **B5** | `ast`, bare structure | reproduce JITGNN's negative result, or fail to |
| **B6** | `ast` + identifier and type tokens | the survey's common thread |
| **B7** | broadcast context vector | reproduce Xu's gain, or fail to |

Then **leave-one-out** for B5, B6 and B7 only, because those three are the contribution and
incremental-add alone cannot tell whether an earlier block already captured their signal.

**B0a against B0b matters.** The readout change alters the baseline, so without both, every later
gain is confounded with it.

**B3 is the cheapest real test in the project.** `lizard` is already a pinned dependency and needs
no parser. If complexity deltas move no metric, the rest of the AST plan needs rethinking before it
is built.

**B5 is designed to reproduce a negative result.** JITGNN found bare AST structure added nothing. If
we reproduce that, it is worth reporting and it makes B6 and B7 the actual contribution.

### Reporting

Report **ROC-AUC, PR-AUC as `average_precision_score`, F1 and MCC**, never AUC alone. The survey's
warning is concrete: LApredict scores 0.72 AUC with 0.13 F1.

Report **two kinds of uncertainty**, because they measure different things:

- **Seed standard deviation** over the 5 runs. This is training stochasticity.
- **Bootstrap confidence interval** over the test set. This is sampling uncertainty, and seeds
  cannot capture it because the test set is fixed.

**Do not claim a win below about 0.02 AUC.** The Kafka test split is roughly 660 to 1,050 PRs
depending on whether the 37% repair lands, which puts the standard error near that magnitude.

---

## 11. Threats to validity we are managing

Stated here so they appear in the write-up rather than being discovered by a reviewer.

| Threat | Management |
|---|---|
| Arms silently sharing graphs | build flags hashed into the output directory and Mongo collection name; rebuild forced on a new hash |
| Stale dataset cache | build-config hash included in the cache signature |
| Test set leaking into the loss | class weights computed from the training split only |
| A collapsed seed reporting another seed's metrics | fail loudly when no checkpoint was written |
| Scale confounding feature blocks | normaliser fitted once and shared |
| Split drifting as the dataset grows | frozen PR-ID lists |
| Arms comparing different PR populations | graphs are dropped silently in three places today; count and log every drop, and assert the arm's PR set matches the frozen split |
| Linked-issue circularity | block I isolated, two checks before use |
| Single-project result | Camel as a final generalisation check |
| Our numbers not matching the seniors' | both baselines run; corrections listed explicitly in §8 |
