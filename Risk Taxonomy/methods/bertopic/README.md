# Method 1 — BERTopic + Gemini LLM

BERTopic discovers the topics locally and then reduces them to the configured six non-outlier topics. Topic `-1` remains the outlier bucket. Gemini receives the reduced topics' c-TF-IDF terms and four representative episodes and produces a readable risk label, description, risk mechanism, and evidence signals. Gemini does **not** create the clusters or change episode assignments.

This follows BERTopic's recommended LLM-representation pattern: first discover candidate topics, then describe them using a small set of keywords and representative documents. See the [BERTopic LLM representation guide](https://maartengr.github.io/BERTopic/getting_started/representation/llm.html) and the [Google Gen AI Python SDK](https://googleapis.github.io/python-genai/).

## Dataset input

Use the external analysis-ready `episodes.csv` or `episodes.jsonl`. Do not copy it into this method folder. Pass its external path with `--input`.

BERTopic reads `analysis_text` from the selected split. It embeds the cleaned Jira problem and fixing-PR repair separately, combines them with equal weight, and uses the complete cleaned text for c-TF-IDF topic terms. This prevents a long Jira section from hiding the repair at the encoder's token limit. During `fit`, only `split=discovery` is allowed. `episode_id`, project, Jira key, review status, text source, and a text hash are retained for audit but are not embedded as topic text.

Prepare `analysis_text` once with `Risk Taxonomy/scripts/add_analysis_text.py` as described in the parent methods README. If the field is absent but structured Jira/PR fields exist, the shared loader derives the same text in memory.

```powershell
$DATASET = "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
```

```bash
DATASET="/data/taxonomy-dataset/prrt-20261125-v0.2.0-analysis-v2/episodes.csv"
```

## Extra requirements

| Requirement | Why it is needed |
|---|---|
| Python 3.10 or 3.11 | Runs BERTopic and sentence-transformers |
| Internet on first setup/run | Installs packages and downloads `all-MiniLM-L6-v2` |
| CPU and sufficient RAM | Embeds and clusters the selected documents |
| Optional NVIDIA GPU | Speeds up sentence embeddings but is not required |
| Gemini API access | Labels and explains the discovered BERTopic topics |
| `GEMINI_API_KEY` | Authenticates the Google Gen AI SDK |

The default is `gemini-3.5-flash-lite`. Change `llm.model` in `config.json` or pass `--llm-model gemini-3.8-flash` if you want the higher-quality model currently recommended by Google for more demanding work. Availability, quotas, and pricing depend on your Google AI project.

`target_topics` is `6` by default. It means six real topics in addition to the optional `-1` outlier bucket. Override it for an experiment with `--target-topics N`, or set it to `0` to disable post-clustering reduction. Gemini labels only the final reduced topics. The default six-second request delay and one application-level attempt per topic keep the labeling run conservative under the configured quota.

## API-key setup

Store the real key in the project-root `.env`, which is ignored by Git:

```text
GEMINI_API_KEY=your-real-key
```

Do not put a real key in `.env.example`. That file is a tracked template. If a real key was inserted there, remove it, replace it with a placeholder, and rotate the key if the file was committed or shared. The runner automatically loads only:

1. `<project root>/.env`
2. `Risk Taxonomy/methods/bertopic/.env`
3. An already-set operating-system environment variable

It never loads `.env.example`.

## Step 1 — Set up

```powershell
cd "Risk Taxonomy\methods\bertopic"
.\setup.ps1
```

On Linux:

```bash
cd ~/FYP_PR_Risk/PR_Risk_Main/'Risk Taxonomy'/methods/bertopic
bash setup.sh
```

The setup installs BERTopic, the Google Gen AI SDK, and dotenv support. The first run downloads the configured sentence-transformer model.

`vectorizer.min_df` is intentionally `1`. BERTopic applies this threshold to
the aggregated topic documents rather than to the original episodes. A larger
value can make small pilot runs fail when HDBSCAN discovers only one or two
topic groups.

## Step 2 — Small BERTopic + Gemini test

With the current pending-review dataset, run:

```powershell
.\run.ps1 --input $DATASET --mode fit --split discovery --max-docs 500 --allow-pending-review
```

Linux equivalent:

```bash
bash run.sh --input "$DATASET" --mode fit --split discovery --max-docs 500 --allow-pending-review
```

The 500 episodes are only for an engineering test. Gemini makes one API request for each non-outlier topic, not for every episode. Topic `-1` is the BERTopic outlier group and is not sent to Gemini.

## Step 3 — Full discovery run

```powershell
.\run.ps1 --input $DATASET --mode fit --split discovery --max-docs 0 --allow-pending-review
```

On Linux, replace `.\run.ps1` with `bash run.sh` and quote `"$DATASET"`.

The command prints the timestamped result folder. Start with:

New result folders include the important experiment settings. For example:

```text
20261214T150000Z_bertopic_fit_discovery_n500_pw1p00_targetnatural_no_llm_seed42
```

Here, `n500` is the number of episodes, `pw1p00` is the Jira-problem embedding weight, `targetnatural` means no forced topic reduction, and `no_llm` means Gemini labeling was skipped. Full Gemini runs use `gemini` in the folder name. Existing result folders are not renamed.

Every successfully completed fit or transform run appends one row to `outputs/experiment_results.csv`. This shared table compares problem/repair weights and records the mode, split, topic counts, topic sizes, outlier rate, reduction settings, LLM status, runtime, input checksum and the exact result folder. Failed or interrupted runs are not recorded as completed results, and the same result folder is never added twice.

- `llm_topic_report.html` — easiest human-readable report; open it in a browser.
- `llm_topic_labels.csv` — main table of Gemini labels, descriptions, mechanisms, evidence signals, terms, episode IDs, token usage, and errors.
- `assignments.csv` — every episode with its BERTopic topic ID and Gemini topic label.

Supporting outputs:

- `topics.csv` — BERTopic topic size, c-TF-IDF name, and `CustomName` Gemini label.
- `topic_reduction.json` — requested target, before/after topic and outlier counts, and the complete original-to-reduced mapping.
- `original_to_reduced_topics.csv` — compact audit table showing which discovered topic was merged into which final topic.
- `llm_topic_labels.json` — full machine-readable LLM result and audit metadata.
- `topic_terms.json` — weighted terms per topic.
- `representative_episode_ids.json` — auditable evidence IDs.
- `model/` — frozen model for later transformation.
- `run_metadata.json` — input checksum, settings, runtime, selected Gemini model, and aggregate token usage.

Open the HTML result on Windows:

```powershell
$RUN = Get-ChildItem .\outputs -Directory | Sort-Object Name | Select-Object -Last 1
Start-Process (Join-Path $RUN.FullName "llm_topic_report.html")
```

Open the main CSV:

```powershell
Invoke-Item (Join-Path $RUN.FullName "llm_topic_labels.csv")
```

If API calls fail, the corresponding rows show `status=error` and retain a c-TF-IDF fallback label. Progress is saved after every topic in `llm_topic_labels.partial.json`; after a successful completion it is replaced by the final JSON.

## Step 4 — Tune without held-out leakage

Change one setting at a time in `config.json`, repeat several seeds, and compare topic stability, outlier rate, project balance, evidence validity, and human interpretability. Development data may be used to choose settings; held-out data must not be used to rename, merge, or tune topics.

Apply a fitted candidate model to development data while tuning:

```powershell
.\run.ps1 --input $DATASET --mode transform --split development `
  --model-dir ".\outputs\<fit-run>\model"
```

## Step 5 — Apply the frozen model

```powershell
.\run.ps1 --input $DATASET --mode transform --split held_out_evaluation `
  --model-dir ".\outputs\<fit-run>\model"
```

This transforms held-out episodes without refitting the taxonomy. Inspect `assignments.csv` and conduct the planned human evaluation.

## Local BERTopic-only debugging

To test clustering without making Gemini API calls:

```powershell
.\run.ps1 --input $DATASET --mode fit --split discovery --max-docs 500 `
  --allow-pending-review --skip-llm
```

This is a debugging baseline, not the BERTopic + LLM experiment.

## Important limitations

Large projects and repeated issue patterns may dominate clusters; HDBSCAN can mark many documents as outliers; and results can change with embeddings, UMAP, HDBSCAN, and random seed. Gemini labels improve readability but do not prove that a topic is valid. Human reviewers must compare every proposed topic with its representative episode IDs and revise, merge, or reject unsupported labels.
