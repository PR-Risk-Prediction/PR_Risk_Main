# Recovered files

Everything in this directory was **deleted from the source repository** and pulled back out of its
git history. It is kept separate from the runnable tree on purpose.

**Nothing here is imported, invoked, or on any code path.** Treat it as evidence, not as working
code. Files move out of `recovered/` only after someone has read them and decided they are wanted.

The reason for the caution: we do not know why most of these were deleted. Some look like ordinary
cleanup, but a deletion can also mean the file was wrong, superseded, or abandoned mid-change. That
has to be checked per file rather than assumed.

| Directory | Recovered from | Reviewed? |
|---|---|---|
| `attach_issue_ticket_features/` | commit `f90b51d`, 2025-12-19 | **Partly.** See below |
| `notebooks/` | commit `6e9407c`, 2026-01-09 | No |
| `experimental_data_V2/` | branch `author_link_similarity_final` (`4be0c11`) | No |

---

## `attach_issue_ticket_features/`

`prepare_labeling.py` (378 lines) and its README.

**This is the one with a known reason to want it.** It builds `szz_origin_issues`, the field the
entire multi-label pipeline depends on: the candidate-pool filter tests it, and the whole LLM prompt
is built from it. `build_szz_origin_mapping()` performs the join

```
PR → Buggy_PRs.bug_introducing_commit → SZZ.issue_key → Issues (full detail)
```

then attaches a Jira URL, pulls `Comment` / `Comment.N` out of `raw_data`, and writes the result into
a new collection, the `ML_Label_Input_*` that the sub-pipeline reads.

**Why the caution still applies.** Our own `docs/inherited/MULTI_LABEL_PIPELINE.md` previously stated that
nothing in the repository produced this field and called reconstructing it the single largest piece
of missing work. That was wrong: the analysis grepped the working tree and not the history. The doc
is corrected, but the episode is the reason this directory exists rather than the file being dropped
straight into the tree. It has not been run and its output has not been checked.

One known defect if it is adopted, in the companion `tools/export_collection_to_csv_flatten.py`
rather than in this file: for PRs with no SZZ issues, `flatten_szz_issues()` emits a key called
`szz_issues_json` instead of `szz_origin_issues`. The column is simply absent for those rows, pandas
reads it as NaN, and the downstream `.isna()` filter therefore works by accident rather than by
design.

## `notebooks/`

`llm_oracle_labeling_pipeline.ipynb`, 96 KB, 28 cells. The Colab ancestor of
`Multi-Label-pipeline/llm_oracle_labeling/`, written against cloud APIs (Gemini, OpenAI, Perplexity)
before the rewrite to a local Ollama server.

Value is mostly provenance. It also records that its input came from Google Drive, at
`/content/drive/MyDrive/ML_Label_Input_apache_kafka.csv`, which is the best lead on where the golden
set physically lives.

## `experimental_data_V2/`

24 files, `{train,val,test}.csv.bak` for eight projects. Schema is `pr_number, commits, label`, where
`commits` is a JSON array of SHAs and `label` is binary buggy or non-buggy.

**These are binary labels, not the five-class risk types.** They are the fixed splits behind the
previous team's reported GNN results, so they are what a reproduction of that result would have to
use. `train_gnn.py --split_strategy pr_csv` reads exactly this layout.

They survived a blanket `*.csv` ignore rule only because of the `.bak` suffix, which is also why no
other labelled data was ever committed.

---

## Not here

**The golden set.** The manually annotated seed for the active-learning loop,
`SamplingLoopData/loop_0_data/labeled_train_data.csv`, does not exist anywhere: not on disk, not
tracked, not in any branch, not in history, and not in any local MongoDB collection. No script in any
branch creates it. It was a runtime-only file that was never committed, and the loop cannot start
without it.

Ask the previous team directly. The notebook above suggests Google Drive.

**Trained checkpoints** are under `artifacts/` rather than here, because they are large binaries and
that directory is gitignored.
