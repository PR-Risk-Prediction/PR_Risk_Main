# `FeatureExtraction/` — stages 5 and 6

Turns labelled pull requests into a feature table, then filters and anonymises it into the dataset
everything downstream trains on.

## Where it plugs in

```
Buggy_PRs_*    ─┐
NonBuggy_PRs_* ─┼──►  [5] extractor  ──►  Features_*  ──►  [6] filter  ──►  ML_Features_*
PRs_*          ─┤                                                                │
Issues_{KEY}   ─┘                                                                ▼
                                                              HeterogeneousGraphBuilding/
```

`ML_Features_{owner}_{repo}` is the handover point. The graph side reads it and nothing before it.

## Stage 5 — `comprehensive_feature_extractor.py`

| | |
|---|---|
| **Inputs** | `Buggy_PRs_*`, `NonBuggy_PRs_*`, `PRs_*`, `Issues_{KEY}`, plus the GitHub API for author history |
| **Output** | `Features_{owner}_{repo}`, roughly 134 features per PR |

```bash
python FeatureExtraction/comprehensive_feature_extractor.py \
  --repo-owner apache --repo-name kafka --project-key KAFKA \
  --db-name prrisk_kafka --workers 4
```

| Flag | Effect |
|---|---|
| `--limit N` | Process only N PRs. Useful for a smoke test |
| `--buggy-only` / `--non-buggy-only` | Restrict to one class |
| `--force` | Re-extract rather than resume |
| `--workers`, `--batch-size` | Accepted but **not wired up**. Extraction is sequential |

### The seven feature groups

| Group | Count | Contents |
|---|---:|---|
| Size and code change | 25 | additions, deletions, churn, files changed, test ratios |
| PR text | 25 | title and description length, readability, keyword counts |
| Temporal and process | 12 | timing, commit counts, day and hour of submission |
| Author experience | 23 | prior PRs, prior bug rate, core-contributor flags |
| Linked Jira issue | 39 | issue type, priority, and keyword-derived severity signals |
| Diff blobs | 5 | `raw_diff` and `cleaned_diff`, stored but not consumed here |
| Bookkeeping | 5 | extraction metadata |

**There is no code structure in any of these.** No AST, no parse, no complexity metric, no
tokenisation. The only code-adjacent features are filename and extension flags that never read file
contents. A binary "will this break" signal can ride on process features; telling *security* from
*performance* from *maintainability* plausibly cannot. That gap is the reason for the AST work, and
it is set out in `docs/design/EXTENDING_THE_GNN.md`.

### Leakage control worth protecting

**Author features are computed against each PR's own creation date, not against today.** Prior PR
counts, prior bug rate and experience all reflect what was true when the PR was opened. This depends
on processing PRs in chronological order, so anything that touches that loop must preserve the
ordering. It is the difference between an honest temporal setup and one that leaks.

The five features deliberately removed for the same reason are `author_account_age_days`,
`author_followers`, `author_following` and `author_public_repos`, which describe the author as they
are now rather than as they were then.

## Stage 6 — `ml_data_filter.py`

| | |
|---|---|
| **Input** | `Features_{owner}_{repo}` |
| **Output** | `ML_Features_{owner}_{repo}` |

```bash
python FeatureExtraction/ml_data_filter.py \
  --repo-owner apache --repo-name kafka --project-key KAFKA \
  --db-name prrisk_kafka --create-collection

# inspect class balance and filter rates without writing anything
python FeatureExtraction/ml_data_filter.py \
  --repo-owner apache --repo-name kafka --db-name prrisk_kafka --analyze

# export to CSV
python FeatureExtraction/ml_data_filter.py \
  --repo-owner apache --repo-name kafka --db-name prrisk_kafka --export kafka.csv
```

What it removes and changes:

- Documentation-only PRs.
- Trivial PRs, at most 10 additions and at most 2 files.
- Internal bookkeeping fields.
- Author identity, hashed with SHA-256. The same author hashes to the same value across PRs, so
  contributor-level patterns survive while the identity does not. `author_created_at` is dropped
  outright, since a timestamp can re-identify.

Author *statistics* are kept. Only identity is removed.

## Gotchas

**`--workers` and `--batch-size` do nothing.** Both are parsed and ignored. Extraction is sequential
and slow on large projects.

**GraphQL failures degrade silently.** A failed author-history call yields zeros rather than an
error, so a few rows carry fabricated-looking history. Measured at 2 in 2,638 rows on Camel, so it is
rare, but it is silent.

**The README of the original project describes fields that do not exist**, including SZZ metrics,
review metrics and sentiment. See the second table in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

## Full detail

`docs/inherited/FEATURE_EXTRACTION.md` is the complete catalogue: all 134 features by group, label provenance,
leakage controls, and measured data-quality rates. Section 12 covers what code-level features would
add.
