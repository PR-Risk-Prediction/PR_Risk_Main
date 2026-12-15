# AST corpus measurement: Kafka, 4,399 pull requests

> **Status: result.** This is the measurement
> [EXTENDING_THE_GNN.md §5.4.3](../../design/EXTENDING_THE_GNN.md#543-what-we-do-instead) requires before any
> size bound is chosen. That section is explicit that a threshold must be anchored to data rather
> than picked, after an earlier draft's caps turned out to be invented.
>
> Produced by `tools/measure_ast_corpus.py` on 2026-09-25 against `prism_kafka_test` and
> `repos/kafka_repo`. Raw records in `artifacts/ast_corpus_kafka/`.
>
> **Superseded.** The size distribution of the graphs that training uses comes from the version 6 build,
> which reads each PR's real change and counts the fixed pipeline's nodes. It is written by
> `study/s9_checks.py summary` to `study/data/S9_build_check.md` once the full build has run. The numbers
> below stay as the record of the first run.

> [!WARNING]
> **The counts below are provisional.** They were produced before the fixes that followed the
> review of PR #3. Several of those fixes change what is counted:
>
> - One-token edits (`<` to `<=`, `int` to `long`, `private` to `public`) and swapped statements
>   were invisible, so those methods are missing. 39 PRs that touched Java produced no nodes at
>   all; two checked by hand were exactly these edits.
> - Overloads and constructors were merged into one method node.
> - Every renamed file was treated as added, because `previous_filename` was never collected. So
>   the added-method share below (72%) includes all renamed files.
> - The construct counts (`n_if`, `n_loop` and the rest) were zero for every method in an added
>   file.
>
> Parse failures (0) and the conclusions about the size distribution are not expected to change.
> The run will be repeated with the fixed pipeline, using the pinned `lizard==1.21.0`; this run
> used 1.24.0.

---

## 1. What ran

| | |
|---|---|
| Pull requests attempted | **4,399** (every Kafka PR with file data) |
| With at least one Java file | 3,329 (75.7%) |
| **With no Java file at all** | **1,070 (24.3%)** |
| File versions parsed | **147,817** |
| **Parse failures** | **0 (0.000%)** |
| Wall time | 188.7 min, 0.39 PR/s |

**Zero parse failures across 147,817 real file versions**, spanning fifteen years of Kafka history
including code that predates several Java releases. That settles the error-tolerance question: the
`parse_ok` path exists for correctness, not because it fires often.

---

## 2. The distribution

### AST nodes per pull request

| | n | median | p90 | p95 | p99 | max | mean | total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| per PR | 3,329 | **468** | 4,045 | 6,487 | 13,751 | **97,769** | 1,520 | 5,060,644 |
| per method | 89,432 | **23** | 136 | 212 | 462 | 9,189 | 57 | 5,060,644 |
| method nodes per PR | 3,329 | **18** | 210 | 376 | 1,009 | 2,639 | 82 | 272,145 |

### How concentrated the mass is

| The largest | PRs | Share of all nodes |
|---|---:|---:|
| 50% | 1,665 | 94.8% |
| **10%** | 333 | **54.7%** |
| 5% | 167 | 38.2% |
| 1% | 34 | 15.1% |

### How many pull requests exceed a threshold

| Threshold | PRs over it | Share |
|---|---:|---:|
| 1,000 nodes | 1,144 | 34.4% |
| 5,000 | 239 | 7.2% |
| 10,000 | 70 | 2.1% |
| **20,000** | **11** | **0.3%** |
| 50,000 | 1 | 0.03% |

---

## 3. What this says about bounding

**The tail is real, and smaller than feared.** The median PR produces 468 nodes, which is nothing.
Only **11 pull requests in the whole corpus exceed 20,000 nodes**, and exactly one exceeds 50,000.
This is a long thin tail, not a broad heavy one.

**A cap on the mean would be the wrong instrument**, exactly as
[§5.4.2](../../design/EXTENDING_THE_GNN.md#542-does-it-need-bounding-at-all) argued. A cap low enough to
constrain the 0.3% would truncate the 99.7% that need no constraint at all.

**Node-budget batching is confirmed as the right one, and is comfortable.** With the current
`BATCH_SIZE = 16` and random ordering:

```
mean nodes per PR          1,520
mean batch of 16          24,323 nodes
worst single PR           97,769 nodes   (64x the mean)
a batch containing it    120,572 nodes   (5x a typical batch)
```

So the worst case is a 5x memory spike, not a 60x one, because a single outlier is diluted by
fifteen ordinary pull requests. A node budget bounds it completely: batches fill to the budget, and
the one 97,769-node pull request takes a batch to itself.

**The budget itself should come from GPU memory, not from this table.** What the measurement
establishes is that a budget is *feasible* and that almost nothing is excluded by it. A starting
value of around 50,000 nodes would give roughly 32 pull requests per typical batch and isolate
exactly one outlier, but it needs calibrating against the 16 GB card rather than against the
distribution.

**Node count does not track file count.** PR #10299 produces 43,377 nodes from **7** Java files,
while PR #7378 produces 24,149 from **619**. Batching on file count, or capping files per PR, would
miss the actual driver.

| The ten largest | Nodes | Java files | Methods | Seconds |
|---|---:|---:|---:|---:|
| PR #7997 | 97,769 | 160 | 1,196 | 15.6 |
| PR #10299 | 43,377 | **7** | 188 | 2.1 |
| PR #4991 | 38,321 | 269 | 535 | 15.3 |
| PR #9874 | 32,126 | 266 | 664 | 16.9 |
| PR #4832 | 25,218 | 35 | 218 | 2.7 |
| PR #10765 | 24,244 | 73 | 402 | 7.1 |
| PR #7378 | 24,149 | **619** | 1,117 | 32.7 |
| PR #6221 | 23,888 | 36 | 380 | 5.9 |
| PR #9520 | 23,650 | 166 | 878 | 16.9 |
| PR #8069 | 23,284 | 20 | 229 | 3.3 |

---

## 4. Edit actions at corpus scale

| Action | Count | Share |
|---|---:|---:|
| inserted | 2,094,622 | 41.4% |
| unchanged | 1,662,651 | 32.9% |
| deleted | 1,145,101 | 22.6% |
| **moved** | **82,316** | **1.6%** |
| updated | 75,954 | 1.5% |

**82,316 moves detected.** This is the number that justifies the tree diff over line-range
intersection. A line diff reports every one of these as a large delete plus a large insert, which is
the maximally wrong signal for exactly the refactoring changes that are the dominant source of SZZ
label noise. 1.6% of actions sounds small until you note it is 82,000 opportunities to mistake a
refactor for a rewrite.

**75,954 updates** are the second thing a line diff cannot express: a node kept with its value
changed, such as a renamed identifier, rather than deleted and reinserted.

### Method change kinds

| Kind | Count | Share |
|---|---:|---:|
| added | 195,214 | 71.7% |
| modified | 56,101 | 20.6% |
| renamed | 12,430 | 4.6% |
| deleted | 8,400 | 3.1% |

72% of method nodes come from added files. Those files emit no `ast` nodes by the decision in
[NODE_FEATURE_DESIGN §2.3a](../Graph/NODE_FEATURE_DESIGN.md#23a-added-files-emit-method-nodes-but-no-ast-nodes),
but they do emit method nodes carrying real complexity and size measurements, which is the intent.

---

## 5. Storage

| | Count | Numeric size |
|---|---:|---:|
| `ast` nodes | 5,060,644 | 223 MB at 11 float32 |
| `method` nodes | 272,145 | 38 MB at 35 float32 |
| **Total numeric** | | **~260 MB** |

Plus spans, identifier token lists and edge indices, so plan for roughly 1 GB per project once
serialised. That is comfortable locally and needs watching on the shared server, which has about
23 GB free.

---

## 6. Two things this surfaced

**24.3% of pull requests have no Java file at all.** 1,070 of 4,399. Those PRs produce no `method`
and no `ast` nodes, and today `data_utils.py` **drops a graph entirely when any listed node type is
empty**. Without an empty-type policy, adding these node types would silently discard a quarter of
the training set. This moves from a known item to a blocking one.

**Throughput is 0.39 PR/s, not the 0.5 estimated.** The estimate came from the first 25 PRs, which
are the oldest and smallest in the corpus; later ones touch far more files. A full corpus pass is a
**3-hour job**, so it is not something to run casually inside an experiment loop. Persist the built
graphs.
