# Pilot link review

Review one row per Jira-to-PR relationship in `data/prrt-20261125-v0.2.0/pilot_review.csv` after downloading and extracting the current core package from the Drive location recorded in `DATASET_LOCATION.md`.

For each row, confirm:

1. The Jira issue describes a defect, failure, regression, or equivalent problem.
2. The pull request addresses that problem.
3. The pull request is merged.
4. The Jira and PR text provide enough evidence to understand the problem or repair.
5. Other coordinated pull requests are not required to understand the fix.
6. The record is not an inseparable mixture, duplicate, or backport that would over-count evidence.

Use `accepted`, `rejected`, or `unclear`. Give a short reason code and explanation. A second reviewer should independently inspect a subset before adjudication. This difficult-case pilot is for rule development and must not be reported as an unbiased link-accuracy estimate.

`ai_assisted_pilot_review.csv` contains non-binding AI-assisted recommendations for all 100 current pilot rows. These recommendations are provided to accelerate human review only. They do not populate the reviewer or adjudication fields in the canonical pilot, do not count as human decisions, and are not applied to `jira_pr_links.jsonl` or `episodes.jsonl`.

