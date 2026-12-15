# Project context

Read this during triage. It says what the project is, where decisions and known problems are
recorded, which decisions are settled, and facts that often matter in a review.

## What the project is

A final-year project that extends a previous team's pull request defect-prediction system. For each
pull request it builds a **heterogeneous graph** (a graph with several node types) and trains a graph
neural network on it to predict risk.

| Node type | Represents |
|---|---|
| `pr` | The pull request |
| `author` | The person who opened it |
| `commit` | Each commit in the PR |
| `file` | Each changed file |
| `method` | Each changed method (added by the AST extension) |
| `ast` | Syntax tree nodes in the changed region (added by the AST extension) |

Main folders: `DataCollection/`, `SZZAnalysis/`, `Mapping/`, `FeatureExtraction/`,
`HeterogeneousGraphBuilding/` (graph building, training and `ast_pipeline/`),
`Multi-Label-pipeline/`, `tools/`, `docs/`. See `README.md` and `docs/inherited/PIPELINE.md` for the
stage order.

## Where decisions and known problems live

| Source | Use it for |
|---|---|
| `docs/impl/AST/` | Parser choice, data availability, corpus measurements |
| `docs/impl/Graph/` | Node feature design |
| `docs/impl/Feature/` | Feature inventory and expansion plan |
| `KNOWN_ISSUES.md` | Numbered list of inherited and found bugs. Fixed entries are struck through, never deleted. Reference issue numbers in comments. |
| `ATTRIBUTION.md` | What came from the previous team |

Folders move. If a path here does not exist, search `docs/` for the topic rather than assuming the
document is gone.

## Settled decisions (do not reopen)

As of 2026-09-26. Check `docs/impl/` at review time for newer ones.

| Decision | Recorded in |
|---|---|
| Java is parsed with tree-sitter, not javalang | `docs/impl/AST/AST_DATA_AVAILABILITY.md` section 8 |
| "Before" is `merge-base(default branch, PR head)` and "after" is the PR head, not the merge commit | same file, section 2.3 |
| The AST extension covers Java only | `docs/impl/AST/` |
| Wholly added files emit `method` nodes but no `ast` nodes | `AST_NODES_FOR_ADDED_FILES` in `ast_pipeline/prune.py`, `docs/impl/AST/AST_CORPUS_MEASUREMENT.md` |

You **may** flag code that does not implement a decision correctly. For example, the merge-base
decision is settled, but code that computes the merge base against today's branch tip, and so gets
the wrong answer for merge-commit PRs, is a valid finding.

## Facts worth knowing

- GitHub reports removed files with status `removed`, never `deleted`.
- Most projects in the corpus squash or rebase merge. WildFly lands about 42 percent of PRs as real
  merge commits (`AST_DATA_AVAILABILITY.md` section 4.1).
- PR head commits are fetched into `refs/prrisk/pr/<N>` by `tools/fetch_pr_refs.py`.
- File nodes embed the PR-level `patch` text with CodeBERT, so anything that changes which `patch`
  ends up in `PRs_With_Files` changes the file embeddings.
- The repository holds a `.env` with real credentials. Never open, quote or summarise it.
