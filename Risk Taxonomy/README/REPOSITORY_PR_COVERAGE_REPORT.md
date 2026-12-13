# Repository PR, label, and risk-taxonomy coverage report

Report date: 29 November 2026  
MongoDB source: local `prrisk_*` databases at `mongodb://127.0.0.1:27017/`  
Published taxonomy version: `prrt-20261125-v0.2.0`  
Published taxonomy snapshot: 25 November 2026

## 1. Purpose

This report answers, for every locally available repository:

- How many raw PR records exist?
- How many PRs are merged, closed without merge, or still open?
- How many merged PRs are labeled buggy or non-buggy?
- How many merged PRs remain outside both label collections?
- How many Jira and SZZ records exist?
- How many PRs were detected, retained, and used in the current risk-taxonomy candidate corpus?
- How do the prediction labels and taxonomy roles overlap?

The counts were read directly from MongoDB on 29 November 2026. The taxonomy counts were independently regenerated from the six-project configuration and reconciled with `prrt-20261125-v0.2.0`.

## 2. Definitions: do not mix these counts

### 2.1 Raw PR

A unique record in `PRs_{owner}_{repository}`. Raw PRs include merged, closed-unmerged, and open PRs.

### 2.2 Merged PR

A raw PR whose stored `state` is `MERGED`. The merged count is the correct denominator for the current buggy/non-buggy label collections.

### 2.3 Buggy PR

A record in `Buggy_PRs_*` with `is_buggy: true`. The inspected records are merged PRs whose originating commit was validated against candidate bug-inducing evidence and whose observation-period checks passed. All current buggy records have `label_confidence: high`.

This means **a PR believed to have introduced a defect**, not a PR that repaired a defect.

### 2.4 Non-buggy PR

A record in `NonBuggy_PRs_*` with `is_buggy: false`. The inspected records are merged PRs for which the pipeline recorded no linked bug during the required observation period. All current non-buggy records have `label_confidence: high`.

“Non-buggy” therefore means **no bug was observed by this labeling process**. It is not proof that the PR can never contain a defect.

### 2.5 Unlabeled merged PR

A raw merged PR absent from both `Buggy_PRs_*` and `NonBuggy_PRs_*`. It must not be counted as non-buggy.

### 2.6 Taxonomy-used fixing PR

A distinct merged repairing PR included in at least one provisional risk episode because it has an eligible Jira–PR relationship. This is a **repair role**, not a buggy/non-buggy prediction label.

One PR can appear in several eligible issue–PR relationships, so:

```text
eligible Jira–PR relationships >= distinct taxonomy-used fixing PRs
```

One issue can also contain several coordinated fixing PRs, so:

```text
distinct taxonomy-used fixing PRs >= issue-level episodes
```

## 3. Overall results

### 3.1 All eight databases currently available locally

| Measurement | Count |
|---|---:|
| Repositories | 8 |
| Raw unique PRs | 170,103 |
| Merged PRs | 110,210 |
| Closed-unmerged PRs | 57,283 |
| Open PRs | 2,610 |
| Buggy-labeled merged PRs | 14,452 |
| Non-buggy-labeled merged PRs | 64,269 |
| Total labeled merged PRs | 78,721 |
| Unlabeled merged PRs | 31,489 |
| Buggy/non-buggy overlap | 0 |
| Label records missing from raw PR collections | 0 |
| Label records that are not merged in raw PR collections | 0 |

The label collections cover 71.43% of all locally available merged PRs (`78,721 / 110,210`). The remaining 28.57% are unlabeled, not non-buggy.

### 3.2 Six repositories in the published taxonomy version

| Measurement | Count |
|---|---:|
| Raw PRs | 135,670 |
| Merged PRs | 88,632 |
| Buggy-labeled PRs | 14,417 |
| Non-buggy-labeled PRs | 48,301 |
| Total labeled merged PRs | 62,718 |
| Unlabeled merged PRs | 25,914 |
| Detected Jira–PR relationships | 101,885 |
| Distinct PRs with at least one detected relationship | 84,048 |
| Review-eligible Jira–PR relationships | 23,235 |
| Distinct fixing PRs used in provisional episodes | 20,797 |
| Provisional issue-level episodes | 13,410 |
| Strong eligible relationships | 16,700 |
| Contextual eligible relationships | 6,535 |
| Automatically excluded relationships | 38,622 |
| Out-of-scope relationships | 40,028 |
| Human-accepted relationships | 0 |

The provisional taxonomy uses 15.33% of all raw PRs and 23.47% of merged PRs from its six configured repositories. These are candidate fixing PRs pending human review. Because no relationship has yet been human-accepted, the number of fixing PRs in the final frozen ground-truth taxonomy is currently **zero**.

## 4. PR and label counts by repository

| Repository | Raw PRs | Merged | Closed | Open | Buggy | Non-buggy | Labeled merged | Unlabeled merged | Label coverage of merged | Buggy share of labeled |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Beam | 32,771 | 23,491 | 8,991 | 289 | 2,669 | 15,837 | 18,506 | 4,985 | 78.78% | 14.42% |
| Camel | 30,605 | 25,705 | 4,853 | 47 | 3,491 | 11,048 | 14,539 | 11,166 | 56.56% | 24.01% |
| Flink | 30,046 | 12,724 | 16,880 | 442 | 2,852 | 7,152 | 10,004 | 2,720 | 78.62% | 28.51% |
| Hadoop | 9,001 | 5,057 | 3,615 | 329 | 247 | 3,825 | 4,072 | 985 | 80.52% | 6.07% |
| HBase | 8,920 | 7,037 | 1,446 | 437 | 865 | 4,268 | 5,133 | 1,904 | 72.94% | 16.85% |
| Kafka | 24,327 | 14,618 | 8,988 | 721 | 4,293 | 6,171 | 10,464 | 4,154 | 71.58% | 41.03% |
| Hibernate ORM | 13,834 | 8,875 | 4,730 | 229 | 0 | 4,983 | 4,983 | 3,892 | 56.15% | 0.00% |
| WildFly | 20,599 | 12,703 | 7,780 | 116 | 35 | 10,985 | 11,020 | 1,683 | 86.75% | 0.32% |
| **Total** | **170,103** | **110,210** | **57,283** | **2,610** | **14,452** | **64,269** | **78,721** | **31,489** | **71.43%** | **18.36%** |

## 5. Taxonomy usage by repository

“Used fixing PRs” below means distinct candidate repairing PRs contained in provisional episodes. It does not mean human-accepted ground truth.

| Repository | Detected links | Distinct PRs detected | Eligible links | Strong | Contextual | Episodes | Distinct fixing PRs used | Used / raw PRs | Used / merged PRs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Beam | 14,315 | 13,070 | 3,112 | 2,173 | 939 | 2,280 | 2,878 | 8.78% | 12.25% |
| Camel | 22,239 | 15,349 | 8,241 | 6,068 | 2,173 | 3,143 | 6,643 | 21.71% | 25.84% |
| Flink | 30,692 | 26,555 | 5,367 | 3,813 | 1,554 | 3,353 | 5,079 | 16.90% | 39.92% |
| Hadoop | 7,499 | 5,207 | 650 | 451 | 199 | 481 | 609 | 6.77% | 12.04% |
| HBase | 9,818 | 8,657 | 2,560 | 1,440 | 1,120 | 1,570 | 2,434 | 27.29% | 34.59% |
| Kafka | 17,322 | 15,210 | 3,305 | 2,755 | 550 | 2,583 | 3,154 | 12.97% | 21.58% |
| Hibernate ORM | Not run in `v0.2.0` | Not run | 0 | 0 | 0 | 0 | 0 | 0.00% | 0.00% |
| WildFly | Not run in `v0.2.0` | Not run | 0 | 0 | 0 | 0 | 0 | 0.00% | 0.00% |
| **Published six-project total** | **101,885** | **84,048** | **23,235** | **16,700** | **6,535** | **13,410** | **20,797** | **15.33%** | **23.47%** |

Hibernate and WildFly were restored after `v0.2.0` was created. Their zero taxonomy usage means “not included in this dataset version,” not “no relevant risk episodes exist.”

## 6. Overlap between taxonomy fixing roles and buggy/non-buggy labels

A PR can repair one defect and later be identified as inducing another defect. Therefore a taxonomy fixing PR may also appear in `Buggy_PRs_*`. This is not a collection error: the two datasets answer different questions.

| Repository | Distinct fixing PRs used | Also buggy-labeled | Also non-buggy-labeled | Outside both label collections |
|---|---:|---:|---:|---:|
| Beam | 2,878 | 688 | 2,188 | 2 |
| Camel | 6,643 | 1,396 | 2,719 | 2,528 |
| Flink | 5,079 | 973 | 2,910 | 1,196 |
| Hadoop | 609 | 52 | 448 | 109 |
| HBase | 2,434 | 327 | 1,440 | 667 |
| Kafka | 3,154 | 1,188 | 1,278 | 688 |
| **Total** | **20,797** | **4,624** | **10,983** | **5,190** |

Interpretation:

- `4,624` taxonomy fixing PRs also carry a buggy label because the PR may have fixed one issue while introducing a different later defect.
- `10,983` are in the non-buggy label collection under the prediction-labeling rules.
- `5,190` were valid candidate fixing PRs for taxonomy construction but are outside both prediction-label collections.
- Buggy/non-buggy labels must not be used to decide whether a PR can supply fixing evidence for taxonomy discovery.

## 7. Jira and SZZ source coverage

| Repository | Jira records | Base SZZ rows | Enhanced SZZ rows | Included in `v0.2.0`? |
|---|---:|---:|---:|---|
| Beam | 14,551 | 7,826 | 13,026 | Yes |
| Camel | 27,356 | 28,293 | 53,285 | Yes |
| Flink | 41,555 | 31,467 | 47,847 | Yes |
| Hadoop | 17,761 | 6,409 | 9,239 | Yes |
| HBase | 30,324 | 36,315 | 50,387 | Yes |
| Kafka | 20,325 | 26,055 | 38,564 | Yes |
| Hibernate ORM | 1,000 | 10 | 20 | No |
| WildFly | 1,000 | 210 | 294 | No |

The two new projects require special caution:

- Hibernate has no buggy-labeled PRs, only 10 base SZZ rows, and 1,000 Jira rows. This is evidence of sparse current linkage coverage, not proof that Hibernate has no buggy PRs.
- WildFly has only 35 buggy-labeled PRs despite 12,703 merged PRs. Its very low buggy share should be investigated for collection-window, issue, SZZ, and commit-to-PR mapping limitations before comparison with the Apache projects.
- Both Jira collections contain exactly 1,000 rows, which may indicate an export cap or partial dump. Completeness must be verified before the next taxonomy rebuild.

## 8. Repository-specific interpretation

### 8.1 Beam

- Raw PRs: 32,771; merged: 23,491.
- Labeled merged PRs: 18,506, including 2,669 buggy and 15,837 non-buggy.
- Unlabeled merged PRs: 4,985.
- Taxonomy: 14,315 detected links, 3,112 eligible relationships, 2,280 episodes, and 2,878 distinct fixing PRs.
- Coverage: 12.25% of merged PRs enter provisional taxonomy episodes.
- Nearly all taxonomy-used PRs are present in one of the prediction-label collections; only 2 are outside both.

### 8.2 Camel

- Raw PRs: 30,605; merged: 25,705.
- Labeled merged PRs: 14,539, including 3,491 buggy and 11,048 non-buggy.
- Unlabeled merged PRs: 11,166, the largest unlabeled count among the eight repositories.
- Taxonomy: 22,239 detected links, 8,241 eligible relationships, 3,143 episodes, and 6,643 distinct fixing PRs.
- Coverage: 25.84% of merged PRs enter provisional taxonomy episodes.
- The large difference between eligible relationships and episodes reflects many issues with several PR links and PRs connected to several issue records.

### 8.3 Flink

- Raw PRs: 30,046; merged: 12,724; closed-unmerged: 16,880.
- Labeled merged PRs: 10,004, including 2,852 buggy and 7,152 non-buggy.
- Unlabeled merged PRs: 2,720.
- Taxonomy: 30,692 detected relationships, 5,367 eligible relationships, 3,353 episodes, and 5,079 distinct fixing PRs.
- Coverage: 39.92% of merged PRs, the highest taxonomy share among the six published projects.
- The detected relationship count exceeds the raw PR count because one PR can reference multiple Jira issues.

### 8.4 Hadoop

- Raw PRs: 9,001; merged: 5,057.
- Labeled merged PRs: 4,072, including 247 buggy and 3,825 non-buggy.
- Unlabeled merged PRs: 985.
- Taxonomy: 7,499 detected links, 650 eligible relationships, 481 episodes, and 609 distinct fixing PRs.
- Coverage: 12.04% of merged PRs.
- Hadoop contributes the fewest published taxonomy episodes and has the lowest buggy share among the six published projects, so project-balanced analysis is necessary.

### 8.5 HBase

- Raw PRs: 8,920; merged: 7,037.
- Labeled merged PRs: 5,133, including 865 buggy and 4,268 non-buggy.
- Unlabeled merged PRs: 1,904.
- Taxonomy: 9,818 detected links, 2,560 eligible relationships, 1,570 episodes, and 2,434 distinct fixing PRs.
- Coverage: 34.59% of merged PRs, the second-highest published-project share.

### 8.6 Kafka

- Raw PRs: 24,327; merged: 14,618.
- Labeled merged PRs: 10,464, including 4,293 buggy and 6,171 non-buggy.
- Unlabeled merged PRs: 4,154.
- Taxonomy: 17,322 detected links, 3,305 eligible relationships, 2,583 episodes, and 3,154 distinct fixing PRs.
- Coverage: 21.58% of merged PRs.
- Kafka has the largest buggy share among labeled PRs at 41.03%; this may reflect genuine project differences, stronger SZZ/link coverage, or both, and should not be interpreted causally without coverage analysis.

### 8.7 Hibernate ORM

- Raw PRs: 13,834; merged: 8,875.
- Labeled merged PRs: 4,983, all currently non-buggy; 3,892 merged PRs remain unlabeled.
- Base SZZ rows: 10; enhanced SZZ rows: 20.
- Taxonomy use: 0 because Hibernate is not configured in `v0.2.0`.
- The zero buggy count is not credible evidence of zero defects. Source completeness and SZZ linkage must be repaired or explained before inclusion in comparative analysis.

### 8.8 WildFly

- Raw PRs: 20,599; merged: 12,703.
- Labeled merged PRs: 11,020, including 35 buggy and 10,985 non-buggy; 1,683 merged PRs remain unlabeled.
- Base SZZ rows: 210; enhanced SZZ rows: 294.
- Taxonomy use: 0 because WildFly is not configured in `v0.2.0`.
- The 0.32% buggy share is extremely different from the published Apache projects and should trigger a completeness and mapping audit before cross-project modeling.

## 9. Correct conclusions

1. The local MongoDB contains 170,103 PRs across eight repositories, but only 110,210 are merged.
2. Buggy and non-buggy collections contain 78,721 labeled merged PRs, not the full raw PR population.
3. The remaining 31,489 merged PRs are unlabeled and must not automatically be treated as non-buggy.
4. The published risk taxonomy uses 20,797 distinct fixing PRs from six repositories to form 13,410 provisional issue-level episodes.
5. The 23,235 eligible link count is not a PR count; it counts Jira–PR pairs.
6. The taxonomy currently has zero human-accepted links. All current taxonomy usage counts are provisional candidates.
7. A PR can be a fixing PR for one problem and a buggy/inducing PR for another problem; repair role and prediction label are not mutually exclusive.
8. Hibernate and WildFly are locally available but absent from `v0.2.0`. They need a new version, and their current Jira/SZZ coverage requires investigation first.

## 10. Recommended next actions

1. Verify whether the 1,000-row Hibernate and WildFly Jira collections are complete or capped.
2. Audit Hibernate's 10 base SZZ rows and WildFly's 210 rows before interpreting their buggy-label rates.
3. Complete the Jira–PR human-review gate for the six-project taxonomy.
4. Recalculate accepted episodes and distinct accepted fixing PRs after review.
5. Version any eight-project rebuild separately; do not overwrite `prrt-20261125-v0.2.0`.
6. For prediction, report coverage and performance separately for buggy, non-buggy, and unlabeled merged PRs.
7. For taxonomy discovery, continue using accepted Jira problem text plus accepted fixing-PR text; retain buggy/non-buggy and inducing evidence as separate metadata.
