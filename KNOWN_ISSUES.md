# Known issues in the inherited code

Bugs and mismatches found while reading the previous project's implementation. Recorded so they are
on the record rather than rediscovered later, and so that a decision to fix one is a deliberate act
with a date against it.

**Fixed entries are struck through and kept, never deleted**, with the date and what the fix
actually changed. An entry that disappears looks like an entry that was never there.

The migration itself carried five runtime fixes only, listed in
[ATTRIBUTION.md](ATTRIBUTION.md), and touched nothing that changes a label, a feature value or a
model, so that a reproduction of their reported result stayed honest.

**That constraint was lifted on 2026-09-22.** Issues 24 and 27 both change feature values, and they
were fixed deliberately because the feature-expansion study cannot be built on a file embedding that
describes the wrong version of the file. Graphs built before that date are not comparable with
graphs built after. No graphs had been built on our side at the time, so nothing needed rebuilding,
and the reproduction baseline will be run in both configurations so the difference is measured
rather than assumed.

Full detail with file and line citations is in `docs/inherited/PIPELINE.md` §15,
`docs/inherited/FEATURE_EXTRACTION.md` §11 and `docs/inherited/MULTI_LABEL_PIPELINE.md` §11.

Issues 1 to 23 were found by reading the code. Issues 24 onwards were found later by measuring
against the live database, and are listed in their own table because two of them would rank near the
top of the first one. Numbering is append-only so that references from the component READMEs stay
valid.

## Priority

Ordered by how much damage each can do while looking like nothing is wrong.

| # | Issue | Effect | Where |
|---|---|---|---|
| 1 | The Jira REST path stores Jira JSON in `raw_data`, but every downstream reader expects CSV column names | If REST succeeds, the step-3 bug corpus matches nothing and the positive class is silently empty. No error is raised. The pipeline only works via the CSV bulk-export path | `docs/inherited/PIPELINE.md` §5 |
| 2 | No refactoring or test-file filter in SZZ | A reformat, a licence-header sweep or a mass rename that happens to be the last toucher of a line is attributed as bug-introducing. This is the dominant label-noise source and the main thing PR-SZZ should improve | `docs/inherited/PIPELINE.md` §7.4 |
| 3 | PRs filtered out of the buggy path remain eligible as non-buggy | Known bug-carriers can land in the negative class | `Mapping/pr_commit_mapper.py:295` |
| 4 | `SZZ_{KEY}.files` is always `[]` | The writer sets a single `file_path` string; the reader expects `files`. Per-file SZZ detail survives only in the `szz_results/` JSON dump and the `_enhanced` collection. We need that detail later for explanation localisation | `SZZAnalysis/szz_orchestrator.py:154` |
| 5 | The SZZ upsert key omits the file path | When one fix touches several files that blame to the same introducing commit, the rows collapse to one document, last write wins | `SZZAnalysis/szz_orchestrator.py:138` |
| 6 | `config_loader` reads `mongodb.connection_string` and `mongodb.database_name`; the YAML has no top-level `mongodb:` key at all | Both lookups always miss and fall through to the caller's hardcoded default. Editing the YAML has no effect | `config/config_loader.py` |
| 7 | Three output directories in `llm_oracle_labeling` are never created | `AcceptedLabels/`, `HumanEscalation/` and `ModelIntermediateOutputs/{model}/` are written with a bare `to_csv`. On a clean checkout this raises `FileNotFoundError`, which is swallowed and surfaces as a confusing crash one loop later | `Multi-Label-pipeline/llm_oracle_labeling/` |
| 8 | Risk-type labels are mapped by positional index into `RISK_TYPE_LABELS` | Reordering that list silently relabels the entire dataset. No name lookup, no assertion | `Multi-Label-pipeline/extract_and_assign_labels.py:78-91` |
| 9 | Escalated PRs are removed from the pool and never returned | The loop permanently discards exactly its hardest, most informative examples. `human_needed_*.csv` is write-only, nothing reads it | `Multi-Label-pipeline/llm_oracle_labeling/merger.py` |
| 10 | `Non-risky` is unreachable through the loop | The candidate pool is restricted to PRs that have SZZ origin issues, while the oracle's rules forbid returning `Non-risky` when such issues exist. The class can only enter via the hand-built seed | `docs/inherited/MULTI_LABEL_PIPELINE.md` §5.2, §11 |
| 11 | `commits(first: 100)` with no pagination | Long-lived PRs are truncated, so step 4 can miss their SHAs. **Measured 2026-11-20 (study S4): 4 of the 4,399 study PRs stop at exactly 100 recorded commits while the PR has more, so their real change cannot be checked and the study leaves them out** | `DataCollection/PRCollection/github_pr_collector.py:262` |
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
[docs/impl/AST/AST_DATA_AVAILABILITY.md](docs/impl/AST/AST_DATA_AVAILABILITY.md).

| # | Issue | Effect | Where |
|---|---|---|---|
| 24 | ~~The PR-level file list keeps the **first** commit's row for each filename, including its `blob_url`~~ **FIXED 2026-09-22** | The graph builder fetches that URL and embeds the result with CodeBERT, so **every file embedding describes an intermediate state of the file rather than what the PR proposes**. On a 22-commit PR that can be a completely different file. Verified on six PRs where a file was touched more than once: first commit every time. The per-commit rows under `commits[].files[]` are correct, so the fix is a re-aggregation, not a re-fetch. **Fix: the aggregation now takes the last commit that touched each file for `blob_url` and `sha`, keeps the running totals, and nets the status across the PR. Replayed over 400 multi-commit PRs and 21,721 file rows: 26.3% of rows get a corrected `blob_url`. Stored data is unchanged until the collection is re-run.** Corrected 2026-09-26: this entry first said `patch` was fixed too. It is not, because the per-commit endpoint's `patch` covers one commit only; see issue 29. **Checked 2026-11-20 (study S4): all 4,395 Kafka PRs checked still follow the original first-row aggregation, so every graph built so far, the study's included, does too** | `HeterogeneousGraphBuilding/prepare_prs_with_files.py:268` |
| 25 | **37% of PRs in `PRs_With_Files_*` have no file data at all** | 2,594 of 6,993 Kafka PRs have an empty or absent `files` array, so they silently contribute nothing downstream. Root cause not established. Candidates are rate-limit failures during the original run, unreachable commits, and the 14 MB document guard | `HeterogeneousGraphBuilding/prepare_prs_with_files.py` |
| 26 | ~~`previous_filename` is dropped for renamed files~~ **FIXED 2026-09-22** | 1,419 Kafka rows have `status == "renamed"` and **none** carries the old path, so the before-side version cannot be located. A rename then reads as a pure addition, which fabricates a large false edit script, or gets discarded. The field is already present in the API response being parsed. **Fix: the field is now copied in `fetch_commit_files_rest`. Existing rows still lack it, so PRs containing a renamed file need re-fetching before the value is present**. Until then the study reads renames from the local clone (`study/real_pr.py`) | `HeterogeneousGraphBuilding/dual_api_fetcher.py:242-250` |
| 27 | ~~`is_deleted` on the `file` node never fires~~ **FIXED 2026-09-22** | `FileNodeEncoder.encode` tested `status == 'deleted'` but GitHub emits `removed`. Measured over 141,638 Kafka file rows: modified 119,835, added 17,279, renamed 2,678, removed 1,846, **deleted 0**. So the flag was permanently zero and the 1,846 removed files carried an all-zero change-type one-hot. Only the default encoder was affected; `node_encoders_with_embedding.py:484` already accepted both spellings, which is why this survived. **Fix: accept `removed` and `deleted`** | `HeterogeneousGraphBuilding/graph_building/node_encoders.py:346` |
| 28 | ~~`pr_auc` is computed with the trapezoid arguments swapped~~ **FIXED 2026-09-22** | `trapezoid(recall_vals, precision_vals)` integrates the wrong variable, so every validation `pr_auc` logged during training was meaningless. Swapping the arguments does not fix it either: `precision_recall_curve` returns recall in decreasing order, so the trapezoid comes out negative. On a synthetic check the three candidates give 0.4025, -0.9240 and 0.9240, where the last is the true average precision. Only the test-set figure in `train_gnn.py:857` was correct, because it already used `average_precision_score`. **Fix: use `average_precision_score` here too** | `HeterogeneousGraphBuilding/graph_training/model_train.py:149` |
| 29 | ~~The PR-level `patch` is one commit's diff, not the PR's~~ **FIXED 2026-12-12 for the version 6 build** | Rows come from the per-commit endpoint, whose `patch` covers only that commit's change to the file. On a PR that edits a file in several commits, the stored patch describes one of those edits, the last since issue 24's fix and the first before it, and never the PR's whole change. File nodes embed this text only when `--use-embeddings` is on, which it is not by default. **Must be fixed before the embedding experiment runs.** The PR heads are now local, so the patch can be rebuilt from `merge-base..head` with git. Found by the Claude review of PR #3, 2026-09-26. **Fix: the version 6 build with `--text-embeddings` (Stage 3 CF study) embeds each real-change file's own PR diff, made from the PR's base and head with git and difflib (`graph_building/pr_diff.py`), so it no longer reads the stored `patch`. Checked on 25 Kafka PRs: every stored text equals the diff rebuilt from git, and every file embedding equals the seniors' encoder run on it. The stored `patch` is unchanged, and the legacy `--use-embeddings` build still embeds it.** | `HeterogeneousGraphBuilding/prepare_prs_with_files.py:297` |
| 30 | **Per-file line counts are summed across commits, so churn is overstated** | `files[].additions` and `deletions` add each commit's counts, so a line changed in two commits counts twice. Against the PR-level `additions` and `deletions` in `Features_*`, over 4,398 Kafka PRs, the summed churn is 1.14 times higher at the median, 17.8 times at the 90th percentile, and more than 10% higher for 53.8% of PRs. The buggy-to-clean churn ratio is 4.23 summed and 3.42 from the PR-level totals. **Cause of the long tail confirmed 2026-11-20 (study S4): merge commits.** A merge of the default branch into the PR branch is fetched like any other commit, so the base branch's changes land in `files[]`, and in the file nodes. Over 4,395 Kafka PRs, 24.7% have file nodes for files the PR did not change. These are 82.3% of all file nodes (186,974 of 227,075) and carry 81.2% of all file-node lines, and 99.4% of them sit in the 15.5% of PRs whose branch has merge commits. The PR-level totals are right: the local clone's diff from base to head reproduces all eight PR-level inputs for 4,393 of the 4,395 PRs (see issue 32 for the other two). **Any size control must use the PR-level totals.** Found 2026-09-26 | `HeterogeneousGraphBuilding/prepare_prs_with_files.py` |
| 31 | **`PRs_With_Files` silently drops commits whose file fetch failed** | The collector keeps a commit only if the file fetch returned files, then replaces the PR's commit list with the commits it kept. A failed fetch therefore removes the commit and every file it changed, with no error. Over the 4,395 study PRs (2026-11-20): 150 PRs lack 193 of 23,566 commits. Merge commits aside, 104 PRs lack 117 commits that changed files, and in 26 PRs whole files of the PR have no node in the graph (137 files, and PR 12383 lacks 66 of its 75). The study's smaller-PR tests leave these PRs out (`study/data/kafka_reproduce.csv`, column `not_eligible`). Found by the study's reproduce test (S4) | `HeterogeneousGraphBuilding/prepare_prs_with_files.py:258-263` |
| 32 | **Two PRs have test and source inputs of 0 although they changed files** | `ML_Features` gives PRs 11599 and 11786, which changed 9 and 2 files, a `src_files_count` and `src_churn` of 0, and PR 11599 also a test count, test churn and ratio of 0, while their `total_churn` is right. The extractor's file list was probably empty when it ran. Two of 4,399 PRs, so negligible for training, but their stored inputs are wrong and the study leaves them out of its smaller-PR tests. Found 2026-11-20 by the study's reproduce test (S4) | `FeatureExtraction/comprehensive_feature_extractor.py` |

## Found while building S9 (method and AST nodes)

Added 2026-11-24. Found by reading the AST pipeline before method and ast nodes joined the graph, and by the
smoke build of 49 Kafka PRs. Every fix has a test in `HeterogeneousGraphBuilding/ast_pipeline/tests`. The
design is in [docs/studies/S9_BUILD_PLAN.md](docs/studies/S9_BUILD_PLAN.md).

| # | Issue | Effect | Where |
|---|---|---|---|
| 33 | ~~The `<file-scope>` pseudo-method carried the largest function's lizard numbers, and its nesting depth counted method bodies~~ **FIXED 2026-11-24** | A change outside any method, such as a field, looked as complex as the biggest method in the file. **Fix:** its lizard columns are 0, `is_file_scope` marks it, and its depth ignores method declarations | `ast_pipeline/nodes.py` |
| 34 | ~~Syntax nodes of methods inside an added or removed class were emitted twice~~ **FIXED 2026-11-24** | They appeared once under the method and once under the file scope, so a new class counted double and the nodes did not form one tree per method. **Fix:** every retained node belongs to exactly one method, the innermost one with a change of its own | `ast_pipeline/prune.py` |
| 35 | ~~`rel_churn` divided syntax nodes by lizard lines~~ **FIXED 2026-11-24** | The value mixed two units and had no upper bound. **Fix:** inserted, deleted, updated and moved nodes over the named nodes of both sides. That is 0 to 1, and 1 for an added or deleted method | `ast_pipeline/nodes.py` |
| 36 | ~~`is_leaf` counted punctuation as children~~ **FIXED 2026-11-24** | A node whose only children are punctuation did not count as a leaf. **Fix:** only named children, as the differ uses | `ast_pipeline/prune.py` |
| 37 | ~~`n_switch` counted a kind the grammar does not have, and the types of varargs parameters never reached the method tokens~~ **FIXED 2026-11-24** | The count was unaffected, but varargs types were missing from the tokens. **Fix:** `n_switch` counts switch expressions, and one function lists parameter types for the tokens and the signature | `ast_pipeline/nodes.py` |
| 38 | ~~A file over the parse error budget kept lizard's measurements~~ **FIXED 2026-11-24** | The design zeroes them, so a file that could not be parsed could look like a normal one. No Kafka file has failed so far. **Fix:** all measurements are 0 except `is_file_scope` and the file flags | `ast_pipeline/nodes.py` |
| 39 | ~~A comment-only edit created a method node~~ **FIXED 2026-11-24** | Against the design, a Javadoc fix made a method look changed. In the smoke build, 25 of 858 Java files changed only comments or whitespace. **Fix:** comments are context and never mark a method as changed | `ast_pipeline/prune.py` |
| 40 | ~~Renaming a class made every changed method in it "renamed"~~ **FIXED 2026-11-24** | The change kind of those methods was wrong. **Fix:** method names are compared without their class. A constructor still counts as renamed | `ast_pipeline/prune.py` |
| 41 | ~~Nothing checked the installed lizard and tree-sitter, or the grammar behind the kind vocabulary~~ **FIXED 2026-11-24** | The `.venv` had lizard 1.24.0 and the pin is 1.21.0. One of four PRs built with both had a method with different token counts. A changed grammar could shift every kind id without an error. **Fix:** version 6 builds refuse a version that is not pinned and check the vocabulary against the grammar (`ast_pipeline/versions.py`, `parse.check_vocabulary`). The versions are recorded in every graph, and a rerun rebuilds graphs of other versions | `ast_pipeline/` |
| 42 | ~~The graph builder opened a MongoDB client per PR and never closed it~~ **FIXED 2026-11-24** | A caller that passed no database left one open client per PR. **Fix:** the builder closes the client it opened | `graph_building/build_hetero_graph_bottom_up.py` |
| 43 | ~~The tree diff ignored whitespace inside string and character literals~~ **FIXED 2026-11-25** | A space added to a log message gave no method node. The first full build found it: 15 of 25,368 Java files changed nothing else, and on a sample of 450 PRs the fix changes 2. A mutation test of 4,292 single edits in 130 Kafka files saw every other kind of edit. **Fix:** whitespace is collapsed only between the tokens of a leaf and in comments. Literals are compared as written | `ast_pipeline/diff.py` |
| 44 | ~~A Java file that git calls renamed from another language was diffed against that language's source~~ **FIXED 2026-11-25** | A small Scala class ported to Java shares its licence header with the new file, so git reports a rename, and the Scala source was parsed as Java. Two of 501 renamed Java files. They gave 6 methods and 122 nonsense syntax nodes, some of them parse errors. **Fix:** the code nodes of such a file are made as for an added file. Its file node keeps git's status | `graph_building/pr_graph.py` |
| 45 | ~~Adding or removing the only keyword beside an annotation was invisible~~ **FIXED 2026-11-25** | `@Override void f()` becoming `@Override public void f()` updated nothing, because the differ compared two keyword lists only when both existed. Found by comparing every method of the second full build token by token, without the differ (`study/s9_checks.py methods`). Of 46,079 changed Kafka methods, 6 changed nothing else. **Fix:** when one side has no keywords, the lists themselves are compared. A field or variable that gains its first value is now also marked as updated, as an `if` that gains an `else` already was | `ast_pipeline/diff.py` |
| 46 | ~~A method that only lost code to another method had no method node~~ **FIXED 2026-11-25** | Code that moves to another method is drawn where it arrives. The method it left looked unchanged when that was its only change. The same check found 121 such methods, and 6 files that lost code outside their methods, such as a field value that moved into the constructor. **Fix:** the method it left gets a node too, and `n_moved` counts both ends of a move. The moved nodes are still drawn once | `ast_pipeline/prune.py`, `ast_pipeline/nodes.py` |
| 47 | ~~A method could get lizard's numbers for another method, or none~~ **FIXED 2026-11-25** | lizard ran on the whole file and was matched to methods by lines. It loses every method annotated like `@Test(expected = X.class)` and some methods of anonymous classes, and it can lose track of a whole file. Such a method got no numbers, or those of the method around it. Against a count from the syntax tree, in every fifth PR, the number of code lines was wrong or missing for 1,061 of 26,562 method versions (4.0%). **Fix:** lizard measures each method on its own text. It is missing for 23 of them (0.1%) and wrong for none, and it takes a sixth of the time. Those 23 hold an anonymous class with an initializer block, or are named `record` | `ast_pipeline/nodes.py` |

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
