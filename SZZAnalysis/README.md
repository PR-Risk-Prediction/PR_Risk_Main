# SZZ and PR-SZZ

Stage 3 supports the existing PyDriller blame-based SZZ (`szz`) and a paper-guided
PR-SZZ implementation (`pr-szz`). Both produce the same `SZZ_{KEY}` schema. The
existing mapper, feature extractor, ML filter, and graph readers use the chosen
database without an algorithm-specific schema change.

## Run and compare

Run from the repository root with the dependencies in `requirements.txt`, MongoDB,
a full local Git clone, and GitHub credentials as described in the root README.

```powershell
# Existing command still defaults to PyDriller SZZ and writes to prrisk_kafka.
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka

# Collect once, run both methods, then map/extract/filter each dataset.
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka --szz-method both

# Reuse your existing issue/PR corpus and compare labels before extracting features.
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka --szz-method both --skip-collection --labels-only

# Run only PR-SZZ, followed by the normal downstream stages.
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka --szz-method pr-szz --skip-collection
```

`both` snapshots the raw collections from `prrisk_kafka` into:

| Database | Contents |
|---|---|
| `prrisk_kafka__szz` | PyDriller SZZ, PR labels, features, ML features |
| `prrisk_kafka__pr_szz` | PR-SZZ, PR labels, features, ML features |

Collection names inside each database stay unchanged: `Issues_KAFKA`,
`PRs_apache_kafka`, `SZZ_KAFKA`, `Buggy_PRs_apache_kafka`,
`NonBuggy_PRs_apache_kafka`, `Features_apache_kafka`, `ML_Features_apache_kafka`.
PR-SZZ alone also uses the `__pr_szz` output database. The default SZZ command
retains its original output database. The original database's derived outputs are
not overwritten by the comparison workflow. PR enrichment updates raw PR metadata
before either snapshot is made.

The comparison is written to `szz_results/prrisk_kafka/comparison/`:

- `comparison.json`: class counts, unlabeled counts, agreement, label transitions,
  fixing coverage, inducing-pair overlap, common-fix overlap, timings and diagnostics.
- `pr_labels.csv`: every collected PR's two labels and empty manual-review columns.
- `disagreements.csv`: PRs with different labels, including labeled/unlabeled changes.

Use `--comparison-dir PATH` to change this destination. Each SZZ run also writes
`szz_results/{KEY}/{database-hash}/{method}/szz_results.json` and `run.json`.

## Collection, history and resuming

PR-SZZ needs more than the old collector's title/body and first 100 commits.
`SZZAnalysis/pr_data.py` enriches merged PRs with paginated commit lists, messages,
comments, reviews, review comments, timeline cross-references, assignees, file
names, and head/base SHAs. Authenticated runs batch ten PRs per GraphQL request;
any incomplete connection, including nested review comments, falls back to fully
paginated REST collection. It uses GraphQL for PRs exceeding REST's 250-commit cap.
Tokens rotate when their quotas are exhausted, and collection waits for renewal
when all tokens are temporarily rate limited.
An incomplete API response stops the run; partial metadata is not marked complete.
GitHub's file-list cap is detected rather than silently accepted.

```powershell
python SZZAnalysis/pr_data.py apache kafka prrisk_kafka
```

This step resumes per PR and is run automatically for `pr-szz` and `both`.
`--skip-pr-enrichment` reuses complete metadata already in MongoDB; it does not
permit missing metadata. Use the collector's `--force` to refresh discussions on
unchanged PRs. `--skip-collection` skips Jira and the basic GitHub collector, but
does not skip PR-SZZ enrichment.

When a needed inner commit is missing locally, PR-SZZ fetches
`refs/pull/N/head` into `refs/pr-szz/N/head`. It does not change the working branch.
Use `--no-fetch-pr-heads` to require those objects locally. A completely offline
label run uses all three skip flags plus `--labels-only`.

Both algorithms traverse the clone's current `HEAD` history. Update the clone
before snapshotting a new experiment. PRs integrated only into another branch are
not fixing candidates for that history. Shallow clones are rejected.

Completed runs are reused only when the method, corpus, configuration, repository
path and HEAD match. An empty completed result is also a valid cached result.
Historical project-only JSON dumps are never imported automatically. Changed
inputs, failed runs, or legacy results without provenance require `--force` or a
new output database. Method changes in an existing output database are rejected
even with `--force`.

`--force` rebuilds selected method-owned experiment snapshots and derived
collections. The mapper rebuilds labels and invalidates features/ML features when
the SZZ signature changes. Failed SZZ runs cannot feed the mapper. The snapshot
records one observation date for both methods; reruns keep it unless forced.
Existing graph/model artifacts are outside this rebuild and must be regenerated
in separate output directories after a label change.

## Continue downstream

After a labels-only comparison, omit `--labels-only` from the same command to
resume at feature extraction. Or run the existing stages explicitly:

```powershell
python -m FeatureExtraction.comprehensive_feature_extractor --repo-owner apache --repo-name kafka --project-key KAFKA --db-name prrisk_kafka__pr_szz
python -m FeatureExtraction.ml_data_filter --repo-owner apache --repo-name kafka --project-key KAFKA --db-name prrisk_kafka__pr_szz --create-collection
python HeterogeneousGraphBuilding/prepare_prs_with_files.py --repo-owner apache --repo-name kafka --db-name prrisk_kafka__pr_szz
```

Substitute `prrisk_kafka__szz` for the baseline. Use the same database selection in
later graph/training configuration, and separate graph/checkpoint output paths
for each method: inherited disk paths are keyed by repository, not by database.

The stage-3 entry point also works independently on a database containing its raw
issues and PRs:

```powershell
python SZZAnalysis/szz_orchestrator.py repos/kafka_repo KAFKA prrisk_kafka
python SZZAnalysis/szz_orchestrator.py repos/kafka_repo KAFKA prrisk_kafka__pr_szz --method pr-szz --repo-owner apache --repo-name kafka
python SZZAnalysis/compare_szz.py apache kafka KAFKA prrisk_kafka__szz prrisk_kafka__pr_szz --output-dir szz_results/kafka_comparison
```

Use `run_pipeline.py --szz-method both` to create aligned snapshots for comparison;
the comparator requires completed SZZ and mapping manifests, matching raw corpora,
HEADs, observation dates, and mapping options.

## Relationship to the paper

Based on Bludau and Pretschner, *PR-SZZ: How pull requests can support the tracing
of defects in software repositories*, SANER 2022, Sections III-C and III-D,
[paper](https://arxiv.org/abs/2206.09967). This is an adaptation for this pipeline,
not a bit-for-bit reproduction of the authors' experimental implementation.

| Paper step | Implementation |
|---|---|
| PR/issue linking | Repository-scoped GitHub references and full Jira keys in PR titles, descriptions, inner messages, discussions, reviews, timeline references, and stored Jira text/raw data; directed transitive links |
| Fixing PR selection | Count reciprocal direct links, matching assignees, nearest opening/report dates and merge/resolution dates; deterministic tie-breaking |
| Fixing commit selection | Score issue-key mention, fixing language, issue summary and assignee; choose the most recent highest-scoring VCS commit; fall back to baseline message discovery when no PR is linked |
| Merge reconstruction | Match preserved SHAs; reconstruct rebases with unique exact messages in the integration window; map squashed inner commits to the integration SHA; reject ambiguous mappings |
| f1 | Diff against the first ancestor outside the fixing PR |
| f2 | Retain files modified by the fixing PR's inner commits |
| f3 | Narrow to files of a uniquely supported inner fixing commit; tied/unsupported choices do not narrow files |
| Line tracing | Token-filter comments, imports and whitespace; retain strings; use Git's line mapping/blame, including old paths for renames |
| Added-only fixes | Trace the old matching method body with PyDriller/Lizard when an existing method only gains code |
| s1 | Reject suspects at/after the earlier of issue reporting and fixing-PR creation |
| s2 | Prefer suspects whose PR is linked to the fixing PR; otherwise choose the most recent eligible suspect |
| s3 | Preserve the VCS introducing SHA and localize blamed lines to inner introducing SHAs, including squashes |

`pr_szz.selection: selected` is the default, corresponding to the paper's selected
variant: choose one introducing VCS commit per issue/fix (latest among linked
suspects when several exist). `all` retains all temporally eligible suspects.
Keep the setting fixed within an experiment; use a new source database name or
`--force` after changing it. File/line thresholds default to 50/1000 in
`config/pipeline_config.yml`; these are explicit engineering choices, not numerical
values claimed to come from the paper. Skipped large fixes are reported.

Scope differences to include in a research write-up:

- Both methods use the same accepted, resolved Jira Bug corpus. The implementation
  does not add GitHub issues or bug-labeled PRs as new bug tickets, or consolidate
  cross-ITS duplicate bug reports. This controls the input corpus for comparison.
- Jira references are extracted from stored documents. Missing Jira remote links
  or comments are not independently fetched. Missing GitHub issue discussion
  threads are not crawled; known PR discussions and timeline links are used.
- Pygments and PyDriller/Lizard replace the paper's ANTLR tooling. Languages without
  a lexer are reported and skipped. Added-only tracing requires a recognized,
  uniquely matching existing method; newly added methods have no old body to blame.
- Source matching for inner squash localization requires corresponding lines and
  paths. Unmatched lines/renamed inner paths have no fine-grained attribution;
  the VCS-level result remains available. `methods` are fixed-method names, not a
  complete dataset of stable method identities across history.
- No refactoring detector is added. PR-SZZ is not a guarantee that refactorings,
  incidental edits, or mislabeled bug reports cannot cause noise.

## Shared schema and comparison meaning

Each `SZZ_{KEY}` document is keyed conceptually by
`(bug_introducing_commit, bug_fixing_commit, issue_key)`. It retains the legacy
dates, authors, messages and `found_via`, plus `szz_method`, `schema_version`, a
deduplicated `files` list and `evidence`. PR-SZZ adds PR numbers, selection reason,
blamed line mappings, method names and inner SHAs. No SHA is replaced by a PR
number. The mapper can use reconstructed PR numbers for rebased SHAs.

The common writer preserves all files and all issue links for a pair. `_enhanced`
is now a replaceable diagnostic copy in the explicitly selected database.
CSV-export and REST-format Jira resolutions are both accepted; missing bug input
raises an error. These repair inherited storage/corpus problems without changing
PyDriller's blame algorithm. Recompute the baseline for a fair comparison.

Higher yield or agreement does not establish accuracy. Review a stratified sample
of shared positives, method-specific positives, negatives, and disagreements;
record verified inducing/fixing links or PR labels. Then estimate precision/recall
with the sampling design accounted for. The report intentionally does not use one
method as ground truth or report accuracy from agreement alone. The common-fix
section compares overlap only; it does not rerun both tracers on identical fixes.

`non_risky` means no defect traced under the configured observation policy.
`unlabeled` includes recent, unmerged or otherwise ineligible PRs and is never
silently converted to a negative in the comparison.

## Verification

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
# Optional: also validate persistence with the local MongoDB service.
python -m pytest tests -q --run-live-mongo
```

Tests use real temporary Git histories and in-memory MongoDB. They cover the PR
filters/selection, rebases/squashes, additions, data loss and failure cases,
isolated snapshots, forced relabeling, and the existing feature/ML filter path.
GitHub-dependent feature calls are stubbed in the offline integration test.
The optional MongoDB test creates and removes only its own uniquely named test
databases; it does not use the project's collected datasets.
