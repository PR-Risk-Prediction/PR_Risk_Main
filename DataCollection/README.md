# `DataCollection/` — stages 1 and 2

Pulls the two raw inputs the rest of the pipeline is built from: Jira issues and GitHub pull
requests. Nothing here interprets or labels anything; it collects and stores.

## Where it plugs in

```
Jira        ──►  [1] jira_issue_collector   ──►  Issues_{KEY}
GitHub      ──►  [2] github_pr_collector    ──►  PRs_{owner}_{repo}
                                                      │
                                                      ▼
                                            [3] SZZAnalysis/
```

Both stages are idempotent. Each checks whether its target collection is already populated and skips
unless `--force` is given, which is what makes a re-run resume rather than restart.

## Stage 1 — `IssueCollection/jira_issue_collector.py`

Bulk-collects every issue in a Jira project.

| | |
|---|---|
| **Input** | A Jira tenant, set by `jira.base_url` in `config/pipeline_config.yml` |
| **Output** | `Issues_{PROJECT_KEY}`, for example `Issues_KAFKA` |
| **Credentials** | `JIRA_USERNAME` and `JIRA_TOKEN`, optional for Apache which permits anonymous access |

```bash
python DataCollection/IssueCollection/jira_issue_collector.py KAFKA prrisk_kafka
python DataCollection/IssueCollection/jira_issue_collector.py KAFKA prrisk_kafka --force
```

Positional arguments are the Jira project key and the database name. `--username` and `--password`
override the environment.

**Every issue type is stored, not just bugs.** Filtering to the bug corpus happens later, in stage 3,
using issue type plus a closed status plus an accepted resolution. Collecting everything means a
change to the bug definition does not require re-collection.

### The acquisition path matters

There are two ways in, and they do not produce the same document shape.

| Path | `raw_data` contains |
|---|---|
| CSV bulk export | Jira's CSV column names |
| REST API | Jira's JSON field structure |

**Every downstream reader expects the CSV shape.** If the REST path succeeds, stage 3's bug corpus
matches nothing, the positive class comes out empty, and no error is raised anywhere. This is issue
1 in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md) and the most dangerous defect in the inherited pipeline,
because everything downstream still runs and produces plausible-looking output.

If a run finishes with zero buggy PRs, check this first.

## Stage 2 — `PRCollection/github_pr_collector.py`

Collects merged pull requests with their commits, over the GitHub GraphQL API.

| | |
|---|---|
| **Input** | A GitHub repository |
| **Output** | `PRs_{owner}_{repo}`, for example `PRs_apache_kafka` |
| **Credentials** | `GITHUB_TOKEN_1` to `GITHUB_TOKEN_3`, rotated to stay inside the rate limit |

```bash
python DataCollection/PRCollection/github_pr_collector.py apache kafka prrisk_kafka
python DataCollection/PRCollection/github_pr_collector.py apache kafka prrisk_kafka --no-incremental
```

Positional arguments are owner, repository name and database. `--force` re-collects, and
`--no-incremental` disables resuming from the highest PR number already stored.

Each token gives 5000 requests per hour; without one you get 60, which is not enough for any project
here. Large repositories take hours.

## Gotchas

**Stage 2 is skipped silently when no GitHub token is present.** `run_pipeline.py` checks the
environment and moves on. The missing data surfaces several stages later as an empty dataset. Issue
15.

**Commits are fetched with `commits(first: 100)` and no pagination.** Pull requests with more than
100 commits are truncated, so stage 4 can fail to find their SHAs. Issue 11.

**Incremental fetch assumes PR number and creation date move together.** They usually do, but a
back-dated PR can end the scan early and leave a gap. Issue 12.

**Token rotation on a rate-limit response does not sleep.** With a single token configured this
becomes a tight retry loop. Issue 13.

## Full detail

`docs/inherited/PIPELINE.md` sections 5 and 6 cover both stages with file and line citations, including the
two `raw_data` shapes.
