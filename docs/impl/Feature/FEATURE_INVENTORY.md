# Feature inventory, and what the method and ast nodes can reuse

> **Status: research.** No implementation decisions committed. This document inventories every
> feature the inherited pipeline collects, checks the published Table 3.1 against the code and the
> stored data, and works out what the two new node types can reuse against what has to be built.
>
> Every section carries a **Difference from the report** box, because the report, the table and the
> code disagree in ways that matter.
>
> Sources: Table 3.1 and §3.4 of `Seniors/Documents/PR_Score_final_report.pdf` pages 47 and 50, the
> extractor at `FeatureExtraction/comprehensive_feature_extractor.py`, the four node encoders in
> `HeterogeneousGraphBuilding/graph_building/`, and the live `prism_kafka_test` database.
> Blue-versus-black in Table 3.1 was recovered from the PDF's per-character colour, not from reading
> the rendered page. Measured 2026-09-21.
>
> Companion: [AST_DATA_AVAILABILITY.md](../AST/AST_DATA_AVAILABILITY.md) covers where the source code comes
> from. This document covers what to compute once you have it.

---

## Contents

1. [Three feature counts, and why they differ](#1-three-feature-counts-and-why-they-differ)
2. [The headline for the AST work](#2-the-headline-for-the-ast-work)
3. [Table 3.1 as published, row by row](#3-table-31-as-published-row-by-row)
4. [What the blue marking claims, and what is true](#4-what-the-blue-marking-claims-and-what-is-true)
5. [What actually reaches the model](#5-what-actually-reaches-the-model)
6. [Defects found while checking](#6-defects-found-while-checking)
7. [What the method node can reuse](#7-what-the-method-node-can-reuse)
8. [What the ast node can reuse](#8-what-the-ast-node-can-reuse)
9. [What has to be newly computed](#9-what-has-to-be-newly-computed)
10. [Proposed node specifications](#10-proposed-node-specifications)
11. [Decisions this raises](#11-decisions-this-raises)

---

## 1. Three feature counts, and why they differ

There are three different numbers in circulation and all three are defensible, because they count
three different things. Getting this straight first, because every later section depends on it.

| Number | What it counts | Where it comes from |
|---:|---|---|
| **134** | fields actually stored per document in `Features_*` | measured, `prism_kafka_test.Features_apache_kafka` |
| **132** | the report's own prose claim | §3.4, page 50: *"From each pull request, 132 features were extracted in four main categories"* |
| **114** | rows listed in Table 3.1 | 50 PR + 23 Author + 19 Code + 11 Commit + 11 File |

The reconciliation is exact:

```
   92   Table 3.1 PR-level rows  (PR 50 + Author 23 + Code 19)
 + 38   linked-issue fields stored but ABSENT from Table 3.1
 +  6   admin and raw fields stored but absent from Table 3.1
 -  2   fields listed in Table 3.1 that are NOT stored
 ----
  134   fields in Features_apache_kafka
```

- The **38 missing** are `issue_key` plus 37 `linked_issue_*` fields, produced by
  `extract_linked_issue_features()`.
- The **6 admin** are `data_source`, `extraction_date`, `is_buggy`, `label`, `pr_description`,
  `pr_title`.
- The **2 not stored** are `embedded_pr_description` and `embedded_pr_title`, which are computed at
  graph build time and never written to `Features_*`.

Table 3.1's remaining 22 rows, the Commit Level and File Level blocks, are **not PR features at
all**. They are the feature lists of two graph node types, assembled during graph building. The
table mixes two different kinds of thing without saying so.

> ### Difference from the report
>
> **The report's prose and its own table disagree on both the count and the categories.**
>
> §3.4 names **four** categories: Author-related, PR-level, Code-level, and **Linked Issue
> Ticket-related**. Table 3.1 has **five** rows: PR, Author, Code, **Commit Level**, **File Level**.
>
> So the prose describes a category the table omits entirely, 38 stored fields' worth, and the table
> lists two blocks the prose never mentions. Neither document is a complete description of what is
> collected.
>
> The prose figure of **132** is two off from the **134** actually stored. The gap is small enough
> that they are plainly counting the same artefact, and we should quote 134 with the note that the
> report says 132, rather than repeat 132.

---

## 2. The headline for the AST work

| | |
|---|---:|
| Fields stored per PR | **134** |
| Numeric features reaching the GNN by default | **41** |
| Of those, computed from **source code structure** | **0** |

**Nothing in the inherited pipeline is method-level or syntax-level.** The finest granularity that
exists is "this file had 12 additions and 3 deletions". No complexity, no nesting, no method
boundary, no syntax anywhere.

So the honest answer to "what can the method and ast nodes reuse" is: **almost none of the values,
but several of the mechanisms.** The reusable parts are the file classification helpers, the
normaliser, the categorical-index pattern, and the CodeBERT wrapper. Every value has to be computed
fresh, and `lizard`, already a pinned dependency and imported nowhere, is the tool for most of them.

A separate finding worth knowing on its own: **only 41 of the 134 stored fields reach the model.**

---

## 3. Table 3.1 as published, row by row

Reproduced from the report with two added columns: whether the report coloured the row **blue**, and
whether the value actually reaches the GNN.

### 3.1 PR Level, PR category (50 fields, 10 blue)

| Field | Blue in report | In graph |
|---|---|---|
| `total_churn`, `num_commits` | **blue** | **yes** |
| `src_churn`, `src_files_count` | **blue** | **yes** |
| `test_churn`, `test_files_count` | **blue** | **yes** |
| `title_word_count`, `description_word_count`, `readability_cli` | **blue** | **yes** |
| `embedded_pr_title` | **blue** | opt-in only |
| `additions`, `deletions` | no | no |
| `files_changed`, `files_added`, `files_deleted`, `files_modified`, `files_renamed` | no | no |
| `is_small_pr`, `is_medium_pr`, `is_large_pr` | no | no |
| `description_length`, `description_unique_words`, `description_avg_word_length`, `description_capital_ratio`, `description_is_detailed`, `description_is_short` | no | no |
| `title_length`, `title_unique_words`, `title_avg_word_length`, `title_capital_ratio` | no | no |
| `has_description`, `has_checklist`, `has_screenshots`, `has_urls`, `has_linked_issue`, `has_merge_conflicts` | no | no |
| `pr_created_hour`, `pr_created_day_of_week`, `pr_created_is_weekend`, `pr_created_is_business_hours` | no | no |
| `pr_lifespan_days`, `pr_lifespan_hours`, `pr_time_to_merge_days`, `pr_was_merged_quickly`, `pr_was_merged_slowly` | no | no |
| `pr_number`, `pr_created_at`, `pr_closed_at`, `pr_merged_at` | no | identifiers |
| `embedded_pr_description` | no | opt-in, see below |

**A leakage note the report does not make.** `pr_lifespan_*`, `pr_time_to_merge_days` and the two
`pr_was_merged_*` flags cannot be known when a pull request opens. They are correctly excluded from
the graph and must stay excluded. §3.4 claims *"these features are ensured to be computable at the
time of pull request submission"*, which is **not true of these five**. They are computable only
after the PR closes. The claim holds for the graph, not for the table.

> ### Difference from the report
>
> **`embedded_pr_title` is blue and `embedded_pr_description` is not, but they are one embedding.**
> `get_pr_text_embedding(title, description)` takes both strings and returns a single 768-dim vector.
> Colouring one and not the other implies two separate features, one used and one not. There is one,
> and it consumes both.
>
> **Neither is stored in `Features_*`.** Both are computed during graph building, so a reader
> checking the table against the database will not find them.

### 3.2 PR Level, Author category (23 fields, 7 blue)

| Field | Blue in report | In graph |
|---|---|---|
| `author_prior_prs_in_project`, `author_prior_buggy_prs`, `author_prior_non_buggy_prs`, `author_prior_bug_rate`, `author_prior_avg_pr_size` | **blue** | **yes** |
| `author_is_core_contributor`, `author_is_first_pr` | **blue** | **yes** |
| `author_is_frequent_contributor` | no | no |
| `author_account_age_days`, `author_followers`, `author_following`, `author_public_repos` | no | **deliberately removed** |
| `author_follower_following_ratio`, `author_total_repos`, `author_total_gists` | no | no |
| `author_has_bio`, `author_has_company`, `author_has_location` | no | no |
| `author_bio`, `author_company`, `author_location`, `author_login`, `author_created_at` | no | identifiers and raw text |

The four marked "deliberately removed" are commented in `AuthorNodeEncoder` as future leakage,
because the GitHub API returns the author's **current** follower count and account age, not their
state at PR time. That is a good call and should be preserved.

> ### Difference from the report
>
> **The author node has eight features, and the table lists seven of them.** The eighth is
> `commit_count_in_pr`, which appears nowhere in Table 3.1. It is the only author feature that
> describes the current PR rather than history.
>
> **The leakage removal is invisible in the table.** Four author fields are collected, stored, and
> then deliberately dropped by the encoder for a good methodological reason. A reader of Table 3.1
> cannot tell that from black text alone, since black also covers fields that were simply never used.

### 3.3 PR Level, Code category (19 fields, **zero blue**)

| Field | What it is | Blue | In graph |
|---|---|---|---|
| `bug_fix` | keyword match on the title | **no** | **YES** |
| `technical_keyword_count` | keyword count over PR text | **no** | **YES** |
| `test_inclusion`, `test_to_src_ratio` | test heuristics | **no** | **YES** |
| `has_java_files`, `has_scala_files`, `has_python_files` | extension booleans | no | no |
| `has_config_files`, `has_doc_files`, `has_code_blocks` | path and markdown heuristics | no | no |
| `has_exception_keywords`, `has_log_keywords`, `has_stack_trace`, `has_version_numbers` | regex over text | no | no |
| `raw_diff`, `cleaned_diff` | the diff text | no | as an opt-in embedding on `file` |
| `raw_diff_length`, `cleaned_diff_length`, `has_raw_diff` | length and presence | no | no |

**Every field here is a string heuristic over diff or PR text.** Not one parses code.
`has_java_files` is a filename check. `has_exception_keywords` is a regex for words like `throw`.
None of it survives a question like "did this change add a branch".

> ### Difference from the report
>
> **This row has no blue at all, yet four of its fields are node features.** `bug_fix`,
> `technical_keyword_count`, `test_inclusion` and `test_to_src_ratio` are in
> `PRNodeEncoder.ML_FEATURES` and reach the model on every run. The report's own caption says the
> blue ones *"were used as node features in hetero graph and its variants"*, so this row's colouring
> is simply wrong, not a different convention.
>
> This is the largest single error in the colour coding and it is easy to miss, because a whole row
> being black reads as "none of this was used".

### 3.4 Commit Level (11 fields, **zero blue**)

`additions`, `deletions`, `total_changes`, `commit_position`, `time_since_pr`, `files_changed`,
`files_added`, `files_deleted`, `files_modified`, `files_renamed`, `embedded_commit_message`.

The first ten are exactly `CommitNodeEncoder`'s ten features. The eleventh is the opt-in embedding.

> ### Difference from the report
>
> **The entire row is black, and the entire row is node features.** The category is literally named
> "Commit Node Related". Every one of these ten reaches the model.

### 3.5 File Level (11 fields, **zero blue**)

`additions`, `deletions`, `is_test`, `is_config`, `is_source`, `is_added`, `is_modified`,
`is_deleted`, `is_renamed`, `embedded_cleaned_diff`, `extension_index`.

The first ten minus the embedding are exactly `FileNodeEncoder`'s ten features.

> ### Difference from the report
>
> **Same as the commit row: all black, all node features**, in a category named "File Node Related".
>
> And one of the ten does not work. `is_deleted` is always zero, see
> [§6.1](#61-is_deleted-never-fires).

### 3.6 The category the table forgot

`extract_linked_issue_features()` produces **38 stored fields** that appear nowhere in Table 3.1,
including `linked_issue_is_bug`, `linked_issue_priority`, `linked_issue_severity_score`,
`linked_issue_has_security_keywords`, `linked_issue_has_performance_keywords`,
`linked_issue_has_data_loss_keywords` and 32 others.

> ### Difference from the report
>
> **§3.4 names this as one of the four categories. Table 3.1 omits it entirely.** That is 38 of the
> 134 stored fields, 28% of the dataset, undocumented in the table that is supposed to document it.
>
> This matters beyond bookkeeping. Several of these fields name **risk types**:
> `linked_issue_has_security_keywords`, `linked_issue_has_performance_keywords`,
> `linked_issue_is_bug`. Our four risk labels are Bug, Security, Performance and Maintainability. So
> the pipeline already computes a weak, free, issue-text-derived signal for three of the four labels,
> and neither the table nor the graph uses it. Whether that is a useful baseline or a leakage hazard
> depends on whether the linked issue predates the PR, and that needs checking before anyone uses it.

---

## 4. What the blue marking claims, and what is true

The report's caption: *"The blue colored ones in the table were used as node features in hetero
graph and its variants."*

| | Count |
|---|---:|
| Fields coloured blue | **17** |
| Numeric features actually used as node features | **41** |
| Blue fields that really are node features | 16 |
| Blue fields that are opt-in only | 1 (`embedded_pr_title`) |
| Node features **missed** by the blue marking | **25** |

The 25 misses, by cause:

| Missed | Why |
|---:|---|
| 4 | in the Code row, which has no blue: `bug_fix`, `technical_keyword_count`, `test_inclusion`, `test_to_src_ratio` |
| 1 | `commit_count_in_pr`, not in Table 3.1 at all |
| 10 | the whole Commit Level row |
| 10 | the whole File Level row |

**So blue identifies 16 of 41, about 39%.** The marking is reliable within the PR and Author rows
and absent everywhere else.

> ### Difference from the report
>
> Reading Table 3.1's colours as a complete answer to "what goes into the graph" **understates the
> node features by a factor of two and a half**. Anyone reproducing this work from the report alone
> would build a materially smaller model than the one that was evaluated.
>
> Our own documentation should state the 41 directly and treat the blue marking as a partial
> annotation of the PR and Author rows only.

---

## 5. What actually reaches the model

### 5.1 The four encoders

| Node type | Numeric | With embedding | Source |
|---|---:|---:|---|
| `pr` | **13** | 781 | `PRNodeEncoder.ML_FEATURES` |
| `author` | **8** | 8, no embedding | `AuthorNodeEncoder.ML_FEATURES` |
| `commit` | **10** | 778 | `CommitNodeEncoder` |
| `file` | **10** | 778 | `FileNodeEncoder` |
| | **41** | | |

The 13 PR features in full, because the shrinkage from 92 published PR-level rows to 13 is the most
surprising thing in this inventory:

```
total_churn, num_commits,
test_inclusion, test_churn, test_files_count, test_to_src_ratio,
src_churn, src_files_count,
title_word_count, description_word_count, readability_cli, technical_keyword_count,
bug_fix
```

Four of those thirteen sit in the Code row and are not blue.

### 5.2 The embeddings are off by default

`build_all_graphs.py` declares `use_embeddings: bool = False`. Unless the flag is passed, the
CodeBERT vectors are never computed and the graph carries **41 numbers per PR subgraph across four
node types**, and nothing else.

When embeddings are on, three node types get a 768-dim vector, all truncated at **128 tokens**:

```python
def get_pr_text_embedding(title, description='', max_length=128)
def get_commit_message_embedding(message,     max_length=128)
def get_code_embedding(code_text,             max_length=128)
```

128 tokens is roughly 400 characters of Java. Generous for a PR title. **Severe for
`embedded_cleaned_diff` on the file node**, and that matters to us directly: the existing "code
semantics" channel sees the first few lines of a diff and nothing more. That is a strong argument
that `ast` nodes add something genuinely new rather than duplicating an existing signal.

> ### Difference from the report
>
> **The report does not say the embeddings are optional, or that they are truncated at 128 tokens.**
> Table 3.1 lists `embedded_pr_title`, `embedded_commit_message` and `embedded_cleaned_diff` as
> features like any other. In the default configuration none of them exists.
>
> §3.5.4 says node features are *"projected into a shared 128-dimensional space"*, which is the
> hidden dimension and unrelated to the 128-token truncation. Two different 128s, easily conflated.

---

## 6. Defects found while checking

### 6.1 `is_deleted` never fires

`FileNodeEncoder.encode` tests:

```python
features.append(1.0 if status == 'deleted' else 0.0)
```

GitHub does not emit `deleted`. Measured over 141,638 file rows in `prism_kafka_test`:

```
modified 119,835   added 17,279   renamed 2,678   removed 1,846   deleted 0
```

The flag is **dead, always zero**. The 1,846 removed files get `is_added`, `is_modified`,
`is_deleted` and `is_renamed` all zero, an invalid one-hot, and are also counted as `is_source`
because that is computed as "not test and not config" without consulting status.

**This matters more once `ast` nodes exist**, because deletion is one of the five edit actions and we
would be building a node-level `deleted` signal on top of a file-level one that has never worked.

> ### Difference from the report
>
> Table 3.1 lists `is_deleted` as a File Node feature without qualification. It has never carried
> information.

### 6.2 `files_deleted` appears at PR and commit granularity too

The same `deleted` versus `removed` mismatch may affect `files_deleted` in the PR and Commit rows.
Not yet verified at those granularities, and worth checking during re-collection rather than
assuming it is the same bug.

### 6.3 `textstat` is declared and never used

Already in [KNOWN_ISSUES.md](../../../KNOWN_ISSUES.md). Noted here because `readability_cli` is one of
only 13 PR features that reach the model, and it comes from a hand-rolled Coleman-Liau rather than
the library the requirements file implies.

> ### Difference from the report
>
> The report presents `readability_cli` as a readability metric without saying it is a bespoke
> implementation. Not wrong, but a reproduction attempt using `textstat` would get different numbers.

---

## 7. What the method node can reuse

**Values: nothing. Mechanisms: four things.**

| Reusable | What it is | How the method node uses it |
|---|---|---|
| `is_test_file()`, `is_config_file()` | path heuristics in the extractor | the method inherits its file's classification through `part_of`, so carry the file node's flags rather than recomputing |
| `FeatureNormalizer` | fitted per-feature scaling with a stats pickle | the method node has about 25 numeric features needing the same treatment |
| `EXTENSION_MAP` pattern | a fixed dict mapping a string to a small integer with a reserved unknown bucket | exactly the pattern `type_id` needs on the ast node, and `change_kind` on the method node |
| `get_code_embedding()` | the CodeBERT wrapper | reusable for the **method signature**, which is short |

**The 128-token caveat.** The design asks for a small embedding of the method name and signature.
That is a handful of tokens and fits. Do **not** reuse this wrapper for the method **body**: a
50-line Java method exceeds 128 tokens several times over, and a truncated body embedding would be
worse than none, because it would look like a feature while carrying only the declaration line.

**What is genuinely unavailable.** Every measurement the method node needs is absent:
`cyclomatic_*`, `nloc_*`, `max_depth_*`, `token_count_*`, parameter counts, the syntax-kind
histogram. There is no method boundary anywhere in the collected data, so there is nothing to
attribute a file's 12 additions to.

**One idea worth relocating.** The Code category computes `has_exception_keywords`,
`has_log_keywords`, `has_stack_trace` and `technical_keyword_count` over the whole PR's diff text. At
PR granularity these are nearly useless, because almost any large PR contains the word `throw`
somewhere. Recomputed per method, or better, replaced by the syntax-kind histogram
(`n_TryStatement`, `n_CatchClause`), they become real signal. The seniors had the right idea at the
wrong granularity.

> ### Difference from the report
>
> **The report's related-work section anticipates exactly this gap and then does not close it.**
> §3.5 cites Xu et al.'s AST-based graph defect prediction and argues it is *"tightly coupled to
> source code structure and feasible to operate only at the commit level"*, concluding that PR risk
> *"is not solely determined by code syntax or semantics"*.
>
> That argument justifies **adding** context around code, not **omitting** code. The delivered
> pipeline has the context and no code structure at all. Our method and ast nodes are the missing
> half of the report's own argument, and that is a good framing for the thesis.

---

## 8. What the ast node can reuse

**Values: nothing. Mechanisms: one.** The categorical-index pattern from `EXTENSION_MAP` is exactly
what `type_id` needs.

Everything else is new, which is expected: the `ast` node exists to carry information the pipeline
has never had.

Two design points that follow from the inventory rather than from the design doc.

**The type vocabulary must be a versioned artefact, not an inline literal.** `EXTENSION_MAP` is a
dict inside the encoder, fine for 20 file extensions that never change. Syntax kinds are different:
grammar updates add and rename kinds, and `type_id` indexes an `nn.Embedding` whose rows are
learned. If the mapping shifts between training and inference, every row silently means something
else. Same bug class as issue 8 in [KNOWN_ISSUES.md](../../../KNOWN_ISSUES.md), where risk labels are
mapped by positional index. Generate the vocabulary once, write it to a file, hash it, and store the
hash alongside `graph_version`.

**Java and Scala grammars name the same construct differently.** `method_declaration` against
`function_definition`. If Scala is ever added, the vocabulary needs a mapping layer, not a second
disjoint table, or the model learns two unrelated embeddings for one concept.

> ### Difference from the report
>
> **Nothing in Table 3.1 or §3.4 corresponds to any part of the ast node.** There is no overlap to
> reconcile. Worth saying explicitly so that a reader does not go looking for one.
>
> `extension_index` on the file node is the only categorical-into-embedding feature in the whole
> inherited design, so it is the only precedent for how `type_id` should behave.

---

## 9. What has to be newly computed

### 9.1 From `lizard`, already a dependency

`lizard==1.21.0` is pinned in `requirements-graph.txt` and **imported nowhere**. It computes, per
Java function: cyclomatic complexity, nloc, token count, parameter count, and the line span. Run it
on both sides and subtract.

```
cyclomatic_before / cyclomatic_after / cyclomatic_delta
nloc_before / nloc_after
token_count_before / token_count_after / token_count_delta
n_params_before / n_params_after
```

Cheapest useful work in the whole AST plan, and it needs no parser. It is stage 1 of the staged plan
in [EXTENDING_THE_GNN.md](../../design/EXTENDING_THE_GNN.md#8-a-staged-plan).

### 9.2 From the parser

```
method identity            qualified name, signature, start and end line
max_depth_before / after   nesting depth
syntax kind histogram      n_IfStatement, n_TryStatement, n_CatchClause, ...
type_id                    per ast node
depth, n_children, sibling_index, subtree_size, is_leaf
```

### 9.3 From the tree diff

```
edit_action                          per ast node, five-way
n_inserted / n_deleted / n_updated / n_moved    per method, edit script summary
change_kind                          per method: added, modified, deleted, renamed
before_span / after_span             per ast node, both nullable
```

### 9.4 Bookkeeping that is not a feature

```
file path, start_line, end_line   per ast node, for explanation back-tracking
parse_ok                          per method, so a parser failure is visible not silent
```

`parse_ok` deserves emphasis. The pipeline's habit is to swallow failures, which is issues 7 and 15
in KNOWN_ISSUES. A method whose file failed to parse should carry zeros **and a flag**, so that "no
structural signal" and "structural signal of zero" stay distinguishable.

### 9.5 New dependencies

| Package | For | Present? |
|---|---|---|
| `lizard` | complexity, nloc, token count | **yes**, pinned and unused |
| `tree-sitter` | parsing | no |
| `tree-sitter-java` | Java grammar | no |
| `tree-sitter-scala` | only if Scala is in scope | no |

Per [AST_DATA_AVAILABILITY.md §15](../AST/AST_DATA_AVAILABILITY.md#15-decisions-taken-and-what-is-still-open),
the decision is tree-sitter as the parser and Java only as the initial scope.

> ### Difference from the report
>
> **The report never mentions `lizard`**, although it is pinned in the environment that produced the
> results. Either it was tried and abandoned, or it arrived with a transitive dependency. Worth one
> question to the seniors, because "we tried complexity metrics and they did not help" would be
> useful evidence and it is not in the report.

---

## 10. Proposed node specifications

### 10.1 The `method` node

| Group | Fields | Source | New? |
|---|---|---|---|
| Complexity | `cyclomatic_before`, `cyclomatic_after`, `cyclomatic_delta` | lizard | new |
| Size | `nloc_before`, `nloc_after`, `token_count_before`, `token_count_after`, `token_count_delta` | lizard | new |
| Shape | `n_params_before`, `n_params_after`, `max_depth_before`, `max_depth_after` | lizard, parser | new |
| Edit summary | `n_inserted`, `n_deleted`, `n_updated`, `n_moved`, `subtree_size` | tree diff | new |
| Kind histogram | `n_IfStatement`, `n_TryStatement`, `n_CatchClause`, short fixed list | parser | new |
| Status | `change_kind`, `parse_ok` | tree diff | new |
| Inherited | `is_test`, `is_config`, `is_source` | carried from the `file` node | **reused** |
| Text | 32-dim embedding of name and signature | `get_code_embedding()` | reused mechanism |

About 25 numbers plus 32 embedding dimensions, roughly 90 total. Lean and readable, because these
values are what the reviewer's report prints.

### 10.2 The `ast` node

| Group | Fields | Source | New? |
|---|---|---|---|
| Kind | `type_id` into a 32-dim `nn.Embedding` | parser, versioned vocabulary | new |
| Edit | `edit_action` one-hot, five-way | tree diff | new |
| Position in tree | `depth`, `n_children`, `sibling_index`, `subtree_size`, `is_leaf` | parser | new |
| Optional text | 32-dim embedding of the identifier on named leaves | `get_code_embedding()` | reused mechanism |
| Bookkeeping | `file_path`, `before_span`, `after_span` | parser, tree diff | new, **never a feature** |

About 42 dimensions, 74 with the optional identifier embedding.

### 10.3 Where the two new types sit

```
pr ── commit ── file ── method ── ast ── ast ── ast
                  │        ▲               │
                  │        └── in_method ──┘   (every node, not just the root)
                  └── the existing 10 file features stay unchanged
```

No existing node type changes.

> ### Difference from the report
>
> **The report's graph has three edge types and four node types.** §3.5 describes PR, Commit, File
> and Author with PR-Commit and Commit-File edges. We add two node types and three edge types on top,
> and change nothing that exists. Stated here so the delta is countable in the thesis: **4 node types
> to 6, and the existing feature vectors untouched.**

---

## 11. Decisions this raises

**D1. Does the file node keep its diff embedding once ast nodes exist?**
They overlap: both represent what the code change is. The file embedding is 768 dimensions truncated
at 128 tokens; the ast subtree is an exact structural representation. Keeping both is defensible,
but it should be an ablation rather than an assumption.

**D2. Which syntax kinds go in the method node's histogram?**
A full histogram over 88 Java kinds would dominate a 25-number node. Compute the full histogram once
over the corpus, then keep the kinds whose frequency actually varies between buggy and non-buggy PRs.

**D3. Fix `is_deleted` now or later?**
A one-word fix that changes feature values, so under the migration rule it is not a runtime fix and
needs a deliberate decision. Fixing it breaks comparability with the seniors' reported numbers. Not
fixing it means building deletion-aware ast nodes on a broken file-level deletion flag.

**D4. Does the method node get a body embedding after all?**
The design says no and the 128-token limit supports that. If the ast channel underperforms, a
properly-sized body embedding with a longer context is the obvious fallback. Named now as a
contingency.

**D5. Do we lift any of the unused PR-level features while we are here?**
`has_linked_issue`, `files_changed` and the `is_*_pr` buckets are collected, free, and discarded.
Tempting and cheap, but out of scope for the AST work, and it should be a separate ablation so it
does not contaminate the AST result.

**D6. What about the 38 linked-issue features?**
Bigger than D5 and more interesting, because three of them name our risk types directly. Two things
have to be established before they are usable: whether the linked issue existed **before** the PR
was opened, and whether the oracle's labels were themselves derived from that same issue text. If
both go the wrong way it is circular. If they go the right way it is a strong, free baseline. Either
answer is worth having.
