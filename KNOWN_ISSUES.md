# Known issues in the inherited code

Bugs and mismatches found while reading the previous project's implementation. **None of these is
fixed.** They are recorded so they are on the record rather than rediscovered later, and so that a
decision to fix one is a deliberate act with a date against it.

The migration carried five runtime fixes only, listed in [ATTRIBUTION.md](ATTRIBUTION.md). Nothing
that changes a label, a feature value or a model has been touched, so that a reproduction of their
reported result stays honest.

Full detail with file and line citations is in `docs/PIPELINE.md` §15,
`docs/FEATURE_EXTRACTION.md` §11 and `docs/MULTI_LABEL_PIPELINE.md` §11.

## Priority

Ordered by how much damage each can do while looking like nothing is wrong.

| # | Issue | Effect | Where |
|---|---|---|---|
| 1 | The Jira REST path stores Jira JSON in `raw_data`, but every downstream reader expects CSV column names | If REST succeeds, the step-3 bug corpus matches nothing and the positive class is silently empty. No error is raised. The pipeline only works via the CSV bulk-export path | `docs/PIPELINE.md` §5 |
| 2 | No refactoring or test-file filter in SZZ | A reformat, a licence-header sweep or a mass rename that happens to be the last toucher of a line is attributed as bug-introducing. This is the dominant label-noise source and the main thing PR-SZZ should improve | `docs/PIPELINE.md` §7.4 |
| 3 | PRs filtered out of the buggy path remain eligible as non-buggy | Known bug-carriers can land in the negative class | `Mapping/pr_commit_mapper.py:295` |
| 4 | `SZZ_{KEY}.files` is always `[]` | The writer sets a single `file_path` string; the reader expects `files`. Per-file SZZ detail survives only in the `szz_results/` JSON dump and the `_enhanced` collection. We need that detail later for explanation localisation | `SZZAnalysis/szz_orchestrator.py:154` |
| 5 | The SZZ upsert key omits the file path | When one fix touches several files that blame to the same introducing commit, the rows collapse to one document, last write wins | `SZZAnalysis/szz_orchestrator.py:138` |
| 6 | `config_loader` reads `mongodb.connection_string` and `mongodb.database_name`; the YAML has no top-level `mongodb:` key at all | Both lookups always miss and fall through to the caller's hardcoded default. Editing the YAML has no effect | `config/config_loader.py` |
| 7 | Three output directories in `llm_oracle_labeling` are never created | `AcceptedLabels/`, `HumanEscalation/` and `ModelIntermediateOutputs/{model}/` are written with a bare `to_csv`. On a clean checkout this raises `FileNotFoundError`, which is swallowed and surfaces as a confusing crash one loop later | `Multi-Label-pipeline/llm_oracle_labeling/` |
| 8 | Risk-type labels are mapped by positional index into `RISK_TYPE_LABELS` | Reordering that list silently relabels the entire dataset. No name lookup, no assertion | `Multi-Label-pipeline/extract_and_assign_labels.py:78-91` |
| 9 | Escalated PRs are removed from the pool and never returned | The loop permanently discards exactly its hardest, most informative examples. `human_needed_*.csv` is write-only, nothing reads it | `Multi-Label-pipeline/llm_oracle_labeling/merger.py` |
| 10 | `Non-risky` is unreachable through the loop | The candidate pool is restricted to PRs that have SZZ origin issues, while the oracle's rules forbid returning `Non-risky` when such issues exist. The class can only enter via the hand-built seed | `docs/MULTI_LABEL_PIPELINE.md` §5.2, §11 |
| 11 | `commits(first: 100)` with no pagination | Long-lived PRs are truncated, so step 4 can miss their SHAs | `DataCollection/PRCollection/github_pr_collector.py:262` |
| 12 | Incremental fetch assumes PR number and date move together | Can terminate early and miss PRs | `DataCollection/PRCollection/github_pr_collector.py:385` |
| 13 | Token rotation on `RATE_LIMITED` without sleeping | Tight retry loop when only one token is configured | `DataCollection/PRCollection/github_pr_collector.py:135-139` |
| 14 | `SZZ_*_enhanced` uses `insert_many` | Duplicate rows on every re-run. The collection has no readers anywhere, so it is diagnostic only | `SZZAnalysis/szz_pydriller_native_enhanced.py:313` |
| 15 | Step 2 is skipped silently when no GitHub token is present | Missing credentials surface as an empty dataset several steps later | `run_pipeline.py:85-87` |
| 16 | Commit-origin validation never runs | `--repo-path` is never passed by `run_pipeline.py`, so `validation_criteria` records a check that did not happen | `Mapping/pr_commit_mapper.py` |
| 17 | Three `mapping.*` knobs are unreachable from YAML | Editing them silently has no effect | `Mapping/pr_commit_mapper.py:133-140` |
| 18 | The non-buggy set is recomputed with `delete_many` | Not incremental, so labels churn between runs as the two-year cutoff moves | `Mapping/pr_commit_mapper.py:309` |
| 19 | `get_mapping()` is defined twice, identically | Harmless in itself, but a signal the file has not been reviewed | `config/config_loader.py:121,125` |
| 20 | Two conflicting `MODELS_CONFIG` constants | The live one is in `pipeline.py`. The one in `config.py` is unused **and** names different model tags than the ones actually called. Reading `config.py` alone gives the wrong answer about which models were used | `Multi-Label-pipeline/llm_oracle_labeling/` |
| 21 | Stale numeric column names in the selection preprocessor | Three `author_*` features pass through unscaled while their renamed originals are skipped, distorting the L1 logistic regression and the distance-based diversity step | `Multi-Label-pipeline/uncertainty_selection/config.py:37-43` |
| 22 | The prompt truncation guard makes over-long prompts longer | On overflow it adds a `truncation_notice` key and re-serialises | `Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py:149-153` |
| 23 | No retry on LLM failure | One transient timeout costs a PR its consensus | `Multi-Label-pipeline/llm_oracle_labeling/` |

## README claims that are not true of the code

The inherited `README.md` describes fields that do not exist. Our `README.md` does not repeat them,
but anyone reading their documentation should know.

| Claimed | Reality |
|---|---|
| `Features_*` holds SZZ metrics: `szz_issue_count`, `szz_issue_keys`, `szz_origin_issues` | None exist. Grepping the 1,784-line extractor for `szz` returns zero matches |
| Review metrics: `review_comments`, `participants_count` | Do not exist. No PR review, comment or approval data is collected anywhere |
| Text metrics include `sentiment` | Does not exist. No sentiment analysis in the codebase |
| `textstat` is used for readability | Declared in `requirements.txt` and never imported. Readability is a hand-rolled Coleman-Liau |
| Field names `changed_files`, `code_churn`, `body_length`, `author_prior_commits`, `author_experience_days` | Paraphrases. The real keys are `files_changed`, `total_churn`, `description_length`, `author_prior_prs_in_project`, `author_account_age_days` |

## Design decisions worth revisiting

Not bugs, but choices that our work may want to change.

- **The oracle never sees the code.** It reads the PR title, the PR description and linked issue
  text, so it classifies risk by what symptom a later bug report described, not by what the change
  did. `cleaned_diff` is already loaded and simply never inserted into the prompt. That makes these
  symptom labels rather than code-risk labels, and it makes issue-text-only classification a strong
  and cheap baseline to beat.
- **Fifteen fixed iterations, no early stopping**, regardless of convergence.
- **Stratification on one label only**, so rare labels can vanish from a bootstrap and the trainer
  then raises rather than skipping.
- **No evaluation of the risk-type classifier exists.** No metric, no held-out split, no baseline.
  What is measured is oracle agreement, not model accuracy.
