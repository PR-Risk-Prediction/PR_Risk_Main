# Baseline SZZ vs PR-SZZ (`selection: all`)

This note explains the HBase results currently stored in MongoDB. The compared databases are `prrisk_hbase__szz` and `prrisk_hbase__pr_szz`; both runs are marked `complete`.

## Concepts in plain language

- A **bug-fixing commit** is a commit believed to repair a reported bug.
- A **bug-introducing commit** is an older commit blamed for the lines removed or changed by that fix.
- A **suspect** is a possible bug-introducing commit found during blame analysis. It is evidence produced by SZZ, not proof that the commit caused the bug.
- A **fixing PR** is the pull request associated with the Jira bug and its repair.
- An **introducing PR** is the earlier pull request containing a suspected bug-introducing commit.

Baseline SZZ starts from a fixing commit and blames the previous authors of changed lines. PR-SZZ adds pull-request context to identify the fixing change more carefully, remove unrelated files or lines, and select among the remaining suspects.

## MongoDB results

| Metric | PR-SZZ (`all`) | Baseline SZZ | Meaning |
|---|---:|---:|---|
| SZZ result documents | 24,307 | 37,052 | Stored introducing-commit/fixing-commit/issue relationships. These are **not** 24,307 and 37,052 unique Git commits. |
| Unique bug-introducing commits | 6,389 | 9,728 | Distinct commits blamed for code later changed by a bug fix. (5821 shared introducing commits) |
| Unique bug-fixing commits | 5,074 | 7,637 | Distinct commits treated as fixes and analyzed by the method. |
| Issues represented | 5,136 | 6,718 | Distinct Jira bug issues that produced at least one stored SZZ result. |
| Bug-inducing PRs | 87 | 822 | Distinct collected PRs to which an introducing commit could be mapped after merged-state and commit-origin validation. |

The methods share 5,821 unique introducing commits. PR-SZZ has 568 commits not found by baseline SZZ, while baseline SZZ has 3,907 not found by PR-SZZ.

## Why the counts differ

`selection: all` does **not** mean "analyze every repository commit" or "retain everything found by baseline SZZ." It means "retain every suspect that remains after the PR-SZZ fixing-PR, file, line, size, and temporal filters." Consequently, PR-SZZ can produce fewer results even in `all` mode.

The stored PR-SZZ diagnostics support this explanation: 8,225 files were removed during PR-based filtering and 11,964 suspect occurrences were rejected by the temporal/PR-membership filter. Large fixes were also skipped.

The PR-count difference is primarily commit-to-PR coverage. Only 98 of PR-SZZ's 6,389 introducing commits occur in the collected PR commit/merge-SHA index, compared with 888 of baseline SZZ's 9,728. PR-SZZ explicitly reconstructed 86 introducing PRs, all of which mapped; one additional normal SHA match produced the total of 87. Most other blamed commits are direct, historical, or cannot be tied reliably to a collected PR.

## PR-SZZ fixing and filtering criteria

PR-SZZ applies the following stages before `selected` or `all` determines the final suspects:

1. **Fixing PR and commit selection:** link Jira issues to PRs using repository references, issue keys, descriptions, discussions, reviews, and stored Jira data. Rank competing PRs using reciprocal links, assignees, and date proximity. Within the chosen PR, score commits using issue-key mentions, fixing language, issue summary, and assignee evidence.
2. **Merge reconstruction:** retain preserved SHAs and reconstruct rebased or squashed inner commits when the mapping is unambiguous.
3. **Fix-base correction (f1):** diff against the first ancestor outside the fixing PR instead of blindly using the immediate parent.
4. **File filters (f2/f3):** keep files modified by the fixing PR's inner commits; when one inner fixing commit has unique evidence, narrow the analysis to its files.
5. **Size limits:** skip a fix when it exceeds 50 changed files or 1,000 changed lines. These are project engineering limits, not thresholds specified by the PR-SZZ paper.
6. **Line filtering:** trace relevant pre-fix code lines while excluding comments, imports, and whitespace. Unsupported file types are skipped; added-only changes are traced only when an existing method can be matched safely.
7. **Temporal and membership filter (s1):** reject a suspect if it belongs to the fixing PR or was committed at/after the earlier of the Jira report date and fixing-PR creation date.
8. **PR mapping:** require a collected merged PR and, when enabled, validate that the blamed commit originated from that PR.

For example, suppose `HBASE-100` is fixed by PR #500. The merge contains commits A, B, and C, but only B mentions `HBASE-100` and contains fixing language. PR-SZZ can select B as the fixing commit. If the PR changes `Cache.java`, documentation, and a generated file, but B changes only `Cache.java`, the file filters narrow blame analysis to `Cache.java`. Comments, imports, and whitespace are then removed from the relevant changed lines before Git blame finds older suspects.

## Effect of `selected` and `all`

- `selected`: after all filters, retain **one** introducing VCS commit per issue/fix. If one or more suspects belong to PRs linked to the fixing PR, choose the most recent linked suspect; otherwise choose the most recent eligible suspect.
- `all`: after the same filters, retain **every eligible** suspect. It does not restore candidates removed by earlier filters.

Example: after filtering, blame finds commits X, Y, and Z. Z was committed after the bug was reported, so the temporal filter removes it. If X belongs to a PR linked to the fixing PR, `selected` stores only X. If neither X nor Y has linked-PR evidence, `selected` stores whichever is newer. `all` stores both X and Y, but never restores Z.

| Stage | Remaining suspects in the example |
|---|---|
| Initial blame | X, Y, Z |
| After temporal filtering | X, Y |
| `selected` result | X, or the newer of X/Y when neither is linked |
| `all` result | X and Y |

Thus, `all` should have yield greater than or equal to `selected` for the same input and configuration, but it is not expected to equal or exceed baseline SZZ.

## Conclusion

The implementation is behaving consistently with its documented design: the MongoDB run is complete, all stored PR-SZZ rows have `selection_reason: all_suspects`, and the lower yield follows from the intended PR-aware filters rather than from `all` being ignored.

It should be described as an **adaptation** of the PR-SZZ paper, not a bit-for-bit reproduction. The 50-file/1,000-line thresholds are local choices, and missing PR links or commit mappings sharply reduce the final PR count. Therefore, the implementation appears technically correct for its stated rules, but the 87-vs-822 result should not be interpreted as evidence that PR-SZZ is more accurate without manual validation of positives, negatives, and method disagreements.
