# PR Risk Taxonomy — Complete New-Chat Handoff

Last updated: 7 December 2026 (Asia/Colombo)

## 1. Purpose of this file

This file is a self-contained handoff for continuing the PR-risk-taxonomy work in a new chat. It summarizes the project goal, dataset design, data locations, research decisions, implemented methods, completed runs, unresolved validity work, exact commands, and safe next actions.

Suggested first message in the new chat:

> Read `Risk Taxonomy/NEW_CHAT_CONTEXT.md` completely before acting. Continue the risk-taxonomy work from its current state. Preserve existing outputs and unrelated working-tree changes. Do not expose or overwrite API credentials. Treat the current dataset and method results as provisional because Jira–PR links are still pending human review.

## 2. Project and scope

- Project root: `C:\My_Works\FYP\PR_Risk_Prediction_Main`
- Taxonomy workspace: `C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy`
- The risk-taxonomy work is deliberately isolated from the main PR-risk-prediction pipeline.
- Generated datasets and large method outputs must not be committed to Git.
- The taxonomy discovers risk concepts from historical defect-repair evidence. The later prediction model is a separate downstream task and must use only information available at its declared prediction time.

The overall FYP concerns explainable pull-request risk prediction. The broader project includes active learning for efficient labeling and counterfactual explanations that recommend minimal changes to reduce predicted risk. This handoff focuses on the risk-taxonomy discovery work.

## 3. Central research decision

### 3.1 Unit of analysis: an episode

An **episode** is one issue-level defect-repair case:

```text
one Jira defect issue
+ one or more accepted fixing pull requests
+ optional supporting commits/SZZ evidence and provenance
```

One episode can contain multiple fixing PRs because one issue can require several related changes. The episode keeps the issue as the semantic anchor instead of duplicating the same Jira narrative once per PR.

### 3.2 What text should drive taxonomy discovery

The primary semantic document is:

```text
Jira problem evidence + accepted fixing-PR repair evidence
```

Why:

- Jira describes the failure, symptom, impact, trigger, and context.
- Fixing PRs describe the repair mechanism and affected technical area.
- Together they support risk-mechanism discovery better than either source alone.

Defect-inducing PRs, SZZ results, commits, timestamps, hashes, grouping fields, and workflow metadata are retained for evidence, traceability, auditing, and later validation. They are not the main natural-language taxonomy document.

### 3.3 Fixing PR is not the same as non-buggy PR

A PR can repair one defect and later be identified as inducing another defect. Therefore a fixing PR in the taxonomy may also appear in a buggy-PR collection. This is not a contradiction:

- `fixing PR` is the PR's role relative to a particular Jira defect;
- `buggy/non-buggy` is a separate prediction label derived under another procedure.

Buggy/non-buggy labels must not determine whether a PR can supply repair evidence for taxonomy discovery.

### 3.4 What the current corpus represents

The corpus contains detectable Jira-linked defect-repair cases, not every PR and not every real defect. It therefore cannot be used to estimate the prevalence of all PR risks in the repositories without qualification.

## 4. Source repositories and MongoDB history

The published taxonomy dataset version uses six Apache repositories/databases:

| Project | Repository | MongoDB database |
|---|---|---|
| Beam | `apache/beam` | `prrisk_beam` |
| Camel | `apache/camel` | `prrisk_camel` |
| Flink | `apache/flink` | `prrisk_flink` |
| Hadoop | `apache/hadoop` | `prrisk_hadoop` |
| HBase | `apache/hbase` | `prrisk_hbase` |
| Kafka | `apache/kafka` | `prrisk_kafka` |

MongoDB dumps for these six databases were created on the server as separate gzip archives under approximately:

```text
~/mongo_exports/20261124/
```

The visible files included `prrisk_beam.archive.gz`, `prrisk_camel.archive.gz`, `prrisk_flink.archive.gz`, `prrisk_hadoop.archive.gz`, `prrisk_hbase.archive.gz`, and `prrisk_kafka.archive.gz`, plus checksums.

Hibernate ORM and WildFly were restored into local MongoDB later. Their raw PR counts are included in the coverage report, but they were restored after dataset `v0.2.0` was created and are **not included** in the 13,410 published candidate episodes. Their zero taxonomy count means “not run in this version,” not “no relevant episodes exist.” A future dataset version must explicitly rerun construction if they are to be included.

## 5. Dataset versions, locations, and archives

### 5.1 Canonical candidate version

- Dataset version: `prrt-20261125-v0.2.0`
- Source snapshot date: 25 November 2026
- Planned reviewed version: `prrt-20261125-v1.0.0`
- Split seed: `prrt-20261125-seed-01`
- Split ratios: discovery 70%, development 15%, held-out evaluation 15%

### 5.2 Google Drive location

Drive folder supplied by the user:

```text
https://drive.google.com/drive/folders/1PiBacrb6F9b4UzMHYR-YbZ_L5PhJumNx
```

Intended hierarchy:

```text
[FYP] - PR-Risk-Prediction / Results / Taxonomy Dataset
```

The cleaned result folder was intentionally reduced to the important files. The two principal archives are:

| Archive | Purpose |
|---|---|
| `prrt-20261125-v0.2.0-core.zip` | Actual usable dataset: episodes, links/review files, exclusions, splits, manifest, validation reports, configuration, schemas, and scripts |
| `prrt-20261125-v0.2.0-raw-snapshot.zip` | Source/audit snapshot used to reproduce or investigate dataset construction |

`ARCHIVE_SHA256SUMS.txt` verifies archive integrity. Redundant standalone copies and internal README files were removed from the Drive result folder/archives to keep it clean. The core ZIP remains the actual dataset.

### 5.3 Current local external dataset

The analysis-ready dataset used by all implemented methods is outside Git:

```text
C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv
```

Equivalent JSONL also exists:

```text
C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.jsonl
```

Important checksums observed in completed runs:

- CSV SHA-256: `57469e1753135dbab72c26d622e043136bbbc4e0196a314779b6d4922740e8fb`
- JSONL SHA-256: `a079e4c008a7f5aa8ce62419864adcfc1367c85f312178475fcc7fef9269b6ce`

CSV and JSONL contain equivalent episode content but naturally have different file hashes.

### 5.4 Why the analysis-ready copy exists

The original `model_text` contained Jira/PR templates, logs, stack traces, generated output, URLs, identifiers, and boilerplate that distorted topic words. A reproducible cleaning process created `analysis_text` while preserving the original fields.

Current cleaning policy:

- policy version: `analysis-text-v2.0.0`;
- keeps meaningful problem and repair prose;
- preserves negation;
- removes templates, long logs, stack traces, markup, generated/test noise, URLs, and low-value identifiers;
- records a per-episode cleaning log and source/output checksums;
- methods prefer `analysis_text` and derive it in memory only as a fallback.

Relevant files:

- `Risk Taxonomy/methods/common/text_cleaning.py`
- `Risk Taxonomy/methods/common/CLEANING_POLICY.md`
- `Risk Taxonomy/scripts/add_analysis_text.py`
- `Risk Taxonomy/scripts/jsonl_to_csv.py`

## 6. Dataset counts and repository coverage

### 6.1 Published six-project candidate corpus

| Measurement | Count |
|---|---:|
| Raw PRs | 135,670 |
| Merged PRs | 88,632 |
| Buggy-labeled PRs | 14,417 |
| Non-buggy-labeled PRs | 48,301 |
| Unlabeled merged PRs | 25,914 |
| Detected Jira–PR relationships | 101,885 |
| Review-eligible Jira–PR relationships | 23,235 |
| Distinct candidate fixing PRs used | 20,797 |
| Provisional issue-level episodes | 13,410 |
| Strong eligible relationships | 16,700 |
| Contextual eligible relationships | 6,535 |
| Human-accepted relationships | 0 |

### 6.2 Episodes by repository

| Repository | Episodes | Distinct fixing PRs used |
|---|---:|---:|
| Beam | 2,280 | 2,878 |
| Camel | 3,143 | 6,643 |
| Flink | 3,353 | 5,079 |
| Hadoop | 481 | 609 |
| HBase | 1,570 | 2,434 |
| Kafka | 2,583 | 3,154 |
| **Total** | **13,410** | **20,797** |

### 6.3 Current split counts seen by the shared method loader

Discovery contains 9,621 provisional episodes:

| Project | Discovery episodes |
|---|---:|
| Beam | 1,570 |
| Camel | 2,440 |
| Flink | 2,314 |
| Hadoop | 342 |
| HBase | 1,129 |
| Kafka | 1,826 |

Development contains 1,900 episodes. The remaining episodes form the held-out split. Related episodes are grouped so shared PR/commit evidence does not cross partitions.

### 6.4 Critical validity status

The dataset passes structural, schema, reference, cleaning, checksum, and group-safe split checks. The automated preparation reported 28/28 integrity checks passing.

However, all 23,235 eligible relationships are still pending human review. Therefore:

> The dataset is a valid, reproducible **candidate corpus**, not final ground truth.

`--allow-pending-review` is only an explicit engineering-test override. Final research claims require accepted/rejected link decisions, rebuilding episodes from accepted links, and freezing a new immutable reviewed version.

## 7. Important dataset files

Within the core archive:

- `episodes.jsonl`: canonical issue-level episodes.
- Jira–PR link/review files: detected relationships, confidence/evidence, and review status.
- `splits.csv`: group-safe split membership.
- exclusions: automatically excluded and out-of-scope relationships with reasons.
- manifest/checksums: version, counts, rules, and hashes.
- validation reports: integrity and quality results.
- configuration and JSON Schemas.
- reproducible build/validation scripts.

Repository documentation in Git:

- `Risk Taxonomy/DATASET_PREPARATION.md`: complete dataset rationale, creation process, validity, files, research references, and method guidance.
- `Risk Taxonomy/REPOSITORY_PR_COVERAGE_REPORT.md`: raw/merged/buggy/non-buggy/taxonomy-use counts by repository.
- `Risk Taxonomy/methods/README.md`: shared instructions for the four discovery methods.

## 8. Four implemented taxonomy methods

Each method is isolated under `Risk Taxonomy/methods/<method>/` and uses the same shared loader and cleaned episode text.

### 8.1 BERTopic + Gemini

Folder:

```text
Risk Taxonomy/methods/bertopic
```

Process:

1. Embed cleaned problem and repair sections separately.
2. Average both embeddings equally.
3. Reduce dimensions with UMAP.
4. Cluster with HDBSCAN.
5. Extract topic terms with c-TF-IDF.
6. Send terms and representative episodes to Gemini for readable labels.

Gemini labels clusters; it does not create or change the clusters.

Completed runs:

| Output folder | Scope | Status |
|---|---|---|
| `20261201T141310Z_fit_discovery` | 500 discovery episodes | Successful pilot; 5 topics labeled |
| `20261201T141858Z_fit_discovery` | All 9,621 discovery episodes | Successful full provisional run; 100 topics requested, 98 Gemini labels, 2 fallbacks |

The full result currently has far more topics than the intended 4–6 final prediction labels. It is a candidate fine-grained taxonomy, not the final reduced label set.

Key outputs:

- `llm_topic_report.html`
- `llm_topic_labels.csv/json`
- `assignments.csv`
- `topics.csv`
- `topic_terms.json`
- `representative_episode_ids.json`
- `model/`
- `run_metadata.json`

Run command:

```powershell
cd "C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy\methods\bertopic"
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
.\run.ps1 --input $DATASET --mode fit --split discovery --max-docs 0 --allow-pending-review
```

### 8.2 TopicGPT with Gemini

Folder:

```text
Risk Taxonomy/methods/topicgpt
```

Implemented stages:

1. Generate topics incrementally in document order.
2. Refine only validated duplicates/near-duplicates.
3. Assign frozen topics with exact evidence quotations.
4. Correct invalid labels or quotations.

Three broad starter examples are supplied: Security Risk, Performance Risk, and Maintainability Risk. They demonstrate format/granularity and do not prevent new topics. Broad “Bug Risk” is intentionally omitted because it can absorb almost all episodes.

Main completed engineering run:

```text
Risk Taxonomy/methods/topicgpt/outputs/20261201T160520Z_discover_discovery
```

Observed metadata:

- generation episodes: 100;
- assignment episodes: 200;
- starter topics: 3;
- final candidate topics: 39;
- API requests: 322;
- final assignment rows: 100;
- documents without a topic: 101;
- documents still invalid after correction: 9.

This is a provisional pilot and shows that TopicGPT needs prompt/rate/error/coverage tuning before it can support a final taxonomy.

Main command:

```powershell
cd "C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy\methods\topicgpt"
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
.\run.ps1 --input $DATASET --mode discover --split discovery --generation-max-docs 100 --assignment-max-docs 200 --generation-model gemini-3.5-flash-lite --assignment-model gemini-3.5-flash-lite --allow-pending-review
```

### 8.3 LLooM with Gemini

Folder:

```text
Risk Taxonomy/methods/lloom
```

Research workflow remains:

```text
Distill → Cluster → Synthesize → Select → Score
```

The official `text_lloom==0.8.2.1` package is used. A custom provider adapter calls Gemini through Google's OpenAI-compatible chat and embedding endpoints. Provider substitution changes the model backend but retains LLooM's operators.

Implemented Gemini defaults:

- distill/score: `gemini-3.5-flash-lite`;
- synthesis: `gemini-3.8-flash`;
- embeddings: `gemini-embedding-001`;
- selected concepts: at most 5;
- positive match threshold: 1.0;
- pacing: 10 requests/minute by default;
- HTTP 429 responses: automatic retry using server delay/backoff.

Windows/package fixes already implemented:

- Python 3.11 setup checks now stop cleanly.
- Windows UTF-8 mode is enabled in `run.ps1`.
- missing `PyYAML` and NLTK `punkt_tab` setup were added.
- LLooM's unnecessary repeated NLTK download attempt is bypassed after the resource is installed.
- saved workbench model clients are rehydrated before scoring development/held-out data.

LLooM output status:

| Output folder | Status |
|---|---|
| `20261205T181609Z_discover_discovery` | Successful small Gemini run before explicit pacing metadata: 15 generated, 5 selected, 12 matched, 2 invalid evidence quotes |
| `20261206T054814Z_discover_discovery` | Incomplete rate-limited attempt; contains manifests only; do not use |
| `20261206T071031Z_discover_discovery` | Successful throttled run: 18 generated, 5 selected, 15 matched, 1 invalid evidence quote, about 396 seconds |

Current recommended small-run command:

```powershell
cd "C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy\methods\lloom"
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
.\run.ps1 --input $DATASET --provider gemini --gemini-requests-per-minute 10 --mode discover --generation-max-docs 20 --score-max-docs 30 --max-concepts 5 --batch-size 5 --allow-pending-review
```

Latest successful report:

```text
Risk Taxonomy/methods/lloom/outputs/20261206T071031Z_discover_discovery/lloom_report.html
```

The root `.env` contains a Gemini key. Never print, paste, commit, or copy its value into documentation. A new key in the same Google project shares the same project quota.

### 8.4 LLM-ITL

Folder:

```text
Risk Taxonomy/methods/llm_itl
```

Research workflow:

1. Convert discovery episodes to Bag-of-Words documents.
2. Warm up an NVDM neural topic model using reconstruction and KL-divergence losses.
3. Extract top-weighted topic words.
4. Ask a local instruction LLM for topic labels/refined words.
5. Use confidence-weighted Optimal Transport to align NTM and LLM suggestions.
6. Continue training with NTM loss plus refinement loss.

The adapter uses the authors' official LLM-ITL repository/training code and defaults to five topics. It adds reproducible dataset conversion, manifests, logs, parsed CSV, and HTML reports.

Requirements:

- Linux CUDA server;
- Python 3.9 environment for the official code;
- CUDA-enabled PyTorch;
- local Hugging Face instruction model (default Llama 3 8B);
- Hugging Face access/token if the model is gated;
- no OpenAI/Gemini API key.

Completed local work:

```text
Risk Taxonomy/methods/llm_itl/outputs/20261205T160142Z_prepare
```

This was **prepare-only**, not training:

- 100 sampled discovery documents;
- 20 sampled development documents;
- 525 vocabulary terms;
- train matrix `100 × 525`;
- test matrix `20 × 525`;
- five configured topics.

No actual LLM-ITL CUDA training has been completed yet.

Important limitation: the authors' released NVDM trainer reads `bow_train` and `voc`; it does not consume `bow_test` or calculate an official held-out score. The prepared development/held-out matrices are for a separately declared validation procedure.

Server pilot command:

```bash
cd ~/FYP_PR_Risk/PR_Risk_Main/'Risk Taxonomy'/methods/llm_itl
bash setup.sh
DATASET="$HOME/taxonomy_data/episodes.csv"
tmux new -s llm_itl
bash run.sh --input "$DATASET" --max-train-docs 500 --max-test-docs 100 --topics 5 --epochs 10 --llm-steps 3 --batch-size 100 --inference-batch-size 2 --llm "meta-llama/Meta-Llama-3-8B-Instruct" --llm-itl --allow-pending-review
```

## 9. API keys and credentials

- Real keys belong only in the ignored project-root `.env` or operating-system environment.
- `.env.example` must contain placeholders only.
- Never paste keys into chat, source code, prompts, screenshots, reports, or commits.
- BERTopic, TopicGPT, and LLooM currently use `GEMINI_API_KEY`.
- LLM-ITL uses a local Hugging Face model and may need Hugging Face authentication, not Gemini.
- Gemini free-tier rate limits are project/model quotas. Creating another key in the same project does not increase quota.

## 10. Why methods can produce many topics and how to reach 4–6 labels

The four discovery methods can produce many fine-grained candidate topics. The prediction system, however, needs a practical taxonomy of approximately 4–6 labels.

It is methodologically acceptable to target 4–6 final categories if the rule is declared before held-out evaluation and supported by evidence. Do not simply delete topics after looking at held-out results.

Recommended process:

1. Treat method outputs as fine-grained candidate mechanisms.
2. Use discovery/development evidence to merge semantically related candidates into 4–6 higher-level risks.
3. Preserve a mapping from every child topic to its parent risk category.
4. Retain definitions, inclusion/exclusion rules, representative episode IDs, and evidence quotes.
5. Measure coverage and ambiguity before freezing.
6. Freeze labels, prompts, merge rules, and thresholds.
7. Apply the frozen taxonomy once to held-out episodes.

For direct comparability:

- LLooM already selects at most 5 concepts.
- LLM-ITL is configured for 5 topics.
- BERTopic requires evidence-backed topic reduction/hierarchical mapping.
- TopicGPT requires validated merging or prompting toward a bounded parent taxonomy.

## 11. Validation plan

Automatic topic coherence alone is insufficient. Use a combined validation design:

| Dimension | Question |
|---|---|
| Evidence validity | Does each label/definition match its supporting Jira–PR episodes? |
| Coverage | What proportion of frozen held-out episodes receives a justified label? |
| Distinctness | Are categories separable rather than synonyms? |
| Interpretability | Can developers understand and apply them consistently? |
| Stability | Do labels recur across seeds, samples, ordering, and model versions? |
| Assignment reliability | Do independent reviewers agree? |
| Project balance | Is a topic general or dominated by one repository/component? |
| Traceability | Can every label and assignment be traced to episode evidence? |
| Method agreement | Where do the four methods converge/diverge? |
| Practical usefulness | Are 4–6 labels usable in the downstream PR-risk model? |
| Efficiency | Runtime, API calls/tokens, GPU needs, and human editing effort |

Recommended human review:

- two independent reviewers plus adjudication;
- blinded evidence review where practical;
- Cohen's kappa or Krippendorff's alpha for categorical decisions;
- bootstrap confidence intervals for evidence validity and coverage;
- project-stratified error analysis;
- repeated seeds/orderings for stability;
- preserve invalid evidence examples rather than silently discarding them.

## 12. Research papers and primary references already used

Dataset/link validity and software-engineering context are documented in `DATASET_PREPARATION.md`. Core method references:

- BERTopic documentation and LLM representation workflow: <https://maartengr.github.io/BERTopic/getting_started/representation/llm.html>
- TopicGPT, NAACL 2024: <https://aclanthology.org/2024.naacl-long.164/>
- TopicGPT official repository: <https://github.com/chtmp223/topicGPT>
- LLooM, CHI 2024: <https://doi.org/10.1145/3613904.3642830>
- LLooM official repository: <https://github.com/michelle123lam/lloom>
- LLooM guide: <https://stanfordhci.github.io/lloom/about/get-started>
- LLM-ITL, ACL 2025: <https://aclanthology.org/2025.acl-long.70/>
- LLM-ITL official repository: <https://github.com/Xiaohao-Yang/LLM-ITL>
- Gemini OpenAI-compatible API: <https://aistudio.google.com/docs/openai>

## 13. Test status

The shared method test suite currently contains 17 tests covering:

- dataset loading, split/review gates, and deterministic sampling;
- analysis-text cleaning and structured-field fallback;
- Gemini BERTopic labeling outputs;
- TopicGPT generation, refinement, evidence validation, and correction;
- LLooM threshold/evidence validation and Gemini provider defaults;
- LLM-ITL final topic parsing.

Most recent verification result:

```text
Ran 17 tests — OK
```

## 14. Git and filesystem state

The worktree is intentionally dirty. Existing changes must be preserved. Observed status includes:

- modified `.env.example` and `.gitignore`;
- deleted old root taxonomy README/location files and the obsolete `bertopic_test_round/` files;
- new/untracked `DATASET_PREPARATION.md`, `methods/`, presentation assets, and analysis-text/CSV scripts.

Do not run destructive Git commands, reset the worktree, restore the removed BERTopic test folder, or overwrite unrelated user changes.

Large/generated paths are ignored, including:

```text
/Risk Taxonomy/outputs/
/Risk Taxonomy/methods/**/.venv/
/Risk Taxonomy/methods/**/outputs/
/Risk Taxonomy/methods/**/official_repo/
```

The large external dataset must remain outside Git.

## 15. Current state and recommended next actions

### Completed

- Six-repository candidate dataset created and validated structurally.
- Comprehensive dataset/process documentation created.
- Repository coverage report created.
- Analysis-text cleaning pipeline and CSV conversion created.
- Four method implementations created in separate folders.
- BERTopic 500-document and full-discovery provisional runs completed.
- TopicGPT 100/200 provisional engineering run completed.
- LLooM Gemini adapter and a successful throttled 20/30 run completed.
- LLM-ITL dataset preparation verified locally.
- Shared test suite passes 17 tests.

### Not completed

- Human review of 23,235 eligible Jira–PR relationships.
- Rebuilding/finalizing `v1.0.0` from accepted links.
- Inclusion of Hibernate/WildFly in a new taxonomy dataset version.
- LLM-ITL CUDA training.
- Systematic multi-seed comparative experiments across all four methods.
- Evidence-backed reduction and freezing of the final 4–6 categories.
- Development tuning and untouched held-out evaluation.
- Inter-rater reliability and statistical comparison.

### Recommended immediate sequence

1. Inspect the latest successful LLooM report and invalid evidence quote.
2. Decide whether to run a larger LLooM pilot under the 10 RPM quota.
3. Copy/sync the LLM-ITL method and analysis-ready CSV to the CUDA server.
4. Run NVDM baseline first, then the small real LLM-ITL pilot inside `tmux`.
5. Define a common comparison table and human-review rubric before more expensive runs.
6. Run multiple declared seeds/orderings on discovery/development only.
7. Build a traceable 4–6 parent-category mapping from fine-grained candidates.
8. Prioritize human Jira–PR link review; without it, all findings remain provisional.
9. Freeze accepted episodes and taxonomy before held-out evaluation.

## 16. Non-negotiable cautions for the next chat

- Do not call the candidate episodes ground truth.
- Do not use held-out data to generate, rename, merge, or tune topics.
- Do not confuse fixing-role PRs with buggy/non-buggy prediction labels.
- Do not remove SZZ/inducing evidence from the canonical dataset merely because it is not topic-model input; it is provenance and validation evidence.
- Do not copy the dataset, model checkpoints, virtual environments, official repositories, or generated outputs into Git.
- Do not expose `.env` contents or API tokens.
- Do not treat one method's output count as the final label count without evidence-backed reduction.
- Preserve episode IDs, manifests, checksums, model versions, prompts, seeds, and representative evidence for every experiment.

