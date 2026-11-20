# Feature Extraction — Deep Dive (Step 5 & 6)

> Companion to [PIPELINE.md](PIPELINE.md). Covers
> [FeatureExtraction/comprehensive_feature_extractor.py](../../FeatureExtraction/comprehensive_feature_extractor.py)
> (1,784 lines) and [FeatureExtraction/ml_data_filter.py](../../FeatureExtraction/ml_data_filter.py) (527 lines).
>
> Written from source. The README's description of this schema is inaccurate in several places —
> see [§11](#11-discrepancies--known-gaps).

---

## Contents

1. [Position in the pipeline & contract](#1-position-in-the-pipeline--contract)
2. [Entry point & CLI](#2-entry-point--cli)
3. [PR selection & ordering](#3-pr-selection--ordering)
4. [Execution model](#4-execution-model)
5. [External data sources](#5-external-data-sources)
6. [The 134 features — full catalogue](#6-the-134-features--full-catalogue)
7. [Label provenance — and a trap](#7-label-provenance--and-a-trap)
8. [Leakage controls](#8-leakage-controls)
9. [Step 6 — ml_data_filter.py](#9-step-6--ml_data_filterpy)
10. [Data-quality risks](#10-data-quality-risks)
11. [Discrepancies & known gaps](#11-discrepancies--known-gaps)
12. [Discussion — possibilities for code-level feature extraction](#12-discussion--possibilities-for-code-level-feature-extraction)

---

## 1. Position in the pipeline & contract

Step 5 converts *labelled PR numbers* into a *feature table*. It invents no labels — those come
from step 4.

| Collection | Access | Role |
|---|---|---|
| `Buggy_PRs_{owner}_{repo}` | read | Source of PR numbers labelled `buggy`; also `count_documents` for `author_prior_buggy_prs` |
| `NonBuggy_PRs_{owner}_{repo}` | read | Source of PR numbers labelled `non-buggy`; also for `author_prior_non_buggy_prs` |
| `PRs_{owner}_{repo}` | read | The PR document itself — title, body, dates, commits; and `createdAt` for chronological ordering |
| `Issues_{PROJECT_KEY}` | read | `find_one({'issue_key': …})` for the linked-issue group |
| `Features_{owner}_{repo}` | **read + write** | Output; also read back mid-run for `author_prior_avg_pr_size` |

Collection names are resolved once by `get_collection_names()`
([:42](../../FeatureExtraction/comprehensive_feature_extractor.py#L42)) into the module-level
`COLLECTIONS` dict.

The write is a single upsert per PR keyed on `pr_number`
([:1642](../../FeatureExtraction/comprehensive_feature_extractor.py#L1642)), with a unique index
created at startup.

---

## 2. Entry point & CLI

`main()` at [:1545](../../FeatureExtraction/comprehensive_feature_extractor.py#L1545).

| Flag | Default | Behaviour |
|---|---|---|
| `--repo-owner` | `apache` | Also sets the module globals used to build GitHub URLs |
| `--repo-name` | `kafka` | |
| `--project-key` | `KAFKA` | Selects `Issues_{KEY}` and the issue-key regex |
| `--db-name` | `{owner}_{name}` | MongoDB database |
| `--limit` | none | Cap on PRs; split evenly across both classes by integer division |
| `--buggy-only` / `--non-buggy-only` | off | Restrict to one class |
| `--force` | off | Disable resume; re-extract PRs already present |
| `--batch-size` | 100 | **Parsed and never referenced anywhere** — fully inert |
| `--workers` | 4 | **Parsed, logged, and not wired to any concurrency** — see [§4](#4-execution-model) |

The defaults mean an argument-free invocation silently targets `apache/kafka`.

---

## 3. PR selection & ordering

1. **Gather** PR numbers from `Buggy_PRs_*` (unless `--non-buggy-only`) and `NonBuggy_PRs_*`
   (unless `--buggy-only`) ([:1674-1705](../../FeatureExtraction/comprehensive_feature_extractor.py#L1674-L1705)).
   With `--limit N`, each class gets `N // 2`.
2. **Resume** (default; disabled by `--force`): load `distinct('pr_number')` from `Features_*` and
   skip anything already extracted
   ([:1617-1633](../../FeatureExtraction/comprehensive_feature_extractor.py#L1617-L1633)). This makes
   interrupted runs cheap to continue — important, because a full project takes hours.
3. **Chronological sort** — for every candidate, look up `createdAt` in `PRs_*`, substituting the
   sentinel `'9999-12-31'` when absent, then sort the whole task list ascending
   ([:1714-1724](../../FeatureExtraction/comprehensive_feature_extractor.py#L1714-L1724)).

Step 3 is **not cosmetic**: it is what makes the author-history features in
[§8](#8-leakage-controls) correct. PRs with no `createdAt` sort last, so their history features are
computed against the most complete view — the safest placement.

---

## 4. Execution model

Extraction is a plain sequential loop
([:1740](../../FeatureExtraction/comprehensive_feature_extractor.py#L1740)):

```python
for task in pr_tasks:
    process_single_pr(task)
```

This is deliberate. The comment at
[:1734-1737](../../FeatureExtraction/comprehensive_feature_extractor.py#L1734-L1737) states that
sequential processing "ensures each PR's features are saved before the next PR queries them."
Because `author_prior_avg_pr_size` reads the partially-written `Features_*` collection, and the
other `author_prior_*` features count rows in `PRs_*` / `Buggy_PRs_*` / `NonBuggy_PRs_*` filtered
by `createdAt < current PR`, parallel workers processing PRs out of order would compute history
against an incomplete or inconsistent view. Throughput was traded for temporal correctness.

Consequences and hazards:

- **`--workers` is a no-op.** It appears only in log lines
  ([:1587-1589](../../FeatureExtraction/comprehensive_feature_extractor.py#L1587-L1589),
  [:1771](../../FeatureExtraction/comprehensive_feature_extractor.py#L1771)). A reader who sets
  `--workers 16` expecting a speed-up gets nothing, with no warning.
- **Three locks are vestigial.** `cache_lock`, `api_lock`, `db_lock`
  ([:196-198](../../FeatureExtraction/comprehensive_feature_extractor.py#L196-L198)) guard the caches,
  the REST call plus rate-limit bookkeeping, and the Mongo upsert. No thread is ever created, so
  none of them do anything today. They are almost certainly residue from an earlier threaded
  version that was disabled to fix exactly the correctness problem described above.
- **If anyone re-enables threading, the locking discipline is inconsistent and will bite.**
  `make_github_request()` and `fetch_pr_diff()` hold `api_lock` around the `requests.get()` call
  *itself* ([:435-439](../../FeatureExtraction/comprehensive_feature_extractor.py#L435-L439),
  [:566-569](../../FeatureExtraction/comprehensive_feature_extractor.py#L566-L569)), so all REST
  traffic would remain fully serialised process-wide no matter how many workers exist — while
  `fetch_pr_files_graphql()`'s POST sits entirely **outside** any lock, with only the
  `API_CALLS_MADE` counter protected
  ([:722-723](../../FeatureExtraction/comprehensive_feature_extractor.py#L722-L723)). The net effect
  would be no REST speed-up plus unsynchronised GraphQL. Restoring parallelism means solving the
  temporal-ordering problem first (e.g. precomputing author history in a separate pass), not just
  adding a thread pool.

---

## 5. External data sources

Roughly **four network calls per PR**, each made exactly once, plus ~4 local Mongo queries. No
batch or bulk endpoints are used anywhere.

| Call | API | Endpoint | Feeds |
|---|---|---|---|
| `fetch_pr_info_from_github()` [:647](../../FeatureExtraction/comprehensive_feature_extractor.py#L647) | REST | `/repos/{owner}/{repo}/pulls/{n}` | `additions`, `deletions`, `files_changed` |
| `fetch_pr_files_graphql()` [:683](../../FeatureExtraction/comprehensive_feature_extractor.py#L683) | GraphQL | `files(first: 100)` | The 16 test/source/language fields |
| `fetch_github_user()` [:472](../../FeatureExtraction/comprehensive_feature_extractor.py#L472) | REST | `/users/{login}` | Author profile block |
| `fetch_pr_diff()` [:547](../../FeatureExtraction/comprehensive_feature_extractor.py#L547) | REST | same PR URL with `Accept: application/vnd.github.v3.diff` | `raw_diff`, `cleaned_diff` |

**Token handling.** `load_github_tokens()`
([:154](../../FeatureExtraction/comprehensive_feature_extractor.py#L154)) reads `.env` and falls back
to scanning the environment for `GITHUB_TOKEN*`. `rotate_token()`
([:200](../../FeatureExtraction/comprehensive_feature_extractor.py#L200)) round-robins on HTTP 403
inside the two REST helpers. `RATE_LIMIT_REMAINING` is tracked only from REST response headers;
retries use exponential backoff (`2**attempt`, capped 16 s, ≤5 attempts).

**The GraphQL path is unprotected.** `fetch_pr_files_graphql()` has no 403 handling, no token
rotation, and no awareness of GraphQL's separate points-based quota. When it fails it returns
`None` — which, as [§10](#10-data-quality-risks) explains, degrades silently.

**Both caches are effectively dead.**

- `AUTHOR_CACHE` is keyed `f"{username}_{reference_date.isoformat()}"`
  ([:484](../../FeatureExtraction/comprehensive_feature_extractor.py#L484)) where `reference_date` is
  the *current PR's* `createdAt`. Two PRs by the same author almost never share a timestamp, so the
  key is effectively unique per PR and the cache never hits. The keying is *correct* — account age
  must be computed as of the PR date — but it makes the cache pointless. A better design would
  cache the raw profile once per user and apply the date arithmetic afterwards.
- `PR_FILES_CACHE` is keyed by `pr_number` and consulted exactly once per PR
  ([:895](../../FeatureExtraction/comprehensive_feature_extractor.py#L895)), so it can never hit
  within a run.

---

## 6. The 134 features — full catalogue

### 6.1 How the count was verified

Not by eye. An AST parse of the module identifies the six builder functions, and for each one
collects the keys of the dict literal assigned to its feature variable (`features` or `metrics`)
plus every subscript assignment on that same variable — ignoring unrelated dict literals such as
Mongo query filters.

| Group | Count | Builder |
|---|---|---|
| 1 · Size / churn / code-change | 25 | `extract_source_code_metrics` [:803](../../FeatureExtraction/comprehensive_feature_extractor.py#L803) |
| 2 · PR text & readability | 25 | `extract_pr_textual_features` [:1175](../../FeatureExtraction/comprehensive_feature_extractor.py#L1175) |
| 3 · Temporal / process | 12 | `extract_temporal_features` [:1257](../../FeatureExtraction/comprehensive_feature_extractor.py#L1257) |
| 4 · Author / developer experience | 23 | `extract_author_features` [:1315](../../FeatureExtraction/comprehensive_feature_extractor.py#L1315) |
| 5 · Linked Jira issue | 39 | `extract_linked_issue_features` [:962](../../FeatureExtraction/comprehensive_feature_extractor.py#L962) |
| 6 · Raw diff blobs | 5 | inline [:1520-1530](../../FeatureExtraction/comprehensive_feature_extractor.py#L1520-L1530) |
| 7 · Bookkeeping | 5 | inline [:1485-1491](../../FeatureExtraction/comprehensive_feature_extractor.py#L1485-L1491) |
| **Sum** | **134** | |
| **Union (deduplicated)** | **134** | zero key collisions between groups |

`build_comprehensive_features()`
([:1473](../../FeatureExtraction/comprehensive_feature_extractor.py#L1473)) merges groups 1–5 with
`features.update(...)` and appends groups 6–7 inline. **Sum equals union**, so no group silently
overwrites another — worth knowing, because `update()` would do so without complaint.

**Confirmed against real data.** The existing `Features_apache_kafka` collection (2,638 documents
from a partial run) has **exactly 134 fields in every document** — a 500-document sample shows a
single field-count value of 134, no variation. The static AST count and the runtime schema agree.

**How many are usable predictors?** Of the 134: 5 are bookkeeping (including the target), 2 are
raw NL strings already summarised by derived metrics, and 5 are diff blobs and their lengths.
Step 6 removes only 3 of these, so `ML_Features_*` carries **131 fields** — about **129 usable
features** after excluding `pr_number` and `is_buggy`.

---

### 6.2 Group 1 — Size / churn / code-change (25)

Source: GitHub REST for the totals; GitHub GraphQL for the per-file breakdown. The `PRs_*`
"read from Mongo first" branch at
[:856](../../FeatureExtraction/comprehensive_feature_extractor.py#L856) almost never fires, because
step 2's GraphQL query never requests `additions`/`deletions`/`changedFiles` — so in practice a
REST call happens for essentially every PR.

| Feature | Type | Computation |
|---|---|---|
| `files_changed` | int | REST `changed_files` |
| `num_commits` | int | `len(pr_doc['commits'])`; if stored as a string, `ast.literal_eval` first ([:850](../../FeatureExtraction/comprehensive_feature_extractor.py#L850)) |
| `additions`, `deletions` | int | REST |
| `total_churn` | int | `additions + deletions` |
| `test_inclusion` | bool | True if any changed path satisfies `is_test_file()` |
| `test_churn`, `src_churn` | int | Churn summed over test / non-test files |
| `test_files_count`, `src_files_count` | int | File counts for the same split |
| `test_to_src_ratio` | float | `test_churn / src_churn`, 3 dp; 0.0 when `src_churn == 0` |
| `bug_fix` | bool | Keyword hit in the PR's own title+body: `fix, bug, error, issue, problem, crash, fail, broken`. **Not the label** — see [§7](#7-label-provenance--and-a-trap) |
| `has_merge_conflicts` | bool | Initialised `False` at [:823](../../FeatureExtraction/comprehensive_feature_extractor.py#L823) and **never assigned** — constant |
| `files_modified`, `files_added`, `files_deleted`, `files_renamed` | int | From GraphQL `changeType`; anything not ADDED/DELETED/RENAMED counts as modified |
| `is_small_pr` | bool | `total_churn < 100` |
| `is_medium_pr` | bool | `100 ≤ total_churn < 500` |
| `is_large_pr` | bool | `total_churn ≥ 500` |
| `has_java_files`, `has_scala_files`, `has_python_files`, `has_doc_files`, `has_config_files` | bool | Extension match per file in an `elif` chain: `.java` → `.scala` → `.py` → `.md/.txt/.rst` → `.xml/.properties/.yml/.yaml/.json` |

`is_test_file()` ([:744](../../FeatureExtraction/comprehensive_feature_extractor.py#L744)) matches on
**path strings only** — directory segments like `test/`, `tests/`, `spec/`, `__tests__` and name
patterns like `test_*.py`, `*Test.java`. No file content is read anywhere in this group.

Two subtleties that matter downstream:

- The three size buckets are mutually exclusive and exhaustive, so they encode exactly the same
  information as `total_churn` binned — collinear with it by construction.
- **`src_files_count` counts every non-test file, including docs and config.** The classification
  at [:939-941](../../FeatureExtraction/comprehensive_feature_extractor.py#L939-L941) is a binary
  test/not-test split, so a README lands in the "src" bucket. This breaks step 6's doc-only
  predicate — see [§9](#9-step-6--ml_data_filterpy).

---

### 6.3 Group 2 — PR text & readability (25)

Source: `title` and `body` already in the `PRs_*` document. No network call.

| Feature | Type | Computation |
|---|---|---|
| `pr_title`, `pr_description` | str | Raw text, stored verbatim |
| `title_length`, `description_length` | int | Character counts |
| `title_word_count`, `description_word_count` | int | `len(text.split())` |
| `title_unique_words`, `description_unique_words` | int | Distinct lower-cased, punctuation-stripped tokens |
| `title_avg_word_length`, `description_avg_word_length` | float | Mean token length, 2 dp |
| `title_capital_ratio`, `description_capital_ratio` | float | Uppercase chars ÷ total chars, 3 dp — a proxy for acronyms and identifiers |
| `readability_cli` | float | Coleman-Liau on `title + " " + description` |
| `has_stack_trace` | bool | Regex `stacktrace\|exception\|error\|\.java:\d+\|\.py:\d+\|at\s+\w+\.\w+` |
| `has_code_blocks` | bool | Regex ` ``` `, `{code}`, `<code>`, `` `word` `` |
| `has_urls` | bool | `https?://` |
| `has_version_numbers` | bool | `\d+\.\d+\.\d+` or `\bv\d+\.\d+` |
| `technical_keyword_count` | int | Hits from a fixed 36-term vocabulary |
| `has_exception_keywords` | bool | `\b(exception\|throw\|catch\|error\|fail)\b` |
| `has_log_keywords` | bool | `\b(log\|logger\|logging\|debug\|trace\|warn\|info)\b` |
| `has_description` | bool | Non-empty after strip |
| `description_is_short` | bool | `< 50` chars |
| `description_is_detailed` | bool | `> 500` chars |
| `has_checklist` | bool | Regex `\[[ xX]\]` — Markdown task list |
| `has_screenshots` | bool | Regex `!\[.*\]\(.*\)` — Markdown image |

Helpers: `calculate_text_complexity()`
([:287](../../FeatureExtraction/comprehensive_feature_extractor.py#L287)),
`extract_technical_keywords()` ([:320](../../FeatureExtraction/comprehensive_feature_extractor.py#L320)).

Two things to flag:

- **`readability_cli` is hand-rolled**, not `textstat`. `calculate_coleman_liau_index()`
  ([:256](../../FeatureExtraction/comprehensive_feature_extractor.py#L256)) implements
  `0.0588·L − 0.296·S − 15.8` directly. `textstat` is declared in
  [requirements.txt](../../requirements.txt) and never imported anywhere in the repo. Applying a
  prose-readability formula to text full of stack traces and identifiers yields values well outside
  its intended range; treat it as a rough text-shape signal, not a reading grade.
- **The technical vocabulary is Kafka-flavoured.** Six of the 36 terms — `kafka`, `broker`,
  `consumer`, `producer`, `partition`, `replication`
  ([:353-360](../../FeatureExtraction/comprehensive_feature_extractor.py#L353-L360)) — are
  project-specific. `technical_keyword_count` is therefore not comparable across the eight
  projects: a Kafka PR can score up to 6 points that a Hibernate PR cannot earn. This matters for
  any cross-project or leave-one-project-out evaluation.

---

### 6.4 Group 3 — Temporal / process (12)

Source: `createdAt` / `mergedAt` / `closedAt` from `PRs_*`. No network call.

| Feature | Type | Computation |
|---|---|---|
| `pr_created_at`, `pr_merged_at`, `pr_closed_at` | str | ISO timestamps, echoed through |
| `pr_lifespan_days`, `pr_lifespan_hours` | float | Merge time if merged, else close time, minus creation |
| `pr_created_day_of_week` | int | `weekday()`, 0 = Monday |
| `pr_created_hour` | int | UTC hour |
| `pr_created_is_weekend` | bool | `weekday() >= 5` |
| `pr_created_is_business_hours` | bool | `9 <= hour < 17`, **UTC** |
| `pr_time_to_merge_days` | float | Merge − creation; `0.0` when never merged |
| `pr_was_merged_quickly` | bool | `< 1` day |
| `pr_was_merged_slowly` | bool | `> 7` days |

Caveats: business hours and weekend are evaluated in **UTC**, not the author's local time, so for
globally distributed projects they partly encode contributor geography rather than working
patterns. `pr_lifespan_days` is a copy of `pr_time_to_merge_days` for merged PRs — exactly
duplicated at [:1294](../../FeatureExtraction/comprehensive_feature_extractor.py#L1294) — and diverges
only for closed-unmerged PRs, which the default `only_merged` labelling excludes anyway.

---

### 6.5 Group 4 — Author / developer experience (23)

Source: GitHub REST `/users/{login}` for the profile; Mongo counting queries for history.

| Feature | Type | Computation |
|---|---|---|
| `author_login` | str | `pr_doc['author']`; SHA-256 hashed in step 6 |
| `author_total_repos`, `author_public_repos`, `author_total_gists`, `author_followers`, `author_following` | int | Profile API |
| `author_created_at` | str | Account creation; **deleted** in step 6 |
| `author_company`, `author_location`, `author_bio` | str | Profile API; hashed in step 6 |
| `author_account_age_days` | int | **As of this PR's `createdAt`**, not today |
| `author_has_company`, `author_has_location`, `author_has_bio` | bool | Non-empty after strip — survive anonymisation |
| `author_follower_following_ratio` | float | `followers / following`, 2 dp; 0.0 when `following == 0` |
| `author_prior_prs_in_project` | int | `PRs_*` count where same author and `createdAt < this PR` |
| `author_prior_buggy_prs` | int | Same filter against `Buggy_PRs_*` |
| `author_prior_non_buggy_prs` | int | Same filter against `NonBuggy_PRs_*` |
| `author_prior_bug_rate` | float | `prior_buggy / (prior_buggy + prior_non_buggy)`, 3 dp |
| `author_prior_avg_pr_size` | float | Mean `total_churn` over the author's earlier rows **in `Features_*`** |
| `author_is_first_pr` | bool | `prior_prs_count == 0` |
| `author_is_frequent_contributor` | bool | `> 5` prior PRs |
| `author_is_core_contributor` | bool | `> 10` prior PRs |

This is the most carefully engineered group in the file — see [§8](#8-leakage-controls).

Note that `author_prior_bug_rate` divides by *validated* prior PRs only (buggy + non-buggy), not
by all prior PRs. PRs that were dropped during labelling are excluded from both numerator and
denominator, which is the right choice but means the denominator differs from
`author_prior_prs_in_project`.

---

### 6.6 Group 5 — Linked Jira issue (39)

The largest group. Path: regex an issue key out of the PR title+body, then one `find_one` against
`Issues_{PROJECT_KEY}`.

`extract_issue_keys_from_text()`
([:53](../../FeatureExtraction/comprehensive_feature_extractor.py#L53)) is driven by
`feature_extractor.linked_issue.*` in the YAML. By default **only the exact `PROJECT-1234` pattern
matches**: `linked_issue_key_pattern` ships empty, and a comment at
[:149-150](../../FeatureExtraction/comprehensive_feature_extractor.py#L149-L150) records that looser
heuristics ("fixes #1234", bare numbers) were deliberately removed — a precision-over-recall
choice that suits Apache projects, whose commit and PR titles conventionally carry the key.

All 39 fields keep their `False` / `0` / `''` defaults when no key is found or the key is absent
from `Issues_*`, so `has_linked_issue` gates the meaningfulness of the other 38.

> **This group is sparse in practice.** On the existing `Features_apache_kafka` data,
> `has_linked_issue` is true for only **55.6%** of PRs — so for roughly **44% of the dataset all 38
> remaining linked-issue fields sit at their defaults**. That is 38 of 134 features (28% of the
> schema) carrying no information for nearly half the rows, and the zeros are not "measured zero"
> but "unknown", which most learners cannot distinguish. Note also that `Issues_KAFKA` currently
> holds 6,000 issues against ~19.6 k in Apache Jira for KAFKA, so part of that 44% is an incomplete
> issue collection rather than genuinely unlinked PRs — worth resolving before treating this group
> as weak.

**Jira metadata (6)** — `has_linked_issue`, `issue_key`, `linked_issue_type`,
`linked_issue_priority`, `linked_issue_status`, `linked_issue_resolution`
(falls back to `raw_data.Resolution`).

**Type flags (4)** — `linked_issue_is_bug`, `linked_issue_is_enhancement`, `linked_issue_is_task`,
`linked_issue_is_improvement`; substring tests on the lower-cased type, so they are **not mutually
exclusive**.

**Age (1)** — `linked_issue_age_days`.

**Text metrics on the issue's title+description (15)** — mirrors group 2 applied to the issue text:
`linked_issue_title_length`, `_description_length`, `_title_word_count`,
`_description_word_count`, `_title_unique_words`, `_description_unique_words`,
`_title_avg_word_length`, `_description_avg_word_length`, `_readability_cli`, `_has_stack_trace`,
`_has_code_blocks`, `_has_urls`, `_has_version_numbers`, `_technical_keyword_count`,
`_has_exception_keywords`, `_has_log_keywords`.

**Severity signals (5)** — from `analyze_issue_complexity()`
([:375](../../FeatureExtraction/comprehensive_feature_extractor.py#L375)):
`linked_issue_has_error_keywords`, `_has_performance_keywords`, `_has_security_keywords`,
`_has_data_loss_keywords`, and `linked_issue_severity_score` — a weighted sum,
`security 0.5 + data-loss 0.4 + error 0.3 + performance 0.2`, capped at 1.0.

> These five are the **only features in the entire schema that carry risk-*type* semantics**. They
> describe the *linked issue*, not the code change, and they come from keyword matching on issue
> prose — but they align closely with four of the five classes in the multi-label prototype. See
> [§12](#12-discussion--possibilities-for-code-level-feature-extraction).

**Interaction counts (8)** — `linked_issue_comments_count`, `_attachments_count`,
`_subtasks_count`, `_components_count`, `_has_assignee`, `_has_reporter`, `_total_interactions`
(sum of the first three), and `linked_issue_severity_score`'s companions above.

> ⚠️ **The interaction counts only work for CSV-sourced issues.** They are computed by scanning
> `raw_data` for keys named `Comment`, `Comment.1`, `Attachment`, `Child-Issue` — these are **Jira
> CSV export column names**. Step 1's CSV path stores the flat CSV row as `raw_data`, so they
> resolve. Step 1's **REST** path stores the raw Jira issue JSON instead (keys: `id`, `key`,
> `fields`), where none of those names exist — so for REST-sourced issues
> `linked_issue_comments_count`, `_attachments_count`, `_subtasks_count` and `_total_interactions`
> are all silently `0`, and `linked_issue_resolution` falls back to an absent
> `raw_data.Resolution` and stays empty. Check `Issues_*.source` (`jira_bulk` vs `jira_rest`)
> before trusting these five fields. The same coupling has a much more serious effect on step 3 —
> see [PIPELINE.md §15](PIPELINE.md#15-discrepancies--known-gaps).

---

### 6.7 Group 6 — Raw diff blobs (5)

Added inline at
[:1520-1530](../../FeatureExtraction/comprehensive_feature_extractor.py#L1520-L1530).

| Feature | Type | Computation |
|---|---|---|
| `raw_diff` | str | Unified diff via REST `Accept: application/vnd.github.v3.diff`, **truncated at 500 KB** ([:573-574](../../FeatureExtraction/comprehensive_feature_extractor.py#L573-L574)) to stay under Mongo's 16 MB document limit |
| `has_raw_diff` | bool | Whether the fetch returned anything |
| `raw_diff_length` | int | `len(raw_diff)` |
| `cleaned_diff` | str | `clean_diff_for_embedding()` ([:602](../../FeatureExtraction/comprehensive_feature_extractor.py#L602)): keeps only `+`/`-` lines, strips `+++`/`---` headers, **truncated at 10,000 chars** |
| `cleaned_diff_length` | int | `len(cleaned_diff)` |

The docstrings state these exist for "Word2Vec, Code2Vec" and "CodeBERT/embedding models". **No
such consumer exists in this repository.** These two fields are the only place code text is
retained, and nothing reads them — including the multi-label prototype, which loads `cleaned_diff`
and then never puts it in the prompt.

---

### 6.8 Group 7 — Bookkeeping (5)

`pr_number` (identity), `label` (`'buggy'` / `'non-buggy'`), `is_buggy` (bool — **the target**),
`extraction_date`, `data_source` (constant `'comprehensive_extraction'`).

---

## 7. Label provenance — and a trap

Two things in this schema sound like the label. Only one is.

| Field | What it is |
|---|---|
| `is_buggy` | **The ground truth.** Set from `label == 'buggy'` at [:1488](../../FeatureExtraction/comprehensive_feature_extractor.py#L1488), where `label` records *which collection the PR number came from* — `Buggy_PRs_*` (SZZ-derived) or `NonBuggy_PRs_*` |
| `bug_fix` | **An input feature.** True when the PR's own title or body contains any of `fix, bug, error, issue, problem, crash, fail, broken` ([:881-882](../../FeatureExtraction/comprehensive_feature_extractor.py#L881-L882)) |

They are unrelated and often anti-correlated: a PR whose description says "fix" is describing a bug
it *repairs*, whereas `is_buggy` means the PR *introduced* a defect found later. Treating `bug_fix`
as the label, or dropping it as leakage, would both be mistakes.

Worth noting for interpretation: `bug_fix` matches on substrings, including `issue`, which appears
in many PR descriptions on Jira-linked projects ("resolves the issue where…"). Measured on the
existing `Features_apache_kafka` data it fires for **54.5%** of PRs — well balanced rather than
degenerate, but broad enough that it is closer to "mentions a problem" than "is a bug fix".

---

## 8. Leakage controls

The strongest engineering in this file. Every historical author metric is computed **as of the
current PR's creation date**, not at extraction time.

- **Account age.** `fetch_github_user(author_login, reference_date=pr_creation_date)`
  ([:1374](../../FeatureExtraction/comprehensive_feature_extractor.py#L1374)); inside, `ref_date`
  defaults to now only when no reference is supplied
  ([:518-519](../../FeatureExtraction/comprehensive_feature_extractor.py#L518-L519)). So
  `author_account_age_days` is the age the account *had* when the PR was opened.
- **Prior-PR counts.** Every history query carries `'createdAt': {'$lt': current_pr_created_at}`
  ([:1401-1421](../../FeatureExtraction/comprehensive_feature_extractor.py#L1401-L1421)), so a PR
  never sees its author's later activity.
- **Prior average size.** Filters `'pr_created_at': {'$lt': current_pr_created_at}` against
  `Features_*` ([:1435](../../FeatureExtraction/comprehensive_feature_extractor.py#L1435)).

**This correctness depends on the chronological ordering from [§3](#3-pr-selection--ordering) and
on sequential execution from [§4](#4-execution-model).** The three are one mechanism: sort
oldest-first, process one at a time, write before reading. Break any one and the `author_prior_*`
features become subtly wrong in a way no test would catch and no error would report — the values
would simply reflect a partially-populated future.

Two residual leakage caveats to state in any write-up:

1. **Profile counters are present-day.** `author_followers`, `author_total_repos`,
   `author_public_repos`, `author_total_gists`, `author_following` and the derived ratio come from
   the live GitHub profile and reflect the state *at extraction time*, not at PR time. GitHub
   exposes no historical snapshot, so this is not fixable through the API — but it does mean six
   author features leak future information. `author_account_age_days` is the exception, since it is
   derived arithmetically from a fixed creation date.
2. **`author_prior_buggy_prs` depends on the labelling of later PRs.** The counts read
   `Buggy_PRs_*` / `NonBuggy_PRs_*`, which were produced by step 4 using SZZ evidence gathered up
   to *today*. A PR is filtered by `createdAt`, so no *later* PR is counted — but whether an
   *earlier* PR is known-buggy was determined using fixes discovered after the current PR existed.
   Strictly, that is information unavailable at prediction time. Common practice in the defect-
   prediction literature, but a reviewer may raise it.

---

## 9. Step 6 — `ml_data_filter.py`

Turns `Features_*` into `ML_Features_*`. Never mutates the source.

### 9.1 Filters

**`is_trivial_pr()`** ([:157](../../FeatureExtraction/ml_data_filter.py#L157)) —
`additions <= 10 AND files_changed <= 2`.

Only `additions` is considered, so a PR that deletes 400 lines from one file with zero additions is
classified trivial and dropped. If deletion-heavy changes are of interest for risk prediction, this
threshold needs revisiting.

**`is_documentation_only_pr()`** ([:112](../../FeatureExtraction/ml_data_filter.py#L112)) — true when

```
(has_doc_files AND NOT (has_java_files OR has_scala_files OR has_python_files) AND src_files_count == 0)
OR (has_config_files AND has_doc_files AND NOT has_code AND src_files_count == 0)
```

> **This predicate rarely fires.** Both branches require `src_files_count == 0`, but upstream
> `src_files_count` counts every file that is not a *test* file — including docs
> ([extractor:939-941](../../FeatureExtraction/comprehensive_feature_extractor.py#L939-L941)). A PR
> editing only `README.md` therefore has `src_files_count == 1`, and the predicate is false. Genuine
> documentation-only PRs are mostly removed by the *trivial* filter instead, if at all. The README
> reports "Documentation-only PRs: 4 (0.0%)" against 2,290 trivial — consistent with the predicate
> almost never matching rather than with Kafka having only four doc PRs.

### 9.2 Anonymisation

`anonymize_author_info()` ([:48](../../FeatureExtraction/ml_data_filter.py#L48)) — SHA-256 of
`f"{salt}_{value}"`, truncated to 16 hex chars, prefixed `anon_`. Applied to `author_login`,
`author_company`, `author_location`, `author_bio`; empty values stay empty so `author_has_company`
and friends keep their meaning. `author_created_at` is removed outright.

The salt is the hard-coded literal `"prism_anonymization_2024"`. Hashes are therefore stable for
the same author across projects and runs — useful, and necessary if the author is ever to be a
graph node — but with a public salt and a small candidate set (a project's contributor list is
public), the mapping is recoverable by brute force. This is pseudonymisation, not anonymisation;
describe it that way in any ethics or data-management statement.

### 9.3 Field exclusion

`EXCLUDED_FIELDS` ([:280](../../FeatureExtraction/ml_data_filter.py#L280) and again at
[:384](../../FeatureExtraction/ml_data_filter.py#L384) — duplicated, must be kept in sync manually)
names 8 keys. Only 4 exist in real documents: `_id`, `extraction_date`, `data_source`,
`author_created_at`. The other 4 — `extracted_at`, `is_trivial_pr`, `is_documentation_only`,
`filtered_at` — are never written by the extractor; they are vestigial guards from a version that
tagged documents with filter checkpoints. Harmless, but misleading when read as schema
documentation.

Net effect: 134 → **131 fields**.

### 9.4 Modes

| Mode | Function | Notes |
|---|---|---|
| `--analyze` | `analyze_dataset_quality()` [:177](../../FeatureExtraction/ml_data_filter.py#L177) | Buckets docs into doc-only / trivial / valid, doc-only tested first so buckets are exclusive; reports class balance for the valid bucket |
| `--export <file>` | `export_filtered_dataset()` [:265](../../FeatureExtraction/ml_data_filter.py#L265) | Honours `--include-trivial` / `--include-doc-only`; anonymises; drops `EXCLUDED_FIELDS`; writes CSV with `pr_number`, `is_buggy` first |
| `--create-collection` | `create_ml_ready_collection()` [:374](../../FeatureExtraction/ml_data_filter.py#L374) | `delete_many({})` then `insert_many`; **always** excludes doc-only and trivial, **ignoring** the include flags |

The asymmetry in the last row is a real trap: `--include-trivial --create-collection` silently
produces a collection with trivial PRs excluded. Only the CSV export respects those flags.

---

## 10. Data-quality risks

| Risk | Trigger | Effect |
|---|---|---|
| **Silent GraphQL degradation** | `fetch_pr_files_graphql()` returns `None` without raising (GraphQL error, missing PR, unexpected shape) | The `if files:` block is skipped and the `except` never fires, so all **16** test/source/language fields keep their zero/`False` defaults while `additions`/`deletions`/`total_churn` stay correct from REST. A PR looks like it changed 800 lines across zero source files. The only `except` fallback sets `src_churn = total_churn`, and it is unreachable in this path. **Measured rate: 2 of 2,638 rows (0.1%)** on the existing Kafka data — the mechanism is real but rare in practice; it would matter more under rate-limit pressure, since this call has no 403 handling |
| **>100 changed files truncated** | `files(first: 100)` with no cursor loop | Large refactors get file-level stats from an arbitrary first 100 files while totals cover everything, making `test_to_src_ratio` and the counts inconsistent with `total_churn` |
| **Diff truncation** | `raw_diff` at 500 KB, `cleaned_diff` at 10,000 chars | `cleaned_diff` covers only the first ~2,500 tokens of change. For any code-model use this is a hard ceiling, and it truncates mid-hunk with no marker |
| **Doc-only predicate rarely fires** | `src_files_count` semantics, [§9.1](#91-filters) | Documentation PRs largely remain in the ML dataset |
| **Trivial filter ignores deletions** | [§9.1](#91-filters) | Deletion-only changes dropped as trivial |
| **`has_merge_conflicts` constant** | Never assigned | A zero-variance column |
| **Interaction counts depend on the Jira acquisition path** | `raw_data` shape differs between CSV and REST | 4–5 linked-issue fields silently zero for REST-sourced issues ([§6.6](#66-group-5--linked-jira-issue-39)) |
| **Kafka-specific keyword vocabulary** | 6 of 36 terms | `technical_keyword_count` not comparable across projects ([§6.3](#63-group-2--pr-text--readability-25)) |
| **Present-day profile counters** | GitHub API has no history | 6 author features leak post-PR information ([§8](#8-leakage-controls)) |

### 10.1 Measured on the existing data

Run against `prism_kafka_test.Features_apache_kafka` (2,638 documents, partial extraction):

| Check | Result |
|---|---|
| Fields per document | **134** in all 500 sampled — no variation |
| `has_merge_conflicts == True` | **0** — confirms the constant |
| GraphQL-degraded rows (`files_changed > 0` but both file counts 0) | **2** (0.1%) |
| `has_raw_diff == True` | 2,636 of 2,638 — diff fetch is reliable |
| `bug_fix == True` | 1,438 (54.5%) |
| `has_linked_issue == True` | 1,467 (55.6%) — see [§6.6](#66-group-5--linked-jira-issue-39) |
| `is_buggy == True` | 213 (8.1%) |

Two things to note about that last row. The 8.1% positive rate reflects **this partial run**, not
the finished dataset: extraction is chronological and had covered 2,638 of the 8,916 labelled PRs
(344 buggy + 8,572 non-buggy ⇒ 3.9% overall). Neither figure resembles the README's claimed 56.3%
buggy, which describes a different (and much more balanced) dataset than what these collections
currently hold — so treat the README's example statistics as illustrative only.

Reusable sanity queries before trusting any run:

```javascript
// silently-degraded GraphQL rows
db.Features_apache_kafka.countDocuments({files_changed: {$gt: 0}, src_files_count: 0, test_files_count: 0})
// zero-variance columns
db.Features_apache_kafka.countDocuments({has_merge_conflicts: true})
// linked-issue coverage
db.Features_apache_kafka.countDocuments({has_linked_issue: true})
// which Jira path populated the issues (affects 5 linked-issue fields, and step 3 entirely)
db.Issues_KAFKA.aggregate([{$group: {_id: "$source", n: {$sum: 1}}}])
```

---

## 11. Discrepancies & known gaps

**README versus code** — [README.md:459-489](../../README.md) describes `Features_*` inaccurately:

| Claim | Reality |
|---|---|
| "SZZ Metrics: `szz_issue_count`, `szz_issue_keys`, `szz_origin_issues` (full JSON)" | **None exist.** Grepping the whole extractor for `szz` case-insensitively returns zero matches. The multi-label prototype depends on `szz_origin_issues`, which nothing here produces |
| "Review Metrics: `review_comments`, `participants_count`, `time_to_merge`" | No review, comment, or participant data is collected. `pr_time_to_merge_days` exists under a different name |
| "Text Metrics: … `sentiment`" | No sentiment analysis anywhere |
| `changed_files`, `code_churn`, `body_length`, `author_prior_commits`, `author_experience_days` | Real keys are `files_changed`, `total_churn`, `description_length`, `author_prior_prs_in_project`, `author_account_age_days` |
| "134+ features" | Exactly 134 in `Features_*`, 131 in `ML_Features_*` |

**Dead and inert code**

| Item | Location |
|---|---|
| `--workers` not wired to concurrency | [:1567](../../FeatureExtraction/comprehensive_feature_extractor.py#L1567) |
| `--batch-size` never referenced | [:1562](../../FeatureExtraction/comprehensive_feature_extractor.py#L1562) |
| `cache_lock` / `api_lock` / `db_lock` unused (single-threaded) | [:196-198](../../FeatureExtraction/comprehensive_feature_extractor.py#L196-L198) |
| `get_feature_list` imported, never called | [:20](../../FeatureExtraction/comprehensive_feature_extractor.py#L20) |
| `has_merge_conflicts` never assigned | [:823](../../FeatureExtraction/comprehensive_feature_extractor.py#L823) |
| Duplicated unreachable `return None` | [:1481-1482](../../FeatureExtraction/comprehensive_feature_extractor.py#L1481-L1482) |
| `AUTHOR_CACHE` / `PR_FILES_CACHE` structurally unable to hit | [§5](#5-external-data-sources) |
| `EXCLUDED_FIELDS` duplicated, half its entries nonexistent | [ml_data_filter:280](../../FeatureExtraction/ml_data_filter.py#L280), [:384](../../FeatureExtraction/ml_data_filter.py#L384) |
| `textstat` declared, never imported | [requirements.txt](../../requirements.txt) |
| `pydriller` declared but unused *here* (used by `SZZAnalysis/`) | — |

---

## 12. Discussion — possibilities for code-level feature extraction

**Exploratory only.** This section maps the terrain for adding code-aware features; it commits to
no design and nothing here is implemented.

### 12.1 The starting position: zero code semantics

Established by reading the full module:

- No AST parsing of source code, no tokenisation, no code embeddings.
- No complexity metrics of any kind — no cyclomatic, cognitive, Halstead, nesting depth.
- No identifier, API-usage, or control-flow extraction.
- The only code-adjacent signals are **filename/extension flags** and `is_test_file()`, both pure
  path-string matching that never opens a file.
- `import ast` at [:849](../../FeatureExtraction/comprehensive_feature_extractor.py#L849) is
  `ast.literal_eval` deserialising a stringified Python list — a naming coincidence with
  "AST", not syntax analysis.
- `raw_diff` / `cleaned_diff` hold code *text*, never parsed, and read by nothing.

So the model currently distinguishes buggy from non-buggy using *who* changed *how much*, *when*,
and *what they wrote about it* — never *what the change did*.

### 12.2 A practical constraint on the AST idea

The corpus is **Java and Scala**. Python's `ast` module cannot parse it, so an AST approach needs a
JVM-language frontend — `tree-sitter` (multi-language, fast, error-tolerant), `javalang` (pure
Python, Java only), or JavaParser / Spoon via a JVM subprocess. Scala coverage is thinner than
Java's across all of these and should be checked against `has_scala_files` prevalence before
assuming full-corpus support.

### 12.3 What is already available at zero dependency cost

Verified while writing this document, and probably the most useful single finding here:

**`pydriller` is already a project dependency** (declared in
[requirements.txt](../../requirements.txt), used by [SZZAnalysis/](../../SZZAnalysis/)), and its
`ModifiedFile` object already exposes, per changed file
(`venv/Lib/site-packages/pydriller/domain/commit.py:226-423`):

| Property | What it gives |
|---|---|
| `source_code`, `source_code_before` | **Complete file contents after and before the change** |
| `nloc` | Logical lines of code |
| `complexity` | Cyclomatic complexity, computed by `lizard` |
| `token_count` | Token count |
| `diff_parsed` | Added/deleted lines as structured `(lineno, text)` pairs |
| `methods`, `methods_before` | Per-method records with their own complexity and length |
| `changed_methods` | **Exactly which methods the change touched** |

`lizard` is installed transitively via pydriller and ships a Java frontend
(`lizard_languages/java.py`), alongside Python, Kotlin, C#, Go, JavaScript and others. So
per-file and per-method size and complexity metrics — including complexity *deltas* before→after
and the identity of changed methods — are reachable **from the local clones already on disk, with
no new dependency and no GitHub API calls**. Scala coverage in `lizard_languages/` should be
confirmed before relying on it.

### 12.4 Why the local clone beats the stored diff as a source

`cleaned_diff` is `+`/`−` lines only, capped at 10,000 characters. A truncated unified diff is not
parseable source: it has no enclosing class or method, unbalanced braces, and no imports. Any
parser will fail or produce a fragment.

`source_code` / `source_code_before` at the relevant commit give **complete, parseable files**,
with no truncation, no rate limit, and no network. The clones are already required by step 3 and
already present under `repos/`. For AST-based work this is the better input by a wide margin.

The remaining question is *which commit* to parse. A PR maps to a merge commit and a commit list,
both already stored in `PRs_*` (`merge_commit_sha`, `commits[]`) — though note `commits` is capped
at 100 by step 2, and squash-merged PRs preserve only the merge commit.

### 12.5 Options, roughly by increasing cost

| # | Approach | Yields | Cost |
|---|---|---|---|
| a | **Structural metrics** — node-type histograms, nesting depth, cyclomatic/cognitive complexity before→after deltas, per-method churn | Tabular features that drop straight into the existing schema | Low; partly free via pydriller/lizard ([§12.3](#123-what-is-already-available-at-zero-dependency-cost)) |
| b | **Fine-grained change types** — tree diffing (GumTree, ChangeDistiller) to classify edits: condition changed, null check removed, exception handler modified, API call replaced | Edit-type distributions per PR | Medium; needs a tree-diff tool, usually JVM-based |
| c | **AST-path embeddings** — code2vec / code2seq style path contexts over changed methods | Dense per-method vectors, aggregable per PR | Medium-high; needs path extraction and an embedding model |
| d | **Pretrained code models** — CodeBERT / GraphCodeBERT / UniXcoder over changed hunks or whole changed files | Contextual embeddings, strongest published results on defect tasks | High; adds torch + transformers, GPU strongly preferred, hits the truncation issue unless files are re-read from the clone |

**For fine-grained *risk types* specifically, (b) is worth serious attention.** Option (a) mostly
measures *how much* and *how complex* — the same axis the existing churn features already cover,
which is plausibly why the binary classifier already works. Option (b) measures *what kind of
change* was made, and edit categories map far more directly onto risk categories: a removed bounds
check is bug risk, a widened access modifier is security risk, an added loop over a collection
inside an existing loop is performance risk. That is the signal the current schema lacks entirely.

### 12.6 Where such features would attach

Two shapes, with different trade-offs:

**A sixth builder function**, alongside the existing five in `build_comprehensive_features()`
([:1494-1518](../../FeatureExtraction/comprehensive_feature_extractor.py#L1494-L1518)). Simplest, and
the output lands in `Features_*` automatically. But it runs inside the sequential per-PR loop, so
any per-file parsing cost multiplies by PR count with no parallelism available
([§4](#4-execution-model)) — and heavyweight options (c)/(d) would make a multi-hour run a
multi-day one.

**A separate stage** writing its own collection keyed on `pr_number`, joined at export time. Keeps
the expensive, GPU-shaped work out of the API-bound extractor, allows independent parallelism and
re-runs, and avoids touching a working pipeline. Better fit for (c)/(d), and better if per-file or
per-method rows are worth keeping rather than aggregating away.

Either way, one schema constraint applies: **`Features_*` is strictly one row per PR.** Per-file or
per-method signal must be aggregated (mean/max/sum over changed methods) or kept in a side
collection. Aggregating discards exactly the granularity a graph model would want.

### 12.7 Granularity notes for later graph work

Recorded here because they constrain both code features and the eventual graph stage:

- **Per-file SZZ detail is already lost.** `SZZ_{KEY}.files` is always `[]`; per-file attribution
  survives only in `szz_results/{KEY}/szz_results.json` and `SZZ_*_enhanced`
  ([PIPELINE.md §7.5](PIPELINE.md#75-outputs)). Recovering file-level bug attribution — which a
  file-node graph would need — means reading those artefacts, not Mongo.
- **`Features_*` has no per-file breakdown at all**, only aggregate counts.
- **`author_login` is pseudonymised in `ML_Features_*`** but stable per author, so it works as a
  node key; it just cannot be joined to anything outside the dataset.
- **The five `linked_issue_*` severity signals** ([§6.6](#66-group-5--linked-jira-issue-39)) are
  the only existing risk-type-flavoured features, and they align with four of the prototype's five
  classes. Cheap to evaluate as weak-supervision seeds or as a baseline before committing to LLM
  labelling — and worth measuring precisely *because* they are keyword-based and thus a low bar
  that a code-aware model should comfortably clear.
