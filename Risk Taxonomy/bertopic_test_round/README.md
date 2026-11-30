# BERTopic provisional test round

This is an isolated engineering test of BERTopic using the existing PR risk-taxonomy candidate dataset.

## Status and interpretation

- Source dataset: `prrt-20261125-v0.2.0`.
- Input: the 100 unique episodes referenced by `pilot_review.csv`.
- Document field: the existing cleaned `model_text` from `episodes.jsonl`.
- Unit: one Jira issue plus all candidate fixing PRs in its issue-level episode.
- Review status: candidate links are still pending human review.

The earlier pilot inputs and outputs were removed because they were derived from the outdated dataset. Download and extract the current core package from the [Taxonomy Dataset Drive folder](https://drive.google.com/drive/folders/1aS-iT-_n9Q1_cMaKGAUxif4Uaeb35tR5) before running this test again. Generated `input/`, `outputs/`, and cache directories remain excluded from Git.
- Scientific status: **provisional smoke test only; not a final taxonomy result**.

The run is intended to verify data loading, embeddings, BERTopic clustering, topic representation, document assignments, serialization, and reporting before the reviewed dataset is frozen.

## Folder contents

```text
bertopic_test_round/
├── .venv/                         # Local Python environment; ignored by Git
├── config.json                    # Reproducible test parameters
├── requirements.txt               # Direct Python requirements
├── requirements.lock.txt          # Exact installed environment after setup
├── run.ps1                        # Convenience runner
├── run_bertopic_test.py           # Complete test pipeline
├── input/                          # Generated copy of the selected pilot documents
└── outputs/                        # Model, assignments, topics, QA, plots, and logs
```

## Run

From this directory:

```powershell
.\run.ps1
```

The script is deterministic where supported and uses random seed `42`.

## Embeddings

The preferred backend is `sentence-transformers/all-MiniLM-L6-v2`. If that model cannot be loaded, the runner falls back to deterministic TF-IDF followed by truncated SVD so that the BERTopic integration can still be tested. `outputs/run_metadata.json` records the backend actually used.

Hugging Face, Torch, and Numba caches are redirected to `.cache/` inside this test folder so the experiment remains isolated. Topic representation uses project/format stop words, BM25-style class weighting, and frequent-word reduction; the exact list and settings are recorded in `config.json`.

## Outputs

| Output | Meaning |
|---|---|
| `input/pilot_documents.jsonl` | Exact 100 selected episode documents and metadata used by the run |
| `input/pilot_documents.csv` | Spreadsheet-friendly copy of the input |
| `outputs/topic_summary.csv` | Topic sizes and BERTopic-generated topic names/representations |
| `outputs/document_assignments.csv` | Episode-to-topic assignments, probabilities, projects, groups, and provisional splits |
| `outputs/topic_terms.json` | Top weighted terms for each topic |
| `outputs/representative_documents.json` | Representative provisional documents selected by BERTopic |
| `outputs/topic_quality_summary.json` | Topic count, coverage, outlier rate, and distribution summaries |
| `outputs/qa_report.md` | Human-readable review of the run |
| `outputs/run_metadata.json` | Configuration, software versions, source hashes, timing, and embedding backend |
| `outputs/model/` | Saved BERTopic model |
| `outputs/visualizations/` | Interactive HTML visualizations when supported by the fitted model |
| `outputs/logs/run.log` | Execution log |

## Correct use

Use the results only to decide whether the pipeline functions and whether the initial parameter range is sensible. Do not name, publish, evaluate, or integrate these topics as the final PR risk taxonomy. The final experiment must use only human-accepted episodes and frozen group-safe splits.

