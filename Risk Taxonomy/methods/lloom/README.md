# LLooM for PR-risk concept discovery

This implementation follows the authors' **Distill → Cluster → Synthesize → Select → Score** process from the [CHI 2024 paper](https://doi.org/10.1145/3613904.3642830), the [official repository](https://github.com/michelle123lam/lloom), and the [official API guide](https://stanfordhci.github.io/lloom/about/get-started). The default adapter uses Gemini's official OpenAI-compatible chat and embedding endpoints; this changes the model provider, not the LLooM operators.

For this comparative study, LLooM automatically selects at most **five concepts** before scoring. This uses the official `select_auto(max_concepts=5)` operation rather than deleting concepts after the run. Concepts may overlap, so one episode can match several risks.

## What the runner does

1. Loads cleaned `analysis_text` from the discovery split.
2. Selects a deterministic project-aware generation sample.
3. Uses the optional seed phrase to focus concept induction on PR risks.
4. Runs LLooM Distill, Cluster, Synthesize and automatic review.
5. Selects at most five concepts with explicit inclusion criteria.
6. Scores a second episode sample against the selected concepts.
7. Validates that returned evidence highlights occur in the original episode.
8. Saves the concepts, scores, evidence, frozen LLooM instance and an HTML report.

The paper uses the strongest score (`1.0`, “Strongly agree”) as a positive match. The runner therefore defaults to `--match-threshold 1.0`.

## Requirements

- Python 3.11
- Internet access
- A Google AI Studio project with Gemini API quota
- `GEMINI_API_KEY` in the ignored repository `.env`
- No CUDA GPU

Add this to `C:\My_Works\FYP\PR_Risk_Prediction_Main\.env`:

```text
GEMINI_API_KEY=your-real-key
```

Do not place the real key in `.env.example`. Running LLooM transmits the selected episode text to the configured provider. The runner automatically prefers Gemini when `GEMINI_API_KEY` is available. Use `--provider openai` only when you intentionally want the original OpenAI models and have `OPENAI_API_KEY`.

## 1. Set the dataset path

```powershell
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
Test-Path $DATASET
```

## 2. Install once

```powershell
cd "C:\My_Works\FYP\PR_Risk_Prediction_Main\Risk Taxonomy\methods\lloom"
.\setup.ps1
```

If setup reports that Python 3.11 is missing, run `py install 3.11`, close and reopen PowerShell, return to this folder, and rerun `.\setup.ps1`.

## 3. Very small API test

This verifies the complete pipeline but is too small for research conclusions:

```powershell
.\run.ps1 --input $DATASET --provider gemini --gemini-requests-per-minute 10 --mode discover --generation-max-docs 20 --score-max-docs 30 --max-concepts 5 --batch-size 5 --allow-pending-review
```

## 4. Comparative-study pilot

```powershell
.\run.ps1 --input $DATASET --provider gemini --gemini-requests-per-minute 10 --mode discover --generation-max-docs 100 --score-max-docs 200 --max-concepts 5 --batch-size 5 --match-threshold 1.0 --allow-pending-review
```

The Gemini defaults are `gemini-3.5-flash-lite` for distillation/scoring, `gemini-3.8-flash` for synthesis, and `gemini-embedding-001` for clustering. Override them with the existing model flags if your Google AI project exposes different names. The runner defaults to 10 requests per minute and automatically retries HTTP 429 responses; this intentionally stays below the observed 15-request free-tier limit. A new key in the same Google project shares that project's quota. Before increasing sample sizes, check quota and usage in the provider dashboard. Scoring usage grows with both the number of episodes and selected concepts.

## 5. Open the latest result

```powershell
$RUN = (Get-ChildItem ".\outputs" -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
Invoke-Item "$RUN\lloom_report.html"
Invoke-Item "$RUN\concepts.json"
Invoke-Item "$RUN\concept_assignments.csv"
```

Result files:

| File | Meaning |
|---|---|
| `concepts.json` | All generated concepts and the five selected concepts |
| `concept_scores.csv` | Raw LLooM score for every evaluated episode/concept pair |
| `concept_assignments.csv` | Thresholded matches, rationales and validated evidence quotes |
| `concept_summary.csv` | Concept definitions, examples and prevalence when export succeeds |
| `lloom_report.html` | Human-readable concepts and matched evidence |
| `lloom_instance.pkl` | Frozen discovery concepts for development/held-out scoring |
| `generation_manifest.json` | Exact discovery episodes used to create concepts |
| `scoring_manifest.json` | Exact episodes used for scoring |
| `run_metadata.json` | Dataset checksum, models, limits, threshold and runtime |

## 6. Score all development episodes with frozen concepts

```powershell
$INSTANCE = "$RUN\lloom_instance.pkl"
.\run.ps1 --input $DATASET --mode score --split development --instance $INSTANCE --score-max-docs 0 --batch-size 5 --match-threshold 1.0 --allow-pending-review
```

`--score-max-docs 0` means every episode in the selected split. Do not generate new concepts in development or held-out data.

## 7. Score held-out episodes after freezing all choices

```powershell
.\run.ps1 --input $DATASET --mode score --split held_out_evaluation --instance $INSTANCE --score-max-docs 0 --batch-size 5 --match-threshold 1.0 --allow-pending-review
```

Do not change the concepts, seed phrase, threshold or selection procedure after examining held-out results.

## Research limitations

The seed phrase steers the interpretation, distillation can omit technical detail, selected concepts may overlap, and LLM evidence can be wrong despite quote validation. Repeat discovery with several seeds, retain manifests, and use independent human reviewers to assess coverage, distinctness, relevance and evidence validity.
