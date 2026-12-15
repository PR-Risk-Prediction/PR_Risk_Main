# How to compute the AST, and what goes in the three new node types

> **Status: design for experiment.** This is the starting specification we build from and refine
> once numbers exist. Nothing here is final, and several items are deliberately marked as arms of an
> experiment rather than as decisions.
>
> **Four inputs.** [Feature_List.md](../Feature/Feature_List.md) and
> [Feature_Explanations.md](../Feature/Feature_Explanations.md) are the literature survey of what other papers
> use. [AST_DATA_AVAILABILITY.md](../AST/AST_DATA_AVAILABILITY.md) settles where the source code comes
> from. [FEATURE_INVENTORY.md](../Feature/FEATURE_INVENTORY.md) settles what we already have. This document is
> the synthesis: the algorithm, and the three node specifications.
>
> Written 2026-09-21.

---

## Contents

1. [The finding that shapes everything](#1-the-finding-that-shapes-everything)
2. [How to compute the AST](#2-how-to-compute-the-ast)
3. [The `method` node](#3-the-method-node)
4. [The `ast` node](#4-the-ast-node)
5. [The `comment` node](#5-the-comment-node)
6. [Two-phase scoring, T0 and T1](#6-two-phase-scoring-t0-and-t1)
7. [What we deliberately leave out](#7-what-we-deliberately-leave-out)
8. [Experiment order](#8-experiment-order)

---

## 1. The finding that shapes everything

Reading the three AST papers in the survey together produces an uncomfortable result that we have to
confront before designing anything.

| Paper | What it added | Verdict on AST structure |
|---|---|---|
| **JITGNN 2024** | GumTree change subtree, node type plus value, changed flag | **No help.** Same AUC as JITLine, which uses no structure at all |
| **Xu 2021** | Pruned AST subtree **plus LDA code-concept vector** | **Large help.** SGC 0.798 to 0.929, GCN 0.717 to 0.925 |
| **IVDetect 2021** | Statement AST **plus variables, types, and dependencies** | **Help, but not from the AST part.** Tokens and AST alone leave nDCG@10 at zero |

Read the IVDetect ablation carefully, because it is the most honest of the three:

```
              ST    +SST   +AST   +Var   +CD    +DD
nDCG@20      0.26   0.27   0.29   0.37   0.44   0.46
first rank     14     12     11      7      5      4
AUC          0.75   0.76   0.77   0.83   0.85   0.90
```

Adding the AST subtree moves AUC by **0.01**. Adding variables and their static types moves it by
**0.06**. The structure is nearly worthless on its own and becomes valuable only once the identifiers
and types are attached to it.

Xu says the same thing from the other direction. Their topic-dimension ablation is the difference
between a bare AST graph and the same graph with a semantic vector attached to every node, and it is
worth 0.13 AUC on SGC.

**So the common thread across all three is: bare syntax structure is weak, and structure carrying
identifier semantics is strong.** JITGNN is the paper that shipped bare structure, and JITGNN is the
paper that found nothing.

### What this means for our design

Three consequences, and they change the node specifications below.

**1. The identifier embedding on the `ast` node is not optional.** Our design document lists it as
"optional, on named leaves". Every piece of evidence in the survey says it is the part that carries
the signal. It moves to required, and the ablation runs the other way: measure what we lose by
removing it, not what we gain by adding it.

**2. Static types belong on the node, not just names.** IVDetect's F3 is variable names **and their
static types**, encoded separately, and it is the single biggest jump in their table. tree-sitter
gives us declared types syntactically without a full type resolver, which covers the common case.

**3. Every `ast` and `method` node needs a PR-level context vector concatenated onto its input.**
This is Xu's LDA topic vector, which they attach to every node in the graph. We cannot get the same
effect from message passing, and the reason is a depth calculation worth spelling out:

```
ast --in_method--> method --part_of--> file --touches--> commit --in--> pr
     1 hop               2 hops            3 hops            4 hops
```

With `NUM_LAYERS = 2`, PR context never reaches an `ast` node. The per-type readout still lets the
classifier see both, but the node representations themselves stay context-blind, which is exactly the
configuration Xu measured at 0.798 rather than 0.929. Raising the layer count to four is expensive
and invites oversmoothing. **Concatenating a broadcast context vector onto the input features is
cheap, needs no architecture change, and is literally what Xu did.**

We already have the vector: the PR node's CodeBERT embedding of title and description. No topic model
to maintain.

### One more finding worth obeying

JITGNN tested encodings for node tokens and reported that **bag-of-words worked well while CodeBERT
and code2vec did not contribute positively**. They also found that heavy token abstraction hurt
badly, dropping AUC from 0.79 to 0.70 when strings, numbers and operators were all replaced by
placeholders. JITLine abstracted **only literals** and found it useful.

So the first arm of our identifier experiment should be **bag-of-words over CamelCase-split
identifiers with literals abstracted and operators kept**, not CodeBERT. It is cheaper and the
evidence favours it. CodeBERT becomes arm two.

---

## 2. How to compute the AST

### 2.1 Prerequisites

| | Settled in |
|---|---|
| `git fetch origin '+refs/pull/*/head:refs/remotes/origin/pr/*'` per repository | [AST_DATA_AVAILABILITY §7](../AST/AST_DATA_AVAILABILITY.md#7-where-the-before-and-after-come-from) |
| Anchor is `merge-base(default_branch, pr_head)` to `pr_head` | [§2.3](../AST/AST_DATA_AVAILABILITY.md#23-the-definition-of-before-is-a-real-decision-with-a-train-and-serve-consequence) |
| Parser is tree-sitter, Java only for now | [§8](../AST/AST_DATA_AVAILABILITY.md#8-choosing-the-parser) |
| `previous_filename` must be collected for renames | [§5](../AST/AST_DATA_AVAILABILITY.md#5-four-defects-found-while-checking) |
| `_dict_to_hetero_data` must carry line spans | [§12.4](../AST/AST_DATA_AVAILABILITY.md#124-the-chain-from-mask-to-annotation) |

### 2.2 The algorithm

```
INPUT  pr  (pr_number, commits[], files[])
OUTPUT method_nodes[], ast_nodes[], edges[]

1  RESOLVE COMMITS
     head = pr.commits[-1].sha                  # verified == refs/pull/N/head
     base = git merge-base <default_branch> head

2  SELECT FILES
     for f in pr.files where f.filename ends with .java:
        old_path = f.previous_filename if f.status == 'renamed' else f.filename
        new_path = f.filename

3  FETCH BOTH SIDES                              # local, no API
     before = git show base:old_path   or null if f.status == 'added'
     after  = git show head:new_path   or null if f.status == 'removed'

4  PARSE
     T_before = tree_sitter.parse(before)        # null-tolerant
     T_after  = tree_sitter.parse(after)
     if either has ERROR nodes covering > X% of the file:
        emit method nodes with parse_ok = 0 and zeroed measurements, skip ast nodes

5  MATCH AND DIFF
     M = match(T_before, T_after)                # GumTree-style: top-down then bottom-up
     E = edit_script(M)                          # insert / delete / update / move
     action[n] = E.action_of(n) or 'unchanged'

6  LOCATE METHODS
     methods = method_declarations(T_after) + method_declarations(T_before)
     pair them through M so a renamed or moved method stays one method
     touched = { m : any node inside m has action != 'unchanged' }

7  PRUNE, per touched method                     # deterministic, not Louvain
     changed = { n in m : action[n] != 'unchanged' }
     retained = {}
     for n in changed:
        retained |= ancestors(n) up to m's declaration node
        retained |= descendants(n)

8  EMIT
     one method node per m in touched
     one ast node per n in retained, carrying action[n] and both spans
     edges: child_of (ast->ast), in_method (every ast -> its method),
            part_of (method -> file)
```

### 2.3 Five things that need a defined answer, not a default

**Where the ancestor walk stops when there is no enclosing method.** Field declarations, imports,
annotations and static initialisers have no method ancestor. They attach to a synthetic
`method` node per file called `<file-scope>`, so the graph shape stays uniform and the reviewer
report can still say "outside any method". **Built in S9 (November 2026):** that node has
`is_file_scope = 1`, its lizard columns (complexity, size, tokens, parameters) are 0, and its nesting
depth ignores method declarations. It keeps only nodes outside every changed method, so a retained syntax
node belongs to exactly one method.

**How a method is identified across the two sides.** Signature matching alone breaks on parameter
changes; position matching breaks on moves. Use GumTree's own mapping, which is what it is for, and
fall back to qualified-name matching when the mapping is absent.

**What counts as a parse failure.** tree-sitter always returns a tree, with `ERROR` nodes where it
could not parse. The budget is 20% of the file (`DEFAULT_ERROR_BUDGET`). The first corpus run measured no
failures over 147,817 Kafka file versions. **As built:** over the budget, all measurements are 0 except
`is_file_scope` and the file flags, `parse_ok` is 0, and the file has no ast nodes.

**No size cap.** Per [EXTENDING_THE_GNN §5.4.2](../../design/EXTENDING_THE_GNN.md#542-does-it-need-bounding-at-all).
Measure the distribution first and handle the tail with node-budget batching.

**Determinism.** Every step above is deterministic given the same two commits. This is deliberate and
it is why we use ancestors-and-descendants rather than Xu's Louvain community detection: Louvain is
stochastic, so the same PR would produce different graphs across runs, and our explanation-stability
experiments would then be measuring graph variance rather than explainer variance.

### 2.3a Added files emit method nodes but no ast nodes

**Decided 2026-09-22 on measurement, and reversible by one flag.** This was not in the original
design and only became visible once the pipeline ran on real data.

A modified file yields about **28** ast nodes: the changed nodes plus context. A wholly new file
yields about **880**, because there is no before version, so every node counts as inserted and the
entire tree is retained. Over 1,156 Kafka file versions:

| Category | Files | AST nodes | Share | Mean per file |
|---|---:|---:|---:|---:|
| added | 312 | 274,678 | **91.2%** | 880 |
| removed | 3 | 2,759 | 0.9% | 920 |
| modified | 841 | 23,592 | 7.8% | **28** |

**27% of files were producing 91% of the nodes**, at 31 times the per-file cost.

Those nodes say little. An `ast` node earns its place by showing change **relative to what was
there**: "this `if` was inserted inside this existing method". A new file has nothing to be relative
to, so every node is equally and uninformatively new, and "this whole file is new" is already
carried by `files_added` on the PR node and `is_added` on the file node. It is also not an
explanation a reviewer can act on.

**Nothing readable is lost.** `method` nodes are still emitted for every method in the new file,
carrying complexity, nloc, nesting depth, parameter count and the kind histogram, so a large deeply
nested new class still looks risky and the report can still name it. `subtree_size` still reports
the method's real node count.

Measured effect: **ast nodes 301,029 to 26,351, a 91% reduction.** Method nodes 2,923 to 2,764; the
159 lost are file-scope stubs on added files whose measurements were all zero.

**To reverse:** set `AST_NODES_FOR_ADDED_FILES = True` in `ast_pipeline/prune.py`, or pass
`ast_nodes_for_added_files=True`. Do this if the AST channel underperforms in the ablation, since
full arrangement inside new files is the main thing this trades away. Graphs must be rebuilt,
because node counts change.

Two scope notes. A **new method inside an existing file** keeps its ast nodes, because its placement
relative to the existing file is meaningful. **Removed files** are deliberately not treated the same
way despite the symmetric argument: they are under 1% of nodes here and about 1.3% of file rows
corpus-wide, so the saving does not justify losing the only structural view the graph has of deleted
code.

### 2.4 Failure modes and what to do

| Failure | Frequency estimate | Response |
|---|---|---|
| File not in the clone | should be zero after the refs/pull fetch | fall back to the HTTP fetcher, log it |
| Parse produces ERROR nodes | unknown, measure it | `parse_ok = 0`, zeroed measurements, no ast nodes |
| Renamed file, no `previous_filename` | 1,419 Kafka rows today | S9 reads the old path from `git diff -M` on the PR's own commits, so a renamed file is compared with its old version |
| PR touches no Java file | around 12% of file rows are non-JVM | no method or ast nodes, presence flag handles it |
| File too large for full matching | rare: 8 of 6,149 Java files at trunk | above 30,000 nodes the bottom-up phase is skipped, and the nodes carry a `degraded` flag |

---

## 3. The `method` node

One per changed method. Features are chosen to be **readable**, because they are what the reviewer's
report prints.

| Group | Fields | Source | Literature basis |
|---|---|---|---|
| **Complexity** | `cyclomatic_before`, `cyclomatic_after`, `cyclomatic_delta` | lizard | CK metrics, Xu's `ck` baseline |
| **Size** | `nloc_before`, `nloc_after`, `token_count_before`, `token_count_after`, `token_count_delta` | lizard | Kamei LA/LD/LT at method scale |
| **Shape** | `n_params_before`, `n_params_after`, `max_depth_before`, `max_depth_after` | lizard, parser | `Excessive Parameter List`, indentation (Zhao cat. 8) |
| **Relative churn** | `(inserted + deleted + updated + moved) / (nodes before + nodes after)`, in named syntax nodes, 0 to 1, and 1 for an added or deleted method | derived | Zhao B13, and Fukushima replaced raw LA/LD with exactly this. An earlier version divided nodes by lizard lines |
| **Edit summary** | `n_inserted`, `n_deleted`, `n_updated`, `n_moved`, `subtree_size`. `n_moved` counts both ends of a move: what moved in or within the method, and what left for another method | tree diff | JITGNN change subtree |
| **Kind histogram** | `n_IfStatement`, `n_TryStatement`, `n_CatchClause`, `n_Loop`, `n_Return`, `n_MethodInvocation` | parser | Xu's `ck` extras: quantity of returns, quantity of loops |
| **Entropy** | `change_entropy` over the method's changed lines | derived | Kamei `Entropy`, re-derived at method scale |
| **Status** | `change_kind`, `parse_ok` | tree diff | ours |
| **Inherited** | `is_test`, `is_config`, `is_source` | carried from the `file` node | reuse, see [FEATURE_INVENTORY §7](../Feature/FEATURE_INVENTORY.md#7-what-the-method-node-can-reuse) |
| **Identity text** | bag-of-words or 32-dim embedding of the **method name, return type, and parameter types** | parser | **Xu §10.2**, IVDetect F3 |
| **Broadcast context** | the PR node's context vector, concatenated | copy | **Xu §10.4**, the LDA topic attached to every node |

About 30 numbers plus the identity and context vectors.

**On lizard (built in S9, November 2026).** lizard measures each method on its own text, without its
annotations. Run on the whole file, it lost every method annotated like `@Test(expected = X.class)` and some
methods of anonymous classes, and the number of code lines was wrong or missing for 4% of the methods. On its
own text it is missing for 0.1%. A method without a body has no measurements.

**On code that moves between methods.** A moved node is drawn once, in the method where it arrived, with both
spans. The method it left has a node too, even if nothing else in it changed. In that case it has no `ast`
nodes of its own, only `n_moved`, its measurements and its name.

**On the identity text.** Xu gives the exact AST paths to extract these, which is a recipe we can
follow directly: `MethodDeclaration-SimpleName` for the method name,
`MethodDeclaration-SingleVariableDeclaration-SimpleType-SimpleName` for parameter types,
`MethodDeclaration-SimpleType-SimpleName` for the return type. Split by CamelCase, filter stop words
and language keywords. This is not a vague "embed the signature", it is a defined extraction.

**On what we are not putting here.** No body embedding. The body is represented by the `ast` nodes,
and the existing CodeBERT wrapper truncates at 128 tokens, which would reduce a 50-line method to its
declaration line. Recorded as a contingency in
[FEATURE_INVENTORY D4](../Feature/FEATURE_INVENTORY.md#11-decisions-this-raises), not as a plan.

---

## 4. The `ast` node

One per node retained by pruning.

| Group | Fields | Source | Literature basis |
|---|---|---|---|
| **Kind** | `type_id` into a learned embedding | parser, versioned vocabulary | Xu: 88 Java types mapped to integers |
| **Edit** | `edit_action` one-hot, five-way | tree diff | GumTree insert/delete/update/move, plus unchanged |
| **Tree position** | `depth`, `n_children`, `sibling_index`, `subtree_size`, `is_leaf` | parser | ours |
| **Identifier text** | bag-of-words over CamelCase-split sub-tokens of the node's value | parser | **JITGNN node tokens**, IVDetect F1 |
| **Static type** | sub-tokens of the declared type, where the node has one | parser | **IVDetect F3**, the biggest single jump in their ablation |
| **Broadcast context** | the PR node's context vector, concatenated | copy | Xu §10.4 |
| **Bookkeeping** | `file_path`, `before_span`, `after_span` | parser, tree diff | **never a feature** |

### 4.1 The encoding decision, as an experiment

JITGNN's result says try the cheap thing first.

| Arm | Identifier encoding | Literal handling | Evidence |
|---|---|---|---|
| **A1** | bag-of-words, vocabulary capped at the most frequent N | abstract literals only | JITGNN found BoW beat CodeBERT; JITLine found literal abstraction useful |
| **A2** | 32-dim CodeBERT on the sub-token string | same | our original plan |
| **A3** | no identifier at all | n/a | the negative control, and the configuration JITGNN effectively shipped |

**A3 is the important arm.** If A3 performs as well as A1, we have reproduced JITGNN's negative
result on our data and that is a publishable finding in itself. If A1 beats A3 substantially, we have
reproduced Xu and IVDetect. Either way the experiment settles whether the AST channel earns its cost,
and it is cheap because it is one feature block toggled on and off.

Do **not** abstract operators or identifiers. JITGNN's "Special Token" variant did that and lost
0.09 AUC.

### 4.2 Not every field on the node is a model feature

Worth stating plainly, because the node table above mixes three different kinds of thing and only
one of them reaches the model.

| Tier | Fields | Goes into `x`? | Purpose |
|---|---|---|---|
| **1. Model features** | `type_id`, `edit_action`, `depth`, `n_children`, `sibling_index`, `subtree_size`, `is_leaf`, identifier sub-tokens, static-type sub-tokens, broadcast context | **yes** | what the GNN learns from |
| **2. Bookkeeping** | `file_path`, `before_span`, `after_span`, each span carrying `start_line`, `end_line`, `start_byte`, `end_byte` | **never** | resolving a mask back to a location |
| **3. Derived at report time** | the source text of the node | not stored | quoting the code in the report |

**Why the spans must not be features.** A raw line number as a model input lets the model learn that
defects cluster around line 200, which is an artefact of how this corpus's files happen to be laid
out, not a property of code. It would also be unstable under any edit above the node. They are
carried for addressing, not for learning.

**Byte offsets are worth carrying alongside line numbers.** tree-sitter returns them for free, and
they make quoting exact: `source[start_byte:end_byte]` is the node's text with no re-splitting and no
column arithmetic. Line numbers are what SARIF and GitHub want; byte offsets are what the renderer
wants. Carrying both costs two integers.

**Tier 3 is deliberately not stored.** Keeping the node's source text would multiply storage for
something reconstructible from the span plus the file, and the file is one `git show` away. See
[AST_DATA_AVAILABILITY §2.2](../AST/AST_DATA_AVAILABILITY.md#22-do-not-store-the-content-store-what-you-derive-from-it).

### 4.3 How a mask becomes a line, concretely

Using the real tree-sitter output for the design document's worked example:

```
source                              node                     span
-----------------------------------------------------------------------------
L3  if (store.size() > limit) {     if_statement             L3-5   b51-109
L3      store.size() > limit        binary_expression        L3-3   b55-75
L4          evict();                expression_statement     L4-4   b91-99
L6  return store.get(key);          return_statement         L6-6   b118-140
```

1. The mask puts weight on `if_statement`, node index *i*.
2. **Tightest-node descent.** Its children are `binary_expression` (L3-3) and `block` (L3-5). If a
   child carries at least `rho` of the parent's score, descend to it. This is what stops the report
   pointing at a whole method when one condition changed.
3. Read `after_span[i]` for the node we settled on: `{path, start_line, end_line, start_byte, end_byte}`.
4. Dedupe by containment, cap at `max_locations`.
5. Emit SARIF: `artifactLocation.uri = path`, `region.startLine = 3`, `region.endLine = 5`.
6. Quote the code for the prose by slicing `after[55:75]`, giving `store.size() > limit`.

Steps 5 and 6 use different fields of the same span, which is why both are carried.

Three things break this chain, all documented in
[AST_DATA_AVAILABILITY §12.4](../AST/AST_DATA_AVAILABILITY.md#124-the-chain-from-mask-to-annotation): the
loader currently drops everything except `x` and `edge_index`, deleted nodes have no after-side line,
and GitHub only renders annotations on lines inside the diff.

### 4.4 Two things the inventory forced

**The type vocabulary is a versioned artefact.** `type_id` indexes a learned embedding, so if a
grammar update shifts the mapping between training and inference, every row silently means something
else. Generate once, write to a file, hash it, store the hash with `graph_version`. Same bug class as
issue 8 in [KNOWN_ISSUES.md](../../../KNOWN_ISSUES.md).

**Two spans, not one.** A deleted node has no after-side line; a moved node has two. Both nullable,
at least one non-null. See
[AST_DATA_AVAILABILITY §12.3](../AST/AST_DATA_AVAILABILITY.md#123-one-span-is-not-enough).

---

## 5. The `comment` node

New, from the proposal evaluator's suggestion. **Nothing in the current pipeline collects review
comments**, verified: no `reviewComment`, `reviewThreads` or `reviews(` anywhere in the codebase, and
the only comment-shaped stored field is `linked_issue_comments_count`, which counts Jira comments on
the linked issue.

So this node is entirely new collection as well as new modelling.

### 5.1 Why it is worth it

Three pieces of evidence from the survey.

**It is the fourth most important factor in the largest catalogue.** Zhang 2023 measures explained
variance of PR decision factors: `same_user` 31.17%, `lifetime_minutes` 21.10%, `prior_review_num`
13.53%, **`has_comments` 11.97%**, `core_member` 5.29%.

**Review comments are mostly about defects.** Li 2017 classified 147,367 comments and found **defect
detecting is the largest category**: 42.5% in Rails, 50.6% in Elasticsearch, 33.1% in Angular.js.
That is a direct human-generated risk signal.

**It corroborates the process-risk axis.** Li found convention-violation comments concentrate on
external contributors (83.9%, 60.1%, 80.7%) and on a contributor's **first five submissions** (68.4%,
75.1%, 91.9%). That is independent evidence for what our coarse head is meant to capture
([EXTENDING_THE_GNN, the two axes](../../design/EXTENDING_THE_GNN.md#the-two-axes)).

### 5.2 Node features

One node per review comment.

| Group | Fields | Source | Literature basis |
|---|---|---|---|
| **Shape** | `comment_length`, `is_inline`, `is_core_team` | GitHub API | **Li 2017 §3.1** `Comment_length`, `Comment_type`, `Core_team` |
| **Content flags** | `has_link`, `has_ping`, `has_code`, `has_quote` | regex | Li 2017 `Link_inclusion`, `Ping_inclusion`, `Code_inclusion`, `Ref_inclusion` |
| **Similarity** | `sim_pr_title`, `sim_pr_desc` | Jaccard over tokens | Li 2017 `Sim_pr_title`, `Sim_pr_desc` |
| **Author role** | `by_pr_author`, `by_integrator`, `by_other` | GitHub API | Zhang `contrib_comment`, `inte_comment`, `other_comment` |
| **Timing** | `minutes_since_pr_open`, `comment_index` | GitHub API | Zhang `first_response_time` |
| **Taxonomy** | 11 L2 probabilities, or 4 L1 probabilities | a classifier we train | **Li 2017 §3.3**, the TSHC taxonomy |
| **Text** | TF-IDF or embedding of the cleaned comment | text | Li 2017 §3.2 |

**On the taxonomy block.** Li's TSHC reaches weighted F around 0.78 to 0.82, and the ablation says
the **regular-expression inspection rules contribute more than the composed features** (7.2 to 9.0
points against 2.9 to 3.0). So a rules-plus-TF-IDF classifier is a reasonable first implementation
and does not need a deep model. Treat the taxonomy as a later refinement, not a phase-one
requirement. Phase one is the shape, content and role features, which are all free from the API.

**Placeholders.** Li replaces code with `cmmcode`, links with `cmmlink`, and quotes with `cmmtalk`
before vectorising, keeping the fact that a reference existed while removing its vocabulary noise.
Cheap and worth copying.

### 5.3 Where a comment node attaches, and why this is the interesting part

GitHub's review comment API returns `path`, `line` and `diff_hunk` for **inline** comments. That
means an inline comment can be attached to the exact code it is about.

| Edge | From | To | When |
|---|---|---|---|
| `discusses` | `comment` | `pr` | always |
| `on_file` | `comment` | `file` | inline comments, via `path` |
| `on_method` | `comment` | `method` | inline comments, when `line` falls inside a method's span |
| `replies_to` | `comment` | `comment` | threaded replies |

**`on_method` is the edge that matters.** It creates a direct link between human review attention and
the code structure we are already modelling. Two consequences:

- For **prediction**, the model can learn that a method a reviewer questioned is riskier than one
  nobody mentioned, which is a signal nothing else in the graph carries.
- For **explanation**, it gives the report something strong to say: "a reviewer already raised a
  question on this method". That is corroboration from a human, not a model assertion, and it sits
  naturally in the findings section rather than the process-context section.

Resolving `line` to a method is free once method nodes exist with line spans, which is the same
machinery the explainer uses to go the other way.

### 5.4 The threat to validity, stated plainly

**Review comments can leak the answer.** If a reviewer writes "this will NPE when the cache is
empty", and the PR later gets an SZZ bug label from exactly that defect, then a model reading the
comment is partly reading the label rather than predicting it.

This is not fatal, because SZZ labels come from defects traced after merge and the comment precedes
the merge, so there is no temporal circularity. But it is real and it needs measuring, not asserting
away. **Required ablation: train with and without the comment text block, keep the structural comment
features in both arms.** If the text block carries most of the gain, be suspicious and report it.

A second, smaller issue: the code the comment was written about may no longer exist, because the
author addressed it. At T1 the AST is recomputed against the new head, so a comment's `line` may no
longer resolve. Attach to `file` when the line does not resolve, and count how often that happens.

---

## 6. Two-phase scoring, T0 and T1

The evaluator's suggestion is better than it first appears, because it resolves a tension the
literature keeps running into. Zhang 2023's warning is explicit: many of the strongest factors,
`lifetime_minutes`, `has_comments`, `num_comments`, `ci_failed_perc`, **are only known after review**,
and are therefore excellent for explaining a decision and unusable for scoring a PR at the moment it
opens.

Two phases turns that from a limitation into a product feature.

| | **T0, PR opens** | **T1, after review activity** |
|---|---|---|
| Node types present | pr, author, commit, file, method, ast | all of T0 **plus comment** |
| Anchor | `merge-base .. head` at open | `merge-base .. head` recomputed at the current head |
| Use | the first-look risk score | the refined score, after discussion |
| Features unavailable | every comment feature | none |

### 6.1 How to train one model for both

Three options, and only one is right.

| Option | Problem |
|---|---|
| Two separate models | doubles training and evaluation, and they would disagree on the same PR |
| One model, always with comments | **train and serve skew.** It would never see the T0 state it has to run in |
| **One model with comment-node dropout** | the model sees both states during training |

**Comment-node dropout.** During training, drop the comment nodes entirely with probability p on each
sample, and set the presence flag accordingly. The model then learns to operate with and without
them. This is not a new technique and it fits the architecture we already have, because the per-type
readout already emits presence flags for empty node types
([EXTENDING_THE_GNN §5.5](../../design/EXTENDING_THE_GNN.md#55-the-readout-and-why-depth-is-no-longer-the-question)).

**Evaluate T0 and T1 separately and report both.** The interesting number is the delta: how much does
review discussion improve the risk estimate. Nobody in the surveyed literature reports that, because
nobody scores the same PR twice.

### 6.2 What this does to the explanation

At T0 the report is as designed. At T1 the explainer runs again and the report gains a fourth thing
it can say, alongside the coarse verdict, the code findings and the process context: **what the
review has already surfaced**. Comment nodes selected by the mask become corroboration rather than
findings, since they are human statements rather than model claims.

One rule to fix now: **a comment node never becomes a code finding.** It can raise the prominence of
a method finding, and it can appear as corroboration, but the location and the severity must come
from the code side. Otherwise the tool starts reporting a reviewer's opinion back to that reviewer as
though the model had found it.

---

## 7. What we deliberately leave out

Recorded with reasons, because "we did not think of it" and "we considered it and declined" look the
same in a thesis otherwise.

| Left out | Why |
|---|---|
| **Personality traits** (`contrib_open`, `inte_neur`, and the 13 others) | require a Big Five inference model over comment text, weak effect in Zhang, and an ethical problem in scoring people's personalities |
| **Emotion features** | Zhang finds `perc_pos_emotion` worth 3.14% only when comments exist, and `perc_neg_emotion` not significant. Low value, high infrastructure cost |
| **Demographics** (`contrib_gender`, `contrib_country`, `same_country`) | inferred attributes about people, used to score their work. We are not doing this |
| **253 PMD rule counts** | Lenarduzzi 2021 is a **negative result** for acceptance prediction. Zhao reports they help for defect prediction, so this is a real candidate later, but it is a separate axis from the AST work and would confound it |
| **CI features** (`ci_failed_perc`, `ci_latency`) | genuinely predictive and genuinely unavailable at T0. A natural **T1** extension once the comment node proves the two-phase design works |
| **Program Dependence Graph** (IVDetect F4, F5) | control and data dependencies gave IVDetect its second-biggest jump, so this is the most promising thing on this list. Excluded now because it needs inter-procedural analysis, not just a parse |
| **LDA topic model** | Xu's mechanism, but we get the same effect from the CodeBERT vector we already compute. No topic model to maintain |
| **`followers`, `stars`** | Gousios dropped both because they cannot be computed at PR time. Our author encoder already drops the equivalents for leakage |

---

## 8. Experiment order

Each step is cheap relative to the one after it, and each answers whether the next is worth doing.

| # | Step | Question it answers | Depends on |
|---|---|---|---|
| **0** | Reproduce the current binary result | nothing is comparable without a baseline | none |
| **1** | `method` nodes with lizard measurements only, no parser, no ast nodes | does **any** structural signal help? | refs/pull fetch |
| **2** | Add the method identity text (Xu's AST paths) | does identifier semantics help, as Xu and IVDetect say? | tree-sitter |
| **3** | Add `ast` nodes, **arm A3 first**, bare structure | reproduce JITGNN's negative result, or fail to | step 2 |
| **4** | Add identifier and type sub-tokens, arms A1 then A2 | is the survey's common thread true on our data? | step 3 |
| **5** | Add the broadcast PR context vector | reproduce Xu's 0.13 AUC jump, or fail to | step 4 |
| **6** | Collect review comments, add `comment` nodes at T1 | does review discussion improve the estimate? | new collection |
| **7** | Comment-node dropout, evaluate T0 and T1 | the two-phase result nobody else reports | step 6 |

**Step 3 is the one to be honest about.** It is designed to reproduce a negative result. If bare AST
structure adds nothing on our data, that is worth reporting and it makes steps 4 and 5 the actual
contribution rather than incidental detail.

**Step 1 is the cheapest real test in the whole project.** `lizard` is already a pinned dependency,
it needs no parser, and if complexity deltas move no metric at all then the entire AST plan needs
rethinking before any of it is built.
