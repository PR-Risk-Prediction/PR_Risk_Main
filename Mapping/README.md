# `Mapping/` — stage 4

Turns commit-level SZZ results into pull-request-level labels. This is where `is_buggy` is decided.

## Where it plugs in

```
SZZ_{KEY}  ─┐
            ├──►  [4] pr_commit_mapper  ──►  Buggy_PRs_{owner}_{repo}
PRs_*      ─┘                           └──►  NonBuggy_PRs_{owner}_{repo}
                                                       │
                                                       ▼
                                              [5] FeatureExtraction/
```

| | |
|---|---|
| **Inputs** | `SZZ_{KEY}`, `PRs_{owner}_{repo}` |
| **Outputs** | `Buggy_PRs_{owner}_{repo}`, `NonBuggy_PRs_{owner}_{repo}` |

```bash
python Mapping/pr_commit_mapper.py apache kafka KAFKA prrisk_kafka --identify-non-buggy
```

Positional arguments are owner, repository, project key and database.

For SZZ/PR-SZZ comparisons, select `prrisk_kafka__szz` or `prrisk_kafka__pr_szz`.
The schema is shared. PR-SZZ can additionally supply a reconstructed introducing
PR number for rebased SHAs. The mapper checks the SZZ run status, rebuilds labels
when the SZZ signature changes, and invalidates feature/ML collections after
relabeling. Experiment runs share a fixed observation date. See the
[comparison workflow](../SZZAnalysis/README.md).

| Flag | Effect |
|---|---|
| `--identify-non-buggy` | Also build the negative class. `run_pipeline.py` always passes this |
| `--observation-years N` | Observation window, default 2 |
| `--include-closed` | Include closed but unmerged PRs |
| `--skip-validation` | Skip commit-origin validation |
| `--repo-path PATH` | Local clone, needed for commit-origin validation |
| `--force` | Recompute rather than resume |

## The two paths are deliberately asymmetric

This is the part worth understanding, because it looks like an inconsistency and is not.

**Buggy.** A PR is buggy if any commit in it appears as a bug-introducing commit in `SZZ_{KEY}`.
Matching is on `commits.sha` or the merge SHA. **No observation window is applied.** The evidence
already exists: a defect was traced back to this PR, and waiting longer cannot make that untrue.

**Non-buggy.** A PR is non-buggy if no bug-introducing commit was traced to it **and** it has
survived the full observation window, two years by default. Without the window the label would mean
"no fix found yet", which for a PR merged last month says nothing at all.

So the positive class needs no window and the negative class does. Applying one uniformly, in either
direction, would be wrong.

The consequence to carry into any write-up: **`NonBuggy` means "no defect traced within two years",
not "defect-free"**. It inherits every false negative from stage 3, and PRs merged inside the window
are right-censored and excluded rather than labelled.

## Gotchas

**PRs filtered out of the buggy path remain eligible as non-buggy.** A PR excluded from the positive
class for a reason other than being clean can still land in the negative class. Known bug-carriers
end up labelled non-buggy. Issue 3 in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

**The non-buggy set is rebuilt with `delete_many`, not incrementally.** Labels therefore churn
between runs as the two-year cutoff moves forward. Two runs a month apart will not agree. Issue 18.

**Commit-origin validation never actually runs.** `run_pipeline.py` does not pass `--repo-path`, so
`validation_criteria` records a check that did not happen. Issue 16.

**Three `mapping.*` config keys are unreachable.** The script reads its own constants, so editing
`config/pipeline_config.yml` for those values has no effect. Issue 17.

## Full detail

`docs/PIPELINE.md` section 8, including why the asymmetry is correct and the config-versus-CLI
precedence trap.
