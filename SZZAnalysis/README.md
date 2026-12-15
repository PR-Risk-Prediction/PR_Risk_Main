# `SZZAnalysis/` — stage 3

Works out which commits introduced the defects that were later fixed. This is where the labels come
from, so it is the most consequential stage in the pipeline.

## Where it plugs in

```
Issues_{KEY}  ─┐
               ├──►  [3] SZZ  ──►  SZZ_{KEY}  ──►  [4] Mapping/
local clone   ─┘
```

## What it does

Three steps, in order.

1. **Select the bug corpus.** From `Issues_{KEY}`, keep issues whose type is Bug, whose status is
   closed, and whose resolution is accepted. Won't Fix, Duplicate and Cannot Reproduce are excluded,
   since they describe reports rather than defects.
2. **Find the bug-fixing commits.** Scan commit messages in the local clone for the project's issue
   key pattern, `KAFKA-1234` and similar. The regexes live in `config/pipeline_config.yml` under
   `szz.*`, and `extra_issue_key_regexes` extends matching without touching code.
3. **Find the bug-introducing commits.** For each line the fix touched, ask git who last modified it,
   via PyDriller's `get_commits_last_modified_lines`, which uses `git blame -w`.

| | |
|---|---|
| **Inputs** | `Issues_{KEY}`, plus a local clone of the repository at `repo_path` |
| **Outputs** | `SZZ_{KEY}`, `SZZ_{KEY}_enhanced`, and `szz_results/{KEY}/szz_results.json` |

```bash
python SZZAnalysis/szz_orchestrator.py repos/kafka_repo KAFKA prrisk_kafka
python SZZAnalysis/szz_orchestrator.py repos/kafka_repo KAFKA prrisk_kafka --force
```

Positional arguments are the clone path, the Jira project key and the database.

## Files

| File | Purpose |
|---|---|
| `szz_orchestrator.py` | Entry point. Selects the bug corpus, drives the analyser, writes `SZZ_{KEY}` |
| `szz_pydriller_native_enhanced.py` | The analysis itself. Blame walking, and the `_enhanced` collection and JSON dump |

## Which SZZ this is

**Blame-based B-SZZ**, the original formulation, plus PyDriller's whitespace and comment-line
skipping. The well-known refinements are absent.

| Refinement | Present |
|---|---|
| Whitespace insensitivity (`blame -w`) | yes, via PyDriller |
| Blank-line and comment skipping | yes, via PyDriller |
| Accepted-resolution filter on the corpus | yes |
| Refactoring-aware filtering (AG-SZZ) | **no** |
| Test-file exclusion | **no** |
| Change-size filters | **no** |
| `--ignore-revs-file` | **no**, never wired up |
| Cosmetic-commit detection (RA-SZZ) | **no** |

A reformat, a licence-header sweep or a mass rename that happens to be the last toucher of a line is
therefore attributed as bug-introducing. **This is the dominant source of label noise in the
dataset** and should be stated as a threat to validity in any write-up. Issue 2 in
[KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

This is the stage PR-SZZ is intended to improve. When that lands it should sit beside this
implementation rather than replacing it, so the two can be compared on the same corpus.

## Outputs, and which one to trust

| Target | Write mode | Notes |
|---|---|---|
| `SZZ_{KEY}` | upsert on `(bug_introducing_commit, bug_fixing_commit)` | What stage 4 reads |
| `SZZ_{KEY}_enhanced` | plain `insert_many` | Duplicates on every re-run. **No readers anywhere.** Diagnostic only |
| `szz_results/{KEY}/szz_results.json` | file dump | **The only place per-file detail survives** |

Two schema facts that matter to anything built on this:

**`SZZ_{KEY}.files` is always empty.** The writer sets a single `file_path` string; the reader
expects a `files` list. Per-file granularity survives only in the JSON dump and the `_enhanced`
collection. We will need that detail for explanation localisation, so recovering it is a
prerequisite for that work rather than a field that can simply be read. Issue 4.

**The upsert key omits the file path.** When one fix touches several files that blame to the same
introducing commit, those rows collapse into one document, last write wins. Issue 5.

## Full detail

`docs/inherited/PIPELINE.md` section 7, including the corpus query, the regex behaviour, and the output schema.
