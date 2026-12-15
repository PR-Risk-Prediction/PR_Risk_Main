# Extending the GNN: Code-Level Features and Fine-Grained Risk Types

> Analysis of two candidate designs for adding AST/code-structure features to the existing
> heterogeneous GNN and moving from binary buggy/non-buggy to fine-grained risk types.
>
> Prerequisite: [GNN_ARCHITECTURE.md](../inherited/GNN_ARCHITECTURE.md) — what the current model does.
>
> Reference paper: *Defect Prediction With Semantics and Context Features of Codes Based on
> Graph Representation Learning* (Xu, Wang & Ai — IEEE Trans. Reliability 70(2), 2021).

---

## Contents

1. [The starting position](#1-the-starting-position)
2. [What the reference paper actually does](#2-what-the-reference-paper-actually-does)
3. [The catch that changes both designs](#3-the-catch-that-changes-both-designs)
4. [Idea 1 — two stacked GNNs](#4-idea-1--two-stacked-gnns)
5. [Idea 2 — one unified graph](#5-idea-2--one-unified-graph)
   - [5.1 The running example](#51-the-running-example)
   - [5.2 The two new node types](#52-the-two-new-node-types)
   - [5.3 The graph, drawn](#53-the-graph-drawn)
   - [5.4 Building the graph](#54-building-the-graph)
     - [Does it need bounding at all?](#542-does-it-need-bounding-at-all)
     - [5.4.4 Dependence edges, and why the AST stays](#544-dependence-edges-and-why-the-ast-stays)
   - [5.5 The readout, and why depth is no longer the question](#55-the-readout-and-why-depth-is-no-longer-the-question)
   - [5.6 What this costs, and what stays uncertain](#56-what-this-costs-and-what-stays-uncertain)
   - [5.7 What the counterfactual explainer needs from the graph](#57-what-the-counterfactual-explainer-needs-from-the-graph)
6. [Labels and active learning — the objection that decides it](#6-labels-and-active-learning--the-objection-that-decides-it)
   - [Multi-label, not multi-class](#the-label-is-a-vector-of-four-independent-yesno-answers)
   - [`Non-risky` is not a fifth output](#non-risky-is-not-a-fifth-output)
   - [Why train the binary head at all?](#two-questions-that-turn-out-to-be-one-question)
   - [The two axes](#the-two-axes)
   - [Where the resolved PRs attach, and imbalance](#where-the-resolved-prs-should-attach-and-how-to-handle-imbalance)
   - [Should the two heads be forced to agree?](#should-the-two-heads-be-forced-to-agree)
   - [One round, in order](#one-round-in-order)
   - [Every arrow, and what travels on it](#every-arrow-and-what-travels-on-it)
   - [What is labelled, what is not](#what-is-labelled-what-is-not-and-what-a-round-actually-does)
7. [Recommendation](#7-recommendation)
8. [A staged plan](#8-a-staged-plan)
9. [The data-engineering blocker](#9-the-data-engineering-blocker)
- [Appendix — Supervisor presentation](#appendix--supervisor-presentation)

---

## 1. The starting position

Two facts from the current implementation frame everything below.

**The model already has *some* code signal.** Each `file` node carries a 768-dim CodeBERT embedding
of that file's patch. So the claim "the GNN uses no code features" is not quite right — it uses
**lexical** code semantics. What it lacks is **structural** code semantics: no AST, no control flow,
no data flow. And the patch is truncated at 128 tokens (~10–20 lines of Java), frozen (CodeBERT is
never fine-tuned), and is a diff fragment rather than parseable source.

**The architecture is already heterogeneous.** It has 4 node types, 10 edge types, a per-node-type
input projection, and a `HeteroConv` that keeps one convolution per edge type. Adding a fifth node
type is an *additive* change, not a redesign. This matters more than anything else in this document.

### The graph as it stands today

A concrete instance — one PR, three commits, two authors, four files. Every diagram later in this
document is a modification of this one, so it is worth fixing in mind. Edges are drawn undirected
for readability; in the real graph each has a forward and a reverse direction.

```mermaid
graph TD
    PR(("PR"))
    AX(("Author X"))
    AY(("Author Y"))
    CA(("Commit A"))
    CB(("Commit B"))
    CC(("Commit C"))
    F1(("File 1"))
    F2(("File 2"))
    F3(("File 3"))
    F4(("File 4"))

    AX --- PR
    AX --- CA
    CA --- PR
    CB --- PR
    CC --- PR
    F1 --- CA
    F2 --- CA
    F3 --- CA
    F1 --- F2
    F3 --- CB
    AY --- CB
    AY --- CC
    F4 --- CC

    classDef pr fill:#f9a825,stroke:#333,color:#000
    classDef auth fill:#d48fb0,stroke:#333,color:#000
    classDef com fill:#90b8e0,stroke:#333,color:#000
    classDef fil fill:#a5d6a7,stroke:#333,color:#000
    class PR pr
    class AX,AY auth
    class CA,CB,CC com
    class F1,F2,F3,F4 fil
```

`File 1 — File 2` is a `relates_to` edge (same directory, or a parsed import). `File 3` is touched by
two commits. `Author Y` authored two commits but did not open the PR, so has no `created` edge to it.
The classification head reads the **PR node** after 2 rounds of message passing.

---

## 2. What the reference paper actually does

Stripped to its mechanics:

**1. Parse both versions.** Take the Java class *before* the bug fix and *after* it. Parse both into
ASTs (Java has 88 node types — `MethodInvocation`, `IfStatement`, `SimpleName`, …), and map each
type to an integer.

**2. Find what changed — GumTree.** Compute the tree edit distance between the buggy AST and the
fixed AST. Nodes appearing in the edit script are **mismatched nodes** — the syntactic footprint of
the fix.

**3. Prune — the part you were interested in.** An AST can have thousands of nodes (their largest:
2,684) while only a few dozen changed. Keeping only the changed nodes gives a "highly discrete and
incomplete" fragment; keeping everything drowns the signal. Their solution: treat the AST as an
undirected graph and run **Louvain community detection**, which greedily maximises modularity

```
Q = (1/2m) · Σᵢⱼ [ Aᵢⱼ − kᵢkⱼ/2m ] · σ(cᵢ,cⱼ)
```

Then **keep only the communities that contain at least one mismatched node**, and if those
communities are disconnected, join them at their roots. The result is a *defect subtree*: the change
plus its tightly-coupled syntactic neighbourhood, with unrelated code dropped. This is the
"minimising the AST" idea — and note it is a graph-clustering trick, not a heuristic about
statements or methods.

**4. Add concepts.** Identifier text (class names, method names, variables) is extracted by node
type, run through **LDA topic modelling**, and each node gets a topic vector as an extra attribute.
This is their "semantics and context".

**5. Classify.** Each node = (type embedding, changed-or-not flag, concept vector). Feed the subtree
to a GNN and do graph classification. They compare GCN/GAT/GIN/SAGE/SGC and report **AUC ≈ 0.825**,
beating CK-metric baselines and a DBN cross-project method. Their ablation shows the concept
features contribute significantly.

### How they handle depth — three choices worth copying

They faced the same "how do I get information from deep in a tree to the classifier" problem, and
answered it in three ways that are all directly relevant to us.

**a. Readout is max-pooling over *every* node, not the root.** Their graph-level vector is

> `H_G = READOUT({ H_v^(L) : v ∈ V })`  — Eq. 3, with max-pooling named as the operation used

so **every node contributes to the decision directly**, no matter how deep in the tree it sits. This
is the single most important detail for us, and it is developed in
[§5.5](#55-the-readout-and-why-depth-is-no-longer-the-question).

**b. Depth is a tuned hyperparameter, searched wide.** `n_layers ∈ {1, 3, 5, 7, 9}`, explored by
Bayesian optimisation alongside hidden size and dropout. They did not reason their way to a layer
count — they measured it. Given that our own hop counts cannot be determined analytically either,
this is the honest approach.

**c. Their best model is SGC, which makes depth cheap.** GCN and SGC were consistently the top two;
SGC took the **highest average AUC** and ran **25% faster** than GCN, and it is the model used for
the headline GNN-DP comparison. That matters because Simple Graph Convolution removes the
nonlinearity *between* propagation steps — K hops collapse into a single linear operator on
K-hop-propagated features. Depth stops being a stack of layers to train and becomes a precomputable
propagation, which is exactly why they could afford to search up to 9.

One honest caveat: SGC removes the *optimisation* difficulty of depth, not smoothing itself.
Repeated propagation still averages neighbourhoods, so representations still converge as K grows —
you just no longer pay for it with vanishing gradients and hard-to-train stacks.

---

## 3. The catch that changes both designs

**The paper's task is not our task.**

> "If a defect was successfully fixed, the class **before** being fixed was treated as a defect
> sample, and the class **after** being fixed was treated as a nondefect sample."

So the paper asks: *given a Java class, is this the buggy version or the fixed version?* Both
versions exist at labelling time, and the pruning is defined by the diff **between buggy and fixed
code**.

Our task asks: *given a PR right now, will it turn out to introduce a bug?* At that moment **the fix
does not exist**. You cannot compute GumTree against a fixed AST that has not been written.

This is not a minor detail — it invalidates a direct port of the method, and it applies equally to
both of your ideas.

### The fix: re-anchor the diff on the PR's own change

The paper's real insight is *"focus the AST on the region that changed, keep its syntactic
neighbourhood, discard the rest."* That insight survives if you change which two trees you diff:

| | Paper | Our adaptation |
|---|---|---|
| Tree A | buggy version of the file | file at **`merge-base(main, pr_head)`** |
| Tree B | fixed version of the file | file at the **PR head commit**, which is `commits[-1].sha` |
| Mismatched nodes | what the fix touched | **what the PR touched** |
| Available at prediction time? | ❌ no | ✅ yes |

Everything downstream — pruning, node-type encoding, changed-node flags, GNN — then works unchanged.
You lose nothing except the ability to say "this is the exact fix footprint", which you never had at
inference anyway.

> ### Corrected 2026-09-14, after checking against the data
>
> An earlier draft of this section named the two sides **"parent commit"** and **"merge commit"**, and
> said both were available from the local clones through PyDriller. **Both claims were wrong.** The
> table above is the corrected version. Full evidence in
> [impl/AST/AST_DATA_AVAILABILITY.md](../impl/AST/AST_DATA_AVAILABILITY.md).
>
> **The merge commit is the wrong anchor.** It does not exist when a pull request is opened, which is
> exactly when the model has to run, so training on it is train and serve skew. It also folds in
> changes made in response to review, which is the thing we are trying to predict ahead of. Measured
> on Kafka, **40% of pull requests have no `merge_commit_sha` at all**: it is null for every CLOSED
> and every OPEN pull request, and OPEN is the inference case.
>
> **The parent of the first commit is also wrong.** It is where the contributor branched, which for a
> long-lived branch can be far behind the base, so the diff would sweep in everyone else's work.
> 32 of 800 sampled pull requests also have a commit list that is not ordered by date, because rebases
> rewrite author dates, so "first" and "last" by date are not reliable.
>
> **The local clones cannot serve the PR side.** A default clone fetches `refs/heads/*` and
> `refs/tags/*`. Kafka squash merges almost everything, only 42 of the last 2,000 commits on `trunk`
> have more than one parent, so PR commits never become ancestors of main and the clone has never seen
> them. Verified on eight squash-merged pull requests: the squash commit is present and the head
> commit is missing, eight times out of eight. PyDriller traverses that same clone, so it cannot
> expose `source_code_before` for a commit the clone does not contain.
>
> **What does work.** `refs/pull/N/head` survives the merge whatever the strategy, and resolves to
> exactly the `commits[-1].sha` already stored in MongoDB, verified on five squash-merged pull
> requests. One `git fetch origin '+refs/pull/*/head:refs/remotes/origin/pr/*'` per repository makes
> every PR commit local, after which `git merge-base` and `git show` give both sides with no API calls
> and no rate limits. The original paragraph's conclusion, that this is free and local, survives. Only
> the route to it changes.

Two smaller adaptations worth noting:

- **Java and Scala, not Python.** Python's `ast` cannot parse this corpus. You need `tree-sitter`
  (multi-language, error-tolerant), `javalang`, or JavaParser/Spoon via a JVM subprocess.
  **Measured: Scala is 28% of the changed JVM files**, 16,590 rows against 43,163 Java, so it is too
  large to drop. That rules out `javalang`, which is Java only, and it rules out official GumTree as
  a universal differ, since GumTree ships no Scala frontend. `tree-sitter` has maintained Java and
  Scala grammars with prebuilt wheels and is the only option that covers both.
- **LDA concepts are optional.** The current graph already embeds identifier-bearing text with
  CodeBERT. Re-using CodeBERT on the node's identifier span is probably a better modern substitute
  for the paper's 2021 LDA topics, and avoids maintaining a topic model.

---

## 4. Idea 1 — two stacked GNNs

> Stage 1: existing GNN predicts buggy / non-buggy. Stage 2: for the PRs it flags buggy, build an
> AST graph and predict the risk type.

```mermaid
graph LR
    subgraph S1["STAGE 1 -- existing graph, no code structure"]
        direction TB
        PR1(("PR"))
        A1(("Author"))
        C1(("Commit"))
        FA(("File"))
        FB(("File"))
        A1 --- PR1
        C1 --- PR1
        FA --- C1
        FB --- C1
        FA --- FB
    end

    S1 --> M1["GNN 1<br/>binary head"]
    M1 --> D{"buggy?"}
    D -->|"no"| STOP["done<br/>no risk type ever assigned"]
    D -->|"yes"| S2

    subgraph S2["STAGE 2 -- code structure added, buggy PRs only"]
        direction TB
        PR2(("PR"))
        C2(("Commit"))
        F2A(("File"))
        M2A["method"]
        M2B["method"]
        C2 --- PR2
        F2A --- C2
        M2A --- F2A
        M2B --- F2A
    end

    S2 --> M2["GNN 2<br/>4-label risk head"]
    M2 --> OUT["risk vector"]

    classDef pr fill:#f9a825,stroke:#333,color:#000
    classDef auth fill:#d48fb0,stroke:#333,color:#000
    classDef com fill:#90b8e0,stroke:#333,color:#000
    classDef fil fill:#a5d6a7,stroke:#333,color:#000
    classDef meth fill:#ce93d8,stroke:#333,color:#000
    classDef bad fill:#ef9a9a,stroke:#c62828,color:#000
    class PR1,PR2 pr
    class A1 auth
    class C1,C2 com
    class FA,FB,F2A fil
    class M2A,M2B meth
    class STOP bad
```

The red box is the problem. Everything routed there is finished — and stage 1's false negatives are
routed there.

### Your own objection is the right one

You wrote that code features "can only be added later for buggy ones", and that is exactly the
problem. But it is worth being precise about *why* it hurts, because there are two separate costs.

**Cost A — code signal cannot help the binary decision.** Stage 1 remains blind to structure. If
AST features carry information about whether a change is risky at all, that information is
unavailable precisely where the hardest decision is made.

**Cost B — error propagation, which is worse.** Stage 2 only ever sees PRs that stage 1 called
buggy. Every stage-1 **false negative is unrecoverable** — a genuinely risky PR that stage 1 misses
can never be assigned a risk type. Your final recall is capped at stage 1's recall, whatever stage 2
does. With the current class imbalance, stage-1 recall is the binding constraint on the whole
system, and stage 2 cannot improve it.

There is also a subtler statistical issue: stage 2 is trained on the *true* buggy PRs but applied at
inference to the *predicted* buggy PRs. Those are different distributions — the predicted set is
contaminated with false positives that the training set never contained. Models degrade on this
shift unless you deliberately train stage 2 on stage-1 outputs (which needs careful
cross-fitting to avoid leaking stage 1's training data).

### What it has going for it

Genuinely non-trivial advantages, and they matter under a thesis deadline:

- **The existing model is untouched.** No risk of regressing a working, tuned, calibrated pipeline.
- **Two smaller problems.** Each stage can be debugged, tuned, and reported separately.
- **Fewer risk-type labels needed.** You only need labels for buggy PRs, not the whole corpus —
  meaningful when labels come from an expensive LLM oracle.
- **It matches the existing risk-scoring stage.** Calibration and ChiMerge bands already consume a
  stage-1 probability and would keep working as-is.

### Verdict

A reasonable fallback, and a poor primary design. Cost B is structural: **the cascade permanently
caps recall at stage 1's recall**, which is the metric a reviewer will attack first in a defect-
prediction thesis.

---

## 5. Idea 2 — one unified graph

> One heterogeneous graph carrying both PR-level and code-level information, one model, one
> multi-label head over four independent risk types.

You described this as "not clear and not well defined". I think it is more tractable than it looks,
because the existing architecture was built in a way that accommodates it.

### Why it is more concrete than it seems

Adding code structure means adding a node type and connecting it to `file`. Everything the model
needs to handle that already exists:

**1. Per-node-type input projections.** `model_definition.py:48-55` builds one MLP per node type
from a `node_feature_dims` dict. A new type needs one more entry — no architectural change.

**2. `HeteroConv` keeps one convolution per edge type.** Adding `('method', 'part_of', 'file')` — or
`('ast', 'part_of', 'file')` for the fine-grained variant — plus its reverse means appending two
entries to the `edge_types` list at `model_definition.py:59-70`. The message-passing machinery is
unchanged.

**3. There is already a worked precedent in this repo.** The `pr_file_link_07_03` branch adds
"sibling PR" nodes and edges — new node type, new edge types, updated encoders, updated
visualisation, updated data loader, plus an ablation with committed checkpoints
(`jit_gnn_comp_with_sibling.pt` vs `..._wo_sibling.pt`). **Read that branch's diff as a template
for the exact operation you need.** Someone on the team has already done this once.

**4. The patch text is already stored in every graph.** `graph['file']['patch']` keeps the raw patch
alongside the features, so existing graphs carry the raw material.

### Where the new nodes attach

Code-structure nodes hang off the **file** they belong to. That is the only attachment point, and
the rest of the graph is untouched. Below is the same instance from
[§1](#the-graph-as-it-stands-today) with `method` nodes drawn in purple. Each purple node also carries
its own change subtree of `ast` nodes, drawn in [§5.3](#53-the-graph-drawn) and left out here to keep
the overall shape readable.

```mermaid
graph TD
    PR(("PR"))
    AX(("Author X"))
    AY(("Author Y"))
    CA(("Commit A"))
    CB(("Commit B"))
    CC(("Commit C"))
    F1(("File 1"))
    F2(("File 2"))
    F3(("File 3"))
    F4(("File 4"))

    M1["method get"]
    M2["method put"]
    M3["method evict"]
    M4["method flush"]

    AX --- PR
    AX --- CA
    CA --- PR
    CB --- PR
    CC --- PR
    F1 --- CA
    F2 --- CA
    F3 --- CA
    F1 --- F2
    F3 --- CB
    AY --- CB
    AY --- CC
    F4 --- CC

    M1 -. part_of .- F1
    M2 -. part_of .- F1
    M3 -. part_of .- F3
    M4 -. part_of .- F4

    classDef pr fill:#f9a825,stroke:#333,color:#000
    classDef auth fill:#d48fb0,stroke:#333,color:#000
    classDef com fill:#90b8e0,stroke:#333,color:#000
    classDef fil fill:#a5d6a7,stroke:#333,color:#000
    classDef meth fill:#ce93d8,stroke:#6a1b9a,color:#000
    class PR pr
    class AX,AY auth
    class CA,CB,CC com
    class F1,F2,F3,F4 fil
    class M1,M2,M3,M4 meth
```

Only files that the PR actually changed get `method` nodes, and only for the methods the PR touched —
`File 2` gets none here because the PR changed only a comment in it. A change outside any method, such as
an import or a field, goes to a `<file-scope>` method node of its file.

Two granularity options. The choice matters more than anything else here, and the difference is
easiest to see on a real example — so the rest of this section works one all the way through.
Every number below was produced by actually parsing the code with `javalang` and measuring
complexity with `lizard`, not estimated.

### 5.1 The running example

A PR modifies one method. Before (at the merge base):

```java
class Cache {
    String get(String key) {
        return store.get(key);
    }
}
```

After (at the PR head) — the PR adds an eviction check:

```java
class Cache {
    String get(String key) {
        if (store.size() > limit) {
            evict();
        }
        return store.get(key);
    }
}
```

Parsed, that is **9 AST nodes before** and **16 after**:

```
BEFORE (9 nodes, max depth 5)          AFTER (16 nodes, max depth 6)
CompilationUnit                        CompilationUnit
  ClassDeclaration                       ClassDeclaration
    MethodDeclaration                      MethodDeclaration
      ReferenceType                          ReferenceType
      FormalParameter                        FormalParameter
        ReferenceType                          ReferenceType
      ReturnStatement                        IfStatement            ← added
        MethodInvocation                       BinaryOperation      ← added
          MemberReference                        MethodInvocation   ← added
                                                 MemberReference    ← added
                                               BlockStatement       ← added
                                                 StatementExpression← added
                                                   MethodInvocation ← added
                                             ReturnStatement
                                               MethodInvocation
                                                 MemberReference
```

The 7 nodes marked `← added` are the **mismatched nodes** — GumTree's edit script, i.e. the
syntactic footprint of this PR's change. Pruning keeps those plus their ancestors up to the
enclosing method, giving a **pruned subtree of 8 nodes** out of 16.

That subtree is the shared starting point. The two options differ entirely in *what you do with it*.

### 5.2 The two new node types

The change subtree is kept. It becomes part of the graph, and two node types are added rather than
one.

| Node type | One per | Carries |
|---|---|---|
| `method` | changed method | readable measurements a reviewer can act on |
| `ast` | node of the pruned change subtree | the syntax itself: kind, edit action, position |

The split matters and is not redundancy. The `ast` nodes carry **arrangement**, which is what a
histogram of counts cannot express: an `if` wrapping a return and an `if` placed after it contain the
same constructs and differ only in how they are arranged. The `method` node carries **the things
that have to be shown to a human**, because an explanation that selects a subtree still has to be
reported as "complexity went from 4 to 9", and that sentence has to come from somewhere.

#### The `method` node

One per changed method, attaching to its file and to nothing else. Its features are chosen to be
readable, because they end up in the reviewer's report.

For the running example, the method `Cache.get` with the eviction check added:

| Field | Value | |
|---|---:|---|
| `cyclomatic_before` | 1 | *(lizard)* |
| `cyclomatic_after` | 2 | the `if` adds a branch |
| `cyclomatic_delta` | **+1** | the classic defect predictor |
| `nloc_before` / `nloc_after` | 3 / 6 | |
| `max_depth_before` / `after` | 5 / 6 | nesting |
| `token_count_delta` | +16 | |
| `subtree_size` | 8 | how many `ast` nodes it has in the graph |
| `n_inserted` / `n_deleted` / `n_updated` / `n_moved` | 7 / 0 / 0 / 0 | edit script summary |
| `change_kind` | modified | added, modified, deleted or renamed |
| `parse_ok` | 1 | zero-filled with a flag when the parser fails |
| `n_IfStatement`, `n_TryStatement`, `n_CatchClause`, … | 1, 0, 0, … | a short histogram of risk-relevant kinds |

Roughly 25 numbers, plus a small embedding of the **method name and signature**. That last one is
cheap, since the text is a few tokens, and it carries real signal for risk *typing*: a change to
something called `authenticate` or `decryptToken` is a different proposition from a change to
`getDisplayName`, and no structural measurement expresses that.

The node stays lean, around 90 dimensions. There is no large embedding of the method body here,
because the body is now represented by the `ast` nodes and the file node already carries a patch
embedding.

#### The `ast` node

One PyG node type, not one per syntax kind. This is the part that trips people up. You might expect
`IfStatement`, `MethodInvocation` and `BinaryOperation` to each become a node type, which for Java
would mean 88 node types, 88 input projections and a combinatorial explosion of relations. Nobody
does that.

Instead the kind becomes a **categorical feature**, an integer id that the model turns into a learned
vector through `nn.Embedding`. So the model learns one representation of what an if-statement means
and reuses it at every occurrence.

The pruned eight-node subtree becomes this node table:

| `ast` node | kind | `type_id` | edit action | `depth` | line span |
|---:|---|---:|---|---:|---|
| 0 | `MethodDeclaration` | 7 | unchanged | 2 | 12 to 20 |
| 1 | `IfStatement` | 5 | **inserted** | 3 | 14 to 16 |
| 2 | `BinaryOperation` | 0 | **inserted** | 4 | 14 |
| 3 | `MethodInvocation` | 8 | **inserted** | 5 | 14 |
| 4 | `MemberReference` | 6 | **inserted** | 5 | 14 |
| 5 | `BlockStatement` | 1 | **inserted** | 4 | 14 to 16 |
| 6 | `StatementExpression` | 11 | **inserted** | 5 | 15 |
| 7 | `MethodInvocation` | 8 | **inserted** | 6 | 15 |

Nodes 3 and 7 are both `MethodInvocation` and share `type_id = 8`. The embedding table is shared
across every occurrence, which is the whole point.

**The edit action is a five-way field, not a yes-or-no flag.** GumTree produces an edit script whose
actions are insert, delete, update and move, so the fifth value is unchanged. Keeping all five is
free once the diff has run, and it is more informative than a binary changed marker: a moved block
and an inserted block are different kinds of risk.

Feature vector per node:

```
[ type_embedding(type_id) : 32 ] ++ [ edit_action one-hot : 5 ]
                                 ++ [ depth, n_children, sibling_index, subtree_size, is_leaf ]
```

Around 42 dimensions, plus an optional 32-dim embedding of the identifier text for leaves that carry
a name or a literal. Small on purpose. The information lives in the structure, not in fat vectors.

#### Line spans are stored, not learned

Every `ast` node carries a span on each side it exists on: `after_span` on the PR's head version and
`before_span` on the merge base, each with start and end lines and byte offsets, plus the file path.
A deleted node has only a base span and an inserted node only a head span.

**These are bookkeeping, not features.** They are never fed to the model. A raw line number is
meaningless as a signal and would let the model learn position artefacts. They exist so that code can
be addressed. The counterfactual explainer places every edit with them: it deletes an inserted
statement by its head span, restores a deleted one from its base span, and reports each edit as lines
in a diff. Byte offsets make the edit exact, and lines make it readable. See
[EXPLAINABILITY.md §10](EXPLAINABILITY.md#10-what-a-counterfactual-resolves-to).

#### The edges

Three new relations, each with a reverse, on top of the ten that already exist.

| Relation | From | To | What it does |
|---|---|---|---|
| `child_of` | `ast` | `ast` | the tree itself. Carries **arrangement** |
| `in_method` | `ast` | `method` | attaches **every** node of a subtree to its method |
| `part_of` | `method` | `file` | attaches the method to the file it lives in |

**`in_method` connects every AST node, not just the subtree root.** That is a deliberate choice and
it does two jobs at once.

It removes depth as a structural problem. If only the root attached, information from a leaf would
have to climb the whole tree before reaching the method, so the required number of message-passing
rounds would depend on how deep the tree happens to be, which is not knowable in advance. With every
node attached, an `ast` node is one hop from its method regardless of tree depth, and the graph's
diameter stops depending on the syntax.

It also gives the method node a learned summary of its own subtree for free. At one hop with mean
aggregation, the method node receives the average of its AST nodes, which is a learned version of the
histogram that would otherwise be computed by hand. `child_of` then adds what the average cannot
express, which is how those nodes are arranged.

The aggregator matters more here than elsewhere. Mean gives "what this change looks like overall",
max gives "the single most alarming element in it". Risk is often driven by one element, so this is
worth ablating rather than assuming.

#### Optional: dependence edges

Two further relations are an **ablation arm**, not part of the base design (Decision 3 of
[EXPLAINABILITY.md](EXPLAINABILITY.md#in-one-page)). Both connect statement-level `ast` nodes inside
one method, and both have reverses.

| Relation | From | To | What it carries |
|---|---|---|---|
| `flows_to` | the statement that defines a local variable or parameter | a statement that uses that definition | **data dependence**: where a value goes |
| `controls` | a branch or loop condition | a statement whose execution it decides | **control dependence**: what a condition guards |

`child_of` says how the code is arranged. These two say how it behaves: a null check `controls` the
dereference it guards, and an assignment `flows_to` the call that uses it. How they are built, and
why the AST stays as the backbone, is in [5.4.4](#544-dependence-edges-and-why-the-ast-stays).

### 5.3 The graph, drawn

Same running example. Eight `ast` nodes, one `method` node, attached to the existing graph.

```mermaid
graph BT
    subgraph SUB["pruned change subtree for Cache.get"]
        direction BT
        N3["MethodInvocation<br/>inserted"] --> N2["BinaryOperation<br/>inserted"]
        N4["MemberReference<br/>inserted"] --> N2
        N7["MethodInvocation<br/>inserted"] --> N6["StatementExpression<br/>inserted"]
        N6 --> N5["BlockStatement<br/>inserted"]
        N2 --> N1["IfStatement<br/>inserted"]
        N5 --> N1
        N1 --> N0["MethodDeclaration<br/>unchanged"]
    end

    ME(("method<br/>get"))
    F1(("Cache.java"))
    CA(("Commit A"))
    PR(("PR"))

    SUB -.->|"in_method<br/>every node"| ME
    ME -->|"part_of"| F1 --> CA --> PR

    classDef ast fill:#b39ddb,stroke:#4527a0,color:#000
    classDef meth fill:#ce93d8,stroke:#6a1b9a,color:#000
    classDef prc fill:#f9a825,stroke:#333,color:#000
    classDef com fill:#90b8e0,stroke:#333,color:#000
    classDef fil fill:#a5d6a7,stroke:#333,color:#000
    class N0,N1,N2,N3,N4,N5,N6,N7 ast
    class ME meth
    class PR prc
    class CA com
    class F1 fil
```

Arrows inside the subtree are `child_of` reversed, drawn pointing the way information travels. The
dotted arrow stands for eight `in_method` edges, one from each node, drawn once to keep the picture
readable.

Six node types and sixteen relations in total. The existing ten are untouched.

### 5.4 Building the graph

Per pull request, offline, once.

1. **Recover both versions.** For every changed file, read the version at the parent of the first
   commit and the version after the last commit, from the local clone. Both are complete files, so a
   parser can read them. A unified diff cannot be parsed and is not used for this.
2. **Parse both sides** into ASTs.
3. **Diff the trees** with GumTree, producing an edit script of insert, delete, update and move
   actions plus a mapping between the two trees.
4. **Find the changed methods.** A method is changed if its subtree contains at least one edited
   node. Comments never count as edits, so a file changed only in comments or whitespace contributes no
   method nodes. A change outside any method, such as an import, a field or an annotation, goes to a
   `<file-scope>` method node of its file. A method that only lost code to another method is changed as
   well: the code is drawn where it arrived, and the method it left keeps its own node. (Built this way in
   S9, November 2026. An earlier draft of this step left imports out.)
5. **Prune.** For each changed method, keep every edited node, every ancestor up to the enclosing
   method declaration, and the descendants of edited nodes down to a fixed depth so that what was
   inserted is visible. Everything else is dropped. With the dependence arm on, the method's
   dependence edges are derived first, and the retained set also keeps every statement one
   dependence hop from a changed statement, with its subtree: a one-hop slice
   ([5.4.4](#544-dependence-edges-and-why-the-ast-stays)).
6. **Record the size**, and apply a bound only under the conditions in [5.4.2](#542-does-it-need-bounding-at-all).
7. **Emit** one `method` node per changed method and one `ast` node per retained subtree node, with
   `child_of`, `in_method` and `part_of` edges, `flows_to` and `controls` when the dependence arm is
   on, and with line spans attached as bookkeeping.
8. **Stamp the version** and store.

#### 5.4.1 Pruning is deterministic

The reference study prunes by running Louvain community detection over the tree and keeping the
communities that contain a changed node, joining them by their roots where they are disconnected. We
use the ancestors-and-descendants rule above instead, for one reason that matters to the evaluation:
community detection is stochastic, so the same pull request could produce different graphs on
different runs, and the explanation stability experiments would then be measuring graph variance
rather than explainer variance. A deterministic rule keeps those two apart.

The counterfactual explainer adds a second, stronger reason. It edits a pull request's source and
rebuilds the graph through this pipeline for every candidate it scores, hundreds of times per pull
request. Its first test is that rebuilding the unedited source reproduces the stored graph exactly
([EXPLAINABILITY.md §4](EXPLAINABILITY.md#the-incremental-rebuild)). With a stochastic pruner that
test could never pass, and a score change after an edit could come from the pruner rather than from
the edit.

#### 5.4.2 Does it need bounding at all?

The instinct to cap graph size is a reasonable one, and an earlier draft of this document did cap it
at fixed numbers. **Those numbers were invented and the caps have been removed.** A threshold that
cannot be justified is not defensible in a thesis, and on inspection most of the reasons for having
one do not survive.

**Three arguments for capping, and why two of them fail.**

*Dilution across node types.* This is the argument that hundreds of syntax nodes would drown out a
handful of process nodes. It fails, because the readout pools each node type to a fixed width before
concatenating
([5.5](#55-the-readout-and-why-depth-is-no-longer-the-question)). Three hundred `ast` nodes and one
`author` node contribute exactly the same number of values. Node count has no effect on how much
influence a type carries.

*Dilution within the `ast` type.* This one is real in principle: mean-pooling a large set of syntax
nodes, of which only a few are the actual change, buries the signal. It is handled by the hierarchy
rather than by a cap. Every syntax node also belongs to a `method` node, so a risky method's subtree
is summarised at its own method node first, and the max-pool over `method` nodes then selects it
without averaging it against every other changed method.

*Compute.* Sparse message passing costs roughly one operation per edge per layer. A graph of a few
thousand nodes at `hidden_dim = 128` and two layers is not a meaningful cost on a GPU. **The
objection that a large graph is expensive to run is, for the average case, simply correct and the
cap was not buying anything.**

**What the published evidence actually says.** The reference study reports its dataset directly:
each sample is one defective subtree, and *"the largest subtree contained 2704 nodes, while the
smallest contained five nodes"*. They applied **no cap**. They trained five different GNN
architectures across that whole range and reported the distribution as a property of the data. That
is direct evidence that subtrees at this scale are workable without truncation, and it is the only
evidence any number in this section could be anchored to.

**Why it cannot simply be inherited.** Their unit of analysis is one subtree. Ours is a pull request,
which may touch many files and many methods, so our node counts are the sum of many of their samples.
A pull request changing two hundred methods is not comparable to anything they measured. So their
result licenses "do not cap a subtree", not "do not bound a pull request".

**Where the cost actually binds, and it is not the predictor.** The explainer is the expensive
consumer of graph size, for two compounding reasons. The counterfactual explainer scores up to a few
hundred candidate edits per flagged verdict, and each one is a rebuild of one file plus a full
forward pass over the edited graph. And it cannot reuse the embedding cache, because every candidate
is a different graph
([EXPLAINABILITY.md](EXPLAINABILITY.md#the-cost-does-not-inherit-the-loops-shortcut)). The
GNNExplainer baseline has the same problem for a different reason: it optimises a mask of shape
`(N, F)` per node type for on the order of a hundred steps, re-encoding the masked graph each step.
So a graph that is cheap to predict on can still be expensive to explain, and the binding constraint
moved downstream when the subtree entered the graph.

**And the real failure mode is the tail, not the mean.** Pull request size is heavy-tailed. Most are
small, and a few are enormous refactors touching hundreds of files. Training batches graphs together
by concatenating them, so a single outlier graph in a batch causes the memory failure, not the
average graph. That is a variance problem, and a cap on the mean is the wrong instrument for it.

#### 5.4.3 What we do instead

**Measure first, then decide.** The distribution of pruned node counts per pull request is computed
over the corpus before any bound is considered. This needs parsing and diffing only, no training, and
it is the only defensible basis for a threshold. The median, 90th, 99th percentile and maximum are
reported as a property of the dataset, in the same way the reference study reported its range.

**No cap by default.** Every retained syntax node enters the graph.

**Handle the tail by batching, not by discarding.** Batches are formed on a **node budget** rather
than a fixed graph count, so a batch holds as many graphs as fit within a memory bound and a single
very large graph simply gets a smaller batch, or a batch to itself. This removes the outlier problem
without losing any data, and it is standard practice for graph datasets with skewed sizes.

**If a bound is ever needed, it goes on methods, not on nodes within a method.** This is worth being
explicit about, because the earlier draft had it the wrong way round. Capping syntax nodes within a
method and keeping "those nearest an edited node" would cut a tree part-way through, leaving a
fragment that is not a valid subtree of anything and whose line spans no longer describe a coherent
region. Dropping the two-hundredth changed method is a clean operation with an honest description:
this pull request was too large to represent in full, and here is what was kept. Truncating a tree is
not.

Any such threshold is set from the measured distribution, for instance at the 99th percentile, and
the proportion of pull requests affected is reported rather than absorbed.

#### Code that will not parse

Real repositories contain files no parser accepts: generated code, unusual syntax, files caught
mid-refactor, encoding problems. Dropping those pull requests would bias the corpus towards
well-behaved code.

Instead the file contributes a `method` node with a zero-filled structural vector and `parse_ok = 0`,
and no `ast` children. The model can learn to discount it, and the parse failure rate is reported
per project and per period rather than being absorbed silently.

#### 5.4.4 Dependence edges, and why the AST stays

The counterfactual explanation papers this project builds on use a program dependence graph, not an
AST. That raises a fair question: should our code graph be a dependence graph, or a full code
property graph, instead of an AST? The short answer is that the AST stays as the backbone, and
dependence edges are added on top as an ablation arm (Decision 3 in
[EXPLAINABILITY.md](EXPLAINABILITY.md#in-one-page)).

**What a code property graph is.** Yamaguchi et al. (IEEE S&P 2014) merged three classic program
representations onto the same nodes:

| Layer | Nodes | Edges | What it answers |
|---|---|---|---|
| AST, abstract syntax tree | syntax constructs | parent to child | how the code is written |
| CFG, control flow graph | statements | which statement can run next | in what order it runs |
| PDG, program dependence graph | statements | data dependence (a definition reaches a use) and control dependence (a condition decides whether a statement runs) | what affects what |

Devign (Zhou et al., NeurIPS 2019) used the same idea for vulnerability detection: an AST backbone
with control-flow, data-flow and next-token edges on the same nodes.

**How to get one: two routes.**

| Route | How | What it costs us |
|---|---|---|
| **Joern** | `joern-parse` builds a code property graph from a source directory; the Java frontend `javasrc2cpg` is based on JavaParser. `joern-export --repr` with `ast`, `cfg`, `cdg`, `ddg`, `pdg`, `cpg14` or `all`, and `--format` with `dot`, `graphml`, `graphson` or `neo4jcsv`, writes it out | A JVM toolchain beside the Python pipeline, and a second parser whose nodes must be matched to our tree-sitter nodes by position, on both sides of every changed file |
| **Our own, from the tree-sitter tree** | A statement-level control flow graph per method: sequence, branches, loops, `break`, `continue`, `return`, `throw`, with `try` approximated. Control dependence from post-dominators (Ferrante, Ottenstein and Warren, TOPLAS 1987). Data dependence by reaching definitions over local variables and parameters | The same nodes and spans we already have and no second parser. Intra-procedural, with no types and no aliasing, so approximate |

We take the second route. A sample of methods is cross-checked against Joern's data dependence, and
the disagreement is reported rather than assumed away.

**Can it be pruned? Yes, by slicing.** Program slicing (Weiser, 1981) keeps the statements that can
affect, or be affected by, a chosen statement, by following dependence edges. A one-hop slice around
the changed statements keeps the change plus what it directly reads, guards or feeds. That extends
the current rule naturally: the current rule keeps the syntax around a change, and the slice adds
the behaviour around it. Each further hop grows the graph, so the node-count increase is measured
before the arm is trained, and the hop count is an ablation row in [5.6](#56-what-this-costs-and-what-stays-uncertain).

**Would it help? Probably somewhat, and it is measurable.**

- Devign's own ablation: on its combined dataset, F1 69.99 with the AST alone and 73.26 with the
  composite graph. A gain, on single C functions and vulnerabilities rather than pull requests.
- KG-Commit's AST layer added little, but its inference was untrained graph traversal that could not
  exploit typed structure, so that is weak evidence either way.
- For the explainer, dependence edges make an edit's reach visible. A restored null check `controls`
  the dereference it guards, and an insertion anchor can follow `flows_to` to where a value is used.

**Why the counterfactual papers use a dependence graph, and why that does not decide it for us.**
CFExplainer (Chu et al., ISSTA 2024) and CF-GNNExplainer delete edges. Deleting a data-dependence
edge reads as a statement about code: "if this value did not reach this call". Deleting an AST
parent edge reads as nothing a developer could do. So an edge-deleting method needs a dependence
graph to be readable at all. Our explainer edits the source and rebuilds the graph
([EXPLAINABILITY.md §4](EXPLAINABILITY.md#4-why-edits-happen-in-source-never-in-the-graph)), so it is
readable through the source whatever the graph looks like. The choice of graph can then be made on
predictive grounds alone.

**Why not replace the AST.** Everything the explainer needs comes from it. Every `ast` node maps to
exact source bytes on both sides, with an edit action from the tree diff, and that edit script is
where most counterfactual candidates come from. A statement-level dependence graph would lose the
sub-statement detail, the operators, literals and identifiers, that the token-level edits change.

### 5.5 The readout, and why depth is no longer the question

AST depth is not knowable in advance. A change inside a nested lambda inside a try block sits deeper
than a change to a field initialiser, and no fixed number of message-passing rounds is correct for
both. So the readout cannot depend on information having climbed to a root.

#### Two problems that "hop count" conflates

| | Question | Controlled by |
|---|---|---|
| **Reachability** | Can this node's information reach the classifier at all? | **the readout** |
| **Contextualisation** | How much of the rest of the graph has this node seen first? | **the number of layers** |

Reading a single root node makes these the same problem, because anything beyond `L` hops is not
merely under-informed, it is absent. Separating them is what makes a variable-depth structure
workable.

#### Per-type pooling, then concatenate

Every node type is pooled to a fixed-width vector, and those are concatenated:

```
z = [ h_pr_main ‖ mean(h_pr) ‖ mean(h_commit) ‖ mean(h_file)
      ‖ mean(h_author) ‖ mean(h_method) ‖ max(h_method) ‖ mean(h_ast) ‖ max(h_ast) ]
```

Three properties follow, and each answers one of the objections to putting a tree in a graph.

**Nothing can swamp anything.** Three hundred `ast` nodes and one author node both contribute exactly
`hidden_dim` numbers. This is the reason for pooling per type rather than pooling globally: a single
global pool over all nodes would let the numerous type dominate the sum simply by being numerous.

**Depth stops mattering for reachability.** Every `ast` node reaches the classifier through its
type's pool, no matter how deep it sits. `L` can stay at 2 or 3.

**The main PR node is kept separately.** The inherited model classifies from it and the sibling pull
requests attached as context are also `pr` nodes, so pooling all `pr` nodes together would blend the
target with its context. `h_pr_main` is the `is_main` node's own vector, kept alongside the pool.

#### Mean and max, and why both for some types

Mean is stable and says what a change looks like on average. Max says what its single most alarming
element looks like. For `pr`, `commit`, `file` and `author` the counts are small and mean is enough.
For `method` and `ast`, one element can carry the risk, so both are kept and concatenated.

#### Empty types have to be handled explicitly

A pull request touching only configuration files has no `method` nodes and no `ast` nodes, so those
pools are taken over an empty set.

They emit zeros, **plus a presence flag per type**. The flag is not decoration. Without it, a pull
request with no parseable code looks identical to one whose code was measured and found unremarkable,
and those are very different situations. This is a small implementation detail that is easy to omit
and produces a silent bug when omitted.

#### What this does not buy

Worth being straight about, because it is the honest limit of the design.

Pooling guarantees a node reaches the decision. It does not guarantee the node has *interacted* with
anything on the way. At `L = 2` an `ast` node has aggregated its local neighbourhood and its method,
and nothing else. It never exchanges messages with the author node or the pull request node, so the
classifier receives code facts and process facts side by side and combines them only in the final
layers.

That is late fusion, which is a weaker form of reasoning than a heterogeneous graph is usually chosen
for. Whether the interaction matters is measurable by varying `L`, and the depth axis of the readout
study should be read as a test of that rather than as a search for the cheapest configuration.

#### What per-type pooling means for counterfactuals

Under this readout every node feeds the classifier directly, through its type's pool. For the
counterfactual explainer, that decides where an edit has leverage.

- An edit that changes a method's measurements, such as adding or removing a branch, moves
  `mean(h_method)`, and moves `max(h_method)` too if that method is the most alarming one.
- Removing one `ast` node among hundreds moves `mean(h_ast)` by a fraction of a percent. Only an edit
  to the most extreme node moves `max(h_ast)`.
- Deleting edges moves little, because SAGE's root term keeps every node's own features in play even
  when all its edges are cut.

So the explainer edits source and lets the rebuild change what the nodes carry, rather than deleting
edges. The expectation that most leverage comes through method measurements and max-pooled outliers
is measured by edit kind, in D1 of
[EXPLAINABILITY.md §13](EXPLAINABILITY.md#13-evaluation).

### 5.6 What this costs, and what stays uncertain

The design is settled. These are the things that have to be measured rather than argued.

**Graph size.** Unbounded by default, and measured before anything is decided
([5.4.2](#542-does-it-need-bounding-at-all)). The number to report is the distribution of nodes per
pull request, not a maximum we chose. The reference study operated over subtrees of 5 to 2,704 nodes
without capping, which is the closest published anchor, though its unit is one subtree and ours is a
whole pull request.

**Build time.** Graph building is already the slowest stage, and parsing two versions of every
changed file plus running a tree diff adds to it. Parsed files and their subtrees are cached and
reused across pull requests that touch the same file, which helps a great deal in practice because
popular files are touched repeatedly.

**Rebuild.** Adding node types means every graph is rebuilt. The `graph_version` string already
exists for this, and `--skip-existing` is the default, so the rebuild is an explicit versioned pass
rather than something that happens by accident. Two other things should ride along with it, because
their marginal cost is zero once a rebuild is running: storing commit SHAs on commit nodes, and
carrying file names through the loader. Both are needed by the explanation component.

**Parser coverage.** The corpus is predominantly Java. Coverage for the other languages present in
these repositories is checked before deciding whether to include them, and the parse failure rate is
reported per project rather than absorbed.

**The ablations that remain.** These are experiments, not open design questions.

| Question | How it is answered |
|---|---|
| Do `ast` nodes earn their cost over `method` nodes alone? | Train with and without the `ast` node type |
| Does `in_method` on every node beat attaching only the root? | Two edge-construction variants |
| Mean, max, or both, for the `ast` pool? | Readout grid |
| Does `L = 3` beat `L = 2` now that reachability is handled? | Depth axis of the same grid |
| Do the readable `method` measurements still help once `ast` nodes exist? | Drop them and see |
| Does bounding very large pull requests cost anything? | Compare unbounded against a percentile bound, on the tail only |
| Do dependence edges help over the AST alone? | `ast` with and without `flows_to` and `controls` ([5.4.4](#544-dependence-edges-and-why-the-ast-stays)), at the same slice |
| How far should the slice reach? | Zero, one and two dependence hops, with node counts reported beside the scores |
| Should added files emit `ast` nodes after all? | `AST_NODES_FOR_ADDED_FILES` flipped. Scored on prediction, and on how fine the counterfactuals inside new files become. It is one flag, but a full rebuild and retrain, and on the measured sample it takes `ast` nodes from 26,351 to 301,029, 11.4 times as many |

The measurements row deserves a note. Even if the measurements add nothing to prediction, they
stay, because the explanation report needs them: a counterfactual is reported with what its edit
changes in readable terms, such as "cyclomatic 9 to 10", and those numbers have to exist somewhere.
They are also where much of an edit's leverage is expected to come from
([5.5](#what-per-type-pooling-means-for-counterfactuals)). Their interpretive value is not what the
experiment measures. It measures the predictive part only.

### 5.7 What the counterfactual explainer needs from the graph

The explainer in [EXPLAINABILITY.md](EXPLAINABILITY.md) edits a pull request's source, rebuilds the
graph, and asks the frozen model again, hundreds of times per pull request. That puts six
requirements on the graph pipeline, on top of the commit SHAs and the identity carry-through already
listed under **Rebuild** in [5.6](#56-what-this-costs-and-what-stays-uncertain). None of them changes
the model, and all are cheaper to build in now than to retrofit.

| Requirement | What it means | Why |
|---|---|---|
| **Incremental rebuild as a pure function** | Given one file's base bytes, head bytes and path, return its `method` and `ast` nodes, edges and file features, with no database access and no global state. The same code path as the corpus build, not a second implementation | Each candidate edit is one call. A second implementation would drift from the one training used |
| **Rebuild determinism** | The same bytes always give the same graph: deterministic pruning ([5.4.1](#541-pruning-is-deterministic)) and stable node ordering | The explainer's first test is that rebuilding the unedited source reproduces the stored graph exactly |
| **Edit-unit export** | Per changed method, its statement-level units: kind, edit action, spans on both sides, the mapped parent and nearest mapped left sibling, and the identifiers each unit declares and uses | Removals, restorations and reverts are read straight from it, and the scope rule needs the identifiers |
| **Spans on both sides, through the loader** | `before_span` and `after_span`, in lines and bytes, on every `ast` node, and the method's own spans, kept beside the tensors and never as features | Nothing can be placed or reported without them |
| **A feature provenance registry** | One table in code that classes every feature as derived, changeable practice, fixed context or cosmetic | The explainer reads it to know what a rebuild must recompute and what each query may change ([EXPLAINABILITY.md §6](EXPLAINABILITY.md#6-the-edit-policy-and-the-feature-provenance-registry)) |
| **The added-files flag fixed at build time** | `AST_NODES_FOR_ADDED_FILES` is part of the recorded graph configuration and is never changed when explaining | A model trained without `ast` nodes in new files must never be shown them. Turning the flag on means a rebuild and a retrain |

With the dependence arm on, the unit export also carries each statement's `flows_to` and `controls`
neighbours, so that insertion anchors can follow data dependence.

## 6. Labels and active learning — the objection that decides it

### The objection

> Multi-label labelling is planned as active learning seeded from a manually labelled golden set.
> That fits the cascade: stage 1 is trained on cheap, plentiful SZZ binary labels, and active
> learning only ever runs on stage 2, over the buggy PRs. In a merged model everything has to arrive
> at once, so the SZZ binary labels become useless and the whole model has to be wrapped in the
> active-learning loop.

This is the strongest argument against the unified design, and it is worth answering carefully
rather than waving away. The conclusion is wrong, but for a non-obvious reason.

### Four words this section depends on

Worth fixing these before going further, because the rest of the argument is hard to follow without
them.

| Term | Plain meaning |
|---|---|
| **Loss** | A score for how wrong the model was on one example. Training = nudge the weights so the score gets smaller. Nothing more. |
| **Head** | The small network that produces an answer, sitting on top of the shared encoder. One head = one task = **its own loss**. |
| **Free label** | We already know the answer without anyone doing work — SZZ told us. |
| **Paid label** | A human, or the LLM oracle standing in for one, has to read the PR and decide its risk types. **Yes — this is exactly "active learning picks the PRs, then someone labels them."** This is the cost we are trying to control. |

### The label is a vector of four independent yes/no answers

This has to come first, because getting it wrong quietly turns the whole design into a different
model. **The task is multi-label, not multi-class.**

The golden set says so directly. It carries a four-term taxonomy — `Bug`, `Security`,
`Performance`, `Maintainability` — and a PR may be assigned more than one of them. `Non-risky` is
**not** one of the four. The oracle pipeline agrees: it does not ask "which type is this?", it puts
*a separate binary question per risk type* to each model and assembles the answers into a vector.

So one PR's label is:

```
[ Bug, Security, Performance, Maintainability ]      e.g. [0, 1, 1, 0]
```

Four independent sigmoids, one `BCEWithLogitsLoss` over all four. Not a softmax. The difference is
not cosmetic:

| | Multi-class (wrong here) | Multi-label (what we need) |
|---|---|---|
| Output layer | softmax over N classes | N independent sigmoids |
| Outputs sum to 1? | yes — the classes compete | no — they are unrelated questions |
| Can two be true at once? | **no** | **yes**, and the golden set contains such PRs |
| Loss | cross-entropy | `BCEWithLogitsLoss`, summed over labels |
| Threshold | argmax | one threshold **per label** |

Every "which of the four" phrasing in an earlier draft of this document was multi-class thinking,
and it is corrected below.

### `Non-risky` is not a fifth output

An earlier draft of this document proposed a **five-output** head with `Non-risky` as its own
label. That is wrong, and it is worth being explicit about why, because the mistake is easy to make
and hard to see once it is in the code.

Under four independent sigmoids, **`Non-risky` is not a label — it is the all-zeros vector.**

```
prediction  = [0, 0, 0, 0]   →   reported as "Non-risky"
```

Making it a fifth output creates four separate problems:

1. **It is redundant by construction.** `Non-risky = 1` if and only if the other four are all 0. A
   fifth output adds no information, only a way to contradict the other four.
2. **`BCEWithLogitsLoss` cannot enforce the constraint.** BCE treats every output as independent, so
   nothing stops the model emitting `Non-risky = 0.9` *and* `Security = 0.9` on the same PR. The
   multi-label prototype in the other repo hit exactly this and patched it with an "exclusivity"
   rule in post-processing — a repair for a problem the architecture created.
3. **It duplicates the coarse head.** The two-head design already has an output answering "is this
   risky at all?". Adding `Non-risky` to the risk head gives two answers to one question, on the
   same encoder, free to disagree.
4. **It corrupts the headline metric.** `Non-risky` would be positive on ~86% of the training set,
   making it a near-trivial label. Macro-averaged F1 over five labels would be inflated by one easy
   class — and macro-F1 over the *risk types* is what the experimental plan nominates as the
   headline number.

**So: the risk head has exactly four outputs.** `Non-risky` is a *reporting* category derived from
them, never a trained one. The change is confined to the head — nothing about the graph, the
convolutions or the readout is affected.

### Where every PR's risk label comes from

Every PR falls into one of three buckets, and the bucket decides what we know and what it costs.

| Bucket | What SZZ tells us | Risk-type label vector | Who does the work |
|---|---|---|---|
| **Non-buggy** | no bug was ever traced to it | `[0, 0, 0, 0]` — **complete** | nobody: free |
| **Buggy, already queried** | a bug was traced to it | exact vector, e.g. `[1, 0, 1, 0]`, and sometimes `[0, 0, 0, 0]` | oracle/human: **paid** |
| **Buggy, not yet queried** | a bug was traced to it | *partial* — we know the vector is **not** all-zeros, but not which entries are 1 | nobody yet |

Two consequences follow, and together they are the whole argument.

**SZZ hands us the entire negative class for free.** If SZZ found no bug traced to a PR, every one
of its four labels is 0 — the complete vector, no annotation needed. Non-buggy PRs are the large
majority of any project, so most of the dataset is labelled for nothing. That is the opposite of
"SZZ becomes useless".

**For buggy PRs, SZZ narrows the question but does not settle it.** SZZ says a defect was traced, so
we expect at least one 1. Annotators sometimes disagree: shown a PR SZZ called buggy, they find no
risk type from the four and return all zeros. So the constraint is a strong prior rather than a
guarantee, which matters for
[the at-least-one term](#using-the-partial-labels-instead-of-discarding-them) below and is discussed
again under the risks. Treated as a constraint on the vector rather than a label — but it is not nothing, and
[the partial-label constraint](#using-the-partial-labels-instead-of-discarding-them) below shows how
to spend it.

### How one model trains on two different kinds of label

This is what "binary loss" and "masked risk loss" mean, and it is simpler than it sounds.

The model has two heads, so it produces two answers per PR and therefore two scores for how wrong it
was:

- **Binary loss** — how wrong the *buggy / non-buggy* answer was. We have a SZZ label for **every**
  PR, so this is computed for every PR, always.
- **Risk loss** — how wrong the *four risk-type* answers were. We only have those answers for some
  PRs, and — this is the part multi-label changes — sometimes only for *some of the four*.

**"Masked" simply means: skip the risk loss wherever we do not know the answer.**

Think of marking an exam. Every student answered Question 1, so you mark Q1 for everyone. Only some
students attempted Question 2, so you mark Q2 only for them. You do **not** give the others zero for
Q2 — that would punish them for a question they were never asked. You just skip it.

That last part matters. If instead of masking we filled the missing risk labels with zeros, we would
be actively teaching the model "this PR has no risk of any kind" for thousands of PRs we simply have
not asked about yet. Masking avoids that.

#### The mask has to be per-label, not per-PR

Under multi-class you could get away with one mask value per PR: either you know the class or you
do not. Under multi-label that is not enough, because **a PR can have some of its four labels known
and others not.**

This is not hypothetical — it is how the golden set was built. Three annotators labelled each PR
independently and the final label was taken by majority vote, with *labels that failed to reach 2-of-3
agreement discarded*. Discarded per label, not per PR. So a golden-set row can perfectly well look
like this:

| | Bug | Security | Performance | Maintainability |
|---|---|---|---|---|
| Annotators | 3 said yes | 1 yes, 2 no | **2 yes, 1 no** *(disputed, dropped)* | 0 said yes |
| Adjudicated | `1` | `0` | **unknown** | `0` |

If that `unknown` is written to the training file as a `0`, the model is taught "no performance risk
here" on precisely the label three experienced people could not agree about. That is not a small
amount of noise in a random place — it is concentrated on the hardest, most ambiguous cases, which
are the ones the model most needs to get right.

**So the mask is a `[batch, 4]` boolean, not a `[batch]` one:**

```python
# y_risk : [B, 4] float   labels, 0/1, arbitrary where unknown
# m_risk : [B, 4] bool    True where the label is actually known
per_elem  = F.binary_cross_entropy_with_logits(
                logits_risk, y_risk, reduction='none', pos_weight=pw)   # [B, 4]
risk_loss = (per_elem * m_risk).sum() / m_risk.sum().clamp(min=1)
```

The mask is then set from three sources:

| Row type | Mask | Why |
|---|---|---|
| Non-buggy (from SZZ) | `[1,1,1,1]` | all four are known to be 0 |
| Golden set, label agreed 2-of-3 | `1` on that label | adjudicated |
| Golden set, label disputed and dropped | **`0` on that label** | unknown, must not be a training signal |
| Oracle-resolved via convergence | `1` on that label | the convergence pipeline is per-label too |
| Buggy, not yet queried | `[0,0,0,0]` | contributes to no risk loss (but see the constraint below) |

Since the per-annotator votes for the golden set still exist, the disputed slots are recoverable and
this mask can be built exactly. **Reconstructing it should happen before the head is trained, not
after** — once the votes are collapsed into a single 0/1 file, the information is gone and the noise
becomes permanent and invisible.

#### Using the partial labels instead of discarding them

For a buggy PR nobody has queried, SZZ tells us the label vector is not all-zeros. Under multi-class
that fact was nearly useless. Under multi-label it is a genuine constraint on the vector, and there
is a standard way to spend it:

```python
# for unqueried buggy rows only: at least one of the four should fire
p_none      = torch.prod(1 - torch.sigmoid(logits_risk[buggy_unlabelled]), dim=1)
constraint  = -torch.log(1 - p_none + 1e-8).mean()
```

This penalises the model for predicting all-zeros on a PR that SZZ says caused a defect, without
claiming to know *which* label should fire. It is the multi-label form of a partial-label loss, it
applies to the large majority of buggy PRs, and it costs no annotation.

> **Do not use it.** The premise is false once process risk is accounted for. SZZ saying a PR is
> buggy is fully expressed by the coarse head being 1, and it implies **nothing at all** about the
> risk vector. A PR can be genuinely defect-inducing for process reasons with no code risk type
> applying, in which case all-zeros is the *correct* answer and this term would train the model to
> invent a type that is not there. See [the two axes](#the-two-axes).
>
> An earlier draft kept it as an ablation on the weaker ground that it inherits SZZ's precision. That
> caveat was about false positives. The real objection is that the constraint is wrong even when SZZ
> is right.
>
> It is recorded here rather than deleted because it looks obviously correct on first reading, and
> the reason it is not deserves to be on the record.

Total loss for a batch is then just the two added together, with a weight on the second:

```
total loss  =  binary loss (every PR)  +  λ × risk loss (only the labelled PRs)
```

So **nothing has to "arrive at once".** The two labels apply to different rows of the same batch, and
each row contributes to whichever losses it actually has answers for. SZZ labels are not wasted —
they train the shared encoder, which is the big expensive part of the model.

### The active-learning loop, step by step

Now the loop itself, in order.

**Before the loop — set up:**

1. Label every non-buggy PR `[0, 0, 0, 0]`. Free, automatic, from SZZ.
2. Take the small hand-labelled golden set of buggy PRs as the starting point, **with its per-label
   mask reconstructed from the annotator votes**.
3. Train the model on what we have.

**Each round of the loop:**

4. Ask the model to predict risk types for every buggy PR we **have not** labelled yet.
5. Find the ones it is **least confident** about — those are the most informative to ask about.
6. Send that batch to the oracle (or a human) and get their exact risk types. ← *this is the paid step*
7. Add those newly-labelled PRs to the training set.
8. Retrain, and go back to step 4.

**Stopping:** after a fixed number of rounds, or when new labels stop changing the model's
predictions.

Two details worth noticing in that loop:

- **Only buggy PRs are ever sent to step 6.** Non-buggy PRs never enter the queue — we already know
  their label. This is why the merged design costs no more to annotate than the stacked one.
- **The uncertainty in step 5 comes from the risk head, not the binary head.** We are asking "which
  types apply?", not "is this buggy?". That is what keeps the querying targeted.

#### Step 5 needs an aggregation rule, and multi-label is why

Under multi-class, "least confident" has one obvious meaning. Under multi-label the model emits
**four** independent probabilities per PR, so there are four uncertainties and the loop has to
combine them into one score before it can rank.

Per label, the uncertainty is ordinary binary entropy — which is what the report's own pipeline
uses:

```
H(i, ℓ) = −p·log₂p − (1−p)·log₂(1−p)          p = P(label ℓ present on PR i)
```

The choice is what to do with the four values, and it is a real design decision because the options
select different PRs:

| Rule | Picks | Risk |
|---|---|---|
| **max** over labels | PRs uncertain about **any one** label | one persistently ambiguous label dominates the whole budget |
| **mean** over labels | PRs uncertain **across the board** | a PR that is genuinely confusing on exactly one label gets averaged into invisibility |
| **sum of top-k** | a middle path — the prototype used the top 3 of 5 | k is another arbitrary constant |
| **per-label quota** | fill a fixed share of the batch from each label's own ranking | guarantees coverage of rare labels; slightly more code |

**Recommendation: per-label quota.** Security and Performance will be much rarer than Bug, and any
aggregate rule lets the common labels crowd them out of the queue — which is the failure mode a
label-efficiency curve makes look fine while the rare classes never improve. A quota costs nothing
and makes the coverage explicit. Whichever is chosen, it is a hyperparameter of the loop and belongs
in the query-strategy comparison, not buried in an implementation.

One more multi-label-specific point: uncertainty should be measured **only over the labels a PR does
not already have**. Once the oracle has resolved `Security` for a PR, re-querying it because
`Performance` is uncertain is legitimate — but the score should not count the label already
answered.

### The consequence: the labelling budget is identical

Using the three buckets from above, compare what each design does with them:

| | Cascade | Merged (multi-task) |
|---|---|---|
| PRs training the encoder | all of them (stage 1) | all of them |
| PRs supervising the **risk** task | **only the queried buggy PRs** | **queried buggy PRs *plus* every non-buggy PR** |
| PRs you pay to annotate | queried buggy PRs | **the same queried buggy PRs** |
| Can `Non-risky` be a learned class? | No — decided by stage 1 | Yes |

**The active-learning budget is the same in both designs**, because in both cases the only thing you
pay to annotate is the risk *type* of buggy PRs. Non-buggy PRs never enter the query pool — their
label is already known.

The difference is what the risk classifier is allowed to learn from. In the cascade, stage 2 only
ever sees PRs that stage 1 filtered in — so **it never sees a single non-risky example in training**.
It has no way to learn where the boundary between risky and non-risky lies, because that boundary was
drawn for it, upstream, by a different model. In the merged design the risk head sees both sides.

That is the opposite of the objection's conclusion. Same annotation spend; far more supervision, and
crucially *both classes*, reaching the risk head.

### The whole thing in one diagram

Every arrow is labelled with what travels along it, and the three arrow styles mean different
things:

| Style | Meaning |
|---|---|
| solid | **data**: graphs, vectors, predictions |
| dotted | **labels and row selection**: no features travel here |
| thick | **gradients**, flowing backwards |

Two things to hold on to before reading it.

**Graph building happens once, offline.** It is not part of the loop. Every PR's graph is built and
stored ahead of time with a version stamp, and the loop never rebuilds one. So no arrow points back
into graph building.

**The risk head runs twice per round, over different rows.** Once over the training rows with
gradients on, which produces the loss. Once over the pool rows with gradients off, which produces
the uncertainty scores.

```mermaid
graph TB
    MONGO[("MongoDB<br/>features + PRs with files")]
    BUILD["graph building<br/>ONCE, offline, versioned"]
    G[("stored PR graphs<br/>one per PR")]
    CACHE[("embedding cache<br/>one vector per PR")]
    SZZ[["SZZ analysis"]]
    NRISK["FREE negatives<br/>all four labels = 0"]
    GOLD[("GOLDEN SET<br/>fixed, never grows")]
    ACQ[("ACQUIRED<br/>grows each round")]
    RSET[["training set<br/>ids + labels + mask + weights"]]
    POOL[("CANDIDATE POOL<br/>ids only, no labels")]
    PTRAIN(["risk output<br/>on training rows"])
    PSCORE(["risk output<br/>on pool rows"])
    PB(["binary output"])
    CB{{"compare"}}
    CR{{"compare<br/>masked per label"}}
    LOSS["total loss"]

    subgraph MODEL["THE MODEL -- has weights"]
        direction TB
        ENC["shared ENCODER<br/>frozen during the loop"]
        HB["binary head"]
        HR["risk head<br/>4 sigmoids"]
    end

    subgraph AL["ACTIVE LEARNING -- no weights"]
        direction TB
        ENT["per-label entropy"]
        TOPK["rank, take top-k"]
        ORACLE["LLM oracle x3"]
        CONV{"agree?"}
        STRIKE{"failed<br/>before?"}
        HUMAN["human adjudication"]
        ENT --> TOPK --> ORACLE --> CONV
        CONV -->|"no"| STRIKE
        STRIKE -->|"2nd failure"| HUMAN
    end

    MONGO -->|"features, patches"| BUILD
    BUILD -->|"one graph per PR"| G
    G -->|"graphs"| ENC
    ENC -->|"one vector per PR"| CACHE
    CACHE -->|"vectors"| HB
    CACHE -->|"vectors"| HR

    SZZ -.->|"non-buggy ids"| NRISK
    SZZ -.->|"buggy ids"| POOL
    NRISK -.->|"ids, zeros"| RSET
    GOLD -.->|"ids, labels"| RSET
    ACQ -.->|"ids, labels"| RSET

    RSET -.->|"which rows"| HR
    POOL -.->|"which rows"| HR

    HR -->|"4 probs"| PTRAIN
    HR -->|"4 probs"| PSCORE
    HB -->|"1 prob"| PB

    PTRAIN -->|"prediction"| CR
    RSET -.->|"labels, mask"| CR
    PB -->|"prediction"| CB
    SZZ -.->|"binary labels"| CB
    CR -->|"masked BCE"| LOSS
    CB -->|"BCE"| LOSS

    LOSS ==>|"gradients"| HR
    LOSS ==>|"gradients"| HB
    LOSS ==>|"phase C only"| ENC

    PSCORE -->|"4 probs, no labels"| ENT
    CONV -->|"agreed labels"| ACQ
    STRIKE -.->|"1st failure"| POOL
    HUMAN -->|"adjudicated"| ACQ

    classDef data fill:#90b8e0,stroke:#333,color:#000
    classDef model fill:#d1c4e9,stroke:#4527a0,color:#000
    classDef free fill:#a5d6a7,stroke:#2e7d32,color:#000
    classDef gold fill:#ffcc80,stroke:#e65100,color:#000
    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef bad fill:#ef9a9a,stroke:#c62828,color:#000
    class MONGO,BUILD,G,CACHE,SZZ data
    class ENC,HB,HR,PB,PTRAIN,PSCORE model
    class NRISK,RSET,ACQ free
    class GOLD,ORACLE,HUMAN gold
    class CB,CR,LOSS,ENT,TOPK,CONV,STRIKE calc
    class POOL bad
```

### Your reading was right, and here is the precise version

You spotted that `training set --> risk head` cannot be a feature set, and that if features were
travelling there then graph building and reading would have to happen again. Both halves of that are
correct.

**No features travel on that arrow.** The training set is not a bag of feature vectors. It is a
**list of PR ids, with a label vector, a per-label mask and a row weight attached to each**. It is an
index, not data. Same for the candidate pool, which is a list of ids with no labels at all. Both are
now dotted, and both are labelled "which rows".

**The features arrive by a different route, and only once.** They go
`MongoDB → graph building → stored graphs → encoder → embedding cache`. The head reads a vector out
of that cache. So the arrow you were suspicious of and the arrow that actually carries features are
two different arrows, and the earlier drawing merged them.

**Where your suggested fix does not apply.** Routing the training set back into graph building would
mean rebuilding graphs each round, and that is exactly what the design avoids. Graph building is the
most expensive stage, so it runs once, offline, with a version stamp, and the loop never touches it.
What varies between rounds is which stored rows are selected, not what those rows contain.

**One exception, worth being exact about.** There are two regimes, and they differ in whether the
encoder runs at all:

| Phase | Encoder | What happens per round |
|---|---|---|
| **B, the loop** | frozen | The cache is valid, so nothing is re-encoded. Selecting rows means indexing a table of stored vectors. Seconds |
| **C, final fine-tune** | unfrozen | The cache is invalid, because changing encoder weights changes every vector. Graphs are loaded and pushed through the encoder again. Hours, once |

That is the reason freezing matters. It is not only that fewer weights are updated. It is that a
frozen encoder makes the embedding cache reusable, which removes graph reading from the loop
entirely.

### Every arrow, and what travels on it

| From | To | Payload | When |
|---|---|---|---|
| MongoDB | graph building | features, PR file lists, patches | once, offline |
| graph building | stored graphs | one `HeteroData` per PR, version stamped | once, offline |
| stored graphs | encoder | graphs, batched | phase A and phase C only |
| encoder | embedding cache | one vector per PR | phase A end, and again after phase C |
| embedding cache | binary head, risk head | vectors for the selected rows | every training step |
| SZZ | free negatives | ids of PRs with no traced defect | once |
| SZZ | candidate pool | ids of PRs with a traced defect | once |
| SZZ | compare, binary | the buggy or non-buggy label | every training step |
| free negatives, golden, acquired | training set | ids, label vectors, per-label masks, row weights | golden and free once, acquired each round |
| training set | risk head | which rows to run on | every training step |
| training set | compare, risk | label vectors and the `[batch, 4]` mask | every training step |
| candidate pool | risk head | which rows to score | once per round, after training |
| risk head | risk output, training rows | four probabilities per row | every training step |
| risk head | risk output, pool rows | four probabilities per row | once per round |
| risk output, pool rows | entropy | four probabilities, no labels involved | once per round |
| total loss | heads | gradients | every training step |
| total loss | encoder | gradients, phase C only | phase C |
| oracle | acquired | agreed label vectors | once per round |
| oracle | candidate pool | id returned with a strike recorded | on first disagreement |
| oracle | human adjudication | id, after a second disagreement | on second disagreement |
| human adjudication | acquired | adjudicated label vector | as resolved |

Two rows in that table are the ones worth noticing. **Nothing points back into graph building**, and
**no arrow carries features into a head**. Those two facts together are what makes the loop cheap.

### One round, in order

The diagram shows what connects to what. This shows what happens when, which is the part that
answers "why is the candidate pool fed into the entropy box".

```mermaid
sequenceDiagram
    participant P as candidate pool
    participant M as model
    participant AL as selection
    participant O as oracle
    participant T as training set

    Note over M: encoder frozen<br/>every PR embedding cached once
    M->>M: 1. TRAIN risk head on the training set
    Note over M: gradients on, loss computed
    M->>P: 2. SCORE every PR in the pool
    Note over M: gradients off, no labels involved<br/>risk head over cached embeddings, seconds
    P-->>AL: 3. four probabilities per pool PR
    AL->>AL: 4. per-label entropy, combine, rank
    AL->>O: 5. send top-k
    O-->>T: 6a. agreed, add to acquired
    O-->>P: 6b. disagreed, return with a strike
    T->>M: 7. retrain, go to step 1
```

**Answering the specific question.** The pool does not produce uncertainty. It supplies *which PRs
to score*. Step 2 is a forward pass of the model over those PRs, and it is a different pass from the
training pass in step 1, on different rows, with gradients off. Nothing is compared against a label,
because there is no label. The output is just four probabilities per PR, which step 4 turns into an
entropy.

**It is not matched against the training prediction.** They are predictions on disjoint sets of PRs.
Training rows have labels and are not in the pool. Pool rows have no labels and are not in the
training set. The only thing they share is the model that produced them.

**Why this is cheap.** During the loop the encoder is frozen, so every PR's embedding is computed
once and cached. Step 2 is then the risk head, a small network, over stored vectors. That is seconds
per round, not hours, which is the whole reason the loop is affordable.

### What is labelled, what is not, and what a round actually does

The simplest version, because the wiring above makes this harder to see than it is.

#### Four things reach the risk head, and only one of them is unlabelled

| What reaches it | Labelled? | What it is for |
|---|---|---|
| Vectors from the stored graphs | not a label at all | the actual input features, for every PR |
| Training set: golden + free negatives + resolved | **yes** | supervision. This is what the loss is computed against |
| Candidate pool: PRs with a traced defect, not yet queried | **no** | nothing is learned from these. They are only *scored* |
| Gradients from the loss | not data | the update that changes the weights |

So yes, your reading is right. **The candidate pool is the only unlabelled input, and nothing is
learned from it.** It never touches the loss. It exists so the model can be asked "which of these
would you most like to be told about".

#### The risk head does two separate jobs in one round

This is the part that is easy to blur, because it is the same head with the same weights both times.

| | Job 1: **train** | Job 2: **score** |
|---|---|---|
| Which rows | the training set | the candidate pool |
| Labels present? | yes | no |
| Gradients | on | **off** |
| Loss computed? | yes | **no** |
| Output used for | updating the weights | ranking which PRs to ask about |

The two row sets do not overlap. A PR is either labelled and in the training set, or unlabelled and
in the pool. Never both. So there is nothing to compare between the two jobs, and no label is being
predicted and checked in job 2. Job 2 just produces four probabilities per PR and stops.

#### One round, with small numbers

Numbers here are illustrative, only to make the shapes concrete.

Say the pool holds 1,000 PRs with a traced defect but no risk labels, the budget is 100 queries per
round, and the oracle agrees on 70 of them.

| Step | What happens | Pool after |
|---|---|---|
| 1 | Train the risk head on the training set | 1,000 |
| 2 | Score all 1,000 pool PRs. No labels, no loss | 1,000 |
| 3 | Rank by uncertainty, take the top 100 | 1,000 |
| 4 | Oracle labels them. 70 agree, 30 do not | 1,000 |
| 5 | The 70 move to the acquired set and join the training set | **930** |
| 6 | The 30 return to the pool with a strike recorded | 930 |
| 7 | Retrain. The pool is re-scored from scratch next round | 930 |

The pool shrinks only by the number the oracle actually resolved. It does not shrink by the number
queried.

#### What happens to the 900 that were not picked

**Nothing at all, and that is the important part.**

They are **not** treated as certain. They are **not** treated as non-risky. They are **not** given a
label of any kind. They stay exactly as they were: unlabelled, in the pool, contributing nothing to
the loss.

The ranking is not a statement about those PRs. It is a statement about **where this round's budget
should go**. Being ranked 250th means only that 249 PRs looked more informative *this round*, with
*this version* of the model.

Two consequences follow, and both matter.

**The ranking is thrown away and rebuilt every round.** It is not a queue that drains from the top.
Every PR still in the pool is re-scored from scratch after each retraining, because the model has
changed and its uncertainty has changed with it. A PR ranked 250th this round can easily be ranked
3rd next round.

**An unlabelled PR is invisible to the loss, not a negative example.** This is the same point as the
masking rule earlier. If the 900 were zero-filled instead of skipped, we would be teaching the model
that 900 PRs carry no risk of any kind, when all we actually know is that we have not asked yet.

```mermaid
graph LR
    POOL[("pool<br/>unlabelled")]
    SCORE["score all of them<br/>no labels, no loss"]
    RANK["rank by uncertainty"]
    TOP["top k<br/>go to the oracle"]
    REST["the rest<br/>stay unlabelled,<br/>re-scored next round"]

    POOL --> SCORE --> RANK
    RANK -->|"picked"| TOP
    RANK -->|"not picked"| REST
    REST -->|"unchanged"| POOL

    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef quiet fill:#f0f0f0,stroke:#999,color:#555
    class POOL store
    class SCORE,RANK,TOP calc
    class REST quiet
```

### Reading the diagram

**All three dotted arrows out of `total loss` are gradients.** They go to both heads always, and to
the encoder only in phase C, because the encoder is frozen during the loop. The dotted arrows *into*
the compare boxes are different, those are labels being supplied.

**Losses are computed, not fed in.** A head produces a prediction; the loss is the result of
comparing that prediction with a label. That is why the label arrows terminate at a `compare` box
rather than at a head.

**The risk compare is masked per label.** A PR can contribute to the loss on two of its four labels
and be skipped on the other two, which is what the `[batch, 4]` mask is for.

**The model is only the purple region**, encoder plus two heads. That is what has weights. The
yellow region has none: active learning is a selection rule that runs *between* training runs, and
the oracle is an external annotator. Nothing in the yellow box learns anything.

**Three provenance groups, one training set.** The golden set is fixed and never grows. The acquired
set grows each round. The free negatives are large and fixed. The training set is a weighted
combination of the three, not their union, which is where imbalance is handled:

```
risk-type training set  =  golden set        weight 1     fixed, hand-labelled seed
                        +  acquired set      weight 1     grows each round
                        +  free negatives    weight w     large, noisier, w below 1
```

**Uncertainty comes from the model, not from the pool.** The pool supplies which PRs are eligible,
as a list of ids. The model supplies how uncertain each one is. A pool cannot rank itself.

### Your question: why would non-buggy PRs be in the active-learning loop?

**They are not, and you are right that they should not be.** Active learning exists to resolve the one
thing we do not know — *which risk type* a buggy PR carries. That is a risk-head question, so only PRs
with an unknown risk type belong in the queue.

Follow the two arrows out of `SZZ` in the diagram and they never rejoin:

| SZZ says | Risk-type label | Enters the AL loop? |
|---|---|---|
| **non-buggy** | `Non-risky` — already complete | **No.** Straight into the training set |
| **buggy** | unknown — which of the four, and how many? | **Yes.** This is the entire candidate pool |

If the earlier diagram suggested otherwise, that was a drawing failure: both pools sat inside one box
labelled "where labels come from", which made it look like both fed the loop. They never did. The two
paths are now visually separate, and the non-buggy path is marked **NEVER queried**.

> **One honest caveat, since you are right to interrogate this.** The reason non-buggy PRs skip the
> queue is the assumption *SZZ non-buggy ⇒ genuinely `Non-risky`*. That assumption is not free of
> error: SZZ misses bug-introducing commits, and the 2-year observation window means the label really
> says "no fix traced to it **yet**". So some PRs sitting in the free green box are mislabelled, and
> because they are never queried, that noise is baked in permanently and the risk head learns it as
> ground truth.
>
> A defensible refinement is to spend a **small, fixed slice** of the annotation budget — say 5% —
> auditing randomly sampled non-buggy PRs, purely to estimate how often that assumption fails. That
> does not change the architecture; it buys you a number you can report as a threat to validity
> instead of an unexamined assumption. Note the cascade design makes exactly the same assumption in
> stage 1 and has no natural place to audit it at all.
### What happens to PRs the oracle cannot agree on

This is the `agree?` branch in the diagram, and it is worth calling out separately because it is easy
to leave out — the existing loop design already handles it and it should be kept.

When the three oracle models do not produce the same label set, the PR is **not** discarded and **not**
guessed at. It returns to the candidate pool, so it can be selected again in a later round once the
model has changed.

That return arrow matters more than it looks. These are by construction the *hardest* PRs, the ones
sitting closest to a class boundary. Dropping them would mean systematically discarding the most
informative examples in the dataset, every single round.

#### But a bare return arrow loops forever

**You are right that it gets re-picked, and unguarded that is a bug rather than a feature.** The
entropy ranking is a deterministic function of the model. After one round the model has changed by a
few hundred rows out of thousands, so a PR that was ranked first and failed will very likely be
ranked near first again. It gets sent to the oracle again, the oracle disagrees again for the same
reason it disagreed the first time, and the round's budget goes on the same handful of PRs. The
loop makes no progress and the failure is silent, because from the outside it looks like the oracle
is simply performing badly.

Something has to break the cycle. Three mechanisms, and they compose:

| Mechanism | What it does | Cost |
|---|---|---|
| **Strike counter** | Record how many times each PR has failed. After `k` failures, stop sending it to the oracle and route it to human adjudication instead | One integer per PR |
| **Cooldown** | A returned PR is ineligible for the next `n` rounds, so the model has time to change materially before it is asked again | One integer per PR |
| **Score demotion** | Multiply a returned PR's entropy by a factor below 1, so it competes rather than dominating | One float |

**Recommendation: strike counter with `k = 2`, plus a short cooldown.** The strike counter is the
important one, because it turns a silent stall into a decision. A PR that three models cannot agree
on twice is not going to be settled by asking a fourth time. It is telling you something, either
that the case is genuinely ambiguous or that the taxonomy does not cover it, and a human is the right
place for it. That also gives a reportable number, the escalation rate, which the experimental plan
already lists as an annotation-efficiency metric.

The strike counter also protects the budget honestly. Without it, "labels consumed" counts oracle
calls that produced nothing, so the label-efficiency curve would understate how efficient the loop
actually is.

> ⚠️ Worth flagging against the current code: in the multi-label prototype the disagreed rows are
> written to `HumanEscalation/human_needed_*.csv` and **never read back by any script**, while the
> selection step removes *all* queried PRs from the unlabelled pool. So in the implementation as it
> stands, that return arrow does not exist and disagreed PRs are lost. The design is right; the wiring
> is missing. Worth fixing before the loop is run at scale.

### Exactly what each head is trained on

The label boxes in the first diagram are deliberately vague about *which rows*, so here it is
explicitly.

| Head | Trained on | Cells with no label |
|---|---|---|
| **Binary** | Every PR in the dataset — SZZ gives a buggy/non-buggy answer for all of them | none exist |
| **Risk type** | **Every non-buggy PR** (all four labels = 0) **+ every buggy PR the oracle has already resolved**, per label | buggy PRs not yet queried, and disputed golden-set labels — **masked out**, not zero-filled |

Note "cells", not "rows". Because the mask is `[batch, 4]`, a single PR can contribute to the loss
on two of its labels and be skipped on the other two. That granularity is what lets the disputed
golden-set labels be excluded without throwing away the whole PR.

The risk-type training set draws on **all** the non-buggy PRs rather than a sample of them, because
they are already labelled and cost nothing. How heavily they are weighted is a separate question,
and [the next subsection](#two-questions-that-turn-out-to-be-one-question) deals with it, because it
turns out to decide something else as well.

The rows fully absent from the risk head's supervision are the buggy PRs the oracle has not been
asked about. Those carry a *partial* label — "the vector is not all-zeros, but we do not know which
entries are 1" — which is not an answer, so it cannot be an ordinary training row. It does two other
jobs: it puts the PR in the candidate pool for querying, and it can feed the
[at-least-one constraint](#using-the-partial-labels-instead-of-discarding-them) as an ablation.

And one thing the diagrams cannot show: **both losses train the shared encoder**, because gradients
from either head flow back through it. The heads differ in which rows they see; the encoder sees
everything.

### Two questions that turn out to be one question

Two objections come up here, and they look independent. They are not, and seeing that they are
coupled is what resolves both.

> **First.** If SZZ decides which PRs enter the active-learning loop, and a non-risky prediction can
> be read off as all four outputs coming out 0, then why train the binary head at all? What does it
> do at prediction time?

> **Second.** Feeding every SZZ non-buggy PR into the risk head's training set creates severe class
> imbalance. Would it not be better to grow the *golden set* with the resolved PRs, and leave the
> free negatives out?

The coupling is this. **If the risk head gets the free negatives, it can answer the coarse question
by itself and the binary head becomes nearly redundant as a gate. If it does not, the risk head has
almost no negatives, and the binary head becomes essential.** So there are two coherent designs here,
not one design with a redundant part.

Read "as a gate" strictly. Even under Design 1 the binary head is not redundant as a *predictor*,
because it is the only output that can fire on process signal, and the four risk types cannot express
that at all. See [the two axes](#the-two-axes).

| | **Design 1**, free negatives go to the risk head | **Design 2**, risk head trains on annotated rows only |
|---|---|---|
| Risk head negatives | thousands, free | only the golden-set and resolved all-zero rows |
| Can the risk head decide "no risk"? | yes | poorly, it has barely seen the case |
| Binary head at prediction time | largely redundant as a gate | **required** |
| Per-label imbalance | severe, needs handling | mild |
| Shape of the system | one model, two views | a cascade sharing an encoder |

Design 2 is a reasonable system. It is the cascade's clean division of labour with the shared
encoder's efficiency, and it deserves naming rather than dismissing. The earlier draft described
Design 1 while listing the binary head as an unqualified benefit, which hid the fact that a choice
was being made.

### What the binary head is actually for

Separating training time from prediction time answers this properly, because the answers differ.

**At training time it is not optional, and this is the strongest argument for keeping it.** There are
on the order of 42,000 coarse-labelled PRs and a few hundred annotated ones. The encoder holds
almost all the parameters, and the binary head is the *only* route by which those 42,000 labels can
reach it. Remove the head and Phase A disappears, and with it the reason the annotation loop is
cheap at all. It also acts as an auxiliary task during joint fine-tuning, holding the encoder away
from overfitting a few hundred rows. C3 measures whether that helps or hurts.

**At prediction time it is, as the objection says, mostly redundant as a gate.** Three things are
still worth keeping, and the first is a technical point rather than a preference.

**1. All-four-zeros is a worse estimate than one head trained on 42,000 rows.** Reading "non-risky"
off the risk head means requiring four separate below-threshold decisions to all be correct at once.
Each of those thresholds was tuned on a few hundred annotated examples and carries its own error. The
errors are correlated, so they do not compound as badly as multiplying them out would suggest, but
they compound in that direction, and worst for the rare labels whose thresholds are least well
estimated. The binary head gives one number, from one threshold, fitted on two orders of magnitude
more data. For the coarse question it is simply the better-estimated quantity. The risk-scoring work
already in the repository, temperature scaling followed by ChiMerge banding, is built on exactly that
number.

**2. SZZ does not exist at prediction time.** This is the part the objection skips. SZZ needs a
future fix to have been written and traced back, so it can label the past and cannot label the pull
request that was opened this morning. The filtering argument holds for assembling a training set and
does not transfer to inference. At inference something has to answer "is this worth looking at", and
only a model can.

**3. Disagreement between the heads is information, not a fault.** The binary head says risky and the
risk head returns all zeros. That is worth surfacing rather than resolving silently, because it has
two readings and both matter: a risk outside the four-type taxonomy, or a risk head under-trained in
that region. It is the same signal as the all-zero golden-set rows described under the risks below,
arriving from the model instead of from an annotator.

**4. It is the only channel that can express process risk.** This is the strongest
prediction-time reason and an earlier draft of this document missed it entirely, which made the
binary head look more redundant than it is.

The four risk types are all properties of code. A change that is risky because of who wrote it, how
it was assembled, or what it resembles cannot be expressed by any of them. The coarse head can,
because process features reach it and SZZ supervises it. Remove the coarse head and that entire
class of prediction becomes inexpressible, not merely worse estimated. See
[the two axes](#the-two-axes).

So the honest summary is that **the binary head is not redundant at prediction time.** It is a
training device, a better-calibrated coarse score, and the sole carrier of process risk. Only the
first of those was clear in an earlier draft.

### Should the two heads be forced to agree?

A natural proposal: at prediction time run the binary head first, then the risk head, and penalise
the risk head when the two disagree. Either it assigns a risk type to a PR the binary head called
clean, or it assigns nothing to a PR the binary head called risky.

The instinct is a good one and it points at something real, but it needs splitting in two, because a
penalty and a decision rule are different things.

#### A penalty only exists at training time

There is no penalty at prediction time. The weights are fixed and nothing is being optimised. What
exists at prediction time is a **decision rule**: the two heads produce numbers, and something has to
decide what to print. So the proposal is really two proposals.

#### As a training-time term, it is already partly there

The relationship between the heads is exact: a PR is risky if and only if at least one of the four
risk labels is 1. Written out, that is

```
P(risky)  should equal  1 - (1-p_bug)(1-p_sec)(1-p_perf)(1-p_maint)
```

and a consistency term would penalise the gap between the binary head's output and that product.

Now notice where it would actually add anything:

| Row type | What the risk head already gets | Does a consistency term add information? |
|---|---|---|
| Non-buggy | the exact label `[0,0,0,0]` | **No.** The hard label already forces agreement |
| Buggy, queried | the exact label vector | **No.** Same reason |
| Buggy, not yet queried | nothing, it is masked out | **Yes.** This is the only case |

So a general consistency term is redundant on two of the three row types, and on the third it reduces
to exactly the
[at-least-one constraint](#using-the-partial-labels-instead-of-discarding-them) already described
above. Your proposal and that constraint are the same idea arrived at from different directions,
which is a good sign for both. The practical form is to scope it to unqueried buggy rows rather than
applying it everywhere.

#### The cost of forcing agreement

There is a real trade-off, and it is the reason not to weight this term heavily.

One of the stated advantages of the merged design is that the risk head **can disagree with the
coarse label**. SZZ is noisy, and a risk head that has learned from code structure may correctly fire
on a PR that SZZ never traced a defect to. In a cascade that PR never reaches the risk model at all.
Being able to revise the coarse verdict is a benefit we specifically claimed, and it is what
experiment C3 measures.

A strong consistency penalty trades that away. It teaches the risk head to reproduce the binary
head's opinion, which makes the merged model behave more like the cascade it was meant to improve on.

So: a **weighted, ablatable term**, scoped to unqueried buggy rows, with the weight as one more entry
in the sensitivity study. Weight zero means full independence. A large weight approaches a soft
cascade. Somewhere between is likely best, and it is measurable rather than something to argue about.

#### At prediction time the two heads answer different questions

An earlier draft treated "coarse head says risky, no risk type fires" as a deficiency, reading it as
either a gap in the taxonomy or an under-trained risk head. **That framing was wrong**, and correcting
it changes what the two heads are for.

There is a third reading, and it is the common one: **the change is genuinely risky for reasons that
are not properties of the code.** A first-time contributor, an author with a weak prior track record
in this area, a change that resembles past work which needed rework. These are the classical
just-in-time defect prediction signals, most of that literature is built on them, and the inherited
binary model works largely because of them.

The four risk types cannot express any of that. `Bug`, `Security`, `Performance` and
`Maintainability` all describe **what is wrong with the code**. Process risk describes **why this
change warrants more attention**. Those are different questions, so they belong on different outputs.

### The two axes

| | Question | Supervised by | Can fire on |
|---|---|---|---|
| **Coarse head** | How much concern does this change warrant? | SZZ, tens of thousands of labels | process **or** code |
| **Risk head** | If there is code risk, what kind? | golden set and oracle, hundreds of labels | code only |

Four states follow, and each is a complete answer rather than a degraded one:

| Coarse | Risk types | Reading | What the reviewer does |
|---|---|---|---|
| low | none | routine change | normal review |
| high | one or more | located code risk | read these methods |
| **high** | **none** | **process risk** | **allocate more review time. There is no line to look at** |
| low | one or more | a code pattern without overall concern | worth a look, low priority |

The third row is the one the design was missing, and its action is different **in kind**. Not "look
here" but "spend more of the review budget here", which is what defect prediction was always for.

#### Why process risk is not a fifth label

The obvious alternative is to add `Process Risk` as a fifth output on the risk head. It should not be
done, for a reason that settles it: **there would be no ground truth for it.**

The golden set carries four categories, assigned by annotators from the evidence in a follow-up
issue report. No Jira issue has ever said that a change broke because its author was new. SZZ cannot
produce the label either. A fifth output would therefore be trained by nothing.

The coarse head, by contrast, already has the labels and already fires on process features. Process
risk is not a missing category. It is the coarse head's answer standing on its own.

#### What this does to the all-zero golden-set rows

[The risks section](#the-honest-risks) notes that the golden set contains rows where SZZ traced a
defect but annotators found no risk type among the four, and treats them as evidence about taxonomy
coverage.

Under the two-axis reading those rows have a specific predicted identity: **they should be the
process-risk population.** That is testable and nearly free. Score them with the coarse head and
inspect the process share of the mask. If they come out process-dominated, the two-axis model is
supported by data we already hold. If they do not, the taxonomy really is missing a code category and
that is worth knowing before annotating at scale.

#### The reverse case

No coarse risk but a type fires is the revision case discussed above. Report it, and let C3 measure
how often such reversals turn out to be right.

### Where the resolved PRs should attach, and how to handle imbalance

On the proposal to grow the golden set instead of the training set: **keep them separate, and fix the
imbalance, which is the real concern underneath it.**

Three reasons not to merge resolved PRs into the golden set:

- The golden set is the **agreement set**. It carries three independent human annotators with
  per-label votes recorded. Oracle-resolved PRs carry LLM convergence instead. Merging the two makes
  inter-annotator agreement uncomputable, and A1 depends on computing it.
- The label-efficiency curve is A3's central result, and it needs "N golden rows plus M acquired
  rows" to stay separable. Once merged, the x-axis of that curve is gone.
- A seed that grows is not a seed. "Seeded from the golden set" stops meaning anything if the golden
  set is different on every round.

The fix is to treat **provenance** and **training set** as different things:

| Provenance group | Source | Fixed? |
|---|---|---|
| Golden | 3 human annotators, per-label votes recorded | fixed, never grows |
| Acquired | selected by the loop, resolved by oracle or human | grows each round |
| Free | SZZ non-buggy, all four labels 0 | fixed, large |

The training set is then a **weighted combination** of the three rather than their union. That is
where imbalance gets handled, and it needs two separate controls, because two different problems are
being confused:

| Problem | Control | Why it is its own knob |
|---|---|---|
| Each label has few positives | `pos_weight`, a **vector of four**, inside `BCEWithLogitsLoss` | Balances positive against negative *within* a label |
| Free rows are far more numerous and less trustworthy than annotated ones | a **per-row weight**, annotated rows at 1.0 and free rows at `w` below 1 | Balances annotated against free *across* provenance |

These are orthogonal. `pos_weight` cannot express "this negative is less trustworthy than that one",
and a row weight cannot express "positives are rare". Both are needed.

The per-row weight does two jobs at once, which is why it is a better answer than subsampling. It
reduces the numerical dominance of the free rows, and it encodes the fact that a free negative means
"no fix traced yet" while a golden negative means "a person looked and found nothing". `w` becomes
one more parameter for the sensitivity study, and `w = 0` recovers Design 2 exactly. So the two
designs sit on a continuum and the choice between them becomes something to measure rather than
something to argue about.

Two alternatives, for completeness. **Subsampling** the free rows to a fixed ratio is simpler and
cheaper per epoch, and bagging over several subsamples recovers much of what is discarded, but it
throws away real data and adds a ratio to tune. **Two-stage training**, pre-training the risk head on
free rows and then fine-tuning on annotated rows only, is also defensible and mirrors the encoder's
own schedule, but it adds a phase and a forgetting problem. The per-row weight is one number and
spans both ends of the range.


### First, what "shared encoder" actually means

This vocabulary is doing a lot of work above, so it is worth pinning down. The existing model already
has both parts — we are only changing how many heads sit on the end.

**The encoder is the part that understands the graph.** It is the two `HeteroConv` layers plus the
per-node-type input projections. You feed in a PR graph; it passes messages between nodes; out comes
**one vector** representing the main PR node. In the current model that vector is 128 numbers. All the
parameters, all the complexity, and all the training cost live here.

**The head is the part that makes a decision.** It is a small MLP that takes that one vector and
produces an answer. The current model's head maps 128 → 2 for buggy/non-buggy. A head is tiny and
cheap by comparison.

```
PR graph ──► [ ENCODER: 2 HeteroConv layers ] ──► one 128-dim vector ──► [ HEAD ] ──► answer
             \_______ big, expensive, ________/                          \__ small __/
                      needs lots of data                                    and cheap
```

**"Shared encoder, two heads"** therefore means: one understanding of the graph, read two different
ways.

```
                                              ┌─► [ binary head ] ──► buggy / non-buggy
PR graph ──► [ shared ENCODER ] ──► vector ───┤
                                              └─► [ risk head ]   ──► 5 risk-type outputs
```

Both heads read the *same* vector. If the encoder learns "this PR touches concurrency code in a file
with a bad history", both heads get to use that.

### Why pretrain, and why freeze

Now the training-cost argument becomes concrete.

**Why pretrain the encoder on the binary task?** The encoder is the part with lots of parameters, so
it is the part that needs lots of examples. Binary labels from SZZ are exactly what we have lots of.
So we use the plentiful cheap labels to teach the big expensive part of the model what a risky change
looks like in general — before the scarce risk-type labels ever get involved.

**Why freeze it afterwards?** Freezing means "stop updating these weights". The moment the encoder is
frozen, every PR's vector becomes **fixed** — the same graph will always produce the same 128 numbers.
That has one very convenient consequence: **you can compute every PR's vector once and store it.**
From then on, training the risk head is not graph learning at all. It is a small MLP over a table of
stored vectors — seconds, not hours.

That is what makes the active-learning loop cheap. Each round you add a few newly-labelled rows and
retrain a small head over cached vectors. You never re-run the GNN.

**Why unfreeze at the end?** Because a frozen encoder was optimised for the binary task, not for
telling risk types apart. Once the label set has stopped growing, one final joint pass with a small
learning rate lets the encoder adjust slightly to the risk task too. Doing this *last* means you pay
the expensive full training once, rather than once per active-learning round.

### The real cost you are sensing

There *is* a genuine disadvantage to wrapping the merged model in the loop, and it is not about
labels — it is **compute per active-learning round**.

In the cascade, each round retrains a small stage-2 model over the labelled buggy PRs: minutes. In the
merged design, a naive implementation retrains the whole GNN over every graph, every round. Fifteen
rounds means fifteen full trainings. That is the cost your intuition is picking up on, and it is real.

**It is also avoidable** — with the three phases above:

| Phase | What trains | What is frozen | Runs |
|---|---|---|---|
| **A · Pretrain** | Encoder + binary head | nothing | **once**, up front |
| **B · Active learning** | **Risk head only** | **the encoder** | **every AL round** — cheap |
| **C · Joint fine-tune** | Everything, small LR | nothing | **once**, at the end |

```mermaid
graph LR
    subgraph PA["PHASE A -- once"]
        direction TB
        EA["ENCODER<br/>training"]
        HA["binary head<br/>training"]
        EA --> HA
    end

    subgraph PB["PHASE B -- every AL round"]
        direction TB
        EB["ENCODER<br/>FROZEN<br/>vectors cached"]
        HB2["risk head<br/>training"]
        EB --> HB2
    end

    subgraph PC["PHASE C -- once at the end"]
        direction TB
        EC["ENCODER<br/>fine-tuning"]
        HC["both heads<br/>fine-tuning"]
        EC --> HC
    end

    PA -->|"weights"| PB
    PB -->|"weights"| PC

    classDef train fill:#a5d6a7,stroke:#2e7d32,color:#000
    classDef frozen fill:#cfd8dc,stroke:#546e7a,color:#000
    class EA,HA,HB2,EC,HC train
    class EB frozen
```

Green is learning, grey is frozen. Only the middle box repeats — and in it, the expensive component is
switched off.

This gives you the cascade's cheap AL loop *and* the merged model's ability to use code structure in
every decision, including the `Non-risky` one. The phases are also independently checkpointable,
which matters when the loop is being babysat over days.

### The honest risks

- **`Non-risky` inherits SZZ's noise.** Treating SZZ-non-buggy as genuinely non-risky imports SZZ's
  false negatives, and the 2-year observation window means the label really says "no fix found yet".
  Worth stating as a threat to validity — but note the cascade makes *exactly the same assumption* in
  stage 1, so it is not a reason to prefer one design.
- **Negative transfer is possible.** The binary and risk-typing tasks are related but not identical;
  a shared encoder can be worse than two specialised ones. This is measurable — compare the joint
  model's risk-head performance against a risk head trained on a frozen encoder and against the
  cascade's stage 2.
- **Class imbalance gets worse, not better — and it is now per label.** The all-zeros majority
  swamps every one of the four outputs, and each label has its own positive rate, with `Security`
  and `Performance` far rarer than `Bug`. So `pos_weight` in `BCEWithLogitsLoss` is a **vector of
  four**, and each label gets its **own decision threshold** tuned on validation. A single global
  threshold across four labels of very different frequency would silently sacrifice the rare ones —
  which are the ones the whole project exists to distinguish.
- **λ needs tuning.** Too high and the risk head overfits a few hundred labels; too low and it never
  learns. One more hyperparameter for the Optuna study.
- **There are two different kinds of all-zeros row, and they do not mean the same thing.** Confirmed:
  the golden set does contain rows where all four labels came out 0. Annotators were shown PRs that
  SZZ had called buggy, and on some of them they found no risk type from the taxonomy. So the paid
  half of the training set is *not* all-positive, and the risk head does get hand-checked negatives
  drawn from the same population as its positives. That is better than assumed.
  But the two sources still say different things:

  | Source | What `[0,0,0,0]` means there |
  |---|---|
  | Golden set, annotator found nothing | SZZ traced a defect to this PR, but a human could not attribute it to any of the four types. Either an SZZ false positive, or a real risk outside the taxonomy |
  | SZZ non-buggy | No defect was ever traced to this PR, within the observation window |

  The first is evidence about the *taxonomy*. If a noticeable share of golden-set rows are all-zero,
  that is worth reporting on its own, because it bounds how much of the risky population the four
  types actually cover. The second is evidence about the *PR*. Recording which of the two a row came
  from costs one column and lets both be reported separately, rather than the first quietly
  disappearing into the second.

### Where this leaves the cascade

The cascade's remaining advantage is *engineering simplicity*, not label efficiency: two small
problems, an untouched production model, and an AL loop over a few hundred rows. Under deadline
pressure that is worth something. But it pays for it with a permanent recall cap
([§4](#4-idea-1--two-stacked-gnns)) and by throwing away the entire free negative class.

---

## 7. Recommendation

**Pursue idea 2, and de-risk it by building it in the order above.**

The reasoning:

1. **Idea 1's recall cap is structural and permanent**, while its main advantage — not touching the
   existing model — is a schedule benefit you can also get by developing idea 2 on a branch.
2. **Idea 2 is not the open-ended research problem it appears to be.** The heterogeneous design was
   built for extension, and the sibling-PR branch is a worked example of the exact change.
3. **Only idea 2 lets the risk head see negative examples at all.** In a cascade, "non-risky" is
   decided by stage 1 and never reaches stage 2, so stage 2 trains without a single all-zeros
   example and cannot learn where that boundary lies. In the merged design the all-zeros rows are
   ordinary training data for all four outputs.
4. Moving to multi-label is a **small change to the head**: `num_classes=2` becomes **4 sigmoid
   outputs** with `BCEWithLogitsLoss` instead of cross-entropy, matching the golden set's four-term
   taxonomy. `Non-risky` is the all-zeros vector, not a fifth output
   ([why](#non-risky-is-not-a-fifth-output)). The convolutions are unchanged. Graph construction and
   the readout do change, and those changes are what carry the code-structure work rather than the
   multi-label work.
5. **Idea 2 is more label-efficient, not less** ([§6](#6-labels-and-active-learning--the-objection-that-decides-it)).
   For the same annotation spend, the risk head receives thousands of free all-zeros examples
   from SZZ that the cascade's stage 2 never sees. This is the strongest argument of the five, and it
   runs opposite to the intuition that a merged model needs more labelling.

Where idea 1 stays useful: as a **baseline and a fallback**. If unified training struggles, a cascade
result is still a publishable comparison, and you can report the recall cap as a finding rather than
a failure. Building it first also costs little that is wasted — the cascade's stage 2 is close to the
merged model's phase-B risk head trained on a frozen encoder.

---

## 8. A staged plan

Each stage is independently useful and gives a go/no-go signal.

| Stage | Work | Decision it informs |
|---|---|---|
| **0** | Reproduce the current binary result on one project. Record AUC/F1/recall as the baseline. | Nothing is comparable without this |
| **1** | Extract per-file structural metrics with PyDriller + lizard (complexity/nloc/token_count before & after, `changed_methods`) — **no parser needed**, both are already dependencies. Needs the `refs/pull` fetch of [§3](#the-fix-re-anchor-the-diff-on-the-prs-own-change) first, otherwise the clone cannot see the PR commits. Append to the `file` node vector. Retrain. | Does *any* structural signal help? Cheapest possible test |
| **2** | Add a real parser (**tree-sitter**, which is the only one covering Scala, see [§3](#the-fix-re-anchor-the-diff-on-the-prs-own-change)). Implement the changed-node marking of [§5.4](#54-building-the-graph) between the two sides, plus the deterministic pruning of [§5.4.1](#541-pruning-is-deterministic), **not** Louvain. Summarise each pruned subtree into the `file` vector. | Does the paper's *pruned* representation beat plain metrics? |
| **3** | Add the `method` node type ([§5.2](#52-the-two-new-node-types)) with `part_of` edges. Ablate with and without, mirroring the sibling-PR ablation already in the repo. | Does a separate node beat concatenation onto `file`? |
| **4** | Add the **4-output** multi-label head alongside the binary one, with a per-label `[batch, 4]` mask. Seed the all-zeros rows free from SZZ, then run active learning in the frozen-encoder phase B ([§6](#6-labels-and-active-learning--the-objection-that-decides-it)). Needs the label pipeline rebuilt first ([§9](#9-the-data-engineering-blocker)). | The actual project goal |
| **4b** | **Fix the readout first** ([§5.5](#55-the-readout-and-why-depth-is-no-longer-the-question)): per-type pooling instead of root-only. Grid over readout × `L` ∈ {2,3} × mean/max. Cheap, no new graph building. | Can code nodes reach the classifier at all? Must be settled before stage 5 is interpretable |
| **5** | Add the `ast` node type ([§5.2](#52-the-two-new-node-types)) with `child_of` and `in_method` edges, on top of the readout chosen in 4b. | Does explicit tree structure earn its size cost, and does it let counterfactual edits be placed at statement level? |
| **5b** | Add the dependence edges `flows_to` and `controls` and the one-hop slice ([§5.4.4](#544-dependence-edges-and-why-the-ast-stays)). Measure the node growth first, and cross-check a sample against Joern. An ablation arm against stage 5. | Does the behaviour around a change add anything to its syntax? |

**The explainer has its own prerequisites.** The counterfactual explainer needs the six things in
[§5.7](#57-what-the-counterfactual-explainer-needs-from-the-graph), most of which belong with
stages 2 and 5 here. Its own staged plan is in
[EXPLAINABILITY.md §14](EXPLAINABILITY.md#14-a-staged-plan).

Note the progression in how much of the AST survives: stage 1 uses **no parser at all** (lizard
metrics only), stage 2 parses and prunes but flattens the result into the existing `file` vector,
stage 3 gives that summary **its own node**, and stage 5 finally puts **the tree itself** in the
graph. Each step adds structure and cost; each has a cheaper predecessor that tells you whether
continuing is justified.

Stage 1 is the one to do first and is genuinely cheap: `ModifiedFile.complexity`, `.nloc`,
`.token_count`, `.methods_before`, `.changed_methods` come free from PyDriller, `lizard` ships a Java
frontend, and neither is a new dependency. Both are already pinned, PyDriller in `requirements.txt`
and `lizard==1.21.0` in `requirements-graph.txt`. If stage 1 moves no metric at all, that is important
evidence *before* committing to stages 2–5.

The one correction to the earlier draft is that stage 1 is **not** free of network calls. PyDriller
reads a local clone, and the clone does not contain the PR commits until `refs/pull` has been fetched
([§3](#the-fix-re-anchor-the-diff-on-the-prs-own-change)). That is one fetch per repository, paid
once, and after it stage 1 really is offline.

---

## 9. The data-engineering blocker

Separate from the *learning* design in [§6](#6-labels-and-active-learning--the-objection-that-decides-it):
even with the right training scheme, the label data currently cannot be produced. Worth stating
plainly, because it is easy to spend a term on the model and discover this late.

Every design above assumes fine-grained risk-type labels exist. **They do not.** The only mechanism
that ever produced them is the multi-label prototype in the other repo, and it cannot be re-run: its
input depends on an `ML_Label_Input_*` collection and an `szz_origin_issues` field that **no
checked-in script produces**. Additionally, in that prototype `Non-risky` is unreachable by
construction — the candidate pool is pre-filtered to PRs that *have* SZZ issues, while the oracle is
forbidden from returning `Non-risky` when such issues exist.

So the critical-path work is:

1. **Reconstruct the `szz_origin_issues` enrichment** — join SZZ-traced follow-up issues back onto
   each PR. The ingredients exist (`SZZ_{KEY}` links bug-introducing commits to fixing commits and
   issue keys; `Issues_{KEY}` holds the issue text); only the join is missing.
2. **Fix the class-coverage flaw** so `Non-risky` is reachable — include PRs without SZZ issues in
   the candidate pool.
3. **Build an evaluation harness.** The prototype computes oracle-agreement statistics only — no F1,
   precision, recall, Hamming loss, or ROC-AUC anywhere, and no held-out test set.

One observation that cuts across both ideas: **the LLM oracle assigns risk types without ever seeing
the code.** It reads the PR title, PR description, and linked-issue text; `cleaned_diff` is loaded
into the PR dict and then never inserted into the prompt. So the labels you would train against are
derived from *issue symptoms*, not from code. If a model then predicts them from code features, you
should expect a ceiling — and you should measure the issue-text-only baseline first to know where
that ceiling sits. Feeding the diff to the oracle is a one-line change to `build_prompt()` and a
cheap experiment worth running before committing to a code-feature pipeline.

**Which code evidence the labellers should see (Decision 5).** Code-level evidence for the
annotators and the oracle is the right instinct, but the evidence matters. The decision is to show
them the **fix evidence**: the lines of this PR that the later fixing commit changed, which are the
lines SZZ blamed, and the fix diff itself, next to the issue text. That is code-level, and it is
based on what actually went wrong. The same extraction feeds the explainer's precondition experiment
D0 and its localisation measure D4
([EXPLAINABILITY.md §11](EXPLAINABILITY.md#better-evidence-for-the-labels)).

Static-analysis reports, such as SonarQube or PMD output, were considered and rejected as label
evidence, for three reasons:

1. **They rarely point at the defect that happened.** Error Prone, Infer and SpotBugs together missed
   over 95 percent of 594 real Java bugs (Habib and Pradel, ASE 2018), and SonarQube violations
   classed as bugs "were generally not fault-prone" (Lenarduzzi et al., SANER 2020).
2. **Annotators anchor on machine output** (Berzak et al., EMNLP 2016). The labels would partly
   encode the tool, the model would learn to imitate it, and any evaluation against those labels
   would overstate the model.
3. **They break the label definition.** The oracle is told to base every decision on observed
   failures and not to speculate, and a warning is a guess about a possible failure.

Static analysis is used instead as an evaluation baseline and as a candidate feature block for the
model, where it is not circular. If annotators should ever see tool output, it is only after a blind
label has been recorded, and training uses the blind label.

**Suggested sequencing:** run stage 1 (cheap, no labels needed, informative) in parallel with
reconstructing the label pipeline. Do not let architecture work block on labels, or labels block on
architecture.

---

## Appendix — Supervisor presentation

Slide text and a spoken script for a four-slide walkthrough. Slide bodies are deliberately terse —
the diagrams carry the detail and the script fills in the reasoning.

---

### SLIDE 1 — Idea 1: Two stacked GNNs

*Diagram: the cascade, two stages with the dead-end branch*

We keep the existing binary model exactly as it is and add a second GNN on top. Only the PRs the
first model flags as buggy go into the second one, which uses code-level features to assign a risk
type.

**How it works**

- Stage 1 — existing GNN, unchanged → buggy / non-buggy
- Stage 2 — new GNN with AST features → which risk type

**Advantages**

- The existing tuned and calibrated model is untouched
- Two smaller problems, debugged and reported separately
- Only buggy PRs need expensive risk-type labels

**Problems**

- Code features cannot influence the binary decision
- Recall is permanently capped by stage 1 — a PR it misses can never be typed
- `Non-risky` is decided by stage 1, so the risk model never sees an all-zeros example
- Stage 2 trains on *true* buggy PRs but runs on *predicted* buggy PRs

---

### SLIDE 2 — Idea 2: the change subtree in the graph

*Diagram: the pruned subtree, its method node, and where both attach*

One graph, one model. For every method a pull request changed, we parse the file before and after,
diff the two syntax trees, and prune to the changed region. **That subtree goes into the graph**
rather than being measured and thrown away.

**Two new node types**

| `method` | one per changed method. Readable measurements: complexity 4 to 9, nesting, edit counts |
|---|---|
| `ast` | one per node of the pruned subtree. Kind, edit action, position |

**How a tree fits in a heterogeneous graph**

- One node type `ast`, not 88 separate types for Java
- The kind becomes an integer feature and a learned embedding, so the model learns once what an
  if-statement means and reuses it everywhere
- Parent-child links become the edge index, which is what carries **arrangement**
- Every `ast` node also links directly to its method, so a leaf is one hop from the method however
  deep the tree is

**Why both node types**

Counts cannot express arrangement. An `if` wrapping a return and an `if` after it contain the same
constructs. The `ast` nodes carry the difference. The `method` node carries what a reviewer has to be
shown, because "complexity went from 4 to 9" has to come from somewhere.

---

### SLIDE 3 — Reading a graph whose depth we cannot predict

*Diagram: per-type pooling, every type contributing a fixed-width slice*

**The problem.** AST depth is not knowable in advance. A change inside a nested lambda sits deeper
than a change to a field initialiser. No fixed number of message-passing rounds is right for both, so
we cannot classify by reading a single root node after `L` rounds.

**Two things that get conflated**

| Reachability | Can this node reach the classifier at all? | the **readout** |
|---|---|---|
| Contextualisation | How much has it seen first? | the number of **layers** |

Reading one root node makes these the same problem. Separating them is what makes variable depth
workable.

**The readout**

- Pool **each node type** to a fixed width, then concatenate
- 300 AST nodes and 1 author node both contribute the same number of values, so nothing swamps
  anything
- Keep the main pull request node's own vector alongside, since sibling pull requests are also `pr`
  nodes
- Depth stays at 2 or 3. It now controls context, not visibility

**What it buys beyond prediction**

Because the subtree is in the graph, an explanation can select an individual syntax node, and each
one carries the source lines it came from. **That is line-level explanation, directly.** No second
model and no separate attribution pass.

---

### SLIDE 4 — A problem we hit: labels and active learning

*Diagram: label sources on the left, the merged GNN on the right*

Planning the merged design surfaced an apparent blocker. Risk-type labels come from active learning
over a small hand-labelled golden set, which fits the stacked design naturally. In a merged model
everything trains together, so it looked as though the SZZ labels would be wasted. **They are not —
SZZ supplies most of the risk labels.**

**One encoder, two heads**

- **Encoder** = the GNN layers. Reads the graph → one vector per PR. Big, expensive.
- **Head** = a small MLP on top of that vector. Cheap.
- Two heads share one encoder: binary (buggy / non-buggy) + risk type (**4 independent sigmoids**,
  one per risk type — `Non-risky` is the all-zeros vector, not a fifth output)
- Binary head trains on **every** PR; the risk head's loss is *masked per label*, so a PR can be
  supervised on two of its four labels and skipped on the other two

**Why SZZ still does the heavy lifting**

- A non-buggy PR is all-zeros on all four labels → the whole negative class, labelled free
- A buggy PR gives a *partial* label: the vector is not all-zeros, but we do not know which entries
- Only buggy PRs are ever queried → **same annotation budget as the stacked design**
- But the stacked design's stage 2 never sees a single all-zeros example

**Multi-label, and why it changes three things**

- The golden set is **4 labels, and a PR may carry several** — so 4 sigmoids and `BCEWithLogitsLoss`,
  never a softmax
- Disputed golden-set labels were **discarded per label**, so the loss mask is `[batch, 4]`, not
  `[batch]` — otherwise "unknown" silently becomes "absent" on the hardest cases
- Uncertainty for querying is now **four** numbers per PR, so the loop needs an aggregation rule; we
  propose a per-label quota so rare types are not crowded out by `Bug`

**The real cost, and the fix**

- Cost is compute per active-learning round, not labels
- **Pretrain** the encoder on the plentiful binary labels — once
- **Freeze** it → every PR's vector is now fixed → cache them all
- Each AL round then trains only the small head over cached vectors — seconds
- **Unfreeze** for one final joint fine-tune at the end

---

## Presentation script

Roughly 45–60 seconds per slide. Square brackets are stage directions, not spoken.

### Slide 1 — Idea 1

> Our first option is to stack two models.
>
> The existing GNN stays exactly as it is and does what it already does well — predict whether a pull
> request is buggy. Then we add a second GNN on top, and only the PRs flagged as buggy go into it.
> That second model is where we add the code-level features and predict the risk type.
>
> The attraction is that it is low-risk. We do not touch a model that already works, and we only need
> expensive risk-type labels for the buggy PRs.
>
> But there are two real problems. First, the code features never influence the binary decision — they
> only get used after the hard call has already been made. Second, and more seriously — [point to the
> dead-end box] — anything the first model misses ends here. It never reaches stage two, so it never
> gets a risk type. That means our final recall can never be better than stage one's recall, no matter
> how good the second model is.
>
> There is also a subtler issue: stage two would be trained on PRs we *know* are buggy, but at run time
> it only sees PRs we *predicted* are buggy. Those are different populations.

### Slide 2 — Idea 2, the change subtree in the graph

> So this is the design. One graph, one model.
>
> For every method a pull request changed, we take the file as it was before and as it is after, parse
> both into syntax trees, and diff them. That gives us the exact set of syntax nodes the change
> touched. We prune to that region plus enough surrounding structure to make it meaningful, and that
> pruned subtree goes into the graph.
>
> We add two node types, and it is worth saying why two rather than one. The `ast` nodes carry the
> syntax itself. The `method` node carries the readable measurements, complexity before and after,
> nesting, how much was inserted.
>
> That might look like duplication. It is not, and the reason is the thing counts cannot do. If you
> only keep a histogram of what a change contains, then an `if` wrapping a return and an `if` placed
> after the return look identical, because they contain the same constructs. Only the tree tells them
> apart. So the `ast` nodes are there for arrangement.
>
> The `method` node is there because at the end of this we have to show a human something. A mask can
> select a subtree, but the sentence a reviewer reads is "complexity went from 4 to 9", and that number
> has to exist somewhere.
>
> On how a tree fits into a heterogeneous graph at all. You might expect every syntax kind to become
> its own node type, which for Java would be 88 of them. Nobody does that. There is one node type, and
> the kind is an integer feature that becomes a learned embedding, so the model learns once what an
> if-statement means and reuses it everywhere it appears.
>
> One more detail that matters more than it looks. Every syntax node links directly to its method, not
> just the root of the subtree. That means a leaf is one hop from its method no matter how deep the
> tree is, which is what stops the graph's shape depending on the shape of the code.

### Slide 3 — Reading a graph whose depth we cannot predict

> This is the part we had to work out, and it is the reason the design is viable.
>
> The problem is that AST depth is not knowable in advance. A change inside a nested lambda inside a
> try block sits much deeper than a change to a field initialiser. So there is no number of
> message-passing rounds that is correct for both, and we cannot classify by reading one root node and
> hoping the information has climbed up to it.
>
> Working through this, we found that hop count is really two separate questions that get conflated.
> The first is reachability, meaning can this node's information reach the classifier at all. The
> second is contextualisation, meaning how much of the rest of the graph has it seen before it gets
> there. When you read a single root node those are the same question, because anything beyond your
> layer count is not under-informed, it is simply absent. Separate them and the problem changes shape.
>
> Reachability is controlled by the readout, not by depth. So we pool each node type separately and
> concatenate. Three hundred syntax nodes and one author node both contribute exactly the same number
> of values. That is why we pool per type rather than pooling everything together: a single global pool
> would let the numerous type dominate just by being numerous, and syntax nodes are by far the most
> numerous thing in the graph.
>
> The consequence is that depth stays where it is, at two or three rounds, and it now controls how much
> context a node carries rather than whether it is seen at all.
>
> And there is a second payoff we did not expect when we started. Because the subtree is actually in the
> graph, the explanation method can select an individual syntax node. Every one of those carries the
> source lines it came from, as bookkeeping rather than as a feature. So the explanation lands on
> specific lines directly. No second model, no separate attribution pass. That falls out of the
> representation choice rather than being built on top of it.

### Slide 4 — Labels and active learning

> Finally, a problem we ran into while planning the merged model, and how we resolved it.
>
> Our risk-type labels come from active learning. We start from a small hand-labelled golden set, ask
> the model which PRs it is least certain about, get those labelled, and repeat. That fits the stacked
> design very naturally, because SZZ gives us cheap binary labels for the first model and active
> learning only ever touches the second one.
>
> Our concern was that merging the models breaks this. If everything trains at once, the SZZ labels seem
> to become useless, and we would have to wrap the entire model in the active-learning loop.
>
> Working through it, that turned out to be wrong — for a reason we did not expect. [point to the left
> side] SZZ does not only give binary labels. For a non-buggy PR it gives us the complete answer
> outright: all four risk labels are zero. That is the whole negative class — the large majority of our
> dataset — labelled for free. And for the buggy ones it still narrows the problem: we know at least one
> of the four labels is set, we just do not know which.
>
> Now, how do we train on two kinds of label at once? [point to the right side] The model splits into
> two parts. The **encoder** is the GNN itself — it reads the graph and produces a single vector
> describing the pull request. That is the big, expensive part. On top of it sits a **head**, which is
> just a small network that turns that vector into an answer. Our current model has one head, for
> buggy or not buggy.
>
> We keep that head and add a second one for risk type. Both read the same vector from the same
> encoder. The binary head trains on every PR. The risk head trains only on the rows that actually have
> risk labels — we simply switch its loss off everywhere else. So nothing has to arrive at once; the two
> supervisions just apply to different rows.
>
> One thing about that second head is worth being precise about, because getting it wrong changes the
> model. It is **multi-label, not multi-class**. Our golden set has four risk types and a pull request
> may carry more than one, so the head is four independent yes-or-no answers, not a choice between
> four options. Which also means "non-risky" is not a fifth output — it is simply all four answers
> coming out no. We had originally written it as a fifth class, and that would have let the model call
> a change non-risky and a security risk at the same time, with nothing in the loss to stop it.
>
> The multi-label framing has one further consequence we nearly missed. When the golden set was built,
> three annotators labelled each pull request and any label that failed to get two out of three was
> discarded — discarded label by label, not pull request by pull request. So a row can have three
> labels settled and one genuinely unknown. If we write that unknown as a zero, we teach the model
> "no performance risk here" on exactly the label three experienced people could not agree about. So
> our mask switches the loss off per label rather than per pull request. The per-annotator votes still
> exist, so we can rebuild that mask exactly — but only if we do it before those votes are collapsed
> into a single file.
>
> The important consequence is this. Only buggy PRs ever need paid labelling, in *both* designs — so the
> annotation budget is identical. But in the stacked design, the second model only ever sees PRs that
> the first one flagged. It never sees a single non-risky example, so it can never learn where that
> boundary is. In the merged design the risk head sees both sides. Same cost, much better supervision.
>
> The one real cost is compute — and this is where pre-training and freezing come in. The encoder is the
> part with all the parameters, so it needs the most data, and binary labels are exactly what we have
> most of. So first we train the encoder on the binary task alone. Then we **freeze** it — meaning we
> stop updating it. And the moment it is frozen, every PR's vector becomes fixed, which means we can
> compute all of them once and just store them.
>
> After that, each active-learning round is not graph learning at all. It is a small network training
> over a table of stored vectors — seconds, not hours. So the loop is just as cheap as it would have
> been in the stacked design. At the very end, once we have stopped collecting labels, we unfreeze
> everything for one final pass so the encoder can adapt to the risk task too.

---

### Likely questions

Short answers worth having ready.

| Question | Answer |
|---|---|
| "Isn't `Non-risky` from SZZ just noise?" | It inherits SZZ's false negatives and the 2-year observation window — but the stacked design makes exactly the same assumption in stage 1, so it does not favour one design over the other. |
| "Why not just run CodeBERT on the whole diff?" | That is what the current model does. It is truncated at 128 tokens, frozen, and carries no structure — which is precisely the gap we are trying to close. |
| "Why not follow the paper exactly?" | The paper diffs buggy code against *fixed* code. At prediction time the fix does not exist yet. We re-anchor the diff on the PR's own before/after versions, which is available. |
| "How do you know code features will help at all?" | We do not yet. That is why the first step uses PyDriller and lizard metrics with no parser at all — it is cheap and tells us whether to continue. |
| "What if the two tasks interfere?" | Negative transfer is possible and measurable: compare the joint risk head against one trained on a frozen encoder, and against the stacked stage 2. |
| "What does *masked* loss mean?" | Only score the risk head on PRs where we actually know the risk types. Like marking an exam question only for the students who attempted it — not giving the rest zero, which would teach the model they are risk-free. |
| "What does a *paid* label mean?" | Active learning picks which PRs to ask about; then the LLM oracle or a person reads them and assigns the risk types. That human/oracle effort is the cost. Non-buggy PRs are never sent, so they cost nothing. |
| "Is active learning part of the model?" | No. The model is the encoder plus the two heads — that is what has weights and gets trained. Active learning has no weights; it is a selection rule that runs between training runs and uses the model's predictions to decide what to ask about next. |
| "What happens when the oracle models disagree?" | The PR goes to a disagreed set and **returns to the candidate pool** to be reconsidered in a later round. It is never guessed at, and it must not be dropped — these are the hardest, most informative examples. |
| "Doesn't the AST blow up your hop count?" | Only under our current readout, which reads the PR node alone. The paper max-pools over all nodes, which makes every node reachable at any depth. We plan to adopt a per-type pooled readout and keep 2 layers. |
| "Then why not just use full readout everywhere?" | It buys reachability, not interaction — at 2 hops an AST node still never meets the author or PR node, so it becomes late fusion. And global pooling would let thousands of AST nodes swamp a handful of process nodes, which is why we pool per node type and concatenate. |
| "What exactly is the encoder?" | The GNN layers that turn a PR graph into one vector. The heads are small networks on top of that vector — one per task. Both heads read the same vector. |
| "Why does freezing make the loop cheap?" | A frozen encoder always produces the same vector for the same graph, so every vector can be computed once and cached. Each round then trains only a small network over stored vectors — no GNN forward pass at all. |
| "Doesn't freezing hurt accuracy?" | Possibly, which is why the last phase unfreezes and fine-tunes jointly. Doing it once at the end costs one full training instead of one per round. |
| "Why is `Non-risky` not one of the outputs?" | Because the head is multi-label: four independent yes/no answers. `Non-risky` just means all four came out no. Making it a fifth output would let the model say "non-risky" and "security risk" at the same time, and would add an easy 86%-positive label that inflates macro-F1. |
| "Then how does the model *revise* a non-risky label?" | The risk head sees the all-zeros rows as ordinary training data, so it can predict a risk type on a PR SZZ called clean. In the stacked design that PR never reaches stage 2 at all. |
| "Why four labels and not five?" | Because that is what the golden set has — Bug, Security, Performance, Maintainability, assigned by three annotators with a PR allowed to carry several. `Non-risky` was never an annotation category. |
| "What if annotators disagreed on one label but not the others?" | Then that one label is masked out of the loss and the other three still train. The mask is per label, not per PR — otherwise a single disputed label would either waste the whole PR or, worse, be silently written as a zero. |
