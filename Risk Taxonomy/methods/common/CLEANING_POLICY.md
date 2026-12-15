# Shared analysis-text cleaning policy

## Purpose

All four taxonomy methods must receive the same episode evidence, but they do not need the same final token representation. The shared dataset therefore stores a conservative, readable `analysis_text`. Each method may derive embeddings, Bag-of-Words tokens, prompts, or concept evidence from it without changing the underlying episode.

The canonical Jira and PR fields are never overwritten. The preparation script only adds:

- `analysis_text`
- `analysis_text_policy_version`
- `analysis_text_cleaning_log`

It also creates `episodes.jsonl.manifest.json` with source/output SHA-256 checksums and aggregate cleaning statistics.

## Document construction

Each document has two evidence sections when available:

```text
Problem:
<clean Jira title and description>

Repair:
<clean fixing-PR title and body>
```

Keeping these fields separate prevents a long PR body from silently replacing the original failure context. BERTopic additionally embeds the two sections separately and gives them equal weight.

## Removed from the shared text

- Jira/Markdown/HTML code and no-format blocks
- stack-trace frames and timestamped log lines
- build/test summary output
- PR templates, empty prompts, checklists, and review/sign-off lines
- HTML comments and formatting-only lines
- URLs, email addresses, issue keys, commit hashes, UUIDs, timestamps, absolute paths, archive names, and version strings
- exact duplicate lines and duplicate evidence sections
- an issue description copied verbatim into a PR body
- repository/project identifiers that could make topics separate by project name instead of risk behavior

Exception and error class names found in removed artifact blocks are retained under `Observed exception types` because they can be meaningful failure evidence.

## Deliberately not performed globally

- no lowercasing
- no stemming or lemmatization
- no deletion of ordinary English stop words before embeddings/prompts
- no minimum/maximum corpus-frequency filtering
- no semantic paraphrasing by an LLM
- no truncation to a model-specific token limit

These operations are representation-specific. BERTopic's transformer needs sentence context, LLM-ITL needs a controlled Bag-of-Words vocabulary, and the LLM methods need readable evidence. Keeping them out of the shared dataset supports a fair comparison.

## Research basis

- Chapman et al. show that code, logs, stack traces, configuration fragments, and other non-natural-language artifacts commonly contaminate bug-report text, and argue for separating them without deleting natural-language lines that contain technical identifiers: [Detecting non-natural language artifacts for de-noising bug reports](https://link.springer.com/article/10.1007/s10515-022-00350-0).
- A software-issue topic-model pipeline removes code/noformat blocks, timestamped logs, `Caused by` lines, hyperlinks, and generated test output before topic modelling: [Predicting the Change Impact of Resolving Defects](https://dl.acm.org/doi/10.1145/3593802).
- BERTopic recommends retaining stop words during transformer embedding and filtering them later in `CountVectorizer`; it also recommends removing genuine noise such as HTML: [BERTopic FAQ](https://maartengr.github.io/BERTopic/faq.html#should-i-preprocess-the-data).
- TopicGPT works from readable documents and then performs topic generation, refinement, and assignment with an LLM: [TopicGPT](https://aclanthology.org/2024.naacl-long.164/).
- LLooM first distils evidence and summaries from natural-language documents before synthesis and scoring: [LLooM](https://hci.stanford.edu/publications/2024/Lam_LLooM_CHI24.pdf).
- LLM-ITL uses Bag-of-Words documents for neural topic-model training and refines topic words with an LLM, so vocabulary filtering belongs to that method rather than the common file: [LLM-ITL](https://aclanthology.org/2025.acl-long.70/).

## Validation checks

The current implementation is covered by automated checks for:

- problem/repair preservation
- PR-template and duplicate removal
- artifact removal with exception-name preservation
- long test-method identifier preservation
- protection against mistaking a real documentation issue for a template heading
- punctuation cleanup after token removal
- use of persisted `analysis_text` by the common loader
- deterministic project-aware sampling and split/review gates

The preparation script refuses to replace the canonical source, fails if an episode becomes empty, detects duplicate episode IDs at load time, and records exact hashes for reproducibility.

## Remaining limitations

- A very short Jira title can still produce a short document when no richer evidence exists.
- Artifact detection is rule-based; unusual logs may remain and unusual prose may occasionally be removed.
- Removing concrete versions, paths, and project names improves cross-project topic discovery but makes the derived field unsuitable for version- or repository-specific analysis. The untouched original fields remain available for that purpose.
- Long documents still need method-specific context handling; the shared file does not truncate them.
- Text cleaning does not validate whether a Jira-to-PR link is correct. Pending link-review rows remain provisional and must not be presented as a final validated taxonomy.

## Commands

Prepare a new external copy:

```powershell
python ".\Risk Taxonomy\scripts\add_analysis_text.py" `
  --input "C:\path\to\canonical\episodes.jsonl" `
  --output "C:\path\to\analysis-v2\episodes.jsonl"
```

Run the checks:

```powershell
python -m unittest discover -s ".\Risk Taxonomy\methods\tests" -v
```
