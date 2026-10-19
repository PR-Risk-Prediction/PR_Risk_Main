# Attribution

This repository continues a previous final-year project. Most of the data-collection pipeline and
the whole heterogeneous graph builder are inherited work, copied here so we can modify them without
touching the original.

## Source

**Repository:** `https://github.com/ThejithaR/Prism_Backup_Final`

It is a single repository with several long-lived branches rather than one linear history. Three of
them matter to us.

| Branch | Tip | Date | What it holds |
|---|---|---|---|
| `DataCollection` | `3fcc897` | 2026-07-01 | The six-step data-collection pipeline and the multi-label sub-pipeline |
| `risk_score_final` | `82e33f5` | 2026-09-06 | `HeterogeneousGraphBuilding/`, the GNN, and the risk-scoring scripts |
| `pr_file_link_07_03` | `c4c6b2b` | 2026-07-01 | Parallel work, **not migrated**, see below |

## What came from where

| Path here | Source branch |
|---|---|
| `config/` | `DataCollection` |
| `DataCollection/` | `DataCollection` |
| `SZZAnalysis/` | `DataCollection` |
| `Mapping/` | `DataCollection` |
| `FeatureExtraction/` | `DataCollection` |
| `Multi-Label-pipeline/` | `DataCollection` |
| `tools/` | `DataCollection` |
| `run_pipeline.py` | `DataCollection` |
| `requirements.txt` | `DataCollection` |
| `HeterogeneousGraphBuilding/` | `risk_score_final` |
| `db_name.json` | `risk_score_final`, values retargeted to our namespace |
| `requirements-graph.txt` | `risk_score_final`, was `requirements.txt` there |

File and directory names are kept exactly as they were, deliberately. It means our tree stays
diffable against theirs, so at any point we can show precisely what we changed and why.

## Our changes so far

Five runtime fixes, all made while bringing their pipeline up on Windows. None of them changes a
label, a feature value or a model. They were uncommitted working-tree changes in the source clone and
are carried here as part of the copy.

| File | Change | Why |
|---|---|---|
| `requirements.txt` | added `PyYAML>=6.0` | Missing, so the very first import failed |
| `run_pipeline.py` | `sys.executable` in place of the string `"python"` in all six subprocess calls | On Windows `CreateProcess` does not honour `PATH` for a bare `python`, so child stages resolved to the base interpreter and could not see the venv |
| `FeatureExtraction/comprehensive_feature_extractor.py` | `load_github_tokens()` reads a `.env` relative to the file, with an environment-variable fallback | It had a hardcoded absolute path to another machine |
| `DataCollection/IssueCollection/jira_issue_collector.py` | credentials fall back to the environment; `authenticate()` degrades to anonymous instead of returning failure | An Atlassian Cloud token is not valid against a self-hosted Jira, and anonymous access works |
| `config/pipeline_config.yml` | `jira.base_url` set to Apache | It shipped pointing at a Red Hat tenant, which returns 410 for Apache project keys |

Anything else we change from here on is ours and should be visible in the git log.

## Recovered files

Four things were deleted from the source repository but are useful to us. They are quarantined in
`recovered/` and are **not** wired into the runnable tree. See `recovered/README.md`.

| What | Recovered from |
|---|---|
| `attach_issue_ticket_features/prepare_labeling.py` and its README | `f90b51d`, 2025-12-19 |
| `notebooks/llm_oracle_labeling_pipeline.ipynb` | `6e9407c`, 2026-01-09 |
| `experimental_data_V2/` train, val and test splits, 24 files | branch `author_link_similarity_final` (`4be0c11`) |
| `checkpoints_s2/best_model.pt` | `3a580a5^`, before the 2026-07-01 cleanup. Stored under `artifacts/`, gitignored |

## Not migrated

**Branch `pr_file_link_07_03`.** It has real work that `risk_score_final` does not: a disk-caching
`FileContentFetcher`, a file-overlap sibling-PR selector, batched CodeBERT embedding, and larger
`train_gnn.py`, `tune_hyperparameters.py` and `data_utils.py`. Neither branch is a superset of the
other, and `risk_score_final` is the one the previous team finished on.

We are deliberately not taking it yet. There may be a reason it was never merged, and that is worth
understanding before we adopt it. The caching fetcher in particular is something we will want before
AST work starts fetching two versions of every changed file, so this is a follow-up rather than a
discard.

**Their `.env`.** It contains live GitHub and Jira tokens. Not copied. Those tokens should be
rotated regardless of what we do, since they have been present on at least one shared machine.

**Their MongoDB databases and dumps.** We regenerate our own data with the modified pipeline, into a
`prrisk_*` namespace. The inherited `prism_*` databases are left untouched.

## Documentation

Everything in `docs/` is **our** analysis of the inherited code, not inherited documentation. It was
written while reading their implementation and is a secondary source: accurate on mechanism, but it
records our reading rather than their intent. Where it makes a claim about their code, that claim is
cited to a file and line so it can be checked.

One such claim has already turned out to be wrong and is corrected in place, in
`docs/inherited/MULTI_LABEL_PIPELINE.md` §11.
