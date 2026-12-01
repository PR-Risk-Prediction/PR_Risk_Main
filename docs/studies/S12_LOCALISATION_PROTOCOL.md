# S12 localisation protocol

**Fixed on 30 November 2026, before any S12 localisation mask or candidate score was produced.**
This document resolves implementation details left implicit by the localisation section of
`S12_RQ5_PLAN.md`. It does not change the completed fix-replay rule or result. Fix replay returned
no-go, so every output below is a localisation result only: it may identify where the frozen model's
concern sits, but it may not recommend a change or call an edit a repair.

## Cohort and unit of analysis

The starting unit is one `(PR, seed)` pair. It is included when:

1. the PR is buggy and in the frozen Kafka test split;
2. S10 gives at least one Java PR-head line for it;
3. the version 6 graph exists and reproduces that seed's saved C probability within `1e-5`; and
4. that saved probability is at least the seed's validation threshold.

The five seeds may flag different PRs. Metrics are first calculated per `(PR, seed)`, then averaged
over the seeds that flag the PR. The PR is the inferential and bootstrap unit. A missing answer is
zero hit@1, zero hit@3 and zero reciprocal rank; it is never dropped from a ranker's denominator.
Coverage is reported separately.

S10 target lines are deduplicated by `(PR, frozen path, one-based line)` across fixing commits and
issues. This prevents a line linked to several later fixes from receiving extra weight.

## Candidate locations and targets

A candidate method is a non-file-scope method node with a valid PR-head span and at least one
inserted, deleted, updated or moved syntax node in its version 6 method measurements. A method is a
target when an S10 target line on the same path falls inside its inclusive PR-head line span. A line
outside every candidate method remains in the line ground truth and is counted in target-universe
coverage, but it cannot become a method hit.

A candidate line is any PR-head line inside a candidate method. Class-level code has no real method,
so lines there enter the universe only when they are covered by the after-span of an inserted,
updated or moved AST node attached to the graph's explicit file-scope node. Deleted nodes have no
head line. This common universe lets G2 rank an operator on an otherwise unchanged line inside a
changed method. Wide changed AST spans may cover unchanged text; this is kept because the trained
graph itself exposes those spans.
A candidate line is a target when its `(path, line)` is in the deduplicated S10 set.

The baseline-only plumbing check found that its first PR's S10 line was a changed class-level
declaration. The file-scope line rule above was therefore recorded after that non-reportable mapping
check but before any GNNExplainer mask or source candidate was scored. File scope is not called a
method and remains outside the method-level universe.

The report gives candidate and target counts plus the share of S10 method and line targets that fall
inside these universes. PRs with no candidate or no in-universe target stay in the cohort with zero
metrics.

## Ranking rules

Every location has a stable textual id. Exact score ties are broken by SHA-256 of
`(ranker, PR, seed, level, location id)`; source order is never an accidental tie-breaker.

### Counterfactual engine

The engine uses the source-edit and rebuild path of fix replay, with no access to a later fix. For
each seed it searches a maximum of three non-overlapping statement units. G1 undo candidates are
tried first, then G2 operator/literal mutations, then cached G3 fill-in-the-middle candidates. Within
a tier, every valid one-unit extension is rebuilt and scored; the extension with the lowest concern
probability is accepted, with the stable hash resolving exact ties. Search stops when the saved
threshold is crossed. A non-improving extension is not accepted, and the next tier is opened. When a
tier contributes an edit, search returns to G1 before considering a later tier, so combinations may
contain more than one generator without reversing the tier priority.

G1 removes an inserted statement, restores a deleted statement at its mapped sibling/parent anchor,
or restores the base text of an updated statement. G2 enumerates the same fixed operator, boolean,
numeric and string substitutions as the replay controls, without the random statement-neutralising
operation. G3 is the base `Qwen/Qwen2.5-Coder-1.5B` model at revision
`df3ce67c0e24480f20468b6ef2894622d69eb73b`, in fill-in-the-middle mode with greedy decoding and no
prose prompt. This identity and placement rule were recorded before any G3 completion was generated
or candidate was scored. Gap placement uses only the completed factual GNNExplainer ranking: the top
three candidate methods per `(PR, seed)`, then at most five changed statement units per method in
factual line order. G3 tries a method-entry statement gap plus statement anchors at those units, and
at most five identifier gaps inside those changed units. It produces one completion per unique gap.
Identifier replacements must already occur elsewhere in the file; statements must end within three
lines and the complete file must parse. The prompt retains at most 2,000 prefix and 500 suffix tokens,
and generation stops after 16 identifier or 64 statement tokens. The cache records the revision and
exact token-trimmed prefix/suffix. G3 is not scored until its complete cache digest is present in the
run manifest.

Only a threshold-clearing candidate is an engine answer. Its accepted units are ranked by their
recorded marginal score drop. A unit supplies its enclosing method and each line of its head span;
duplicates keep the highest marginal drop. Failure, invalid source and budget exhaustion are
uncovered rows, not exclusions.

### GNNExplainer

PyG GNNExplainer runs for 200 epochs at learning rate `0.01`, with a phenomenon explanation of class
1, object masks, no edge mask and the seed fixed from `(model seed, PR)`. It runs on the exact
normalised, tokenised and feature-masked graph used by C.

The method score is that method node's object-mask value. A line score is the maximum object-mask
value of any AST node whose PR-head span covers the line. Max is used instead of a sum so broad or
deeply nested syntax does not win merely by contributing more nodes.

### Largest and random baselines

The largest-method baseline orders methods by the sum of their inserted, deleted, updated and moved
node counts, then by PR-head span length. At line level it orders by the number of changed AST
after-spans covering the line, then by its enclosing method's changed-node count. A line with no
changed AST after-span has a primary score of zero but remains in the common universe.

The random baseline orders the fixed candidate universe by SHA-256 of
`(random, PR, seed, level, location id)`. It therefore varies by seed but reproduces without saved
RNG state.

## Measures and tests

For each ranker at method and line level:

- hit@1 is one when the first answer is a target;
- hit@3 is one when any of the first three answers is a target;
- MRR is the reciprocal rank of the first target, or zero;
- coverage is one when the ranker returns at least one answer; and
- target-universe coverage is reported independently of the ranker.

Elapsed seconds and model calls include failed and uncovered engine searches. GNNExplainer counts
one explainer optimisation as 200 model calls. The deterministic baselines use zero model calls.

The confirmatory family has exactly six two-sided paired Wilcoxon tests over per-PR MRR:
counterfactual engine against GNNExplainer, largest and random, separately for method and line.
Holm correction is applied once over all six. A12 and a 1,000-resample PR bootstrap interval accompany
each mean difference. Hit rates, coverage, GNNExplainer-versus-baseline comparisons and process
profiles are descriptive.

## Checkpoints and outputs

Each `(PR, seed, ranker)` result is checkpointed before the next unit. A run manifest hashes this
protocol, the scripts, S10 targets, graph identity, all five C run records and any G3 model/cache
identity. Resume refuses a different digest.

`study/outputs/s12/localisation.csv` contains one row per `(PR, seed, ranker, level)`, including
uncovered rows, the ordered location ids and all metrics. A separate cache keeps masks and candidate
provenance. `summary.json` and `summary.md` are regenerated from the CSV only after every requested
ranker is complete.
