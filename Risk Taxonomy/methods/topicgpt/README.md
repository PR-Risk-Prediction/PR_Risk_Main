# TopicGPT with Gemini for PR-risk discovery

This folder implements the four core TopicGPT stages in readable Python:

1. **Generate** topics incrementally from an ordered episode sample.
2. **Refine** only clear duplicate or near-duplicate topics.
3. **Assign** the frozen taxonomy to episodes with exact evidence quotations.
4. **Correct** assignments that fail label or quotation validation.

It follows the [TopicGPT NAACL 2024 paper](https://aclanthology.org/2024.naacl-long.164/) and its [official repository](https://github.com/chtmp223/topicGPT), but calls Gemini directly. This avoids the old official Python package's dependency conflict on newer Python and makes validation, prompts, sampling, and outputs visible in this folder.

## The two different samples

Yes, TopicGPT needs initial sampling, but two different ideas must not be confused:

1. **Starter topic examples:** `prompts/seed_topics.md` contains three broad examples from our current taxonomy: Security Risk, Performance Risk, and Maintainability Risk. They tell the LLM the domain and expected format. They are not a complete taxonomy and do not prevent new topics. Bug Risk is deliberately omitted because it is so broad that it could absorb most defect episodes.
2. **Generation document sample:** TopicGPT reads a reproducible, project-aware sample of real discovery episodes one at a time. It reuses a known topic or creates a specific new one. The paper used only two starter topics in its experiments, used 1,000/1,100 sampled documents for its corpora, and observed topic growth approaching a plateau around 600 documents. For this dataset, use 100 documents for an engineering check and about 600 for the first research pilot, then inspect the topic-growth evidence before increasing it.

The assignment sample is independently selected and can overlap the generation sample. It tests how the frozen taxonomy covers episodes; a later frozen-taxonomy run can assign every development or held-out episode. `--seed 42` makes both samples reproducible, and their exact episode IDs are saved in manifests.

## Dataset

Use the analysis-ready CSV outside the repository:

```powershell
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
Test-Path $DATASET
```

The shared loader uses `analysis_text`, selects the requested split, excludes rejected evidence, checks unique episode IDs, and records the source checksum. Your current corpus is pending review, so include `--allow-pending-review`; such runs are provisional rather than final research results.

## API key

Put the real key only in the ignored repository file:

```text
GEMINI_API_KEY=your_real_key
```

The file is `C:\My_Works\FYP\PR_Risk_Prediction_Main\.env`. Do not put a real key in `.env.example`, source code, prompts, or screenshots. Gemini is hosted, so CUDA is not needed.

## 1. Install once

```powershell
cd "C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy\methods\topicgpt"
.\setup.ps1
```

## 2. Low-cost engineering test

This makes approximately 100 generation calls, one refinement call, and 200 assignment calls, plus retries/corrections. It can therefore consume paid quota.

```powershell
.\run.ps1 --input $DATASET --mode discover `
  --split discovery `
  --generation-max-docs 100 `
  --assignment-max-docs 200 `
  --generation-model gemini-3.5-flash-lite `
  --assignment-model gemini-3.5-flash-lite `
  --allow-pending-review
```

For a very small connectivity check, first use `--generation-max-docs 3 --assignment-max-docs 3`. Its topics are not scientifically meaningful.

## 3. Research pilot

After reviewing quota and the small result:

```powershell
.\run.ps1 --input $DATASET --mode discover `
  --split discovery `
  --generation-max-docs 600 `
  --assignment-max-docs 1000 `
  --allow-pending-review
```

The default configuration uses `gemini-3.8-flash` for topic generation/refinement and the cheaper `gemini-3.5-flash-lite` for assignment. Model availability, quota, and pricing depend on your Google AI project. Do not use `--generation-max-docs 0` until you intentionally want one generation request for every discovery episode.

## 4. Inspect results

The final line prints the timestamped result folder. Open the visual report:

```powershell
$RUN = ".\outputs\<timestamp>_discover_discovery"
Invoke-Item "$RUN\topicgpt_report.html"
```

Important files:

| File | Meaning |
|---|---|
| `topics_generated.json/.md` | Starter examples plus topics added in document order |
| `topics_refined.json/.md` | Final taxonomy after validated near-duplicate merges |
| `generation.jsonl` | Every generation decision, evidence quote, model metadata, and validation result |
| `assignments.csv` | Easy-to-read episode-to-topic assignments |
| `assignments_initial.jsonl` | First assignment response and validation errors |
| `assignments_final.jsonl` | Final grounded result after optional correction |
| `topicgpt_report.html` | Topic counts and evidence quotations |
| `generation_manifest.json` | Exact topic-generation episode sample |
| `assignment_manifest.json` | Exact assignment episode sample |
| `run_metadata.json` | Dataset checksum, settings, models, runtime, and token totals |

Review whether each label is a risk mechanism rather than a component, each quotation actually supports its label, related topics remain distinct, and rare topics were not lost during refinement.

## 5. Assign a frozen taxonomy to all development episodes

After manually reviewing and freezing the discovery taxonomy:

```powershell
$TOPICS = ".\outputs\<discovery-run>\topics_refined.json"
.\run.ps1 --input $DATASET --mode assign `
  --split development `
  --topic-file $TOPICS `
  --assignment-max-docs 0 `
  --allow-pending-review
```

`0` means all documents in the selected split. Use development results to improve decision rules. Only after the taxonomy is frozen should the same command be run with `--split held_out_evaluation`; do not rename, merge, or add topics after seeing held-out results.

## Optional switches

- `--skip-refinement` keeps the raw generated topic list.
- `--skip-correction` records invalid assignments without a second LLM call.
- `--seed-topics PATH` supplies another file, but discovery intentionally requires exactly 2–3 examples.
- `--seed N` changes the reproducible project-aware samples and document order.
- `--output-root PATH` keeps result folders outside Git.

TopicGPT is order-sensitive because each document sees topics created by earlier documents. Keep the seed and manifests, and repeat the pilot with several seeds to measure stability rather than treating one ordering as ground truth.
