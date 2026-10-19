# Known issues in the inherited code

Bugs and mismatches found while reading the previous project's implementation.
The tables below preserve the original findings; the dated updates state which
parts have since been addressed.

## Update 2026-09-21

The SZZ/PR-SZZ comparison workflow fixes the stage-3 part of issue 1 (REST and CSV
resolution formats), issues 4 and 5 (preserved files and per-issue pairs), and issue
14 when run through the shared orchestrator (diagnostics use the selected database
and are replaced on rerun). Other downstream readers of Jira raw data still need
their own normalization. PR-SZZ enrichment addresses issue 11 for comparison runs,
including GraphQL pagination beyond REST's commit limit. Experiment snapshots
freeze the observation date for issue 18. Changed labels invalidate features.
The mapping CLI now reads the configured observation period; other existing
mapping policy limitations remain. See [SZZAnalysis/README.md](SZZAnalysis/README.md).

The original migration carried five runtime fixes, listed in [ATTRIBUTION.md](ATTRIBUTION.md).
The subsequent comparison changes above can affect the recovered corpus and stored evidence;
recompute both methods rather than mixing historical and newly generated results.

Full detail with file and line citations is in `docs/PIPELINE.md` §15,
`docs/FEATURE_EXTRACTION.md` §11 and `docs/MULTI_LABEL_PIPELINE.md` §11.

Issues 1 to 23 were found by reading the code. Issues 24 to 26 were found later by measuring against
the live database, and are listed in their own table because two of them would rank near the top of
the first one. Numbering is append-only so that references from the component READMEs stay valid.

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

## Found by measurement, not by reading

Added 2026-09-14 during the AST data-availability study. Every row here was verified against
`prism_kafka_test`, not inferred from the code. Evidence and method in
[docs/impl/AST_DATA_AVAILABILITY.md](docs/impl/AST_DATA_AVAILABILITY.md).

| # | Issue | Effect | Where |
|---|---|---|---|
| 24 | The PR-level file list keeps the **first** commit's row for each filename, including its `blob_url` | The graph builder fetches that URL and embeds the result with CodeBERT, so **every file embedding describes an intermediate state of the file rather than what the PR proposes**. On a 22-commit PR that can be a completely different file. Verified on six PRs where a file was touched more than once: first commit every time. The per-commit rows under `commits[].files[]` are correct, so the fix is a re-aggregation, not a re-fetch | `HeterogeneousGraphBuilding/prepare_prs_with_files.py:268` |
| 25 | **37% of PRs in `PRs_With_Files_*` have no file data at all** | 2,594 of 6,993 Kafka PRs have an empty or absent `files` array, so they silently contribute nothing downstream. Root cause not established. Candidates are rate-limit failures during the original run, unreachable commits, and the 14 MB document guard | `HeterogeneousGraphBuilding/prepare_prs_with_files.py` |
| 26 | `previous_filename` is dropped for renamed files | 1,419 Kafka rows have `status == "renamed"` and **none** carries the old path, so the before-side version cannot be located. A rename then reads as a pure addition, which fabricates a large false edit script, or gets discarded. The field is already present in the API response being parsed | `HeterogeneousGraphBuilding/dual_api_fetcher.py:242-250` |

**Two things that turned out to be fine**, recorded so they are not re-investigated:

- **Squash merges are handled in the mapping.** `Mapping/pr_commit_mapper.py` joins SZZ commits to PRs
  on `$or: [commits.sha, merge_commit_sha]`. Sampling 600 bug-introducing commits, **46.8% match only
  through `merge_commit_sha`**, so without that arm roughly half the buggy label set would vanish.
- **GitHub still serves PR commits after a squash.** `refs/pull/N/head` survives and resolves to the
  `commits[-1].sha` we already store.

One open question raised by the same sampling: **30.5% of bug-introducing commits match no PR at
all.** Candidates are direct pushes to main, PRs outside the collected window, and issue 11's
100-commit page limit. Not investigated.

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
