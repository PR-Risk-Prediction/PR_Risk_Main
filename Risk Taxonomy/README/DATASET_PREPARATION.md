# PR risk taxonomy dataset: complete creation and usage documentation

Document updated: 28 November 2026  
Dataset snapshot: 25 November 2026  
Current dataset version: `prrt-20261125-v0.2.0`  
Planned reviewed version: `prrt-20261125-v1.0.0`  
Current status: **automatically prepared and validated; pending human link review**

Dataset storage: [Google Drive — Taxonomy Dataset](https://drive.google.com/drive/folders/1aS-iT-_n9Q1_cMaKGAUxif4Uaeb35tR5)

Repository-level counts: [local report](REPOSITORY_PR_COVERAGE_REPORT.md) · [Google Drive copy](https://docs.google.com/document/d/1pZRNiksoDRz69Y8_XAr5Xps11UYFkE-S/edit)

**Actual episode dataset:** download [`prrt-20261125-v0.2.0-core.zip`](https://drive.google.com/file/d/1Xvo5zeNfs_CfX-pCemiCbd1hCuL0wHBf/view), extract it, and open `data/prrt-20261125-v0.2.0/episodes.jsonl`. This file contains the 13,410 provisional episodes and is the single canonical episode input; the former derived `documents.pending_review.jsonl` convenience copy was removed from the cleaned package.

This document explains the complete risk-taxonomy dataset process: the research goal, source data, extraction and filtering rules, Jira–PR linking, episode construction, text cleaning, splitting, review workflow, validation, every generated dataset file, current limitations, and the data that should be used for taxonomy discovery and later PR-risk prediction.

Configuration, schemas, scripts, and documentation are isolated under the project-root `Risk Taxonomy` directory. Generated datasets are built in temporary storage and delivered through Google Drive so large data files do not increase the Git repository size. The process does not modify the project's feature, graph, labeling, or prediction outputs.

---

## Section 00 — Start here: the dataset in simple terms

### 0.1 The shortest correct explanation

This dataset is built to discover recurring **software risk patterns** from real defects and their repairs.

The basic logic is:

1. A Jira issue explains **what failed**, under which conditions, and with what impact.
2. A merged fixing pull request explains **what developers changed** to repair that failure.
3. Link evidence connects the issue to the PR.
4. One issue and all of its accepted fixing PRs are combined into one **risk episode**.
5. The problem text and repair text become one document for BERTopic, LLM-ITL, LLooM, or TopicGPT.

The main document combination is therefore:

> **One Jira defect issue + all human-confirmed fixing PRs for that issue**

Candidate defect-inducing commits from SZZ are retained as optional provenance. They are not required taxonomy text and are not treated as unquestionable truth.

### 0.2 Why this combination is used

| Possible combination | Decision | Reason |
|---|---|---|
| Jira issue only | Not the main design | Explains the symptom and impact but may be mislabeled and may not explain the actual repair |
| Fixing PR only | Not the main design | Explains the change but may omit the original failure, user impact, or trigger |
| One row for every issue–PR pair | Kept for link review, not used as the final document unit | Repeats the same issue when several PRs jointly fix it and can over-weight large fixes |
| Jira issue + all accepted fixing PRs | **Main taxonomy episode** | Preserves the complete problem–repair story while avoiding repeated issue text |
| Jira issue + fixing PR + candidate inducing PR/commit | Optional enriched experiment | Useful for causal or prediction research, but SZZ uncertainty would add noise to the core taxonomy |
| Existing Bug/Security/Performance/Maintainability labels | Excluded from discovery text | They would tell the methods the answer in advance and prevent genuinely inductive discovery |

### 0.3 What each source contributes

| Source | Simple role | Used in taxonomy text? |
|---|---|---|
| Jira issue | Problem: symptom, trigger, impact, expected behavior | Yes: title and description |
| Fixing PR | Repair: technical cause, changed behavior, mitigation | Yes: title and body |
| PR merge and commit metadata | Confirms provenance and supports link checking | No; metadata only |
| SZZ fixing commit | Strengthens issue–PR linkage | No; supporting evidence only |
| SZZ candidate inducing commit | Suggests which earlier change may have caused the defect | No; optional provenance only |
| Code metrics, graph features, developer metrics | Useful for later risk prediction | No; separate prediction dataset |

### 0.4 What one row means

The final analysis unit is an **issue-level episode**, not an arbitrary PR and not an SZZ row. For example, if one Jira defect required a Java fix and a separate test or integration PR, both accepted fixing PRs belong to the same episode. If one PR mentions three Jira keys, each relationship must be reviewed; an incidental reference must not become a false episode.

### 0.5 Current validity verdict

The current package is **valid as a reproducible candidate dataset**, but **not yet valid as final ground truth**.

| Question | Current answer |
|---|---|
| Are the files internally consistent and reproducible? | Yes. All 28 automated integrity checks passed. |
| Is the problem + repair episode design supported by research? | Yes. Research supports combining issue, change, and link evidence and warns against trusting issue labels or links blindly. |
| Has every Jira–PR relationship been proven correct? | No. All 23,235 eligible links still require human review. |
| Can it be used for an engineering test run? | Yes, if results are clearly labeled provisional. |
| Can it be reported as a frozen benchmark or ground-truth taxonomy corpus? | No, not until review, adjudication, rebuilding, and version freezing are complete. |
| Does it cover every kind of PR risk? | No. It mainly covers defect-related risks that produced a Jira record and a detectable merged fix. |

### 0.6 The complete process in one paragraph

The builder read Jira, GitHub PR, and SZZ collections from local MongoDB; normalized project-specific fields; detected Jira–PR links from issue keys and fixing commits; filtered for resolved defect-like issues and merged PRs; retained exclusions with reasons; grouped all candidate fixes for one issue into an episode; cleaned identifiers and repeated boilerplate from the shared text; grouped related episodes to prevent train/test leakage; created discovery, development, and held-out splits; generated review worklists; validated schemas, counts, references, hashes, cleaning, and split safety; then packaged the large files in Google Drive rather than Git. Human link review is the remaining step before freezing the final dataset.

---

## Contents

0. [Section 00 — Start here: the dataset in simple terms](#section-00--start-here-the-dataset-in-simple-terms)
1. [Section 01 — About the dataset](#section-01--about-the-dataset)
2. [Section 02 — Data sources and why they are used](#section-02--data-sources-and-why-they-are-used)
3. [Section 03 — Research basis for choosing Jira and PR data](#section-03--research-basis-for-choosing-jira-and-pr-data)
4. [Section 04 — How the dataset was created](#section-04--how-the-dataset-was-created)
5. [Section 05 — Exact inclusion, exclusion, linking, and cleaning rules](#section-05--exact-inclusion-exclusion-linking-and-cleaning-rules)
6. [Section 06 — Current dataset results](#section-06--current-dataset-results)
7. [Section 07 — Folder structure](#section-07--folder-structure)
8. [Section 08 — Explanation of every dataset file](#section-08--explanation-of-every-dataset-file)
9. [Section 09 — Important fields in the main files](#section-09--important-fields-in-the-main-files)
10. [Section 10 — Human-review and freezing process](#section-10--human-review-and-freezing-process)
11. [Section 11 — Which data must be used for the taxonomy](#section-11--which-data-must-be-used-for-the-taxonomy)
12. [Section 12 — Taxonomy data versus later prediction data](#section-12--taxonomy-data-versus-later-prediction-data)
13. [Section 13 — Inputs for the four taxonomy-discovery methods](#section-13--inputs-for-the-four-taxonomy-discovery-methods)
14. [Section 14 — Validation and quality assurance](#section-14--validation-and-quality-assurance)
15. [Section 15 — Reproducing the dataset](#section-15--reproducing-the-dataset)
16. [Section 16 — Limitations and threats to validity](#section-16--limitations-and-threats-to-validity)
17. [Section 17 — Research references](#section-17--research-references)

---

## Section 01 — About the dataset

### 1.1 Research purpose

The dataset is designed to answer this question:

> What recurring pull-request risk patterns can be discovered from real software problems and the changes that repaired them?

The intended comparison uses four taxonomy-discovery approaches:

1. BERTopic with LLM-assisted topic naming.
2. Neural Topic Modeling with Large Language Models in the Loop (`LLM-ITL`).
3. LLooM concept induction.
4. TopicGPT.

All four methods must receive the same reviewed evidence so differences in the resulting taxonomy are attributable to the methods, not to different source datasets.

### 1.2 What one dataset record represents

The main unit is a **risk episode**:

> One Jira problem report together with one or more merged pull requests that appear to fix that problem.

An episode combines two complementary views:

| Evidence | What it explains |
|---|---|
| Jira issue | The observed symptom, failure conditions, user or system impact, and reported context |
| Fixing PR | The repair, implementation change, technical cause, mitigation, or design response |

One episode becomes one document for taxonomy discovery. A document is stored as one JSON object in `episodes.jsonl`; it is not a Word or PDF document.

### 1.3 What this dataset does not claim

This is a defect-focused corpus. It can support a taxonomy of **observed defect-related PR risks**, but it does not prove that every possible PR risk is covered. Risks that never produced a Jira report, security weaknesses that remained undisclosed, maintainability concerns, and rejected or unmerged changes may be underrepresented.

The current version is also not a final training dataset. Automated preparation has finished, but the eligible Jira–PR relationships still require human confirmation.

### 1.4 Three concepts that must remain separate

| Concept | Meaning | Role in this dataset |
|---|---|---|
| Jira issue | A reported problem | Main problem evidence |
| Fixing PR | A later change intended to repair the problem | Main repair evidence |
| Candidate inducing PR or commit | An earlier change that may have introduced the problem | Optional provenance for later prediction research |

A fixing PR must **not** automatically be labeled as the PR that introduced the risk. The fixing PR provides evidence about the failure and its repair. SZZ can suggest earlier inducing commits, but these are candidates rather than unquestionable ground truth.

---

## Section 02 — Data sources and why they are used

### 2.1 Where the data came from

Dataset creation read the existing local MongoDB snapshot at `mongodb://127.0.0.1:27017/`. It did not scrape Jira or GitHub again during this preparation run.

The records in MongoDB were originally collected from:

- Jira-compatible issue trackers for issue reports.
- GitHub for pull-request records and PR commit SHAs.
- The project's SZZ pipeline for fixing and candidate inducing commit relationships.

The builder accessed the sources read-only and wrote generated artifacts to an ignored temporary staging directory before packaging and uploading them to Google Drive.

### 2.2 Source collections

| Source family | Collection pattern | Important data | Why it is needed |
|---|---|---|---|
| Jira | `Issues_{PROJECT_KEY}` | Issue key, title, description, type, status, resolution, created and resolved dates | Describes the real problem, conditions, and impact; supports defect and workflow filtering |
| Pull requests | `PRs_{owner}_{repo}` | PR number, URL, title, body, state, merge time, merge SHA, commit SHAs | Describes the repair and supports verification that the proposed fix was merged |
| SZZ | `SZZ_{PROJECT_KEY}` | Jira key, fixing commit, candidate inducing commit, commit messages, affected files | Supplies structural Jira–commit–PR evidence and optional inducing-change provenance |

### 2.3 Packaged snapshot versus databases now available locally

The canonical Drive package `prrt-20261125-v0.2.0` was built from the following six databases. These are the only projects represented in the published counts, episodes, splits, and review files.

| Project | Repository | Project key | Database | Included in `v0.2.0`? |
|---|---|---:|---|---|
| Beam | `apache/beam` | `BEAM` | `prrisk_beam` | Yes |
| Camel | `apache/camel` | `CAMEL` | `prrisk_camel` | Yes |
| Flink | `apache/flink` | `FLINK` | `prrisk_flink` | Yes |
| Hadoop | `apache/hadoop` | `HADOOP` | `prrisk_hadoop` | Yes |
| HBase | `apache/hbase` | `HBASE` | `prrisk_hbase` | Yes |
| Kafka | `apache/kafka` | `KAFKA` | `prrisk_kafka` | Yes |

After that package was created, two additional databases were restored locally on 28 November 2026:

| Project | Repository | Project key | Database | Current local source status | Included in `v0.2.0`? |
|---|---|---:|---|---|---|
| Hibernate ORM | `hibernate/hibernate-orm` | `HHH` | `prrisk_hibernate` | 1,000 Jira rows, 13,834 PR rows, 10 base SZZ rows | **No** |
| WildFly | `wildfly/wildfly` | `WFLY` | `prrisk_wildfly` | 1,000 Jira rows, 20,599 PR rows, 210 base SZZ rows | **No** |

The new databases must not be described as part of `v0.2.0`. Adding them requires a new inventory, workflow audit, dataset rebuild, validation, review sample, manifest, and version number. Their Jira collections contain only 1,000 rows each and Hibernate has very sparse base SZZ coverage, so completeness and linkage yield must be examined before inclusion.

No configured project was unavailable for the six-project `v0.2.0` build. Completeness relative to every historical Jira or GitHub record is not assumed; per-project date ranges, missingness, merge coverage, and commit-truncation warnings are recorded in `data_inventory.csv`.

### 2.4 Data used and data deliberately excluded

The corpus uses original issue, PR, and relationship evidence. It does not require the rest of the main project's modeling pipeline.

Used:

- Jira title and description.
- Jira issue type, status, resolution, and timestamps.
- PR title and body.
- PR merge state, merge date, merge SHA, and commit SHAs.
- Jira keys found in PR text.
- SZZ fixing-commit evidence.
- SZZ candidate inducing commits as optional metadata.

Not used as taxonomy-discovery text:

- Existing Bug, Security, Performance, and Maintainability labels.
- Existing graph or GNN features.
- Author names, email addresses, and other irrelevant personal fields.
- Project names, URLs, and issue identifiers as topic-bearing words.
- Candidate inducing commits as proof of taxonomy membership.
- Full tracker-specific `raw_data` payloads that are not required to reproduce the curated relationship evidence.

The existing four risk labels are intentionally excluded so the taxonomy methods discover patterns instead of reproducing the project's earlier categories.

---

## Section 03 — Research basis for choosing Jira and PR data

### 3.1 Why Jira data is necessary

Issue reports contain the most direct account of an observed failure: the symptom, triggering conditions, impact, expected behavior, and reproduction context. This makes Jira title and description valuable for discovering **what went wrong**.

However, an issue marked as a bug cannot be accepted blindly. Herzig, Just, and Zeller manually examined more than 7,000 issue reports and found substantial issue-type misclassification. Their result motivates the manual review gate and the use of repair evidence rather than relying only on Jira's `Bug` label.

### 3.2 Why PR data is necessary

Pull requests contain the implementation-side explanation: what was changed, why the change works, and sometimes the technical cause or rejected alternatives. Research on pull-based development treats PRs as central development and review artifacts rather than simple commit containers.

PR evidence also helps determine whether a Jira report led to a real merged repair. Using Jira alone would lose this confirmation and most repair-side technical language.

### 3.3 Why Jira and PR data should be combined

For taxonomy discovery, neither side is sufficient by itself:

| Input choice | Main weakness |
|---|---|
| Jira only | Strong on symptoms and impact, weak on the actual repair; issue type can be mislabeled |
| PR only | Strong on the change, but may omit the observed impact, reference several issues, or contain incidental Jira-key mentions |
| Jira + fixing PR | Connects the observed problem with the corrective change and supports human verification |

The selected episode design therefore uses Jira title/description plus fixing-PR title/body as the shared taxonomy document.

### 3.4 Why link evidence must be reviewed

Śliwerski, Zimmermann, and Zeller's SZZ work links bug reports to version-history fixes and then traces earlier changes. Later studies by Bird et al. and Bachmann et al. show that bug-fix links can be incomplete, irregular, and systematically biased because developers do not consistently record identifiers. Therefore:

- Jira-key matches are candidate evidence, not truth.
- Commit matches strengthen a relationship but still require contextual inspection.
- Missing SZZ evidence must not automatically exclude an otherwise credible Jira–PR fix.
- The full review sheet and exclusion log must remain auditable.

### 3.5 Why the taxonomy inputs are textual

BERTopic, LLM-ITL, LLooM, and TopicGPT are designed to discover latent topics or concepts from document collections. Their research papers operate on textual documents or representations derived from text. This supports using the episode's problem and repair text as the common evidence.

Numeric change metrics such as code churn and developer experience are important for just-in-time defect prediction, as demonstrated by Kamei et al., but they do not by themselves explain the semantic risk category. They belong to the later prediction model rather than the core taxonomy-discovery document.

### 3.6 Research-derived design decisions

| Research concern | Dataset response |
|---|---|
| Issue labels can be wrong | Require problem/repair review; do not rely on `Bug` alone |
| Bug–change links can be missing or biased | Preserve multiple evidence methods, exclusions, and unresolved cases |
| SZZ outputs are candidates | Keep inducing commits as optional provenance rather than taxonomy truth |
| PRs are rich development artifacts | Retain PR title/body and merge/commit metadata |
| Topic methods require comparable documents | Give all methods the same reviewed `model_text` and episode IDs |
| Prediction must use information available at prediction time | Keep retrospective taxonomy evidence separate from future PR-prediction inputs |

---

## Section 04 — How the dataset was created

### 4.1 End-to-end process

```mermaid
flowchart TD
    A[Read local MongoDB collections] --> B[Inventory projects and field quality]
    B --> C[Normalize Jira, PR, and SZZ records]
    C --> D[Detect Jira–PR candidate links]
    D --> E[Apply defect, workflow, merge, and text rules]
    E --> F[Build issue-level risk episodes]
    F --> G[Clean model text without inserting taxonomy labels]
    G --> H[Group shared PRs, commits, and duplicate descriptions]
    H --> I[Create provisional group-safe splits]
    I --> J[Create pilot and complete review worklists]
    J --> K[Run schemas, integrity checks, hashes, and workbook QA]
    K --> L{Human link review complete?}
    L -- No --> M[Current v0.2.0 candidate corpus]
    L -- Yes --> N[Freeze reviewed v1.0.0 and method inputs]
```

### 4.2 Step 1 — Read-only inventory

The preparation script checked all six projects configured for `v0.2.0` and measured:

- Collection availability.
- Jira, PR, merged-PR, and SZZ counts.
- Date ranges.
- Missing Jira titles/descriptions.
- Missing PR titles/bodies.
- Unparseable dates.
- Unique issues and commit identities.
- Candidate links and provisional episodes.

This prevents a large collection from being mistaken for a high-quality corpus when its text or merge metadata is incomplete.

### 4.3 Step 2 — Normalize Jira records

Jira records from different tracker/export formats were converted into consistent fields:

- `issue_key`
- `title`
- `description`
- `issue_type`
- `status`
- `resolution`
- `created_at`
- `resolved_at`
- `collected_at`
- `source_format`

Original projected values remain under `source_values` in the curated raw snapshot. The refreshed six-project snapshot uses the Apache Jira bulk-export date format, which is normalized to ISO timestamps during preparation.

### 4.4 Step 3 — Detect candidate Jira–PR relationships

The builder retained every configured Jira key found in a PR title or body. It also matched SZZ fixing commits against PR commit SHAs and merge SHAs.

Evidence methods include:

- Explicit fixing language in PR text.
- Jira key in the PR title.
- Jira key in the PR body.
- SZZ fixing commit found in the PR commit list.
- SZZ fixing commit equal to the PR merge SHA.

One PR can reference several Jira issues, and one Jira issue can have several fixing PRs. Every candidate pair is preserved in `jira_pr_links.jsonl`.

### 4.5 Step 4 — Automated screening

Candidate relationships were screened using:

- Defect-like Jira issue type.
- Project-specific accepted status and resolution.
- Required resolved timestamp.
- Merged PR state and merge date.
- Meaningful source text.
- Link evidence type.

Automated screening produces `strong_candidate`, `candidate_needs_review`, excluded, or out-of-scope outcomes. These are workflow states, not ground-truth labels or calibrated probabilities.

### 4.6 Step 5 — Form issue-level episodes

Eligible links were grouped by Jira issue. One issue with multiple coordinated fixing PRs becomes one episode. This avoids repeating the same problem description as many independent documents.

For a PR that references several distinct issues, issue-specific episodes are created only when the evidence can be represented separately. Shared PR and commit identities are retained for grouping and split safety.

### 4.7 Step 6 — Prepare `model_text`

The common taxonomy text is constructed from:

1. Jira title.
2. Jira description.
3. Fixing PR title or titles.
4. Fixing PR body or bodies when present.

The cleaning process:

- Masks configured Jira identifiers as `[[ISSUE]]`.
- Removes URLs that would create project-specific topic tokens.
- Removes signature metadata such as `Signed-off-by` lines.
- Removes email addresses and irrelevant personal identifiers.
- Reduces exact duplicated source text.
- Preserves failure terms, technical identifiers, negation, conditions, and repair explanations.
- Does not add any existing taxonomy label.

Original source fields are retained separately so cleaning is reversible and auditable.

### 4.8 Step 7 — Create related groups

Episodes sharing any of the following are placed in the same connected group:

- A fixing PR.
- A fixing commit SHA.
- An exact sufficiently long Jira description.

The resulting `related_group_id` prevents highly related or duplicated evidence from being split across discovery, development, and held-out evaluation partitions.

### 4.9 Step 8 — Create provisional splits

A deterministic seeded hash assigns whole related groups to:

- Discovery: 70% target.
- Development: 15% target.
- Held-out evaluation: 15% target.

Actual current counts are 9,621 discovery, 1,900 development, and 1,889 held-out episodes. The assignments are group-safe but remain provisional until human review is complete.

### 4.10 Step 9 — Create review material

Two review levels were prepared:

1. A deliberately varied 100-row pilot to test and revise the preparation rules.
2. A complete 23,235-row eligible-link worklist for human decisions.

AI-assisted recommendations exist for all 100 current pilot rows. They are advisory only and have not been copied into human-review or adjudication fields.

### 4.11 Step 10 — Validate and package

The validator checked schemas, identifiers, link references, group-safe splits, shared fixing commits, cleaning leakage, raw snapshot reconciliation, manifest hashes, pilot uniqueness, and review-gate status. All 28 automated checks passed.

An inventory workbook was generated, rendered for visual inspection, exported to XLSX, and reopened to verify the saved file.

---

## Section 05 — Exact inclusion, exclusion, linking, and cleaning rules

### 5.1 Eligibility rule

A provisional episode requires all of the following:

- A Jira issue with a configured defect-like type (`bug`, `defect`, or `regression`).
- A project-accepted closed/resolved status.
- A project-accepted fixed resolution.
- A resolved timestamp where required.
- At least one candidate PR recorded as merged with usable merge information.
- A detected Jira–PR relationship supported by PR text or fixing-commit evidence.
- Sufficient meaningful problem or repair text.

Human review is still required to confirm that the PR actually addresses the Jira problem.

### 5.2 Project-specific workflow mappings

| Project key | Accepted statuses | Accepted resolutions | Resolved time required |
|---|---|---|---|
| BEAM | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |
| CAMEL | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |
| FLINK | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |
| HADOOP | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |
| HBASE | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |
| KAFKA | Closed, Resolved, Done | Fixed, Done, Resolved, Implemented | Yes |

Observed values are recorded separately so these mappings can be revisited if a source workflow changes.

Hibernate (`HHH`) and WildFly (`WFLY`) are not in the `v0.2.0` project configuration. Their status and resolution mappings must be re-audited from the newly restored collections before a later dataset version includes them; old mappings must not be copied forward without checking the current data.

### 5.3 Typical exclusion reasons

- Configured source database is unavailable.
- Jira issue cannot be found.
- Issue type is outside the defect-focused scope.
- Status or resolution does not indicate a completed fix.
- Resolution is duplicate, invalid, cannot reproduce, won't fix, abandoned, or similar.
- Resolved timestamp is missing when required.
- PR is unmerged or lacks reliable merge information.
- Jira key is only an incidental reference.
- Text is insufficient to understand the problem or repair.
- Relationship is entangled and cannot be separated reliably.

Every excluded relationship is retained in `exclusions.csv` with a reason and whether it may be revisited.

### 5.4 Evidence strength

| Evidence | Automated interpretation | Human action |
|---|---|---|
| Explicit fixing language and matching problem/repair | Strong candidate | Confirm the described relationship |
| SZZ fixing commit found in PR | Strong structural candidate | Check that the commit and PR address the issue |
| Jira key in PR title | Contextual candidate | Read both records |
| Jira key in PR body | Contextual candidate | Determine whether it fixes or only mentions the issue |
| Incidental key in examples, tests, or discussion | Possible false link | Reject if it does not address the issue |

### 5.5 Many-to-many and duplicate treatment

| Situation | Treatment |
|---|---|
| One issue, one fixing PR | One episode |
| One issue, several coordinated PRs | One episode containing all relevant fixing PRs |
| One PR, several separable issues | One issue-specific episode per issue; shared group retained |
| Backports of the same fix | Keep provenance but group repeated evidence |
| Duplicate Jira reports | Group and prevent copied text from crossing splits |
| Inseparable unrelated work | Flag for review or exclude |

### 5.6 SZZ rule

SZZ fixing commits strengthen Jira–PR linkage. Candidate inducing commits are stored for later research, but successful inducing-commit discovery is **not required** for taxonomy inclusion. Otherwise, the corpus would inherit additional SZZ and link-recording bias.

---

## Section 06 — Current dataset results

### 6.1 Overall counts

| Measurement | Count |
|---|---:|
| Jira records measured | 151,872 |
| PR records measured | 135,670 |
| Base SZZ rows measured | 136,365 |
| Detected Jira–PR relationships | 101,885 |
| Review-eligible relationships | 23,235 |
| Automatically excluded relationships | 38,622 |
| Out-of-scope relationships | 40,028 |
| Provisional issue-level episodes | 13,410 |
| Connected related groups | 11,448 |
| Pilot relationships | 100 |
| Human-accepted relationships | 0 at the current review gate |

Of the 23,235 eligible links, 16,700 are strong automated candidates and 6,535 are contextual candidates requiring closer review.

### 6.2 Project-level coverage

| Project | Jira records | PR records | Merged PRs | Detected links | Eligible links | Episodes |
|---|---:|---:|---:|---:|---:|---:|
| Beam | 14,551 | 32,771 | 23,491 | 14,315 | 3,112 | 2,280 |
| Camel | 27,356 | 30,605 | 25,705 | 22,239 | 8,241 | 3,143 |
| Flink | 41,555 | 30,046 | 12,724 | 30,692 | 5,367 | 3,353 |
| Hadoop | 17,761 | 9,001 | 5,057 | 7,499 | 650 | 481 |
| HBase | 30,324 | 8,920 | 7,037 | 9,818 | 2,560 | 1,570 |
| Kafka | 20,325 | 24,327 | 14,618 | 17,322 | 3,305 | 2,583 |

### 6.3 Provisional split counts

| Split | Episodes | Intended use |
|---|---:|---|
| Discovery | 9,621 | Generate candidate taxonomy categories |
| Development | 1,900 | Refine prompts, parameters, merging, and naming rules |
| Held-out evaluation | 1,889 | Evaluate only after taxonomy and review rules are frozen |

### 6.4 Pilot review status

The refreshed version contains a newly selected 100-relationship pilot. Recommendations from the earlier dataset version were not reused because the source scope, episode identities, and sample changed. All pilot and full-review decisions are currently blank and pending human review.

---

## Section 07 — Folder structure

```text
Repository: Risk Taxonomy/
├── README.md               # Complete process documentation
├── DATASET_LOCATION.md     # Current Drive package and version
├── config/                 # Dataset, project, workflow, and schema definitions
├── scripts/                # Reproducible extraction and validation code
└── methods/                # Four separate taxonomy-method implementations

Google Drive: Taxonomy Dataset/
├── README.md
├── REPOSITORY_PR_COVERAGE_REPORT.md
├── ARCHIVE_SHA256SUMS.txt
├── prrt-20261125-v0.2.0-core.zip
└── prrt-20261125-v0.2.0-raw-snapshot.zip
```

The separation is intentional:

- `raw` answers, “What source values were used?”
- `data` answers, “What canonical candidate corpus was constructed?”
- `review` answers, “What must humans verify?”
- `method_inputs` answers, “What can each taxonomy method consume after freezing?”
- `reports` answers, “Did the build pass its checks?”

---

## Section 08 — Explanation of every dataset file

### 8.1 Canonical data directory

Directory: `data/prrt-20261125-v0.2.0/`

| File | Format | What it contains | How to use it |
|---|---|---|---|
| `data_inventory.csv` | CSV | One row per configured project: source availability, collection names, full counts, unique counts, missingness, date ranges, snapshot counts, candidate links, eligible links, episode counts, and notes | Understand coverage and data quality before modeling |
| `jira_pr_links.jsonl` | JSONL | One row per detected Jira–PR candidate relationship, including identities, PR merge data, evidence, automated screen status, and review state | Audit and review every possible relationship |
| `episodes.jsonl` | JSONL | One provisional canonical risk episode per Jira issue, with Jira text, one or more fixing PRs, evidence, optional inducing commits, cleaned model text, grouping, split, and hashes | Primary canonical candidate corpus; use only after accepted review decisions are applied |
| `exclusions.csv` | CSV | Every excluded or out-of-scope entity with stage, reason code, explanation, rule version, dataset version, and revisit flag | Explain selection decisions and revisit rules without silently losing records |
| `observed_status_resolution_values.csv` | CSV | Counts of observed issue types, statuses, and resolutions by project | Check whether configured workflow mappings match actual data |
| `pilot_payload.jsonl` | JSONL | Nested full evidence for each of the 100 pilot links: link, Jira, and PR objects | Detailed inspection when the CSV excerpts are insufficient |
| `pilot_review.csv` | CSV | A human-readable 100-link pilot with problem/repair excerpts, evidence, and two-reviewer/adjudication columns | Test rules and perform independent pilot review |
| `splits.csv` | CSV | Episode ID, related group, provisional split, split status, review status, and project | Verify group-safe dataset partitions |
| `dataset_manifest.json` | JSON | Dataset version, source scope, counts, preparation settings, source availability, file paths, sizes, SHA-256 hashes, and validation status | Reproduce, cite, and verify the dataset package |
| `SHA256SUMS` | Text | SHA-256 checksums for generated data files | Detect accidental modification or corruption |
| `preparation_report.md` | Markdown | Concise build outcome, coverage, rules, split counts, limitations, and next actions | Quick status report for researchers |
| `.generated_by_prrt` | Marker | Identifies the directory as generated by this dataset pipeline | Safety marker for controlled regeneration; not research data |

JSONL means **JSON Lines**: each line is a complete JSON object. The entire file is not wrapped in one JSON array, allowing large files to be streamed one record at a time.

### 8.2 Curated raw snapshot directory

Directory: `raw/2026-11-25/`

| File or pattern | What it contains |
|---|---|
| `jira/{project}.jsonl` | Relationship-scoped Jira records with normalized fields, exact projected `source_values`, components, labels, priority, collection metadata, and a curated snapshot hash |
| `prs/{project}.jsonl` | Relationship-scoped PR records with title/body, state, dates, merge SHA, commit SHAs, truncation warning, exact projected source values, and hash |
| `szz/{project}.jsonl` | Relationship-scoped SZZ rows with Jira key, fixing commit, candidate inducing commit, messages, dates, files, discovery method, exact source values, and hash |
| `source_metadata.json` | Snapshot policy, source collections, extraction metadata, and project coverage |
| `SHA256SUMS` | Checksums for the curated raw snapshot |
| `.generated_by_prrt` | Generated-directory safety marker |

Present project files are `beam`, `camel`, `flink`, `hadoop`, `hbase`, and `kafka`. Every project has Jira, PR, and SZZ relationship-scoped snapshot files.

These are curated, relationship-scoped snapshots, not complete exports of the entire MongoDB databases. The original local databases remain authoritative for full source records.

### 8.3 Review directory

Directory: `review/candidates/prrt-20261125-v0.2.0/`

| File | What it contains | How to use it |
|---|---|---|
| `full_link_review.csv` | All 23,235 eligible relationships with Jira/PR excerpts, link evidence, screen reasons, and blank human decision fields | Main complete human-review worklist |
| `.generated_by_prrt` | Generated-directory safety marker | Not research data |

The package no longer duplicates review instructions or a second modeling view here. Review instructions are maintained in this document, and all episode text remains available in canonical `episodes.jsonl`.

The final five editable columns in `full_link_review.csv` are:

- `human_decision`
- `reason_code`
- `reason`
- `reviewer_id`
- `reviewed_at`

Do not alter `link_id`, `episode_id`, source identities, or evidence columns.

### 8.4 Method inputs

Empty method-input placeholder directories and their repeated README files were removed from the cleaned archive. All four runners consume the same canonical `episodes.jsonl` through their shared loader. After human review, accepted method inputs must be generated from the frozen accepted episode IDs rather than stored as four duplicated copies.

### 8.5 Report directory

Directory: `reports/prrt-20261125-v0.2.0/`

| File | What it contains |
|---|---|
| `validation_report.json` | Machine-readable result of all 28 checks, counts, warnings, and final `passed_with_review_gate` status |
| `data_quality_summary.csv` | Project-level candidate-link and episode counts |
| `.generated_by_prrt` | Generated-directory safety marker |

The duplicate report-level `preparation_report.md` was removed. Its canonical copy remains under `data/prrt-20261125-v0.2.0/`.

### 8.6 Drive delivery files

The clean Drive folder intentionally contains only five items:

| Drive item | Keep? | Purpose |
|---|---|---|
| `README.md` | Yes | Start here: process, field, method, validity, and limitation documentation |
| `REPOSITORY_PR_COVERAGE_REPORT.md` | Yes | Repository-by-repository raw, merged, buggy, non-buggy, unlabeled, and taxonomy-usage counts |
| `prrt-20261125-v0.2.0-core.zip` | **Yes — actual dataset** | Contains `episodes.jsonl` with 13,410 episodes, link/review files, exclusions, splits, manifest, validation reports, configurations, schemas, and scripts |
| `prrt-20261125-v0.2.0-raw-snapshot.zip` | Yes — supporting evidence | Contains relationship-scoped Jira, PR, and SZZ source snapshots used to audit or reproduce the prepared records |
| `ARCHIVE_SHA256SUMS.txt` | Yes | Verifies that the two ZIP archives were downloaded without corruption or accidental modification |

The previously visible standalone `data_inventory.csv`, `dataset_manifest.json`, `preparation_report.md`, and `validation_report.json` were convenience duplicates of files already present in the core ZIP. They were moved to Drive Trash on 30 November 2026 to keep the result folder clean. They remain recoverable from Trash, and their canonical packaged copies were not removed.

On 1 December 2026, the core archive received a packaging-only cleanup. Redundant internal README files, the empty `method_inputs/` placeholder tree, the derived `documents.pending_review.jsonl` view, and the duplicate report-level preparation report were removed. Canonical episode, link, review, split, exclusion, manifest, validation, schema, configuration, and script files were retained. The raw-snapshot archive was already minimal and was left unchanged.

The core ZIP is the primary deliverable. After extraction, JSONL and CSV files inside it are authoritative; the Markdown files explain how to interpret them.

### 8.7 Configuration and schema files

| File | Purpose |
|---|---|
| `config/dataset.json` | Versions, snapshot date, seed, pilot size, split ratios, defect issue types, and rule versions |
| `config/projects.json` | Project, repository, tracker, database, and collection mappings |
| `config/status_resolution_mappings.json` | Explicit project-specific fixed-workflow rules |
| `config/schemas/episode.schema.json` | JSON Schema for canonical episodes |
| `config/schemas/link.schema.json` | JSON Schema for Jira–PR link records |
| `config/schemas/manifest.schema.json` | JSON Schema for the dataset manifest |

### 8.8 Reproduction scripts

| Script | Purpose |
|---|---|
| `scripts/build_dataset.mongosh.js` | Reads MongoDB and creates raw snapshots, candidate links, episodes, exclusions, pilot, groups, splits, manifest, and reports |
| `scripts/validate_dataset.mjs` | Runs schemas and cross-file integrity/quality checks and refreshes validation reporting |
| `scripts/prepare_full_link_review.mjs` | Creates the complete 23,235-row human-review CSV |
| `scripts/compile_ai_pilot_review.mjs` | Combines recorded AI recommendations for the current 100-row pilot while keeping them separate from human decisions |
| `scripts/build_inventory_workbook.mjs` | Produces and verifies the formatted XLSX inventory workbook |

---

## Section 09 — Important fields in the main files

### 9.1 `episodes.jsonl`

Important field groups:

| Field or group | Meaning |
|---|---|
| `episode_id` | Stable issue-level record identifier |
| `dataset_version`, `schema_version`, `source_snapshot_date` | Version and provenance |
| `project`, `repository`, `jira_tenant` | Source-system identity |
| `jira_key`, `jira_url` | Original issue reference |
| `jira_title`, `jira_description` | Original problem text |
| `jira_issue_type`, `jira_status`, `jira_resolution` | Workflow evidence used in screening |
| `created_at`, `resolved_at`, `collected_at` | Timeline and collection provenance |
| `fixing_prs` | One or more candidate fixing PR objects with title/body, state, dates, SHAs, and truncation warning |
| `link_ids`, `link_evidence` | References to candidate relationships and their evidence |
| `link_review_status`, `link_review_reason` | Human-review gate state |
| `candidate_inducing_prs` | Optional SZZ provenance for possible earlier risk-introducing changes |
| `curated_source_fields` | Source text retained separately from cleaned modeling text |
| `model_text` | Shared cleaned document intended for taxonomy methods after acceptance |
| `cleaning_policy_version`, `cleaning_log` | Reproducible text-cleaning record |
| `quality_flags`, `truncation_info` | Known missingness, text, or collection limitations |
| `related_group_id` | Connected group used to prevent leakage |
| `split`, `split_status` | Provisional dataset partition and freeze status |
| `curated_snapshot_hashes` | Hash links to source snapshot records |

### 9.2 `jira_pr_links.jsonl`

Important fields:

| Field or group | Meaning |
|---|---|
| `link_id` | Stable relationship identifier used by the review files |
| Jira and repository identities | Exact issue and PR pair |
| `pr_state`, `pr_merged_at`, `pr_merge_commit_sha` | Merge verification |
| `relationship` | Candidate semantic relationship, such as `fixes` or `references` |
| `evidence` | Methods, source fields, excerpts, and commit SHAs supporting detection |
| `detection_rule_version` | Reproducibility of link generation |
| `link_review_status` | `pending`, `accepted`, `rejected`, or `not_applicable` |
| `automated_screen_status`, `automated_screen_reasons` | Preparation aid, not a final label |
| `pr_candidate_issue_count` | Indicates one-to-many PR references |
| Issue workflow fields | Context for scope and eligibility decisions |

### 9.3 `full_link_review.csv`

The review sheet repeats only the evidence needed for a human decision:

- Stable link, episode, and group identifiers.
- Jira key, URL, title, and description excerpt.
- PR identity, URL, title, and body excerpt.
- Evidence methods and evidence excerpts.
- Automated screen status and reasons.
- Blank human decision, reason, reviewer, and date fields.

### 9.4 `splits.csv`

The `related_group_id` is more important than an isolated episode split. All episodes in one related group must remain together. Moving a single episode without its group could leak near-duplicate evidence into held-out evaluation.

---

## Section 10 — Human-review and freezing process

### 10.1 Current review gate

Current canonical state:

- Eligible links: 23,235 pending.
- Accepted links: 0.
- Candidate episodes: 13,410.
- Split status: provisional.
- Validation status: `passed_with_review_gate`.

This means the files are internally consistent and ready for review, not that every detected relationship is correct.

### 10.2 Pilot review procedure

For each pilot row, reviewers answer:

1. Does the Jira issue describe a defect, failure, or regression?
2. Does the PR actually address that problem?
3. Is the PR merged?
4. Is there enough evidence to understand the problem or repair?
5. Are coordinated PRs required to understand the fix?
6. Is the case a duplicate, backport, or inseparable mixture?

Use `accepted`, `rejected`, or `unclear`, with a reason code and concise explanation. A second reviewer should independently inspect a subset. Disagreements and all `unclear` cases require adjudication.

The pilot is deliberately rich in difficult cases and must not be reported as an unbiased accuracy sample.

### 10.3 Full review procedure

1. Open `review/candidates/prrt-20261125-v0.2.0/full_link_review.csv`.
2. Preserve all source and identity columns.
3. Complete `human_decision`, `reason_code`, `reason`, `reviewer_id`, and `reviewed_at`.
4. Independently double-review a defensible subset.
5. Adjudicate disagreements and `unclear` rows.
6. Revise automated rules only with a documented new rule version.
7. Rebuild accepted issue-level episodes.
8. Recompute or confirm connected groups and group-safe splits.
9. Freeze the reviewed dataset as a new immutable version, currently planned as `prrt-20261125-v1.0.0`.
10. Generate method inputs only from accepted episode IDs.

### 10.4 Additional random audit

The difficult-case pilot evaluates preparation rules, not population accuracy. After rules stabilize, draw a separate random audit sample from retained links to estimate link precision. Record the sampling seed, sample size, reviewer agreement, adjudication, and uncertainty.

### 10.5 Meaning of a frozen dataset

A frozen version requires:

- No pending or unclear eligible links.
- Stable accepted and rejected decisions.
- Stable episode construction.
- Stable related groups.
- Stable group-safe splits.
- Final manifests and checksums.
- No method-specific modification of the shared text.

---

## Section 11 — Which data must be used for the taxonomy

### 11.1 Required taxonomy text

The recommended core document must use:

1. `jira_title`
2. `jira_description`
3. Each accepted fixing PR `title`
4. Each accepted fixing PR `body`, when available and relevant

This combination captures both the **problem** and the **repair**.

### 11.2 Required supporting metadata

The following is required for filtering, review, provenance, and evaluation, but should not dominate topic vocabulary:

- Issue type, status, resolution, and dates.
- PR state and merge date.
- PR and issue identities and URLs.
- Link evidence methods and excerpts.
- Commit and merge SHAs.
- Review decision and reason.
- Dataset and rule versions.
- Related group and split.
- Quality flags and truncation information.
- Source snapshot hashes.

### 11.3 Data that should remain optional enrichment

Use these only in a separately versioned experiment after measuring their availability:

- Jira comments.
- PR review comments and discussion.
- Commit messages beyond the evidence already available.
- Code diffs or selected changed-code excerpts.
- Test failures and CI logs.

Optional sources can add causal and technical detail, but inconsistent coverage can bias topic prevalence. Compare an enriched version against the same frozen core corpus.

### 11.4 Data that should not be placed in taxonomy text

- Existing risk labels or proposed taxonomy answers.
- Reviewer decisions and automated screen labels.
- Project names solely as identifiers.
- Jira keys, URLs, hashes, and author names as ordinary topic tokens.
- Candidate inducing commits presented as proven causes.
- Large repeated logs, templates, signatures, or copied issue text.

### 11.5 Direct answer: PR data, Jira data, or both?

**Use both Jira and fixing-PR text for taxonomy discovery.**

- Jira provides symptom, trigger, impact, and expected behavior.
- The fixing PR provides implementation change, cause, and mitigation.
- Link and SZZ data verifies provenance and relationships.
- Numeric PR/change metrics are useful later for predicting risk, not for defining semantic taxonomy categories.

If only one source must be used in a sensitivity experiment, run two clearly labeled ablations—Jira-only and PR-only—and compare them against the combined corpus. Do not silently mix those results with the main taxonomy.

---

## Section 12 — Taxonomy data versus later prediction data

The project needs two conceptually separate datasets.

| Dataset | Research question | Allowed evidence |
|---|---|---|
| Taxonomy discovery corpus | What risk patterns are visible in observed failures and repairs? | Retrospective Jira reports and accepted fixing PRs |
| PR risk-prediction dataset | What risks could be predicted when a PR is opened or reviewed? | Only data available at the chosen prediction timestamp |

### 12.1 Taxonomy discovery

Retrospective evidence is appropriate because the purpose is to understand recurring problems and repairs. The accepted fixing PR is evidence about a risk pattern; it is not necessarily the PR that introduced the risk.

### 12.2 Later PR prediction

At prediction time, do not supply future Jira reports, later fixing PRs, future review outcomes, or post-merge failures as model inputs. Those may serve as retrospective labels, but using them as predictors would create temporal leakage.

Prediction inputs may include, depending on the chosen prediction point:

- PR title and body available at that time.
- Code diff and change size.
- Files and subsystems touched.
- Test and CI results already available.
- Developer and review-process metrics available at that time.
- Historical defect and ownership features computed strictly from earlier data.

This separation follows the logic of just-in-time quality assurance research: change-level properties available at check-in or review time can prioritize risky changes, while later outcomes define what eventually happened.

---

## Section 13 — Inputs for the four taxonomy-discovery methods

The runnable implementations and a common step-by-step guide are in [`methods/README.md`](methods/README.md). Each method has its own folder, setup file, runner, requirements, detailed instructions, and ignored output directory. The old BERTopic-only test folder was removed when these four implementations replaced it.

### 13.1 Shared input contract

The canonical input is not the full MongoDB export and not `jira_pr_links.jsonl`. It is the set of **accepted episodes** after human review. Each method receives one document per episode:

```text
episode_id   stable identity
model_text   cleaned Jira problem text + accepted fixing-PR text
split        discovery, development, or held_out_evaluation
```

Project, issue key, PR number, link strength, reviewer decision, and SZZ metadata remain available for audit and analysis, but they must not be inserted as ordinary topic-bearing words.

At the present review gate, canonical `episodes.jsonl` may be used only for a clearly labeled engineering test with the runner's explicit pending-review override. The final experiment must regenerate method inputs from accepted episodes after the reviewed dataset is frozen.

Every method must receive:

- The same accepted episode IDs.
- The same frozen `model_text` source content.
- The same discovery, development, and held-out group assignments.
- The same source and review metadata kept outside the text.
- No access to held-out evaluation during taxonomy generation, topic-number selection, prompt design, threshold tuning, merging, or naming-rule development.

### 13.2 What each split is for

| Split | Allowed use | Prohibited use |
|---|---|---|
| Discovery | Learn clusters, topics, concepts, vocabulary, and initial taxonomy | Report it as unseen evaluation |
| Development | Choose parameters, prompts, topic counts, thresholds, merge rules, and naming rules | Repeatedly tune until held-out results look good |
| Held-out evaluation | Apply the already frozen taxonomy and measure coverage, agreement, usefulness, and errors | Generate new topics or revise definitions before reporting the result |

The group-safe split must be respected. Episodes sharing a PR, fixing commit, or long duplicate issue description remain in the same partition.

### 13.3 Minimum preparation before any method

1. Finish Jira–PR human review and adjudication.
2. Rebuild episodes from accepted links only.
3. Freeze the dataset version and checksums.
4. Export `episode_id`, `model_text`, and `split` for each method.
5. Keep the original episode record available for evidence inspection.
6. Record preprocessing, software version, model version, prompts, random seeds, hardware, cost, failures, and truncation.
7. Run repeated trials where the method is stochastic.
8. Save document-to-topic or document-to-concept assignments, not only topic names.

### 13.4 BERTopic: recommended first baseline

BERTopic is the easiest first full-corpus baseline because an implementation already exists, it scales better than sending every document to a large LLM, and its intermediate outputs are inspectable.

**Input**

- Discovery-split `episode_id` and `model_text`.
- Development documents for tuning only.
- Held-out documents only after the model and naming process are frozen.

**Procedure**

1. Embed each discovery document with one fixed sentence-embedding model.
2. Reduce the embedding space, normally with UMAP.
3. Cluster documents, normally with HDBSCAN.
4. Generate topic words with class-based TF-IDF.
5. Inspect top words, representative episodes, cluster size, and outlier count.
6. Use the development split to select embedding model, UMAP settings, minimum cluster size, representation settings, and any topic-reduction rule.
7. Run several seeds and compare stability; do not select a run using held-out results.
8. After the clusters are fixed, optionally ask an LLM to produce a short risk name, definition, inclusion criteria, exclusion criteria, and supporting episode IDs from the topic words and representative documents.
9. Freeze the topic set and label-generation prompt.
10. Transform or assign held-out documents without refitting the taxonomy.

**Save**

- Topic ID, label, definition, keywords, size, and representative episode IDs.
- Episode-to-topic probability or assignment.
- Outlier/unassigned episodes.
- Parameters, random seeds, embedding model, BERTopic version, and LLM labeling prompt/model if used.

**Main risks**

- Large projects or repeated templates can dominate clusters.
- HDBSCAN may leave many outliers.
- Results can change across embeddings, seeds, and cluster settings.
- An LLM label can sound convincing while misrepresenting the actual cluster; always retain keywords and episode evidence.

### 13.5 LLM-ITL: neural topic model with LLM refinement

LLM-ITL is not simply “ask an LLM to name BERTopic clusters.” The paper trains a neural topic model, then uses an LLM to suggest clearer topic words and aligns the neural topics with those suggestions through a confidence-weighted Optimal Transport objective.

**Input**

- The same discovery documents, converted into a reproducible bag-of-words representation required by the selected neural topic model.
- Vocabulary built from the discovery split only.
- Development documents for choosing topic count and training/refinement settings.

**Procedure**

1. Define tokenization, casing, stop-word, rare-word, number, and technical-identifier rules. Preserve negation and meaningful software terms.
2. Train the chosen neural topic model on discovery documents with a warm-up period so it first learns corpus-based topics and document representations.
3. Provide the model's top words—not the hidden held-out documents—to the LLM refinement step.
4. Record the LLM's proposed label, refined words, confidence calculation, and the Optimal Transport/refinement weights.
5. Use the development split to choose topic count, vocabulary limits, warm-up duration, learning settings, LLM, prompt, and confidence/refinement thresholds.
6. Freeze all choices, retrain only according to the declared protocol, and infer held-out document-topic distributions without revising the taxonomy.

**Save**

- Topic-word distributions and human-readable labels.
- Episode-topic distributions.
- Original versus LLM-refined topic words.
- LLM confidence and refinement settings.
- Neural model checkpoints, vocabulary, prompts, seeds, and versions.

**Main risks**

- Bag-of-words preprocessing can discard phrase order and context available to the other methods.
- The chosen number of topics strongly affects the result.
- LLM refinement may introduce plausible words not supported by the corpus; the implementation should enforce the paper's corpus-vocabulary filtering and retain the original words.
- Training and hyperparameter selection are more complex than BERTopic.

### 13.6 LLooM: high-level concept induction

LLooM aims to produce interpretable concepts with explicit criteria rather than only word lists. Its pipeline distills text, groups related summaries, synthesizes concepts, and then scores documents against the generated criteria.

**Input**

- Stable discovery episode IDs and `model_text`.
- A deterministic, project-aware discovery sample if cost prevents using every discovery document during concept generation.
- The full discovery corpus for concept scoring and coverage measurement.

**Procedure**

1. Select a fixed stratified sample from the discovery split and record the seed, project composition, and length distribution.
2. Distill long episodes while preserving symptom, trigger, impact, technical cause, and repair information.
3. Cluster distilled examples.
4. Ask LLooM to synthesize concept names, natural-language inclusion criteria, and representative episode IDs.
5. Score the complete discovery corpus against every concept criterion; do not estimate prevalence only from the generation sample.
6. Use development documents to identify vague, overlapping, unsupported, or missing concepts and to freeze refinement rules.
7. Apply the frozen concept criteria once to the held-out split. Because concepts may overlap, allow justified multi-label assignments.

**Save**

- Concept name, definition, explicit criteria, exclusions, and representative evidence.
- Sampling and distillation records.
- Per-episode concept scores and assignments.
- Coverage, overlap, unassigned documents, prompts, models, seeds, token/cost totals, and human edits.

**Main risks**

- A small generation sample can miss rare risks or over-represent large projects.
- Distillation can remove technical details.
- LLM-generated concepts may be broad, overlapping, or hallucinated.
- Human refinement is part of the method and must be logged; silent editing would make comparison unfair.

### 13.7 TopicGPT: topic generation followed by evidence-backed assignment

TopicGPT has two distinct stages: it iteratively generates a topic list from sampled documents, then assigns one or more frozen topics to documents with a supporting quotation.

**Input**

- A fixed, project-aware sample from discovery documents for topic generation.
- All discovery documents for assignment and prevalence analysis.
- Development documents for prompt, duplicate-merging, and infrequent-topic thresholds.

**Procedure**

1. Define a neutral output format using example topics that demonstrate granularity but do not insert the project's existing four risk labels.
2. Process the fixed discovery sample in a recorded order. For each document, assign an existing topic or generate a genuinely new topic.
3. Merge near-duplicate topics and handle low-frequency topics using rules selected on development data. Do not delete a rare but important risk solely because it is uncommon.
4. Freeze topic label, definition, inclusion/exclusion criteria, generation prompt, assignment prompt, model, and document order.
5. Assign topics to all discovery and held-out documents separately. Preserve the quotation or evidence span supporting every assignment.
6. Flag unsupported, conflicting, unassigned, and genuinely novel held-out cases instead of silently expanding the taxonomy.

**Save**

- Ordered topic-generation history.
- Pre-merge and final topic lists.
- Every merge/removal decision and threshold.
- Episode-to-topic assignments with evidence quotations.
- Model, prompt, temperature, seed where supported, document order, retries, failures, tokens, and cost.

**Main risks**

- Topic generation can depend on document order, sample, prompt, and model version.
- LLM costs can encourage a sample too small to cover rare risks.
- Removing low-frequency topics can erase safety- or security-relevant minority cases.
- Evidence quotations improve traceability but do not prove that the topic is correct; humans must still evaluate definitions and assignments.

### 13.8 Fair comparison across all four methods

The methods do not produce exactly the same mathematical object: BERTopic produces clusters, LLM-ITL produces topic distributions, and LLooM/TopicGPT may produce overlapping natural-language concepts. A fair comparison should therefore evaluate the common research goal rather than force every output into an identical internal format.

Use a shared reporting table containing:

| Evaluation dimension | What to measure |
|---|---|
| Evidence validity | Does the label/definition match its supporting episodes? |
| Coverage | What proportion of held-out episodes receives at least one justified category? |
| Distinctness | Are categories meaningfully different rather than renamed duplicates? |
| Interpretability | Can independent software-engineering reviewers understand and apply the category? |
| Assignment reliability | Do reviewers agree with document-to-category assignments? |
| Stability | Do repeated seeds, samples, or equivalent prompts produce similar categories? |
| Traceability | Can every category and assignment be traced to episode evidence? |
| Novelty/usefulness | Does the taxonomy reveal actionable risk patterns beyond the existing four labels? |
| Efficiency | Runtime, hardware, API tokens, monetary cost, and manual effort |

Do not choose a winner using coherence alone. Research shows that automatic coherence can disagree with human interpretability. Use blinded human topic rating, word/topic intrusion or comparable evidence-based review, held-out coverage, stability, and qualitative error analysis alongside automated metrics.

### 13.9 Recommended experiment order

1. Complete a small reviewed pilot and run BERTopic end to end.
2. Add LLM-based names and definitions to the frozen BERTopic clusters.
3. Run TopicGPT or LLooM on the same reviewed discovery subset to establish the LLM workflow and cost.
4. Run LLM-ITL after the preprocessing, vocabulary, training, and compute requirements are fixed.
5. Scale all methods to the same frozen accepted corpus.
6. Compare them on the untouched held-out split using the shared evaluation dimensions above.

---

## Section 14 — Validation and quality assurance

### 14.1 Current result

The current validation status is `passed_with_review_gate` with 28 of 28 automated checks passing.

### 14.2 What was checked

- Required directories and outputs exist.
- Link IDs and episode IDs are unique.
- Pilot size is exactly 100.
- Pilot rows come from 100 distinct episodes.
- Pending documents reconcile with episode counts.
- Split rows reconcile with episode counts.
- Every episode link ID exists in the link table.
- Every episode has at least one merged fixing PR candidate.
- Existing taxonomy-label fields are absent from episode text.
- Related groups do not cross splits.
- Shared fixing commits do not cross splits.
- Configured Jira identifiers are masked in `model_text`.
- Signature metadata is removed from `model_text`.
- Raw Jira, PR, and SZZ snapshots reconcile with manifest counts.
- Link, episode, and manifest JSON Schemas pass.
- Manifest file hashes and `SHA256SUMS` match generated files.
- Review states are correctly gated: eligible links are pending and ineligible links are not applicable.

### 14.3 Interpreting the result correctly

`passed_with_review_gate` means:

- The package is structurally valid.
- Cross-file identities and counts reconcile.
- Cleaning and split leakage checks passed.
- Human relationship review is still incomplete.

It does not mean that all 23,235 eligible relationships have been proven correct.

### 14.4 Research-backed validity assessment

Dataset validity is not one yes/no property. The current version has different answers for different validity dimensions:

| Validity dimension | Current assessment | Evidence and remaining work |
|---|---|---|
| Structural/file validity | **Pass** | Schemas, IDs, counts, references, hashes, cleaning checks, and group-safe splits passed 28/28 automated checks |
| Provenance validity | **Good but incomplete** | Source database, collection, link evidence, snapshots, versions, and hashes are recorded; full Mongo exports are not inside the package |
| Construct validity | **Reasonable candidate design** | Jira problem + fixing-PR repair text matches the intended “observed defect risk” construct, but it does not represent every kind of PR risk |
| Jira issue-label validity | **Not established automatically** | Herzig et al. found substantial bug-report misclassification; the dataset therefore needs contextual review rather than trusting `Bug` alone |
| Jira–PR link validity | **Pending** | Key and commit matches are candidates. Research by Bird et al. and Bachmann et al. shows missing and biased bug-fix links; 23,235 eligible links remain unreviewed |
| SZZ inducing-link validity | **Supporting evidence only** | SZZ variants can disagree and require a reliable oracle; candidate inducing commits are not treated as ground truth |
| Internal validity for method comparison | **Strong design after review** | Shared accepted documents and group-safe splits support fair comparison, provided held-out data is not used for generation or tuning |
| External validity | **Limited** | The packaged corpus covers six Apache projects and only detectable, resolved, issue-linked merged fixes |
| Temporal validity | **Snapshot-specific** | Results describe the 25 November 2026 snapshot; later WildFly/Hibernate restores are not in this version |
| Taxonomy-output validity | **Not yet assessed** | It requires repeated runs, evidence-backed human evaluation, held-out coverage, assignment reliability, and error analysis |

### 14.5 Final verdict

The dataset is suitable for:

- Testing the extraction and modeling pipeline.
- Performing the human-link review.
- Running explicitly provisional topic-model experiments.
- Reproducible comparison work after accepted links are rebuilt and frozen.

The dataset is not yet suitable for:

- Claiming 23,235 verified Jira–PR fixing relationships.
- Calling the current episodes gold-standard or ground truth.
- Reporting a final risk taxonomy without human evaluation.
- Generalizing directly to all repositories, organizations, languages, or all forms of PR risk.

The validity gate is therefore **human review and adjudication**, followed by rebuilding and freezing `v1.0.0`; it is not another automated schema check.

---

## Section 15 — Reproducing the dataset

Generate into a temporary directory rather than the Git working tree. The following example copies only the lightweight configuration and scripts, then builds the dataset beside them:

```powershell
$stage = Join-Path $env:TEMP "prrt-20261125-v0.2.0"
New-Item -ItemType Directory -Force "$stage\Risk Taxonomy" | Out-Null
Copy-Item ".\Risk Taxonomy\config" "$stage\Risk Taxonomy\config" -Recurse
Copy-Item ".\Risk Taxonomy\scripts" "$stage\Risk Taxonomy\scripts" -Recurse
Set-Location $stage
mongosh "mongodb://127.0.0.1:27017/" --quiet ".\Risk Taxonomy\scripts\build_dataset.mongosh.js"
node ".\Risk Taxonomy\scripts\prepare_full_link_review.mjs"
node ".\Risk Taxonomy\scripts\validate_dataset.mjs"
```

Run validation a second time only if a generated report was deliberately edited after the first validation, so the refreshed manifest and checksum files can themselves be rechecked. Package and upload the validated output, then remove the temporary directory. Do not copy generated `data`, `raw`, `review/candidates`, `reports`, `method_inputs`, or `outputs` directories into Git.

### 15.1 Reproducibility controls

- Snapshot date: `2026-11-25`.
- Sampling seed: `prrt-20261125-seed-01`.
- Schema version: `1.0.0`.
- Link rule: `link-rules-1.0.0`.
- Cleaning policy: `text-cleaning-1.0.0`.
- Split rule: `grouped-hash-split-1.0.0`.
- File hashes: `dataset_manifest.json` and `SHA256SUMS`.

If a rule, source snapshot, review decision, or cleaning policy changes, create a new version instead of silently overwriting a cited frozen dataset.

---

## Section 16 — Limitations and threats to validity

### 16.1 Source coverage

- Beam, Camel, Flink, Hadoop, HBase, and Kafka sources are available in the refreshed snapshot.
- All six packaged projects are large Apache open-source systems. Organization, governance, tracker conventions, review practice, and technical domain are correlated, so six projects do not equal six independent populations.
- Availability does not prove complete historical coverage. Use the recorded date ranges, merge coverage, missingness, and collection warnings when interpreting results.
- Project contributions remain uneven: Hadoop contributes 481 provisional episodes while Flink contributes 3,353.
- Five PR-before-issue temporal anomalies were flagged for human inspection rather than silently corrected.
- Hibernate and WildFly are present in local MongoDB only after the published snapshot. They require a new version and cannot be used to retroactively broaden the external-validity claim for `v0.2.0`.

### 16.2 Linkage bias

Developers do not use Jira keys or fixing language consistently. Some real fixes will be missed, while incidental references can create false links. Research on bug-fix datasets shows that linked subsets may be systematically biased.

This creates two errors:

- **False negatives:** genuine fixes without a detectable Jira key or commit link are absent.
- **False positives:** PRs that only mention, depend on, duplicate, or discuss an issue may be mistaken for fixes.

Consequently, topic prevalence means “prevalence among retained detectable episodes,” not prevalence among all real defects.

### 16.3 Issue classification

Issue types and resolutions can be wrong or project-specific. Automated workflow filtering reduces noise but cannot replace human inspection.

Resolved and fixed records also create survivorship bias: unresolved, abandoned, confidential, quickly reverted, or never-reported risks are not represented in the same way.

### 16.4 PR commit completeness

The underlying PR collection requests up to 100 commits. Larger PR commit lists may be truncated. Squash merges and rebases can also prevent SHA matches. Truncation warnings are retained.

### 16.5 SZZ limitations

SZZ depends on a correct fixing relationship and may misidentify the earlier inducing change because of refactoring, line movement, tangled changes, incomplete history, or incorrect issue–fix links. Candidate inducing commits are therefore optional provenance.

Different SZZ variants can return different inducing commits. A reliable inducing-change study needs its own validated oracle; the current taxonomy does not gain validity merely because an SZZ row exists.

### 16.6 Text availability

Some PR bodies and Jira descriptions are missing. A strong title and fixing commit can still make a link reviewable, but sparse text may be inadequate for taxonomy discovery.

### 16.7 Defect-focused scope

The corpus is most defensible as evidence about observed defect-related risks. It should not be presented as a complete taxonomy of security, maintainability, process, architectural, or product risks without additional coverage samples.

The use of merged fixing PRs also means the documents describe risks retrospectively, after a failure is known. This is appropriate for discovery, but the resulting text must not be used as a future PR-prediction feature.

### 16.8 Human and LLM review bias

Reviewers may disagree about whether a PR truly fixes an issue or whether two problems are separable. Use written criteria, independent double review, adjudication, and agreement reporting. AI recommendations can accelerate inspection but must not be reported as human ground truth.

### 16.9 Topic-model instability

Topic and concept methods can change with model versions, random seeds, prompts, sampling, embeddings, and topic-merging decisions. Record every configuration and use the frozen splits for fair comparison.

Automatic coherence alone is insufficient. Human studies show that better likelihood or coherence does not necessarily mean more interpretable topics, especially for neural models.

### 16.10 Project imbalance and dominant vocabulary

Large projects contribute more episodes and may dominate learned topics. Project-specific components, APIs, and templates can be mistaken for general risk categories. Report both micro-averaged results over episodes and macro/project-level results, inspect project concentration per topic, and run a sensitivity analysis with project-balanced sampling or weighting.

### 16.11 Missing evidence modalities

The core text omits code diffs, review discussion, Jira comments, CI failures, logs, and test results. This keeps coverage more consistent and the cross-method input simpler, but it can hide the actual technical cause. Treat these as separately versioned enrichment experiments rather than silently adding them to only one method.

### 16.12 Long-document and cleaning effects

Concatenating several PRs can create long episodes. Truncation by an embedding or LLM context window can favor the Jira beginning and omit later repair details. Every method must record truncation and use a common section-aware policy. Identifier masking and boilerplate removal reduce leakage, but aggressive cleaning may remove meaningful version, component, or API information; compare cleaned text against the original fields during audit.

### 16.13 LLM-specific validity risks

LLM methods may hallucinate names, criteria, or assignments; depend on proprietary model revisions; and vary with prompt, order, sampling, and temperature. Evidence spans, prompts, exact model identifiers, run dates, costs, retries, and human edits must be saved. An LLM should assist interpretation, not serve as the only judge of its own taxonomy.

### 16.14 Review feasibility and reviewer bias

Reviewing 23,235 relationships is expensive. A rushed single-reviewer process may replace automated noise with human inconsistency. Define the protocol before seeing method results, train reviewers on a pilot, independently double-review a defensible subset, adjudicate disagreements and every unclear case, report agreement, and keep reviewer decisions separate from automated recommendations.

If resources permit only a sample review, report the corpus as a **sample-validated candidate dataset**, estimate precision with uncertainty, and do not call all remaining links ground truth.

---

## Section 17 — Research references

The following papers directly support the dataset and taxonomy decisions described above.

1. Jacek Śliwerski, Thomas Zimmermann, and Andreas Zeller. **When Do Changes Induce Fixes?** MSR 2005. Introduces the bug-report → fixing-change → earlier inducing-change logic associated with SZZ. [Paper page and PDF](https://www.st.cs.uni-saarland.de/papers/msr2005/). DOI: `10.1145/1083142.1083147`.

2. Christian Bird, Adrian Bachmann, Eirik Aune, John Duffy, Abraham Bernstein, Vladimir Filkov, and Premkumar Devanbu. **Fair and Balanced? Bias in Bug-Fix Datasets.** ESEC/FSE 2009. Shows that recorded bug-fix links can form a systematically biased sample. [Author manuscript](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/bird2009fbb.pdf). DOI: `10.1145/1595696.1595716`.

3. Adrian Bachmann, Christian Bird, Foyzur Rahman, Premkumar Devanbu, and Abraham Bernstein. **The Missing Links: Bugs and Bug-fix Commits.** FSE 2010. Demonstrates missing and unreliable links and motivates manual ground-truth annotation. [Author manuscript](https://cabird.com/pdfs/bachmann2010mlb.pdf). DOI: `10.1145/1882291.1882308`.

4. Kim Herzig, Sascha Just, and Andreas Zeller. **It's Not a Bug, It's a Feature: How Misclassification Impacts Bug Prediction.** ICSE 2013. Demonstrates substantial issue-report misclassification and motivates manual validation. [Author manuscript](https://www.st.cs.uni-saarland.de/publications/files/herzig-icse-2013.pdf). DOI: `10.1109/ICSE.2013.6606585`.

5. Georgios Gousios, Martin Pinzger, and Arie van Deursen. **An Exploratory Study of the Pull-based Software Development Model.** ICSE 2014. Establishes PRs as rich workflow and review artifacts in pull-based development. [Publication page](https://research.tudelft.nl/en/publications/an-exploratory-study-of-the-pull-based-software-development-model/). DOI: `10.1145/2568225.2568260`.

6. Yasutaka Kamei et al. **A Large-Scale Empirical Study of Just-in-Time Quality Assurance.** IEEE TSE 2013. Shows how change-level metrics available around check-in can be used for later risk prediction, supporting the separation between taxonomy evidence and prediction-time inputs. [Author manuscript](https://das.encs.concordia.ca/pdf/Kamei_TSE2013.pdf). DOI: `10.1109/TSE.2012.70`.

7. Maarten Grootendorst. **BERTopic: Neural Topic Modeling with a Class-based TF-IDF Procedure.** 2022. Describes transformer document embeddings, clustering, and class-based TF-IDF topic representation. [Paper](https://arxiv.org/abs/2203.05794).

8. Xiaohao Yang et al. **Neural Topic Modeling with Large Language Models in the Loop.** ACL 2025. Describes LLM-ITL, combining neural topic modeling with LLM-based topic refinement. [ACL Anthology](https://aclanthology.org/2025.acl-long.70/).

9. Michelle S. Lam, Janice Teoh, James A. Landay, Jeffrey Heer, and Michael S. Bernstein. **Concept Induction: Analyzing Unstructured Text with High-Level Concepts Using LLooM.** CHI 2024. Describes iterative LLM-based concept generation and scoring with explicit, interpretable concepts. [ACM publication](https://doi.org/10.1145/3613904.3642830).

10. Chau Minh Pham, Alexander Hoyle, Simeng Sun, Philip Resnik, and Mohit Iyyer. **TopicGPT: A Prompt-based Topic Modeling Framework.** NAACL 2024. Describes iterative LLM topic generation and document assignment with supporting evidence. [ACL Anthology PDF](https://aclanthology.org/2024.naacl-long.164.pdf).

11. Giovanni Rosa, Luca Pascarella, Simone Scalabrino, Rosalia Tufano, Gabriele Bavota, Michele Lanza, and Rocco Oliveto. **Evaluating SZZ Implementations Through a Developer-Informed Oracle.** ICSE 2021. Shows why SZZ variants require evaluation against a reliable oracle rather than being treated as automatic ground truth. [IEEE publication](https://doi.org/10.1109/ICSE43902.2021.00049). [Open manuscript](https://arxiv.org/abs/2102.03300).

12. Jonathan Chang, Jordan Boyd-Graber, Sean Gerrish, Chong Wang, and David M. Blei. **Reading Tea Leaves: How Humans Interpret Topic Models.** NeurIPS 2009. Demonstrates that predictive likelihood and human interpretability can disagree and motivates human topic and document-assignment evaluation. [NeurIPS paper](https://papers.nips.cc/paper/2009/hash/f92586a25bb3145facd64ab20fd554ff-Abstract.html).

13. Alexander Hoyle, Pranav Goel, Andrew Hian-Cheong, Denis Peskov, Jordan Boyd-Graber, and Philip Resnik. **Is Automated Topic Model Evaluation Broken? The Incoherence of Coherence.** NeurIPS 2021. Shows that automatic coherence can select a winner when human evaluation does not, motivating multi-dimensional and human evaluation. [NeurIPS paper](https://proceedings.neurips.cc/paper/2021/hash/0f83556a305d789b1d71815e8ea4f4b0-Abstract.html).

---

## Final operational summary

The automated six-project dataset preparation is complete and reproducible. The canonical candidate corpus contains 13,410 issue-level episodes derived from 23,235 review-eligible Jira–PR relationships. All 28 integrity checks pass. WildFly and Hibernate are now available in local MongoDB but are not part of this published dataset version.

The next required research action is human link review. After every eligible relationship is accepted or rejected, the accepted episodes must be rebuilt and frozen as a new version before any taxonomy method receives the documents.

For the taxonomy itself, the required semantic evidence is **Jira problem text plus accepted fixing-PR text**. SZZ, commits, workflow fields, groups, hashes, and splits are supporting evidence and provenance. For later PR-risk prediction, use only information available at the chosen prediction time and keep future Jira/fix evidence out of model inputs.

The research-backed verdict is therefore: **valid candidate corpus, not yet final ground truth**. Its strongest properties are traceability, reproducibility, explicit exclusions, shared cross-method inputs, and group-safe splits. Its main weaknesses are pending link review, issue/link/SZZ noise, defect-only observability, Apache-project concentration, uneven project contributions, missing modalities, and topic/LLM instability.
