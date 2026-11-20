# The PRism GNN — How It Actually Works

> A walkthrough of the heterogeneous GNN that predicts whether a pull request is
> bug-inducing. Written from the source on branch `risk_score_final`.
>
> Companion: [EXTENDING_THE_GNN.md](../design/EXTENDING_THE_GNN.md) — how to add code-level
> (AST) features and move to fine-grained risk types.

---

## Contents

1. [The idea in one page](#1-the-idea-in-one-page)
2. [Branch map — which code is the real one](#2-branch-map--which-code-is-the-real-one)
3. [The pipeline end to end](#3-the-pipeline-end-to-end)
4. [The graph: one graph per PR](#4-the-graph-one-graph-per-pr)
5. [Node features in detail](#5-node-features-in-detail)
6. [How the code diff is used](#6-how-the-code-diff-is-used)
7. [The model](#7-the-model)
8. [Training](#8-training)
9. [Risk scoring](#9-risk-scoring)
10. [What the model sees and what it misses](#10-what-the-model-sees-and-what-it-misses)

---

## 1. The idea in one page

A pull request is not a flat row of numbers. It is a small **network of related things**:
a PR contains commits, commits touch files, people author commits, files sit near other files,
and the PR resembles earlier PRs.

The seniors' insight was to represent each PR as exactly that — a small graph — and let a
**heterogeneous graph neural network** learn from the structure rather than from a hand-flattened
feature row.

```
                    ┌────────────┐
                    │   AUTHOR   │  prior bug rate, prior PR count …
                    └─────┬──────┘
                authored  │  created
                    ┌─────▼──────┐          ┌──────────┐
                    │   COMMIT   │─────────►│    PR    │◄── the thing we classify
                    │ msg embed  │belongs_to│ 13 feats │
                    └─────▲──────┘          │ + title  │
                modified_by│                │  embed   │
                    ┌──────┴─────┐          └────┬─────┘
                    │    FILE    │               │ similar_to
                    │ patch embed│               ▼
                    └──────┬─────┘          ┌──────────┐
                           │ relates_to     │ PAST PRs │
                           ▼                └──────────┘
                    ┌────────────┐
                    │  OTHER FILE│
                    └────────────┘
```

Information flows **bottom-up**: from code and developers, up through commits, into the PR node.
The PR node's final embedding is what the classifier reads. The graph version string in the code
literally says so — `'5.0-bidirectional-bottom-up-expanded-related-prs'`
([build_hetero_graph_bottom_up.py:956](../../HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py#L956)).

Output: a probability that the PR is bug-inducing, later turned into one of four named risk bands.

---

## 2. Branch map — which code is the real one

Four branches, and they are **not** a simple line. This matters before you change anything.

| Branch | Commits | Contains | Status |
|---|---|---|---|
| `DataCollection` | 70 | The Mongo data pipeline (SZZ, features) — *the other repo* | Separate concern, default branch |
| `author_link_similarity_final` | 150 | Earlier GNN work, author-similarity PR linking | **Fully merged into `risk_score_final`** — superseded |
| `pr_file_link_07_03` | 157 | GNN + **sibling-PR linking via shared files** | **Diverged Feb 2026, never merged — 35 unique commits** |
| `risk_score_final` | 162 | GNN + risk scoring (calibration, bands) | **The main line — read this one** |

Two things to take away:

- `author_link_similarity_final` is an ancestor of `risk_score_final`, so you can ignore it.
- **`pr_file_link_07_03` is a genuine fork of the work, not an older version.** It explores
  "sibling PRs" — connecting a PR to *other PRs that touched the same files* — and ships two
  committed checkpoints (`jit_gnn_comp_with_sibling.pt`, `jit_gnn_comp_wo_sibling.pt`) that look
  like an ablation on whether siblings help. It has **no** risk-scoring code; `risk_score_final`
  has no sibling code. Neither is a superset.

If you extend the GNN, start from `risk_score_final`. But read `pr_file_link_07_03` first — it is
a worked example of adding a new node type and new edge types to this architecture, which is
exactly the operation you will need ([see the extension doc](../design/EXTENDING_THE_GNN.md)).

---

## 3. The pipeline end to end

```mermaid
flowchart LR
    A[("MongoDB<br/>ML_Features_*<br/>PRs_*")] --> B["prepare_prs_with_files.py<br/>fetch per-file patches<br/>from GitHub"]
    B --> C[("PRs_With_Files_*")]
    C --> D["build_all_graphs.py<br/>one graph per PR"]
    A --> D
    D --> E[("Hetero_Graphs_*<br/>+ graphs/PR_*.pkl")]
    E --> F["train_gnn.py<br/>HeteroGNN"]
    F --> G["best_model.pt"]
    G --> H["fit_temperature_scaling.py<br/>calibrate probabilities"]
    H --> I["construct_risk_bands_chimerge.py<br/>4 risk bands"]
```

The input is the output of the *other* repo: `ML_Features_{owner}_{repo}` (the 134-feature table
and the `is_buggy` label from SZZ). The resolver prefers a `_corrected` variant when present.

The one step that costs real time is `prepare_prs_with_files.py`, which calls the GitHub API to
fetch the **per-file patch** for every commit in every PR. That patch text is what makes code
content available to the graph at all.

---

## 4. The graph: one graph per PR

Each PR becomes an independent `HeteroData` object. **Four node types:**

| Node | What it represents | How many per graph |
|---|---|---|
| `pr` | The PR being classified — plus optional related past PRs | 1 + N related |
| `commit` | Each commit in the PR | a few to ~100 |
| `file` | Each file changed by those commits | a few to hundreds |
| `author` | Each distinct commit author | usually 1–3 |

**Ten edge types** — five real relations, each with a reverse copy so messages can travel both
ways ([model_definition.py:59-70](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L59-L70)):

| Forward | Reverse | Meaning |
|---|---|---|
| `file → modified_by → commit` | `commit → rev_modified_by → file` | this commit changed this file |
| `commit → belongs_to → pr` | `pr → rev_belongs_to → commit` | this commit is part of this PR |
| `author → authored → commit` | `commit → rev_authored → author` | who wrote the commit |
| `author → created → pr` | `pr → rev_created → author` | who opened the PR |
| `file → relates_to → file` | *(symmetric)* | the two files are related |
| `pr → similar_to → pr` | *(symmetric)* | this PR resembles a past PR |

Why reverse edges? A `SAGEConv` only passes messages along the direction of the edge. Without the
reverse copies, the PR node could never *receive* anything from its commits and files — the whole
point of the model. The forward set alone is a DAG pointing up; the reverse set lets context flow
back down and mix.

### The two "interesting" edges

**`file → relates_to → file`** is built by `FileToFileEdgeBuilder`
([edge_builders.py:207](../../HeterogeneousGraphBuilding/graph_building/edge_builders.py#L207)) in one
of two ways:

- **Directory proxy (default)** — files in the same directory get connected. Cheap, no code needed.
- **Import parsing (`--use-imports`, opt-in)** — actually fetch each file's content and regex out
  `import package.Class;` (Java) or `import`/`from` (Python) to connect files that really depend on
  each other. Slower, needs API access, and is **off by default**.

So the "code structure" in the graph today is, in the normal configuration, *directory co-location* —
a proxy for relatedness, not real dependency.

**`pr → similar_to → pr`** attaches N past PRs as extra `pr` nodes, chosen by `--similar-pr-mode`:

| Mode | Rule |
|---|---|
| `cosine` | top-N most similar past PRs by feature-vector cosine similarity |
| `same_author_recent` | most recent prior PRs by the same author(s) |
| `author_overlap_recent` | prior PRs with the highest author overlap, then most recent |

Only *prior* PRs are eligible, which keeps the setup honest with respect to time.

Because extra `pr` nodes are added, the model needs to know which one is the PR under
classification. That is the `is_main` boolean mask — see [§7](#7-the-model).

---

## 5. Node features in detail

This is where the "semantics" live. With `--use-embeddings`, every text-bearing node carries a
**768-dimensional CodeBERT vector** alongside a handful of numbers.

| Node | Dim | Composition |
|---|---:|---|
| `pr` | **781** | 13 numeric features + 768 CodeBERT embedding of *title + description* |
| `commit` | **778** | 10 numeric features + 768 CodeBERT embedding of *commit message* |
| `file` | **778** | 10 numeric features + 768 CodeBERT embedding of *the code patch* |
| `author` | **8** | 8 numeric history features, no embedding |

### The PR node uses only 13 of the 134 features

Worth stating plainly, because it surprises people
([node_encoders_with_embedding.py:190-206](../../HeterogeneousGraphBuilding/graph_building/node_encoders_with_embedding.py#L190-L206)):

```
total_churn, num_commits,
test_inclusion, test_churn, test_files_count, test_to_src_ratio,
src_churn, src_files_count,
title_word_count, description_word_count, readability_cli, technical_keyword_count,
bug_fix
```

Everything else from the 134-feature table is dropped — all 39 linked-Jira-issue features, all 12
temporal features, most text features, and all the author features. The author features are not
lost, though; they were **moved to the author node**, which is the more natural place for them in a
graph. The linked-issue and temporal groups are simply unused.

### The author node is deliberately leakage-free

([node_encoders.py:364-395](../../HeterogeneousGraphBuilding/graph_building/node_encoders.py#L364-L395))

Kept: `author_prior_prs_in_project`, `author_prior_buggy_prs`, `author_prior_non_buggy_prs`,
`author_prior_bug_rate`, `author_prior_avg_pr_size`, `author_is_core_contributor`,
`author_is_first_pr`, plus `commit_count_in_pr`.

Explicitly **removed** with a comment saying why: `author_account_age_days`, `author_followers`,
`author_following`, `author_public_repos` — because those come from the *current* GitHub profile
and describe the author as they are today, not as they were when the PR was opened. That is a real
leak, and the seniors caught it. Good call, and worth preserving in anything you build on top.

---

## 6. How the code diff is used

This is the part most people get wrong when they skim the repo, so here it is precisely.

**Yes — the actual code change reaches the model.** It arrives through the **file node**.

```
GitHub API per-file "patch"          ← the unified diff hunk for ONE file
        │
        ▼  clean_code_patch()
strip diff metadata lines            ← "diff --git", "index", "---", "+++", "@@",
                                        "new file mode", "rename from", binary markers
        │                               (keeps the actual code lines)
        ▼  embed_with_codebert(max_length=128)
microsoft/codebert-base              ← frozen, no fine-tuning
        │
        ▼  mean-pool over tokens, then L2-normalise
768-dim vector
        │
        ▼
file node feature = [10 numbers | 768 embedding]  = 778 dims
```

The 10 numbers on a file node
([node_encoders_with_embedding.py:460-490](../../HeterogeneousGraphBuilding/graph_building/node_encoders_with_embedding.py#L460-L490)):
`log1p(additions)/10`, `log1p(deletions)/10`, `is_test`, `is_config`, `is_source`, and a four-way
one-hot of `added / modified / deleted / renamed`, plus a normalised file-extension index.

### Four limitations you should know before building on it

**1. It is truncated at 128 tokens.** `get_code_embedding(code_text, max_length=128)`
([:144](../../HeterogeneousGraphBuilding/graph_building/node_encoders_with_embedding.py#L144)) — and
`embed_with_codebert` truncates, it does not chunk. A CodeBERT token is roughly a sub-word, so 128
tokens is on the order of **10–20 lines of Java**. For anything but a tiny patch, the model sees
the *beginning* of the diff and nothing else. CodeBERT itself supports 512; the 128 is a local
choice.

**2. CodeBERT is frozen.** The embedding is computed once at graph-build time and baked into the
node feature vector. No gradient flows back into CodeBERT during GNN training, so the code
representation never adapts to the defect-prediction task. It is a fixed, general-purpose "what does
this code look like" vector.

**3. It is sequence semantics, not structure.** CodeBERT reads the patch as a *token sequence*.
There is no AST, no parse, no control flow, no data flow. It can capture "this looks like a
null-check being removed" as a lexical pattern; it cannot represent "this modifies the guard
condition of the loop that wraps the changed statement".

**4. It embeds the *diff*, not the code.** The input is `+`/`-` lines with headers stripped —
a fragment, without the enclosing class or method, often with unbalanced braces. This is fine for
a sequence model and fatal for a parser, which matters a great deal for the AST extension.

### A source of confusion worth clearing up

The other repo's feature extractor also stores `raw_diff` and `cleaned_diff` on each PR row. **The
GNN does not use those.** They are PR-level blobs (500 KB / 10 K char caps) that nothing consumes.
The GNN gets its patches independently, per file, via `prepare_prs_with_files.py` → the
`PRs_With_Files_*` collection. Two different diff paths; only the second one is live.

Also note the graph keeps the raw patch text alongside the features —
`graph['file']['patch'] = file_patches`
([build_hetero_graph_bottom_up.py:972](../../HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py#L972)).
Useful: if you add AST features later, the patch is already sitting in every stored graph.

---

## 7. The model

`HeteroGNN` ([model_definition.py](../../HeterogeneousGraphBuilding/graph_training/model_definition.py)) —
only 152 lines, and simpler than it looks.

**Step 1 — bring every node type to the same width.** Node types have different dims (781, 778,
778, 8), so each gets its own small MLP into `hidden_dim = 128`:

```python
Linear(in_dim, 128) → ReLU → Linear(128, 128)
```

This is also what makes the architecture extensible: a new node type just needs its own projection.

**Step 2 — message passing.** `num_layers = 2` rounds of `HeteroConv`, which holds **one convolution
per edge type** and sums their outputs at each destination node:

```python
HeteroConv({edge_type: SAGEConv((128,128), 128, aggr="mean") for edge_type in 10_edge_types},
           aggr="sum")
```

`--conv_type` picks `sage` (GraphSAGE, default) or `gat` (attention). With SAGE, `--sage_aggr`
selects `mean` / `max` / `lstm`. ReLU + dropout between layers.

**What "layer" means here.** A GNN layer is **one round of message passing** — every node
simultaneously collects its direct neighbours' vectors and updates itself. So layers and hops are the
same count: two layers means information travels at most two edges. This is unlike an MLP or CNN,
where extra layers add depth but not reach.

Note also that only these `convs` count as hops. The `input_projs` before them and the `classifier`
after them are `Linear` layers too, but neither moves information along an edge. And each round holds
**one `SAGEConv` per edge type** — ten in the current model — so a single layer is already ten small
networks in parallel, summed at each destination. Adding a node type widens a layer; it does not
deepen the model. Longer walkthrough in
[EXTENDING_THE_GNN.md §5.4](../design/EXTENDING_THE_GNN.md#55-the-readout-and-why-depth-is-no-longer-the-question).

Two layers therefore means a PR node's final embedding is influenced by everything **two hops** away:
its commits and authors (1 hop), and the files those commits touched (2 hops). File→file and PR→PR
edges extend that reach slightly.

**Step 3 — readout.** This is the neat bit. Because related past PRs are also `pr` nodes, the model
must not average them into the answer. It selects only the main PR using the `is_main` mask
([:138-145](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L138-L145)):

```python
main_pr_x = pr_x[is_main]                                   # only the PR under test
pr_embedding = global_mean_pool(main_pr_x, batch[is_main])  # one vector per graph in the batch
```

So the graph-level prediction is really **the main PR node's embedding after 2 rounds of
neighbourhood mixing** — not a pooled summary of the whole graph.

**Step 4 — classify.** An MLP funnel `128 → 128 → 64 → 32 → 2`, with dropout 0.1/0.1/0.2.

### Defaults

| Setting | Value |
|---|---|
| `hidden_dim` | 128 |
| `num_layers` | 2 |
| `dropout` | 0.3 |
| `conv_type` / `sage_aggr` | `sage` / `mean` |
| optimiser | lr 2e-4, weight decay 5e-4 |
| batch size / epochs | 16 / 100 |
| loss | focal loss (γ = 2.0) **and** class weighting, both on by default |

Focal loss plus class weighting is a strong response to imbalance — reasonable given the positive
class is a minority, though the two mechanisms overlap and are worth ablating separately.

---

## 8. Training

`train_gnn.py` loads graphs from pickle folders or straight from MongoDB.

**Three split strategies** (`--split_strategy`):

- **`time` (default)** — sort PRs by creation date, train on the past, test on the future. The right
  choice for defect prediction: a random split lets the model learn from PRs that were merged
  *after* the ones it is tested on, which inflates results.
- **`stratified`** — class-balanced random split. Easier numbers, weaker claim.
- **`pr_csv`** — explicit per-repo `train`/`val`/`test` PR lists from CSV, for reproducible splits.

**Cross-project evaluation** is supported directly by pointing `--train_dir`, `--val_dir` and
`--test_dir` at different repositories — e.g. train on Beam/Flink/Hadoop/HBase/Kafka, validate on
Camel, test on Hibernate and WildFly. That is the honest test of whether the model generalises to a
project it has never seen.

**Metrics**: accuracy, precision, recall, F1, AUC
([model_train.py:153-159](../../HeterogeneousGraphBuilding/graph_training/model_train.py#L153-L159)).

**Threshold selection** — instead of a blind 0.5 cut, `--target_precision` picks the threshold on
*validation* data that hits a required precision while maximising recall, and `--decision_threshold`
sets one manually. This is the right instinct for a developer-facing tool, where a flood of false
alarms destroys trust.

**Hyperparameter tuning** via Optuna (`tune_hyperparameters.py`), with SQLite storage so studies
resume, and it emits the best-parameters training command.

---

## 9. Risk scoring

A trained classifier gives a probability. Two problems: neural network probabilities are usually
**overconfident**, and a bare number like `0.63` means little to a reviewer. The risk-scoring stage
fixes both.

**Step 1 — temperature scaling** (`fit_temperature_scaling.py`). Learn a single scalar *T* on the
validation set and divide the logits by it before softmax. It cannot change any ranking or any
accuracy — it only stretches or compresses the probability scale so that "0.7" really means about
70%. The cheapest, most standard calibration method there is.

**Step 2 — ChiMerge banding** (`construct_risk_bands_chimerge.py`). Turn the calibrated probability
into four ordered, human-readable bands:

```
Low Risk  │  Moderate Risk  │  High Risk  │  Critical Risk
```

ChiMerge is a supervised discretisation algorithm: start with many fine intervals and repeatedly
merge the adjacent pair whose χ² statistic is lowest — i.e. the pair whose buggy/clean distributions
are most alike — until only four remain. The result is data-driven cut points rather than arbitrary
quartiles, so each band is genuinely distinguishable in bug rate from its neighbours. The script
also does k-fold stability checks on the thresholds.

Supporting experiments live in `RiskScoring/scripts/experiments/`: chi-square tests on band
separation, band confidence intervals, point-biserial correlation, top-k analysis.

This stage is a real strength of the project and often skipped in student work — it turns a
classifier into something a reviewer can act on.

---

## 10. What the model sees and what it misses

**Sees:**

- Process and size signal — churn, commit count, test ratios (13 PR features)
- Developer history, leakage-controlled (author node)
- Natural-language semantics of the PR title/description and commit messages (CodeBERT)
- **Lexical semantics of the code change** (CodeBERT over each file's patch, first ~128 tokens)
- Structural context *between artefacts* — which commit touched which file, who wrote what,
  which files sit together, which past PRs resemble this one

**Does not see:**

- **Any syntactic structure of the code.** No AST, no parse tree, no control or data flow. The patch
  is a token sequence.
- **Most of the patch**, for any change longer than ~10–20 lines (the 128-token cut).
- **Real dependency structure** between files, unless `--use-imports` is enabled; the default is
  directory co-location.
- **Task-adapted code representation** — CodeBERT is frozen, so its vectors never specialise to
  defect prediction.
- **Risk *type***. The head is `num_classes=2`. There is no notion of bug vs security vs performance
  vs maintainability anywhere in this repo.

That final pair — no syntax, and no risk type — is precisely the gap our project needs to close.
How to do that is [EXTENDING_THE_GNN.md](../design/EXTENDING_THE_GNN.md).
