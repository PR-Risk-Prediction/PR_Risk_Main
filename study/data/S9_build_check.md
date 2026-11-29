# S9 build check

This page reports the version 6 graphs of the Kafka corpus (method and AST nodes from each PR's real change) and the checks on them. It is written by `study/s9_checks.py summary`. The plan is `docs/studies/S9_BUILD_PLAN.md`.

## What was built

Graphs `kafka_S9`, graph version 6.0-code-nodes, pipeline 3de2ede25a674fda (the code of commit 3e72e5a3), lizard 1.21.0, tree-sitter 0.26.0, tree-sitter-java 0.23.5, git version 2.47.1.windows.2.

| Outcome | PRs |
|---|---:|
| built | 4,395 |
| skipped | 4 |

| Why a PR was not built | PRs |
|---|---:|
| the recorded commit list stops at 100 | 4 |

4,395 graphs. 3,179 PRs change Java and 1,216 (27.7%) do not, so their method and ast types are empty (decision D7). 0 graphs have more than 100,000 nodes.

| Nodes per graph | median | p90 | p99 | max |
|---|---:|---:|---:|---:|
| all types | 241 | 3,174 | 11,789 | 39,524 |
| pr | 1 | 1 | 1 | 1 |
| commit | 3 | 12 | 39 | 91 |
| file | 4 | 20 | 69 | 276 |
| author | 2 | 2 | 3 | 9 |
| method | 7 | 69 | 254 | 911 |
| ast | 220 | 3,067 | 11,502 | 38,386 |

| Sub-tokens per node | nodes | 99th percentile | nodes over it | tokens cut | max |
|---|---:|---:|---:|---:|---:|
| method | 109,674 | 20 | 0.86% | 1.03% | 66 |
| ast | 4,874,731 | 6 | 0.67% | 1.91% | 26 |

Files 39,725, of them Java 25,368. Java files with a missing side 0, over the parse error budget 0, diffed without the bottom-up phase 93. Merge-commit rows outside the real change 223,243, kept 4,496. Files without a commit edge 151. Pickles 794 MB, 0.785 s per PR.

## Checks

| Check | Result | Date |
|---|---|---|
| s4-diff | pass: 300 PRs, 41 columns, 0 differences | 2026-11-25 |
| legacy | pass: 50 of 50 Stage 1 graphs identical | 2026-11-26 |
| rebuild | pass: 50 of 50 graphs identical when built again, largest 39,524 nodes, 50 with identical bytes | 2026-11-26 |
| inherited | pass: 1,060 of 1,066 PRs with one stored commit equal Stage 1 up to file order, 6 lost a commit when they were collected, 0 other differences | 2026-11-26 |
| unseen | pass: 1,164 of 25,368 Java files have no method node, 0 of them with a code change | 2026-11-26 |
| methods | pass: 46,079 changed methods, 57,000 added or deleted and 12,891 files changed outside methods, 0 of them without a node. 470 of 632,878 unchanged methods have one | 2026-11-26 |
| d6 | in_method uses max: mean minus max +0.0002, the rule needs +0.02 | 2026-11-27 |
