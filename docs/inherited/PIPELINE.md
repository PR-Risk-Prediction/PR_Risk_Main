# PRism Data-Collection Pipeline — Architecture & Walkthrough

> Written from source, not from [README.md](../../README.md). The README is out of date on
> several points (notably the feature schema); where the two disagree, this document
> describes the **code** and records the disagreement in
> [§15 Discrepancies](#15-discrepancies--known-gaps).
>
> **Companion documents**
> - [FEATURE_EXTRACTION.md](FEATURE_EXTRACTION.md) — deep dive on step 5 and the 134-feature schema
> - [MULTI_LABEL_PIPELINE.md](MULTI_LABEL_PIPELINE.md) — the separate multi-label / active-learning prototype

---

## Contents

1. [Purpose & research framing](#1-purpose--research-framing)
2. [End-to-end data flow](#2-end-to-end-data-flow)
3. [Prerequisites & environment](#3-prerequisites--environment)
4. [Orchestration contract](#4-orchestration-contract)
5. [Step 1 — Jira issue collection](#5-step-1--jira-issue-collection)
6. [Step 2 — GitHub PR collection](#6-step-2--github-pr-collection)
7. [Step 3 — SZZ analysis](#7-step-3--szz-analysis)
8. [Step 4 — PR-commit mapping](#8-step-4--pr-commit-mapping)
9. [Step 5 — Feature extraction](#9-step-5--feature-extraction)
10. [Step 6 — ML data filtering](#10-step-6--ml-data-filtering)
11. [MongoDB collection reference](#11-mongodb-collection-reference)
12. [Configuration reference](#12-configuration-reference)
13. [The multi-label pipeline](#13-the-multi-label-pipeline)
14. [Downstream: graph building & the GNN](#14-downstream-graph-building--the-gnn)
15. [Discrepancies & known gaps](#15-discrepancies--known-gaps)
16. [Gap analysis for fine-grained risk classification](#16-gap-analysis-for-fine-grained-risk-classification)
- [Appendix A — current state of the local dataset](#appendix-a--current-state-of-the-local-dataset)

---

## 1. Purpose & research framing

The pipeline builds a supervised dataset for **binary PR-level defect prediction**: given a
merged pull request, was it *bug-inducing* (`is_buggy = true`) or not?

Corpus — eight mature JVM projects:

| Owner | Repo | Jira key | Jira tenant |
|---|---|---|---|
| apache | kafka | `KAFKA` | `issues.apache.org/jira` |
| apache | spark | `SPARK` | `issues.apache.org/jira` |
| apache | hadoop | `HADOOP` | `issues.apache.org/jira` |
| apache | hbase | `HBASE` | `issues.apache.org/jira` |
| apache | flink | `FLINK` | `issues.apache.org/jira` |
| apache | camel | `CAMEL` | `issues.apache.org/jira` |
| wildfly | wildfly | `WFLY` | `issues.redhat.com` |
| hibernate | hibernate-orm | `HHH` | `hibernate.atlassian.net` |

**Why SZZ is the labelling oracle.** No repository records "this PR introduced a bug." The
pipeline reconstructs that label indirectly:

1. A Jira issue of type `Bug` is filed and later resolved as genuinely fixed.
2. Some commit's message references that issue key — that commit is a **bug-fixing commit**.
3. `git blame` on the lines the fix *changed* points back to whichever earlier commit last
   touched them — the **bug-introducing commit**.
4. The PR that contributed that commit is labelled **buggy**.

Everything in steps 1–4 exists to make that chain computable; steps 5–6 turn the labelled PRs
into a model-ready table. The label's quality is therefore bounded by SZZ's assumptions — see
[§7](#7-step-3--szz-analysis) for which SZZ refinements are and are not implemented.

---

## 2. End-to-end data flow

Collection names below use the Kafka run as a concrete example; the general templates are in
[§11](#11-mongodb-collection-reference).

```mermaid
flowchart TD
    subgraph ext["External sources"]
        JIRA["Jira<br/>REST v3 JQL, CSV bulk export"]
        GH["GitHub<br/>GraphQL v4 and REST v3"]
        GIT[("Local git clone<br/>repos/kafka_repo")]
    end

    subgraph mongo["MongoDB - one database per project"]
        ISS[["Issues_KAFKA"]]
        PRS[["PRs_apache_kafka"]]
        SZZ[["SZZ_KAFKA"]]
        SZZE[["SZZ_KAFKA_enhanced<br/>diagnostic, no readers"]]
        BUG[["Buggy_PRs_apache_kafka"]]
        NBUG[["NonBuggy_PRs_apache_kafka"]]
        FEAT[["Features_apache_kafka"]]
        MLF[["ML_Features_apache_kafka"]]
    end

    S3["step 3 - SZZ<br/>blame-based"]
    S4["step 4 - mapping<br/>LABEL IS ASSIGNED HERE"]
    S5["step 5 - feature extraction<br/>134 fields, sequential"]
    S6["step 6 - ML filter<br/>and anonymisation"]
    CSV["CSV export<br/>terminal artefact"]

    JIRA -->|step 1| ISS
    GH -->|step 2| PRS
    ISS -->|bug corpus| S3
    GIT --> S3
    S3 --> SZZ
    S3 --> SZZE
    SZZ --> S4
    PRS --> S4
    S4 --> BUG
    S4 --> NBUG
    BUG --> S5
    NBUG --> S5
    PRS --> S5
    ISS --> S5
    GH -->|per-PR enrichment| S5
    S5 --> FEAT
    FEAT --> S6
    S6 --> MLF
    MLF -.->|tools/export_collection_to_csv| CSV
```

Read the diagram as three phases: **acquire** (1–2), **label** (3–4), **featurise** (5–6). Each
step is a separate process reading and writing MongoDB; no data is passed in memory between
steps, so any step can be re-run independently against a populated database.

---

## 3. Prerequisites & environment

| Requirement | Notes |
|---|---|
| MongoDB | Reachable at `mongodb://localhost:27017/` — every call site hard-codes this default (see [§12](#12-configuration-reference)) |
| Python venv | Windows: `venv\Scripts\activate`. `venv/bin/activate` is Linux/macOS only — the README's instruction fails on Windows |
| `PYTHONPATH` | Must be the repo root, or child scripts cannot `import config` |
| `.env` | At repo root; see below |
| Local clones | Under `repos/`; required by step 3. Auto-cloned if missing (see [§4](#4-orchestration-contract)) |

`.env` keys actually consumed:

```bash
GITHUB_TOKEN_1=...      # any var whose name starts with GITHUB_TOKEN is picked up
GITHUB_TOKEN_2=...      # multiple tokens enable round-robin rotation
GITHUB_TOKEN_3=...
JIRA_USERNAME=...       # optional — anonymous read works on public Jira instances
JIRA_TOKEN=...          # an Atlassian Cloud token; NOT valid on self-hosted Jira Server
```

Invocation:

```bash
source venv/Scripts/activate     # Windows (Git Bash)
export PYTHONPATH=$(pwd)
python run_pipeline.py <repo_owner> <repo_name> <PROJECT_KEY> <repo_path> <db_name>
# e.g.
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prism_kafka_test
```

### Environment pitfalls found while bringing the pipeline up on Windows

These are real failure modes, listed because each one costs an hour to diagnose from the
traceback alone.

| Symptom | Cause |
|---|---|
| `ModuleNotFoundError: No module named 'yaml'` even after `pip install -r requirements.txt` succeeds | `PyYAML` was missing from [requirements.txt](../../requirements.txt) although [config/config_loader.py](../../config/config_loader.py) imports `yaml`. pip correctly reports "already satisfied" for everything listed and still leaves `yaml` absent |
| A child step fails on `import requests` while the parent runs fine | `run_pipeline.py` spawned children as bare `"python"`. On Windows that resolves to the **base** interpreter, not the active venv, regardless of `PATH` order and regardless of `env=`. `shutil.which('python')` finds the venv copy, but `CreateProcess` does not use it |
| Jira returns `410 Gone` / `400 Bad Request` for an Apache project | `jira.base_url` in [config/pipeline_config.yml](../../config/pipeline_config.yml) pointed at a different tenant. The auto-override at `run_pipeline.py:69` only fires when the configured URL contains `"jenkins"`, and `allow_env_overrides: false` disables the `JIRA_BASE_URL` env var — so the YAML is the only effective control |
| Jira `401` on `issues.apache.org` with valid credentials | An Atlassian **Cloud** API token is not valid on self-hosted **Jira Server**. Apache Jira permits anonymous reads (~19.6 k KAFKA issues visible unauthenticated) |
| Feature extraction warns "No GitHub token found — using public API (60 req/hour)" | `load_github_tokens()` read a hard-coded absolute path from the original author's Linux machine, and its fallback matched only the exact name `GITHUB_TOKEN` — never `GITHUB_TOKEN_1..3` |

> **Local modifications.** The four code-level problems above have been fixed in this working
> copy: `PyYAML` added to `requirements.txt`; the six `subprocess` calls in `run_pipeline.py`
> now use `sys.executable`; `load_github_tokens()` resolves `.env` relative to the repo root and
> falls back to scanning `os.environ` for any `GITHUB_TOKEN*` key; `jira.base_url` set to
> `https://issues.apache.org/jira`; and Jira authentication now degrades to anonymous instead of
> aborting the run. These are environment fixes only — no pipeline logic, schema, or labelling
> behaviour was changed.

---

## 4. Orchestration contract

[run_pipeline.py](../../run_pipeline.py) is a thin sequential driver — no state, no resume logic of
its own.

| Positional arg | Meaning | Example |
|---|---|---|
| `repo_owner` | GitHub org/user | `apache` |
| `repo_name` | GitHub repo | `kafka` |
| `project_key` | Jira project key | `KAFKA` |
| `repo_path` | Local clone path for SZZ | `repos/kafka_repo` |
| `db_name` | Target MongoDB database | `prism_kafka_test` |

Behaviour worth knowing:

- **`load_dotenv()` at import** ([:19](../../run_pipeline.py#L19)) loads `.env` into the parent
  process, so every child inherits the credentials.
- **`clone_repo_if_not_exists()`** ([:30](../../run_pipeline.py#L30)) shallow-checks
  `os.path.isdir(repo_path)` and runs `git clone https://github.com/{owner}/{repo}.git` if absent.
  It only tests *directory existence* — an empty or partially-cloned directory is accepted as valid.
- **`run_command()`** ([:21](../../run_pipeline.py#L21)) uses `subprocess.run(..., check=True)`, so
  **any non-zero exit aborts the entire pipeline**. There is no per-step retry, no
  continue-on-error, and no checkpoint file; recovery means re-running the whole command and
  relying on each step's own skip-if-populated guard.
- **Step 2 is conditionally skipped** ([:85-87](../../run_pipeline.py#L85-L87)): if no
  `GITHUB_TOKEN*` env var exists, PR collection is skipped with a warning rather than failing.
  Because later steps depend on `PRs_*`, this converts a missing-credentials error into a
  confusing empty-dataset outcome much further downstream.
- **Only step 1 receives a custom `env`** ([:78](../../run_pipeline.py#L78)); the other five inherit
  the parent environment unchanged.

The six steps, in order:

| # | Script | Args passed |
|---|---|---|
| 1 | `DataCollection/IssueCollection/jira_issue_collector.py` | `project_key db_name` |
| 2 | `DataCollection/PRCollection/github_pr_collector.py` | `repo_owner repo_name db_name` |
| 3 | `SZZAnalysis/szz_orchestrator.py` | `repo_path project_key db_name` |
| 4 | `Mapping/pr_commit_mapper.py` | `repo_owner repo_name project_key db_name --identify-non-buggy` |
| 5 | `FeatureExtraction/comprehensive_feature_extractor.py` | `--repo-owner --repo-name --project-key --db-name --workers 4` |
| 6 | `FeatureExtraction/ml_data_filter.py` | `--repo-owner --repo-name --project-key --db-name --create-collection` |

Note that step 4 is **not** given `--repo-path`. That single omission silently disables
commit-origin validation — see [§8](#8-step-4--pr-commit-mapping).

---

## 5. Step 1 — Jira issue collection

**Script** [DataCollection/IssueCollection/jira_issue_collector.py](../../DataCollection/IssueCollection/jira_issue_collector.py)
· **Writes** `Issues_{PROJECT_KEY}` · **Reads** nothing

Two acquisition mechanisms, tried in order by `collect_issues()`
([:568](../../DataCollection/IssueCollection/jira_issue_collector.py#L568)):

1. **REST v3 JQL search** — `download_issues_rest()`
   ([:410](../../DataCollection/IssueCollection/jira_issue_collector.py#L410)) POSTs to
   `{base_url}/rest/api/3/search/jql`, attempting two payload shapes (`{"query": …}` then
   `{"jql": …}`) because tenants disagree, paginating on `startAt`/`maxResults` (≤1000), with a
   final `GET {base_url}/rest/api/3/search` fallback.
2. **CSV bulk export** — `download_issues_bulk()`
   ([:206](../../DataCollection/IssueCollection/jira_issue_collector.py#L206)) hits
   `/sr/jira.issueviews:searchrequest-csv-all-fields/temp/SearchRequest.csv`, retrying each page
   3× with `(retry+1)*30`s backoff, then `combine_csv_files()`
   ([:286](../../DataCollection/IssueCollection/jira_issue_collector.py#L286)) de-duplicates on
   `Issue key` and `csv_to_mongodb()`
   ([:342](../../DataCollection/IssueCollection/jira_issue_collector.py#L342)) inserts.

The REST path targets **Jira Cloud's** API shape; self-hosted Jira Server (Apache) serves HTML
there, so for Apache projects the run in practice falls through to the CSV exporter — which
works, and works anonymously.

**Auth** — `authenticate()` ([:123](../../DataCollection/IssueCollection/jira_issue_collector.py#L123))
sets optional HTTP Basic auth on a `requests.Session` and probes
`/secure/Dashboard.jspa`. Credentials come from `--username`/`--password` or, failing that,
`JIRA_USERNAME`/`JIRA_TOKEN`; with neither, it prompts on stdin, which **blocks** an unattended run.

**Skip guards.** `collect_issues()` returns early if the collection already holds documents
(unless `--force`), and prefers existing CSVs in `jira_bulk_exports/{PROJECT_KEY}/` over
re-downloading.

**Document shape.** `issue_key` (unique index), `title`, `description`, `issue_type`, `status`,
`priority`, `reporter`, `assignee`, `created`, `updated`, `resolved`, `fix_versions[]`,
`components[]`, `labels[]`, `source` (`jira_bulk` | `jira_rest`), `collected_at`, and
**`raw_data`** — the complete original record.

**All issue types are stored** — Bug, Task, Improvement, everything. Bug filtering happens in step 3.

### ⚠️ The two acquisition paths produce different `raw_data` shapes

This is the most consequential coupling in the whole pipeline, and it is invisible from the
top-level schema.

| Path | `source` | `raw_data` contents | Example keys |
|---|---|---|---|
| CSV bulk export | `jira_bulk` | The flat CSV row ([:382](../../DataCollection/IssueCollection/jira_issue_collector.py#L382)) | `Summary`, `Issue key`, `Issue Type`, **`Resolution`**, `Comment`, `Comment.1`, `Attachment`, `Child-Issue` |
| REST v3 | `jira_rest` | The raw Jira issue JSON ([:517](../../DataCollection/IssueCollection/jira_issue_collector.py#L517)) | `id`, `key`, `self`, `fields` — **no `Resolution`, no `Comment`, no `Attachment`** |

Downstream code reads **CSV column names** out of `raw_data`:

- **Step 3's bug corpus requires `raw_data.Resolution`** ([§7.1](#71-bug-corpus-selection)). For
  REST-sourced issues that field does not exist, so the query matches **nothing** — SZZ finds no
  bug-fixing commits, step 4 produces no buggy PRs, and the pipeline completes "successfully" with
  an empty positive class.
- **Five `linked_issue_*` features** in step 5 (`comments_count`, `attachments_count`,
  `subtasks_count`, `total_interactions`, `resolution`) scan for `Comment*`, `Attachment*`,
  `Child-Issue` keys and silently return `0`/`''` on REST-sourced data.

In other words **the pipeline only works end-to-end when step 1 takes the CSV path.** Since the
REST path is attempted *first*, a tenant on which REST succeeds would produce a quietly broken
dataset. Verified on the current database: all 6,000 `Issues_KAFKA` documents have
`source: "jira_bulk"` and all 6,000 have `raw_data.Resolution`, so the CSV path is what actually
ran. Always check `source` before trusting a run:

```javascript
db.Issues_KAFKA.aggregate([{$group: {_id: "$source", n: {$sum: 1}}}])
```

---

## 6. Step 2 — GitHub PR collection

**Script** [DataCollection/PRCollection/github_pr_collector.py](../../DataCollection/PRCollection/github_pr_collector.py)
· **Writes** `PRs_{owner}_{repo}` · **Reads** its own collection (for incremental mode)

**GitHub GraphQL v4 exclusively** — no REST calls in this step. Tokens come from `GITHUB_TOKENS`
(comma-separated) or any `GITHUB_TOKEN*` env var, via `get_github_tokens()`
([:30](../../DataCollection/PRCollection/github_pr_collector.py#L30)), and are cycled with
`itertools.cycle`. `_graphql_query()`
([:92](../../DataCollection/PRCollection/github_pr_collector.py#L92)) handles failure as follows:

| Condition | Response |
|---|---|
| HTTP 401 | Rotate token, retry immediately |
| GraphQL error `RATE_LIMITED` | Rotate token, retry immediately — **no sleep** |
| `INTERNAL` error or network exception | Exponential backoff, base 2 s, ×2^attempt, capped 60 s, ≤7 retries |

Rotating on `RATE_LIMITED` without sleeping assumes at least one token in the pool still has
headroom; with a single token it becomes a tight retry loop against an exhausted budget.

**Three fetch modes**, chosen by `get_all_prs()`
([:188](../../DataCollection/PRCollection/github_pr_collector.py#L188)):

- `--force`, or an empty local collection → `_fetch_prs_from_scratch()`
  ([:309](../../DataCollection/PRCollection/github_pr_collector.py#L309)): full walk ascending by
  `CREATED_AT`, 100/page, bulk upsert per page.
- default (incremental) → `_fetch_prs_incremental()`
  ([:385](../../DataCollection/PRCollection/github_pr_collector.py#L385)): walk **descending**,
  keep PRs numbered above the local maximum, and stop at the first page containing a PR at or
  below it. This assumes PR numbers increase monotonically with creation date.
- `--no-incremental` with data already present → returns without fetching. There is no CLI route
  back to a full ascending re-walk short of `--force`.

**Document shape.** `pr_number` (unique index), `url`, `title`, `author`, `state`
(`OPEN`/`CLOSED`/`MERGED`), `createdAt`, `updatedAt`, `closedAt`, `mergedAt`,
`merge_commit_sha`, `body`, `commits[]` of `{sha, author_name, author_email, date}`,
`collected_at` ([`_store_prs`](../../DataCollection/PRCollection/github_pr_collector.py#L478)).

Two consequences for later steps:

- **`commits` holds only the first 100** (GraphQL `commits(first: 100)`, no cursor loop). A PR
  with more commits is silently truncated, so step 4 can miss a bug-introducing SHA that is
  genuinely part of that PR.
- **`additions` / `deletions` / `changedFiles` are never requested.** Step 5's "read size from
  Mongo first" branch therefore almost never fires, forcing a REST call per PR.

---

## 7. Step 3 — SZZ analysis

**Scripts** [SZZAnalysis/szz_orchestrator.py](../../SZZAnalysis/szz_orchestrator.py) +
[SZZAnalysis/szz_pydriller_native_enhanced.py](../../SZZAnalysis/szz_pydriller_native_enhanced.py)
· **Reads** `Issues_{KEY}` + the local clone · **Writes** `SZZ_{KEY}`, `SZZ_{KEY}_enhanced`

Entirely offline: no network. The `_enhanced` module's docstring describes itself as a copy of a
`szz_pydriller_native.py` that does not exist in the repo; `szz_orchestrator.py` imports it and
aliases it to `PyDrillerNativeSZZ` for compatibility.

### 7.1 Bug corpus selection

`prepare_issue_data()` ([:84](../../SZZAnalysis/szz_orchestrator.py#L84)) queries:

```python
{"issue_type": "Bug",
 "status": {"$in": ["Closed", "Resolved", "Done"]},
 "resolved": {"$exists": True, "$ne": None},
 "raw_data.Resolution": {"$in": ["Fixed", "Done", "Done-Errata", "Resolved", "Closed"]}}
```

The `raw_data.Resolution` clause is the important one: it demands the issue was *actually fixed*,
excluding `Won't Fix`, `Duplicate`, `Cannot Reproduce`, `Incomplete`. Without it, non-defects
would pollute the bug corpus and every downstream label. Result: `{issue_key: {created, resolutiondate}}`.

Measured on the current database, the clause does substantial work: the full query matches **2,092**
of 6,000 `Issues_KAFKA` documents, versus **3,004** without it — so it removes 912 issues (30%) that
are closed bugs but were never genuinely fixed.

But see the warning in [§5](#-the-two-acquisition-paths-produce-different-raw_data-shapes):
`raw_data.Resolution` exists **only** on CSV-sourced issues. On REST-sourced issues this query
matches zero documents and the entire labelling chain silently produces nothing.

### 7.2 Bug-fixing commit identification

`find_bug_fixing_commits()`
([:113](../../SZZAnalysis/szz_pydriller_native_enhanced.py#L113)) traverses **every commit** in the
clone via PyDriller's `Repository(...).traverse_commits()` and regex-scans each **commit message**:

- Primary pattern `\b{PROJECT_KEY}-(\d+)\b`, case-insensitive (config: `szz.issue_key_regex`).
- Optional `szz.bug_fixing_commit_regex` supports alternate reference styles via named groups
  `issue` / `number`; bare numbers are resolved back to full keys through a suffix map.
- A commit is linked only if the extracted key exists in the §7.1 bug corpus.
- **Noise guard:** a message containing more than 3 hex-SHA-like tokens is skipped entirely — a
  cheap defence against merge and cherry-pick commits that enumerate hashes.

### 7.3 Bug-introducing commit discovery

`run_szz_analysis()` ([:216](../../SZZAnalysis/szz_pydriller_native_enhanced.py#L216)) delegates to
PyDriller's `Git.get_commits_last_modified_lines(fix_commit)`. For each file the fix modified,
PyDriller:

1. Diffs the fix against its parent.
2. Takes the deleted/changed lines.
3. Runs `git blame -w <fix_commit>^ -- <file>` on the parent revision to find which earlier commit
   last touched each of those lines, skipping blank lines, single-line comment markers
   (`//`, `#`, `/*`, `'''`, `"""`, `*`) and blame lines marked unblamable.

Every commit so attributed becomes a bug-introducing candidate.

### 7.4 Which SZZ is this?

**Blame-based B-SZZ** — the original Śliwerski–Zimmermann–Zeller formulation, plus PyDriller's
whitespace and comment-line skipping. Deliberately or otherwise, the well-known refinements are
**absent**:

| Refinement | Present? |
|---|---|
| Whitespace/formatting insensitivity (`blame -w`) | ✅ via PyDriller |
| Blank-line and comment-line skipping | ✅ via PyDriller |
| Accepted-resolution filter on the bug corpus | ✅ §7.1 |
| Refactoring-aware filtering (AG-SZZ) | ❌ |
| Test-file exclusion | ❌ |
| Minimum/maximum change-size filter | ❌ |
| `--ignore-revs-file` (PyDriller's `hashes_to_ignore_path`) | ❌ never wired up |
| Meta-change / cosmetic-commit detection (RA-SZZ) | ❌ |

So a pure reformat, a license-header sweep, or a mass rename that happens to be the last toucher
of a line will be attributed as bug-introducing. This is the dominant known source of label noise
in the dataset and should be stated as a threat to validity in any write-up.

### 7.5 Outputs

| Target | Written by | Write mode |
|---|---|---|
| `SZZ_{KEY}` | `_store_szz_results()` ([:138](../../SZZAnalysis/szz_orchestrator.py#L138)) | Upsert on `(bug_introducing_commit, bug_fixing_commit)` |
| `SZZ_{KEY}_enhanced` | inside `run_szz_analysis()` ([:313](../../SZZAnalysis/szz_pydriller_native_enhanced.py#L313)) | Plain `insert_many` — **duplicates on re-run** |
| `szz_results/{KEY}/szz_results.json` | same | File dump, retains per-file detail |

Two schema notes that matter for anyone extending this:

- **`SZZ_{KEY}.files` is always `[]`.** The result dict sets a single `file_path` string; the
  orchestrator reads `result.get("files", [])`. Per-file granularity survives only in the JSON
  dump and the `_enhanced` collection.
- **The upsert key omits the file path.** When one fix touches several files that blame to the
  same introducing commit, those rows collapse to a single document, last-write-wins.

`SZZ_{KEY}_enhanced` has **no readers** anywhere in the pipeline — verified by grep. It is a
diagnostic artefact.

---

## 8. Step 4 — PR-commit mapping

**Script** [Mapping/pr_commit_mapper.py](../../Mapping/pr_commit_mapper.py) · **Reads** `SZZ_{KEY}`,
`PRs_*` · **Writes** `Buggy_PRs_*`, `NonBuggy_PRs_*`

**This is where the ground-truth label is created.** Everything the models learn depends on the
two predicates below.

### 8.1 The buggy path

`map_commits_to_prs()` ([:117](../../Mapping/pr_commit_mapper.py#L117)):

1. Collect `SZZ_{KEY}.distinct("bug_introducing_commit")`.
2. For each SHA, find a PR where `commits.sha == SHA` **or** `merge_commit_sha == SHA`. The second
   clause covers squash-merged PRs, whose individual commit SHAs never reach `main`.
3. Require `state == "MERGED"` when `only_merged` (default true).
4. Require a `mergedAt` or `closedAt` date; PRs without one are counted `too_recent` and dropped.
5. **Optional** observation window, gated by `require_observation_for_buggy` (default **false**):
   when enabled, reject PRs merged after the cutoff.
6. **Commit-origin validation**, gated by `validate_commit_origin` (default true):
   `_is_commit_from_pr()` ([:89](../../Mapping/pr_commit_mapper.py#L89)) requires the commit's
   committer date to be ≥ `PR.createdAt − 1 day`, so an old commit merely *reachable* through
   history is not attributed to the PR.
7. `_mark_pr_as_buggy()` ([:244](../../Mapping/pr_commit_mapper.py#L244)) upserts on `pr_number`
   with `is_buggy: true`, `bug_introducing_commit`, `label_confidence: "high"`, and a
   `validation_criteria` sub-document.

> **Step 6 is inert in the standard pipeline run.** `_is_commit_from_pr()` returns `True`
> immediately when `self.repo_path` is falsy ([:97-99](../../Mapping/pr_commit_mapper.py#L97-L99)),
> and `run_pipeline.py` never passes `--repo-path`. So although
> `mapping.validate_commit_origin: true` and `--skip-validation` is not set, **no origin
> validation actually occurs** end-to-end, and `validation_criteria.commit_origin_validated`
> records a check that did not run. To enable it, pass `--repo-path <clone>` to the mapper.

### 8.2 The non-buggy path

`identify_non_buggy_prs()` ([:276](../../Mapping/pr_commit_mapper.py#L276)), only when
`--identify-non-buggy` is given (which `run_pipeline.py` always does — without it you get a
positive-only, unusable dataset):

1. Exclude `Buggy_PRs_*.distinct('pr_number')`. Note this excludes only PRs that survived *all*
   buggy criteria — a PR holding a bug-introducing commit that was filtered out at step 3 or 4 is
   **not** excluded here, and can be labelled non-buggy.
2. Candidates: `pr_number $nin buggy`, optionally `state == "MERGED"`.
3. `delete_many({})` — the collection is recomputed from scratch every run.
4. **Observation window, unconditional here:** accept only if
   `mergedAt < now − 365 × observation_period_years` (default 2 years).
5. `_mark_pr_as_non_buggy()` ([:353](../../Mapping/pr_commit_mapper.py#L353)) upserts `is_buggy: false`.

### 8.3 Why the asymmetry is correct

A buggy label is **positive evidence**: a fix exists, so the PR is confirmed bug-inducing
regardless of age. A non-buggy label is **absence of evidence**, which is only meaningful once
enough time has passed for a latent defect to surface and be fixed. Labelling a PR merged last
week as clean would be *right-censoring* — mistaking "not yet discovered" for "not defective".
Hence: no window for positives, a 2-year window for negatives.

The cost is a dataset skewed toward older PRs on the negative side while positives span all ages.
That is a covariate shift between classes and interacts with the temporal author features in
step 5.

### 8.4 Config-versus-CLI precedence trap

`map_commits_to_prs()` resolves `only_merged`, `observation_period_years` and
`validate_commit_origin` from `get_mapping(...)` **only when the caller passes `None`**
([:133-140](../../Mapping/pr_commit_mapper.py#L133-L140)). But `main()` always passes concrete values
derived from CLI flags and their defaults. Therefore:

| Knob | Effective source |
|---|---|
| `only_merged` | CLI default — YAML **ignored** |
| `observation_period_years` | CLI default — YAML **ignored** |
| `validate_commit_origin` | CLI default — YAML **ignored** (and inert anyway, §8.1) |
| `require_observation_for_buggy_prs` | **YAML only** — no CLI flag exists |

Editing the YAML's `mapping:` block changes nothing for the first three. They currently coincide
with the YAML values, which hides the problem.

---

## 9. Step 5 — Feature extraction

**Script** [FeatureExtraction/comprehensive_feature_extractor.py](../../FeatureExtraction/comprehensive_feature_extractor.py)
· **Reads** `Buggy_PRs_*`, `NonBuggy_PRs_*`, `PRs_*`, `Issues_*`, `Features_*` · **Writes** `Features_{owner}_{repo}`

In brief — full treatment in **[FEATURE_EXTRACTION.md](FEATURE_EXTRACTION.md)**:

- PR numbers and labels come from the two label collections; everything else is enrichment.
- **134 fields** per PR, verified by AST parse: 25 size/churn, 25 PR text, 12 temporal,
  23 author, 39 linked-issue, 5 diff blobs, 5 bookkeeping.
- **Strictly sequential, by design.** PRs are processed oldest-first and each is written before
  the next is read, because author-history features query the partially-built `Features_*`
  collection. `--workers` is parsed and logged but wired to nothing.
- ~4 GitHub calls per PR (3 REST + 1 GraphQL), token rotation on 403.
- **No source-code syntax or semantics is captured.** The diff is stored as opaque text and never
  parsed. See [§16](#16-gap-analysis-for-fine-grained-risk-classification).

---

## 10. Step 6 — ML data filtering

**Script** [FeatureExtraction/ml_data_filter.py](../../FeatureExtraction/ml_data_filter.py)
· **Reads** `Features_*` · **Writes** `ML_Features_{owner}_{repo}`

Never mutates `Features_*`. Three independent modes, combinable in one invocation:

| Mode | Effect |
|---|---|
| `--analyze` | Buckets every document into doc-only / trivial / valid and reports class balance |
| `--export <file>` | Writes a filtered, anonymised CSV; honours `--include-trivial` / `--include-doc-only` |
| `--create-collection` | Rebuilds `ML_Features_*` (`delete_many` then `insert_many`); **always** excludes doc-only and trivial, ignoring the include flags |

Filtering and privacy handling:

- **Trivial** — `additions <= 10 AND files_changed <= 2`
  ([:157](../../FeatureExtraction/ml_data_filter.py#L157)). Deletions are not considered, so a
  large deletion-only cleanup counts as trivial.
- **Documentation-only** — [:112](../../FeatureExtraction/ml_data_filter.py#L112); see
  [FEATURE_EXTRACTION.md §9](FEATURE_EXTRACTION.md#9-step-6--ml_data_filterpy) for why this
  predicate rarely fires in practice.
- **Anonymisation** — SHA-256 of `salt + value`, truncated to 16 hex chars, prefixed `anon_`
  ([:48](../../FeatureExtraction/ml_data_filter.py#L48)). Applied to `author_login`,
  `author_company`, `author_location`, `author_bio`; empty stays empty so the `has_*` flags keep
  their meaning; `author_created_at` is dropped. The salt is a hard-coded literal, so hashes are
  stable per author across projects but offer no real protection against a targeted
  re-identification attempt on a known contributor set.
- Drops 8 `EXCLUDED_FIELDS` ([:280](../../FeatureExtraction/ml_data_filter.py#L280)), of which only
  `_id`, `extraction_date`, `data_source` and `author_created_at` actually occur in documents.

Terminal artefact: `ML_Features_*`, exportable to CSV with
[tools/export_collection_to_csv.py](../../tools/export_collection_to_csv.py) or
[tools/export_collection_to_csv_flatten.py](../../tools/export_collection_to_csv_flatten.py).

---

## 11. MongoDB collection reference

One database per project (`db_name` argument). Names come from `naming.templates` in the YAML via
`config_loader.format_collection()`; every module also carries an identical hard-coded f-string
fallback, so behaviour is the same either way.

| Collection | Written by | Read by | Key fields | Terminal? |
|---|---|---|---|---|
| `Issues_{KEY}` | Step 1 | Steps 3, 5 | `issue_key`ᵘ, `issue_type`, `status`, `resolved`, `raw_data` | no |
| `PRs_{owner}_{repo}` | Step 2 | Steps 2, 4, 5 | `pr_number`ᵘ, `state`, `createdAt`, `mergedAt`, `merge_commit_sha`, `commits[]` | no |
| `SZZ_{KEY}` | Step 3 | Step 4 | `bug_introducing_commit`, `bug_fixing_commit`, `issue_key`, `files` (always `[]`) | no |
| `SZZ_{KEY}_enhanced` | Step 3 | — **nothing** | per-file SZZ detail | diagnostic |
| `Buggy_PRs_{owner}_{repo}` | Step 4 | Steps 4, 5 | `pr_number`ᵘ, `is_buggy: true`, `bug_introducing_commit`, `validation_criteria` | no |
| `NonBuggy_PRs_{owner}_{repo}` | Step 4 | Step 5 | `pr_number`ᵘ, `is_buggy: false`, `validation_criteria` | no |
| `Features_{owner}_{repo}` | Step 5 | Steps 5 (self), 6 | 134 fields keyed on `pr_number`ᵘ | no |
| `ML_Features_{owner}_{repo}` | Step 6 | — (export tools only) | 131 fields, anonymised | **yes** |

ᵘ = unique index. Two self-referential reads are load-bearing: step 2 reads `PRs_*` to compute its
incremental watermark, and step 5 reads its own partially-written `Features_*` for
`author_prior_avg_pr_size`.

---

## 12. Configuration reference

[config/pipeline_config.yml](../../config/pipeline_config.yml), loaded once and cached by
[config/config_loader.py](../../config/config_loader.py).

| Key | Status | Notes |
|---|---|---|
| `allow_env_overrides` | **live** | `false` ships. While false, `JIRA_BASE_URL`, `MONGODB_CONNECTION_STRING` and `MONGODB_DB_NAME` env vars are all ignored |
| `jira.base_url` | **live** | The one knob that must change per Jira tenant |
| `jira.jql_queries.all_issues` | **live** | Default `project = {PROJECT_KEY} ORDER BY key ASC` |
| `jira.batch_size`, `jira.output_dir` | **live** | CSV page size; export directory |
| `jira.mongodb_connection_string` | **dead** | No code path reads this key |
| `szz.issue_key_regex` | **live** | Primary issue-key pattern |
| `szz.bug_fixing_commit_regex` | **live** | Unset by default |
| `szz.hex_sha_regex` | **live** | Drives the >3-token noise guard |
| `szz.extra_issue_key_regexes` | **inert** | Compiled, never used in matching |
| `szz.version_regex` | **inert** | Not used by the SZZ module |
| `feature_extractor.linked_issue.*` | **live** | Step 5 issue-key extraction; `linked_issue_key_pattern` ships empty |
| `mapping.only_merged` | **CLI-overridden** | See [§8.4](#84-config-versus-cli-precedence-trap) |
| `mapping.observation_period_years` | **CLI-overridden** | ditto |
| `mapping.validate_commit_origin` | **CLI-overridden** | ditto, and inert — [§8.1](#81-the-buggy-path) |
| `mapping.require_observation_for_buggy_prs` | **live, YAML-only** | The only mapping knob with no CLI flag |
| `naming.templates.*` | **live** | Single source of truth for collection names |
| `mongodb.*`, `project_overrides.*` | **absent** | `config_loader` reads them, the shipped YAML does not define them |

Consequence of the last row: because no `mongodb:` block exists and `allow_env_overrides` is
false, the Mongo URI always falls back to each call site's hard-coded
`"mongodb://localhost:27017/"`. Pointing the pipeline at a remote Mongo requires either adding a
`mongodb:` block or setting `allow_env_overrides: true` plus the env var.

---

## 13. The multi-label pipeline

[Multi-Label-pipeline/](../../Multi-Label-pipeline/) is separate extra work: instead of the binary
label, it assigns **five risk types** — `Bug Risk`, `Security Risk`, `Performance Risk`,
`Maintainability Risk`, `Non-risky` — using **active learning** (query-by-committee with a
bootstrap ensemble, entropy scoring, k-center-greedy diversity) and an **LLM oracle** built from
three locally hosted Ollama models with 2-of-3 consensus and human escalation.

It is architecturally disjoint from the main pipeline: it contains no `pymongo` and imports
nothing from the parent project, operating entirely on CSV files. It also cannot be re-run from
checked-in code alone, because its input depends on an `ML_Label_Input_*` collection and an
`szz_origin_issues` field that no script in this repository produces.

Full treatment: **[MULTI_LABEL_PIPELINE.md](MULTI_LABEL_PIPELINE.md)**.

---

## 14. Downstream: graph building & the GNN

**There is no graph construction anywhere in this repository.** The pipeline's terminal artefact
is a flat table, one row per PR.

Evidence, reproducible from the repo root:

```bash
grep -rniE "torch|torch_geometric|\bdgl\b|networkx|adjacency|edge_index|node_features|node2vec|GraphSAGE|\bGCN\b|\bGAT\b" \
  --include=*.py --include=*.txt --include=*.yml \
  DataCollection FeatureExtraction Mapping Multi-Label-pipeline SZZAnalysis config tools \
  run_pipeline.py requirements.txt Multi-Label-pipeline/requirements.txt | grep -vi graphql
# → no matches
```

Every occurrence of the string "graph" in first-party code is GitHub's GraphQL API
(`GITHUB_GRAPHQL`, `_graphql_query`, `fetch_pr_files_graphql`). Neither
[requirements.txt](../../requirements.txt) nor
[Multi-Label-pipeline/requirements.txt](../../Multi-Label-pipeline/requirements.txt) declares
PyTorch, PyTorch Geometric, DGL or NetworkX. No file builds an adjacency structure, edge list, or
node-feature matrix.

The GNN that consumes this dataset therefore lives in a **separate codebase**, outside this
repository. Documenting it — its graph schema, how nodes and edges are derived from
`ML_Features_*`, and the training setup — is deferred to a later phase.

For anyone building that handoff later, two granularity facts from this repo are relevant:
`ML_Features_*` is strictly one row per PR with no per-file or per-method breakdown, and
`author_login` is SHA-256 hashed there — stable per author, so usable as a node key, but not
joinable to anything external.

---

## 15. Discrepancies & known gaps

Consolidated; each is a real mismatch between documentation and code, or code that cannot do what
it appears to.

### README versus code

| README claim | Reality |
|---|---|
| `Features_*` contains "SZZ Metrics: `szz_issue_count`, `szz_issue_keys`, `szz_origin_issues` (full JSON)" ([README.md:466](../../README.md)) | **None exist.** Grepping the 1,784-line extractor for `szz` (case-insensitive) returns zero matches. This matters: the multi-label pipeline depends on `szz_origin_issues` |
| "Review Metrics: `review_comments`, `participants_count`" | **Do not exist.** No PR review, comment, or approval data is collected anywhere in the pipeline |
| "Text Metrics: … `sentiment`" | **Does not exist.** No sentiment analysis in the codebase |
| Field names `changed_files`, `code_churn`, `body_length`, `author_prior_commits`, `author_experience_days` | Paraphrases. Real keys: `files_changed`, `total_churn`, `description_length`, `author_prior_prs_in_project`, `author_account_age_days` |
| `textstat` used for readability | Declared in `requirements.txt` and never imported. Readability is a hand-rolled Coleman-Liau at [extractor:256](../../FeatureExtraction/comprehensive_feature_extractor.py#L256) |
| `source venv/bin/activate` for Windows | Windows venvs use `venv\Scripts\activate` |
| "No configuration changes needed for Apache projects" | True only if `jira.base_url` already points at Apache; it ships pointing elsewhere after a WildFly/Hibernate run |

### Code-level

| Issue | Location | Effect |
|---|---|---|
| **Pipeline works only via the Jira CSV path** — downstream code reads CSV column names from `raw_data`, but the REST path stores Jira JSON there | [§5](#-the-two-acquisition-paths-produce-different-raw_data-shapes) | If REST succeeds, step 3's bug corpus matches nothing → empty positive class, no error raised |
| `SZZ_{KEY}.files` always `[]` | writer sets `file_path`, reader expects `files` ([orchestrator:154](../../SZZAnalysis/szz_orchestrator.py#L154)) | Per-file SZZ detail lost from Mongo |
| SZZ upsert key omits file path | [orchestrator:138](../../SZZAnalysis/szz_orchestrator.py#L138) | Multi-file fixes collapse, last-write-wins |
| `SZZ_*_enhanced` uses `insert_many` | [enhanced:313](../../SZZAnalysis/szz_pydriller_native_enhanced.py#L313) | Duplicate rows on every re-run |
| Commit-origin validation inert | `--repo-path` never passed by `run_pipeline.py` | `validation_criteria` records a check that never ran |
| Three `mapping.*` knobs unreachable from YAML | [mapper:133-140](../../Mapping/pr_commit_mapper.py#L133-L140) | Editing the YAML silently has no effect |
| `commits(first: 100)` with no pagination | [collector:262](../../DataCollection/PRCollection/github_pr_collector.py#L262) | Long-lived PRs truncated; step 4 can miss their SHAs |
| Rotate-on-`RATE_LIMITED` without sleeping | [collector:135-139](../../DataCollection/PRCollection/github_pr_collector.py#L135-L139) | Tight retry loop when only one token is configured |
| Incremental fetch assumes PR number ↔ date monotonicity | [collector:385](../../DataCollection/PRCollection/github_pr_collector.py#L385) | Can terminate early and miss PRs |
| Step 2 skipped silently when no token | [run_pipeline:85-87](../../run_pipeline.py#L85-L87) | Missing credentials surface as an empty dataset several steps later |
| Non-buggy set recomputed via `delete_many` | [mapper:309](../../Mapping/pr_commit_mapper.py#L309) | Not incremental; label churn between runs as the 2-year cutoff moves |
| PRs filtered out of the buggy path are eligible as non-buggy | [mapper:295](../../Mapping/pr_commit_mapper.py#L295) | Known bug-carriers can land in the negative class |
| No refactor/test filtering in SZZ | [§7.4](#74-which-szz-is-this) | Primary label-noise source |

Step-5-specific issues (dead `--workers`/`--batch-size`, caches that never hit, silent
GraphQL-failure degradation) are catalogued in
[FEATURE_EXTRACTION.md §11](FEATURE_EXTRACTION.md#11-discrepancies--known-gaps).

---

## 16. Gap analysis for fine-grained risk classification

What has to change for **fine-grained risk-type** prediction, in dependency order.

**1 · No code-level signal exists.** The 134 features are process, text and metadata only — zero
AST parsing, tokenisation, embeddings, or complexity metrics. The only code-adjacent features are
filename/extension flags that never read file contents. A binary "will this break" signal can be
carried by process features; distinguishing *security* from *performance* from *maintainability*
risk plausibly cannot. See
[FEATURE_EXTRACTION.md §12](FEATURE_EXTRACTION.md#12-discussion--possibilities-for-code-level-feature-extraction)
for the available hooks — including per-method complexity and `changed_methods` that PyDriller
already exposes from the local clones at no new dependency cost.

**2 · No graph stage.** Nothing here builds nodes or edges ([§14](#14-downstream-graph-building--the-gnn)),
and the schema that would feed one is per-PR only. Per-file and per-method granularity exists
transiently in step 3 but is discarded before `Features_*`.

**3 · The label inherits SZZ's weaknesses.** With no refactoring-aware filtering, no test
exclusion, and commit-origin validation inert, some fraction of `is_buggy: true` is noise. Any
fine-grained taxonomy built on top of these labels inherits that noise and subdivides it — the
per-class error rate can only get worse. Quantifying label noise on a sampled subset is worth
doing before adding classes.

**4 · The risk taxonomy is prototype-only and its data is unreproducible.** The five labels exist
solely in [Multi-Label-pipeline/](../../Multi-Label-pipeline/), and its input depends on an
`ML_Label_Input_*` collection plus an `szz_origin_issues` field produced by no checked-in script.
Reconstructing that enrichment — joining SZZ-traced follow-up issues back onto each PR — is a
prerequisite for reusing any of that work. The machinery is sound; the data path is missing.

**5 · Class construction has a structural flaw worth not repeating.** In the prototype the
candidate pool is pre-filtered to PRs that *have* SZZ origin issues, while the oracle is
instructed to never return `Non-risky` when such issues exist. `Non-risky` is therefore
unreachable through the loop's own query mechanism and can only enter via the hand-built seed set.
See [MULTI_LABEL_PIPELINE.md §11](MULTI_LABEL_PIPELINE.md#11-discrepancies--known-gaps).

**6 · There is no evaluation harness to inherit.** The prototype computes oracle-agreement
statistics only — no F1, precision, recall, Hamming loss, or ROC-AUC anywhere, and no held-out
test set (all test-set plumbing is commented out). Multi-label evaluation has to be built from
scratch.

---

## Appendix A — current state of the local dataset

Snapshot of `mongodb://localhost:27017` as inherited, useful for knowing how far the previous run
got. Only one project database exists.

**`prism_kafka_test`**

| Collection | Documents | Status |
|---|---|---|
| `Issues_KAFKA` | 6,000 | **Partial** — Apache Jira reports ~19,618 KAFKA issues. All `source: jira_bulk` |
| `PRs_apache_kafka` | 23,108 | Looks complete |
| `SZZ_KAFKA` | 10,162 | Derived from 2,092 eligible bug issues |
| `SZZ_KAFKA_enhanced` | 15,851 | Diagnostic; may include duplicates from re-runs |
| `Buggy_PRs_apache_kafka` | 344 | |
| `NonBuggy_PRs_apache_kafka` | 8,572 | |
| `Features_apache_kafka` | 2,638 | **Partial** — 2,638 of 8,916 labelled PRs (~30%) |
| `ML_Features_apache_kafka` | — | **Absent — step 6 never ran** |

Reading this table:

- **Step 1 is incomplete.** 6,000 of ~19.6 k issues. Because the bug corpus feeds SZZ, a fuller
  issue set would likely yield more bug-fixing commits and therefore more buggy PRs. This is the
  single highest-leverage gap if the dataset is to be regenerated.
- **Class balance is 344 : 8,572 ≈ 3.9% positive** — heavily imbalanced, and far from the 56.3%
  the README quotes as example output. The README's figures do not describe this database.
- **Step 5 stopped at ~30%.** Extraction is resumable (it skips PR numbers already in
  `Features_*`), so re-running continues rather than restarting.
- **Step 6 never ran**, so there is no ML-ready collection and no exported CSV here.
- The other seven projects have no database at all; only `repos/` clones exist for them.

Re-running the pipeline for Kafka is safe with respect to already-collected data — steps 1–3 skip
when populated and step 5 resumes — with two exceptions: `NonBuggy_PRs_*` is deleted and recomputed
every run ([§8.2](#82-the-non-buggy-path)), and `SZZ_*_enhanced` accumulates duplicates.
