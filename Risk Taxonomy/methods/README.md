# Four risk-taxonomy discovery methods: implementation guide

This directory contains four independent, readable implementations that use the same episode corpus:

1. `bertopic/` — BERTopic embedding/clustering followed by Gemini topic labeling.
2. `llm_itl/` — adapter for the authors' official neural-topic-model + LLM refinement code.
3. `lloom/` — concept induction and document scoring through the official `text_lloom` package.
4. `topicgpt/` — transparent Gemini implementation of topic generation, refinement, evidence-backed assignment, and correction.

The old `bertopic_test_round/` folder has been removed. Generated environments, caches, official-repository clones, and outputs are ignored by Git.

## 0. Prerequisites

- Download the core dataset ZIP from Drive and extract it **outside this Git repository**.
- Use Python 3.10 or 3.11 for BERTopic, LLooM, and TopicGPT. LLM-ITL follows its official repository's Python 3.9 environment.
- Install Git for the LLM-ITL official-code download.
- Use a CUDA server for LLM-ITL training.
- Supply API keys through the ignored `.env` file or operating-system environment. BERTopic, LLooM, and TopicGPT use `GEMINI_API_KEY`; never commit keys or place them in configuration files.

### What extra each method needs

| Method | Extra software or service | GPU | API credential | Typical first use |
|---|---|---:|---:|---|
| BERTopic + Gemini | Sentence-transformer, Google Gen AI SDK, and Gemini access | No | `GEMINI_API_KEY` | Full-corpus discovery with readable LLM topic labels |
| LLM-ITL | Python 3.9, Git, official research repository, CUDA-enabled PyTorch, local Hugging Face instruction model | **Yes** | No paid API; model access may require a Hugging Face token | Advanced neural-topic-model experiment |
| LLooM | `text_lloom`, internet access, and Gemini quota (OpenAI remains optional) | No | `GEMINI_API_KEY` by default | Overlapping concepts with explicit criteria |
| TopicGPT | Google Gen AI SDK, internet access, and Gemini quota | No | `GEMINI_API_KEY` | Evidence-backed topic generation and assignment |

## 1. Dataset used by every method

Pass the exact analysis-ready `episodes.jsonl` or `episodes.csv` file, or its containing directory. The shared loader supports both formats, checks IDs and text, selects one declared split, excludes rejected rows, and records a SHA-256 checksum. It does **not** copy the full dataset into Git. In CSV, nested objects and arrays are preserved as compact JSON strings inside quoted cells.

Required fields:

| Field | Use |
|---|---|
| `episode_id` | Stable traceability key |
| `analysis_text` | Automatically cleaned Jira problem plus fixing-PR repair evidence |
| `split` | `discovery`, `development`, or `held_out_evaluation` |
| `project` | Project-aware sampling and bias checks |
| `link_review_status` | Prevents pending links from silently becoming final evidence |

Use the discovery split to create the taxonomy, development to choose settings, and held-out evaluation only after the taxonomy is frozen. A pending-review file is rejected unless `--allow-pending-review` is explicitly supplied; that flag is for engineering tests, not final findings.

PowerShell example:

```powershell
$DATASET = "D:\Taxonomy Dataset\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
```

Linux server example:

```bash
DATASET="/data/taxonomy-dataset/prrt-20261125-v0.2.0-analysis-v2/episodes.csv"
```

The ZIP may contain additional parent folders. It is also valid to pass the extracted root directory. If it contains both formats, pass the exact CSV or JSONL file path to make the intended source explicit.

Create the analysis-ready copy once, outside Git, without overwriting the canonical dataset:

```powershell
python ".\Risk Taxonomy\scripts\add_analysis_text.py" `
  --input "D:\Taxonomy Dataset\prrt-20261125-v0.2.0\episodes.jsonl" `
  --output "D:\Taxonomy Dataset\prrt-20261125-v0.2.0-analysis-v2\episodes.jsonl"
```

The command adds `analysis_text`, its policy version, and a per-episode cleaning log. It also writes an output manifest containing source/output checksums and corpus-level cleaning counts. Original fields, including `model_text`, remain unchanged. For compatibility, the shared loader can derive `analysis_text` in memory when it is absent, but persisted preparation is preferred for final reproducibility.

Convert the prepared JSONL into a lossless CSV view:

```powershell
python ".\Risk Taxonomy\scripts\jsonl_to_csv.py" `
  --input "D:\Taxonomy Dataset\prrt-20261125-v0.2.0-analysis-v2\episodes.jsonl" `
  --output "D:\Taxonomy Dataset\prrt-20261125-v0.2.0-analysis-v2\episodes.csv"
```

### Why the shared cleaning is conservative

The common `analysis_text` policy removes high-confidence structural noise: PR templates and checklists, HTML/Jira formatting, URLs and emails, code/noformat blocks, stack traces, timestamped logs, build summaries, signatures, paths, hashes, version strings, repeated lines, and repeated issue text copied into a PR. Exception/error class names found inside removed traces are retained as a short evidence line. Jira title and description form the `Problem` section; fixing-PR title and body form the `Repair` section.

This follows software-engineering text studies that remove code, logs, stack traces, hyperlinks, generated test output, and other non-natural-language artifacts before topic modelling. The distinction between natural prose and technical artifacts is important because bug reports often interleave both ([Chapman et al., 2022](https://link.springer.com/article/10.1007/s10515-022-00350-0); [issue-text preprocessing example](https://dl.acm.org/doi/10.1145/3593802)).

The shared view deliberately does **not** lowercase, stem, lemmatize, delete ordinary English stop words, or apply corpus-frequency pruning. BERTopic advises preserving normal sentence context for transformer embeddings and handling stop words at the vectorizer stage ([BERTopic FAQ](https://maartengr.github.io/BERTopic/faq.html#should-i-preprocess-the-data)). LLM-ITL instead needs its own Bag-of-Words vocabulary controls, while TopicGPT and LLooM need readable natural language. Applying those transformations once to the shared file would make it less suitable for at least one method.

Method-specific preparation therefore remains inside each runner:

| Method | Additional preparation after shared cleaning |
|---|---|
| BERTopic + Gemini | Embeds `Problem` and `Repair` separately, averages them equally, removes stop words only for c-TF-IDF terms, then asks Gemini to label each non-outlier topic from its terms and representative episodes. |
| LLM-ITL | Builds a Bag-of-Words vocabulary with its configured stop-word/document-frequency rules, then trains five NVDM topics with optional confidence-weighted LLM/Optimal-Transport refinement. |
| TopicGPT | Uses readable documents, 2–3 broad starter examples, ordered project-aware generation sampling, and exact evidence-quote validation. |
| LLooM | Uses readable documents for Distill–Cluster–Synthesize, selects at most five high-level concepts, and scores episodes with rationales and evidence highlights. |

See [`common/CLEANING_POLICY.md`](common/CLEANING_POLICY.md) for the exact policy, research basis, checks, and known limitations.

The runners use these fields as follows:

- `analysis_text` is the topic-bearing text used by all four methods.
- `episode_id`, `project`, and `jira_key` remain traceability metadata.
- `split=discovery` creates the taxonomy.
- `split=development` is for parameters, prompts, thresholds, and merge decisions.
- `split=held_out_evaluation` is used once after the taxonomy is frozen.
- `--allow-pending-review` is permitted only for an explicitly provisional engineering test.

## 2. Common workflow

For each method:

1. Open that method's folder.
2. Run `.\setup.ps1` on Windows or `bash setup.sh` on Linux once. Each method gets its own `.venv` to avoid dependency conflicts.
3. Run the small test command in its README.
4. Inspect the created timestamped folder under `outputs/`.
5. Review whether topics match their supporting episode IDs and text.
6. Tune only with discovery/development data.
7. Record the final configuration, freeze the taxonomy, then evaluate held-out data once.

The most important shared command options are:

| Option | Meaning |
|---|---|
| `--input PATH` | Exact `episodes.jsonl` or the extracted dataset directory |
| `--split NAME` | Selects discovery, development, or held-out records |
| `--max-docs 0` or method-specific maximum | `0` means all documents in that selected split |
| `--output-root PATH` | Optional external output location; useful when results should live outside the repository |
| `--allow-pending-review` | Bypasses the review gate for a provisional test only |

## 3. Recommended order

Start with BERTopic on a small sample. Use `--skip-llm` for a local clustering-only check, then enable Gemini to inspect the final labeling workflow and API usage. Test TopicGPT or LLooM on a small, project-aware sample next. Run LLM-ITL last because the official implementation requires CUDA, a local instruction model, and substantially more setup.

## 4. What each implementation saves

Every runner writes source checksum, split, sample size, configuration, and episode-ID manifest. Method-specific folders additionally contain topic/concept definitions and document assignments. Full source text is not copied into the output manifest; only a text hash and length are stored.

## 5. Fair comparison

Use identical frozen episode IDs and source text across methods. Compare evidence validity, held-out coverage, distinctness, interpretability, assignment agreement, stability, traceability, runtime, hardware, API tokens/cost, and human editing. Do not select a method from automatic coherence alone.

The README commands use PowerShell. On Linux, replace `.\run.ps1` with `bash run.sh` and use the same arguments. See each subfolder README for exact setup, test, full-run, and held-out commands.
