# Methodology diagrams

> Mermaid source for the methodology section of our proposal presentation, following the structure
> of the seniors' slides 30 to 37 so the two can be read side by side.
>
> Drawn at proposal level. Each diagram is meant to fit one slide, so tools and stages are named but
> parameters, thresholds and library calls are not. Implementation detail lives in
> [GNN_ARCHITECTURE.md](../../inherited/GNN_ARCHITECTURE.md), [EXTENDING_THE_GNN.md](../../design/EXTENDING_THE_GNN.md) and
> [EXPLAINABILITY.md](../../design/EXPLAINABILITY.md).

---

## Contents

- [How to read the colours](#how-to-read-the-colours)
- [What the seniors actually completed](#what-the-seniors-actually-completed)
1. [Methodology overview](#1-methodology-overview)
2. [Data collection, step 1](#2-data-collection-step-1)
3. [Data collection, step 2](#3-data-collection-step-2)
4. [Data collection, step 3](#4-data-collection-step-3)
5. [Graph construction](#5-graph-construction)
6. [Active learning and model training](#6-active-learning-and-model-training)
7. [The three training phases](#7-the-three-training-phases)
8. [Explainability](#8-explainability)
9. [Inference](#9-inference)
10. [GitHub plugin](#10-github-plugin)
11. [What changed from the seniors' methodology](#11-what-changed-from-the-seniors-methodology)
12. [Architectural and evolutionary features, the deferred decision](#12-architectural-and-evolutionary-features-the-deferred-decision)

---

## How to read the colours

| Colour | Meaning |
|---|---|
| **Blue** | Inherited and working. Reused as it stands |
| **Green** | Inherited but changed by us |
| **Orange** | New in this project |
| **Grey, dashed** | The seniors planned it and it was never built |

## What the seniors actually completed

Worth one slide, because their slides describe the full plan rather than what exists.

| Their step | Status |
|---|---|
| 1. Dataset collection | **Built**, except the AST parts |
| 2. Feature and graph encoding | **Built** |
| 3. Binary classifier | **Built.** This is what we inherit |
| 4. Categorise risks | Prototyped separately, not as a GNN |
| 5. ATD quantifier | Not built |
| 6. GitHub plugin | Not built |

Three boxes inside their steps 1 and 2 were also never built, and we checked the code rather than
assuming: the **NLP issue labelling** on slide 31, the **GumTree AST extraction** on slide 32, and
**all of slide 34**.

---

## 1. Methodology overview

Their slide 30 is a six-box chain. Ours keeps six steps, drops one, adds one, and turns the middle
into a loop.

**Shape carries meaning.** This is the convention used in every diagram below.

| Shape | Means |
|---|---|
| Parallelogram | Input or output, data crossing a boundary |
| Cylinder | Stored data |
| Rectangle | Process, something we run |
| Circle | Model artefact, something with learned weights |

```mermaid
graph LR
    IN[/"GitHub data<br/>PRs, issues, commits"/]
    P1["<b>1</b> Data collection<br/>and feature extraction"]
    P2["<b>2</b> Graph construction<br/>including AST subtrees"]
    DB[("stored graphs")]
    P3["<b>3</b> Annotation and<br/>active learning"]
    P4["<b>4</b> Model training<br/>pretrain, loop, fine-tune"]
    MOD((("multi-label<br/>risk model")))
    P5["<b>5</b> Explanation<br/>component"]
    OUT[/"risk types with<br/>located explanations"/]
    P6["<b>6</b> GitHub plugin"]

    IN --> P1 --> P2 --> DB
    DB --> P4
    DB --> P3
    P3 -->|"new labels"| P4
    P4 -->|"uncertainty"| P3
    P4 --> MOD --> P5 --> OUT --> P6

    classDef io fill:#e1f5d8,stroke:#4a7c2f,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef proc fill:#cfe3f7,stroke:#1a4a7a,color:#000
    classDef model fill:#ffcc80,stroke:#e65100,color:#000
    class IN,OUT io
    class DB store
    class P1,P2,P3,P5,P6 proc
    class P4 proc
    class MOD model
```

- **Model training is its own step.** It has three phases: pre-train the encoder on the plentiful
  coarse labels, retrain only the small risk head during each annotation round, then fine-tune
  everything once at the end.
- **Graph construction now includes the AST.** The pruned change subtree becomes real nodes in the
  graph rather than being measured and discarded, which is what makes line-level explanation
  possible later.
- Steps 3 and 4 form a **cycle**, not a line. The model produces uncertainty, annotation turns it
  into labels, the model retrains.
- Their step 3, the binary classifier, is our **starting point**. We reproduce it as a baseline.
  Their step 5, the ATD quantifier, is **descoped**.

---

## 2. Data collection, step 1

Issue collection. Their slide 31, corrected.

```mermaid
graph LR
    JIRA[("Issue<br/>Tracker")]
    EXT["Extract issues<br/>via tracker API"]
    ISC[("Issue<br/>Collection")]
    FIELDS["Issue title, description,<br/>discussion, type, resolution"]
    NLP["Apply NLP<br/>for labelling"]

    JIRA --> EXT --> ISC --> FIELDS
    FIELDS -.->|"never built"| NLP
    NLP -.-> ISC

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef dropped fill:#f0f0f0,stroke:#bbb,color:#999,stroke-dasharray: 5 3
    class EXT,FIELDS inherited
    class JIRA,ISC store
    class NLP dropped
```

- All issue types are stored. Filtering to bugs happens later, at the tracing step.
- The NLP labelling box does not exist. We drop it, because our risk labels come from annotators and
  the oracle instead.

---

## 3. Data collection, step 2

Defect-inducing PR tracking and AST extraction. Their slide 32.

```mermaid
graph LR
    ISC[("Issue<br/>Collection")]
    FIXPR["Issue-fixing<br/>PRs"]
    INDPR["Defect-inducing<br/>PR"]
    PRC[("PR<br/>Collection")]
    BH["Base and<br/>head files"]
    AST[("Pruned change<br/>subtree")]

    ISC -->|"track linked PR"| FIXPR
    FIXPR -->|"SZZ backtracing"| INDPR
    INDPR -->|"GitHub API"| PRC
    PRC -->|"base, head SHAs"| BH
    BH -->|"GumTree tree diff"| AST
    AST --> PRC

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    class FIXPR,INDPR inherited
    class ISC,PRC store
    class BH,AST new
```

- The tracing half is inherited and works. The AST half is new.
- Their **base and head anchoring is already right** and we keep it. Both versions come from the
  inducing PR itself, which is the only pair available when a PR is opened.
- The subtree is extracted for every PR, not only the defective ones, because the model needs it at
  inference for any incoming change.

---

## 4. Data collection, step 3

Feature extraction. Their slide 33.

```mermaid
graph LR
    PRC[("PR<br/>Collection")]
    ISC[("Issue<br/>Collection")]
    F1["PR and<br/>change features"]
    F2["Author<br/>features"]
    F3["Linked issue<br/>features"]
    F4["Structural features<br/>from the subtree"]
    M(("+"))
    DS[("Dataset")]

    PRC --> F1 --> M
    PRC --> F2 --> M
    ISC --> F3 --> M
    PRC --> F4 --> M
    M --> DS

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    class F1,F2,F3 inherited
    class PRC,ISC,DS store
    class F4,M new
```

- The inherited feature set describes size, text, timing, author history and the linked issue. It
  contains **no code structure**.
- The fourth group is where structure enters, and it is the reason the AST work exists.

---

## 5. Graph construction

Our step in their slide 34 slot. Theirs collects architectural metrics, which was never built and is
discussed in [Section 12](#12-architectural-and-evolutionary-features-the-deferred-decision).

```mermaid
graph LR
    IN[/"changed files<br/>base and head versions"/]
    ENC["encode nodes<br/>metrics and text embeddings"]
    AST["parse, diff, prune<br/>the change subtree"]

    subgraph G["One graph per PR"]
        PR(("PR"))
        CM(("Commit"))
        FL(("File"))
        AU(("Author"))
        ME(("Method"))
        AS(("AST"))
        CM --- PR
        FL --- CM
        AU --- PR
        ME --- FL
        AS --- ME
        AS --- AS
    end

    STORE[("stored graphs<br/>version stamped")]

    IN --> ENC --> G
    IN --> AST --> G
    G --> STORE

    classDef io fill:#e1f5d8,stroke:#4a7c2f,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef proc fill:#cfe3f7,stroke:#1a4a7a,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    class IN io
    class STORE store
    class ENC,PR,CM,FL,AU proc
    class AST,ME,AS new
```

- **Two new node types.** A method node per changed method, and an AST node per element of that
  method's pruned change subtree. Adding node types is additive, not a redesign.
- The AST nodes carry **arrangement**, which counts cannot express. The method node carries the
  readable measurements the explanation report shows a reviewer.
- Every AST node links directly to its method, so its distance to the rest of the graph does not
  depend on how deep the syntax happens to be.
- Graphs are built once and reused. Nothing in the training or annotation loops rebuilds one.

### 5.1 Why the readout has to change

A GNN sees only as far as the number of message-passing rounds it runs. The inherited model runs two
rounds and classifies by reading the pull request node alone, so anything more than two steps away
contributes nothing at all. It is not under-informed, it is absent.

**AST depth is not knowable in advance.** A change inside a nested lambda sits deeper than a change
to a field initialiser, so no fixed number of rounds is correct for both. Raising the round count
until the deepest case is covered is not a fix either, because the right number is different for
every pull request and deep stacks oversmooth.

**The solution is to change how the graph is read, not how far it is traversed.**

```mermaid
graph LR
    subgraph OLD["Inherited: read the PR node only"]
        O1["AST nodes sit beyond<br/>the round count"] --> O2["they contribute nothing"]
    end
    subgraph NEW["Ours: pool each node type, then concatenate"]
        N1["every type gives one<br/>fixed-width vector"] --> N2["300 AST nodes and 1 author node<br/>carry the same weight"]
    end
    classDef bad fill:#ef9a9a,stroke:#c62828,color:#000
    classDef good fill:#a5d6a7,stroke:#2e7d32,color:#000
    class O1,O2 bad
    class N1,N2 good
```

Two consequences. Every AST node reaches the classifier however deep it sits, so the round count can
stay at two or three. And no type can swamp another by sheer number, which is why we pool per type
rather than pooling every node together.

### 5.2 The AST size experiment

Subtrees can grow large, and the honest answer is that we do not yet know how large. **No limit is
set in advance, because any number chosen now would be arbitrary.** The distribution is measured
first and reported as a property of the dataset.

The closest published anchor is the reference study, whose defect subtrees range from **5 to 2,704
nodes with no cap applied**, trained across five GNN architectures over that whole range. Their unit
is one subtree, though, while ours is a whole pull request that may contain many, so their result
licenses "do not cap a subtree" rather than "do not bound a pull request".

**The supervisor's observation is correct: this matters more at the explainer than here.** Message
passing costs roughly one operation per edge, so a large graph is cheap to predict on. The explainer
is different. It allocates a mask over every node and every feature, optimises it for on the order of
a hundred steps, repeats that per predicted risk type, and cannot reuse cached embeddings because
masking changes the graph. So graph size binds downstream, not at construction.

| What we measure | Why |
|---|---|
| Node count per pull request: median, 90th, 99th percentile, maximum | The only defensible basis for any threshold |
| Explanation time against graph size | This is where the cost actually binds |
| Mask sparsity against graph size | A large graph may make the explanation too diffuse to report |
| Prediction quality with and without a bound, on the tail only | Whether bounding costs anything at all |

If a bound turns out to be needed, it goes on the **number of methods**, not on nodes within a
method. Truncating a tree part-way leaves a fragment that is not a valid subtree and whose line spans
no longer describe a coherent region. Dropping the two-hundredth changed method is a clean operation
with an honest description.

---

## 6. Active learning and model training

New. Their slides have no counterpart. This is the slide where both heads have to be visible, because
SZZ's own judgement, buggy or not, is only expressible through the coarse head. The risk head sees
the non-defect PRs too, but as all-zero risk vectors rather than as a coarse label.

```mermaid
graph LR
    G[("Stored<br/>graphs")]
    ENC["Shared<br/>encoder"]
    RO["Readout<br/>per node type"]
    HB(("Coarse head<br/>how much concern<br/>process or code"))
    SZZ[["SZZ labels<br/>every collected PR"]]
    FREE["Non-risky<br/>free, never queried"]
    GOLD[("Golden<br/>set")]

    G --> ENC --> RO
    RO --> HB
    SZZ ==>|"all of them, both branches"| HB
    SZZ -->|"no defect"| FREE

    subgraph LOOP["Active learning loop"]
      direction LR
      TRAIN[["Risk-type<br/>training set"]]
      HR(("Risk head<br/>which code risk"))
      SELECT["Select the most<br/>uncertain PRs"]
      ORACLE["LLM oracle,<br/>human escalation"]
      POOL[("Candidate<br/>pool")]

      TRAIN -->|"model training"| HR
      HR -->|"uncertainty"| SELECT
      POOL --> SELECT --> ORACLE
      ORACLE -->|"agreed labels,<br/>all-zero included"| TRAIN
      ORACLE -->|"disagreed"| POOL
    end

    RO --> HR
    FREE --> TRAIN
    GOLD --> TRAIN
    SZZ -->|"defect traced"| POOL

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef changed fill:#a5d6a7,stroke:#2e7d32,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    class ENC,HB,SZZ inherited
    class RO,FREE changed
    class HR,TRAIN,SELECT,ORACLE new
    class G,POOL,GOLD store
```

- **The coarse head is where the cheap labels get in.** Tens of thousands of SZZ labels reach the
  encoder through it, on both branches, and the risk head never sees them as risk types.
- **SZZ supplies the whole negative class for free.** Those PRs are never queried, so most of the
  risk-type training set costs no annotation.
- Only PRs with a traced defect are paid for, which is why this costs no more to annotate than a
  two-stage design would.
- **The oracle is allowed to return all four labels off.** A defect-traced PR can carry no code risk
  type at all, and that is a real answer rather than a failed query. Those rows are what we expect
  the coarse head to explain as process risk
  ([EXTENDING_THE_GNN.md](../../design/EXTENDING_THE_GNN.md#what-this-does-to-the-all-zero-golden-set-rows)).
- Disagreed PRs return to the pool once, then escalate to a human rather than looping.

---

## 7. The three training phases

Their slide 35. Theirs shows three phases meaning three models. Ours shows three phases of training
one model, so this diagram carries only what changes between them.

```mermaid
graph LR
    PA["<b>A</b> Pre-train<br/>encoder and coarse head<br/>on SZZ labels"]
    PB["<b>B</b> Encoder frozen,<br/>risk head retrained<br/>every round"]
    PC["<b>C</b> Joint fine-tune,<br/>both heads, once"]
    PA --> PB --> PC

    NA["everything trainable.<br/>This is the only phase that<br/>sees all the coarse labels"]
    NB["only the small head moves,<br/>so one round costs seconds"]
    NC["the coarse head stays on<br/>as an auxiliary task"]
    PA -.- NA
    PB -.- NB
    PC -.- NC

    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    classDef note fill:#f5f5f5,stroke:#999,color:#000
    class PA,PB,PC new
    class NA,NB,NC note
```

- The risk head is **multi-label**, four independent outputs. A PR may carry several risk types at
  once, and non-risky simply means all four are absent.
- **Freezing the encoder is what makes the annotation loop affordable.** Each round trains only the
  small head, in seconds rather than hours.
- The **readout pools each node type separately**, so an AST node reaches the classifier however
  deep it sits, and hundreds of AST nodes cannot swamp a handful of process nodes.
- The coarse head is kept through Phase C rather than dropped, both as an auxiliary task and because
  it is the only output that can express process risk at prediction time.

---

## 8. Explainability

Their slide 36 pairs GNNExplainer with a language model. We keep both, in a different arrangement:
GNNExplainer runs **per head**, and the language model is downstream of a fixed structure rather
than in place of one.

```mermaid
graph TB
    G[("PR graph<br/>pr, commit, file, author,<br/>method, ast")]
    ENC["Shared encoder"]
    HB(("Coarse head"))
    HR(("Risk head<br/>4 independent outputs"))

    CO["<b>Concern</b> HIGH<br/>always explained"]
    P1["Performance<br/>predicted"]
    P2["Maintainability<br/>predicted"]
    P0["Security, Bug<br/>below threshold<br/>no mask learned"]

    G --> ENC
    ENC --> HB --> CO
    ENC --> HR
    HR --> P1
    HR --> P2
    HR --> P0

    MC["mask for<br/>concern"]
    M1["mask for<br/>performance"]
    M2["mask for<br/>maintainability"]
    CO --> MC
    P1 --> M1
    P2 --> M2

    subgraph GX["GNNExplainer, one run per mask"]
      direction TB
      L1["Penalty 1<br/>how many gates are left on"]
      L2["Penalty 2<br/>push each gate to 0 or 1"]
      K["A gate from 0 to 1 on every<br/>edge and every node feature"]
      KEEP["Turn gates off while the masked<br/>prediction stays where it was"]
      L1 --> K
      L2 --> K
      K --> KEEP
    end

    MC --> GX
    M1 --> GX
    M2 --> GX

    RC["<b>Concern</b><br/>71% process, 29% code<br/>first contribution, resembles #3902"]
    R1["<b>Performance</b><br/>File1.java method1()<br/>loop added, complexity 4 to 9"]
    R2["<b>Maintainability</b><br/>File2.java method3()<br/>method length 45 to 55"]
    KEEP --> RC
    KEEP --> R1
    KEEP --> R2

    OBJ[("Explanation object<br/>JSON, the contract")]
    RC --> OBJ
    R1 --> OBJ
    R2 --> OBJ

    TPL["Templates<br/>always produced"]
    LLM["Optional: an LLM rewrites the<br/>template. It may not add,<br/>reorder or invent"]
    CHK{"Is every name and number<br/>already in the object?"}
    REP[/"Reviewer report<br/>and SARIF for GitHub"/]

    OBJ --> TPL --> REP
    TPL --> LLM --> CHK
    CHK -->|"pass"| REP
    CHK -->|"fail, the template is used"| REP

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef off fill:#f5f5f5,stroke:#999,color:#000
    classDef io fill:#e1f5d8,stroke:#4a7c2f,color:#000
    class ENC,HB inherited
    class HR,CO,P1,P2,MC,M1,M2,L1,L2,K,KEEP,RC,R1,R2,TPL,LLM,CHK new
    class G,OBJ store
    class P0 off
    class REP io
```

- **Two heads, so two explanations, on every pull request.** The coarse head is masked whether or not
  a risk type fires. A weak prior track record and a maintainability problem can be true at once, and
  a reviewer needs both.
- **The concern explanation reports a split**, the share of retained mask weight sitting on process
  node types against code node types. It says in one number whether to go and read code or to book
  more review time.
- Risk types below threshold get **no mask at all**, which is why the greyed box has no arrow leaving
  it.
- **The explanation object is the contract.** Everything to its left is model side and produces it;
  everything to its right only consumes it. That is what makes "the renderer may not add anything" a
  checkable property rather than a style note.
- **The language model is optional, downstream, and verified.** Templates are produced in every case
  and are what the evaluation measures. If the checked rewrite fails, the template ships. Reasoning
  in [Section 11](#11-what-changed-from-the-seniors-methodology).
- If this is too dense at slide size, the cut is **at the explanation object**: masks on one slide,
  words on the next.

---

## 9. Inference

Their slide 36, with the ATD box removed and the explanation path changed.

```mermaid
graph LR
    PRIN["Incoming<br/>pull request"]
    EX["Query and<br/>extract"]
    GB["Build the<br/>graph"]
    MOD["Risk model<br/>two heads"]
    EXP["Explainer<br/>1 mask for concern,<br/>1 per predicted risk type"]
    OUT["Concern, with its evidence<br/>split, plus any located<br/>code risk types"]

    PRIN --> EX --> GB --> MOD
    MOD -->|"concern, always"| EXP
    MOD -->|"predicted types"| EXP
    EXP --> OUT
    MOD -->|"risk score"| OUT

    classDef inherited fill:#90b8e0,stroke:#1a4a7a,color:#000
    classDef changed fill:#a5d6a7,stroke:#2e7d32,color:#000
    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    class EX inherited
    class GB,MOD changed
    class PRIN,EXP,OUT new
```

- **One mask per predicted risk type, plus one for concern.** Two risk types may point at two
  different parts of the same change, so a single mask would blend them, and the concern mask answers
  a different question from all of them.
- Because AST nodes are in the graph and each stores the lines it was parsed from, a mask resolves to
  a line span and the edit action that produced it.
- Risk types below threshold get no mask at all. The coarse head is masked every time.
- **High concern with no risk type is a verdict, not a gap.** Its action is "allocate more review
  time", and it carries no line number because none exists for it.
- The report is **rendered from templates**, with an optional checked language-model pass. Reasoning
  in [Section 11](#11-what-changed-from-the-seniors-methodology).

---

## 10. GitHub plugin

Their slide 37, kept as a real deliverable.

```mermaid
graph LR
    DEV["Developer"]
    GH["GitHub"]
    HOOK["Webhook"]
    SVC["Risk predictor and<br/>explainer service"]
    OUT["Checks summary and<br/>review comments"]

    DEV -->|"opens a PR"| GH --> HOOK --> SVC --> OUT
    OUT -->|"GitHub API"| GH
    GH -->|"visible in review"| DEV

    classDef new fill:#ffcc80,stroke:#e65100,color:#000
    classDef ext fill:#e0e0e0,stroke:#666,color:#000
    class HOOK,SVC,OUT new
    class DEV,GH ext
```

- Two surfaces. A summary panel carries the verdict and the process context. Review comments carry
  the located evidence, anchored to lines where possible.
- Nothing here is evaluated by the research questions. It demonstrates the work in its intended
  setting.

---

## 11. What changed from the seniors' methodology

Ten changes. The first four are the ones worth spending time on in the talk.

| | Their approach | Ours | Why |
|---|---|---|---|
| 1 | Multi-class, one label per PR | Multi-label, four independent outputs | The golden set has four categories and permits several per PR |
| 2 | Cascade: binary model, then a risk model on what it flags | One shared encoder, two heads | A cascade's recall is capped by its first stage, and its second stage never sees a non-risky example |
| 3 | ATD quantifier as step 5 | Dropped | Outside the four research questions |
| 4 | Explainer is GNNExplainer plus an LLM | GNNExplainer plus templates, with an optional checked LLM pass | See below |
| 5 | AST folded in as flat features | AST enters the graph as nodes, under a method node | Counts cannot express arrangement, and syntax nodes are what make line-level explanation possible |
| 6 | Readout not discussed | Per-type pooling, settled first | AST depth is not knowable in advance, so no fixed hop count can be correct |
| 7 | No annotation step in the methodology | Annotation and active learning is a first-class step | It is the dominant cost and the subject of RQ1 |
| 8 | Graph is touched files as nodes | PR, commit, file, author, method | That is what was actually built. Their slide predates it |
| 9 | NLP labelling of issues | Dropped | Never built, and risk labels now come from annotators and the oracle |
| 10 | Architectural extraction as step 4 | Deferred, discussed in Section 11 | Never built, and the cost splits sharply |

### On change 1, multi-class to multi-label

This is the correction that matters most, because getting it wrong changes the model rather than the
wording. Their slide says "Multi-class Classifier", and the proposal text in places says each PR is
assigned exactly one class with the categories mutually exclusive.

The data says otherwise. The golden set was built by three annotators over four categories, with an
explicit rule that a PR may be assigned multiple risk labels, and the LLM oracle asks a separate yes
or no question per risk type rather than asking which one applies.

The practical danger is in the annotation protocol rather than in the model. A rule telling
annotators to pick the most prominent risk and note the others in free text would mean the extra
labels are never recorded as labels. They become prose, and the multi-label dataset the model needs
would not exist. That has to be fixed before the next annotation round, not before training.

### On change 2, cascade to shared encoder

A cascade is attractive. It leaves a working system untouched, splits the work into two smaller
problems, and keeps the annotation loop small. We keep it as a baseline and expect to report its
ceiling as a finding.

It is not the primary design for two reasons that cannot be engineered away. Anything the first
stage misses is never seen by the second, so a genuinely risky PR that slips through can never be
assigned a risk type at all, which caps overall recall regardless of how good the second stage is.
And the second stage would be trained on PRs that are truly risky while being applied to PRs the
first stage merely believes are risky, which are not the same population.

The merged design also costs no more to annotate. In both designs the only thing paid for is the
risk type of PRs with a traced defect. The difference is that the merged risk head additionally sees
the free negatives, so it can learn where the boundary lies instead of having it drawn upstream.

### On change 2, the second head is not just a gate

One point is easy to miss and changes what the second head is for. All four risk types describe
what is wrong with the **code**. A change that warrants attention because its author is new, has a
weak prior track record, or is repeating work that needed rework cannot be expressed by any of them.

The coarse head can, because the process features reach it and SZZ supervises it. So the two heads
are two **axes**, not two stages: how much concern, and what kind of code risk. High concern with no
risk type is a complete answer whose action is more review time, and it is what a cascade would have
had to discard. Full argument in
[EXTENDING_THE_GNN.md](../../design/EXTENDING_THE_GNN.md#the-two-axes).

We do not add process risk as a fifth label, and the reason settles it: there is no ground truth for
it. The four categories come from annotators reading follow-up issue reports, and no issue report
says a change broke because its author was new.

### On change 4, why not a language model for the report

Their slide 36 shows GNNExplainer plus an LLM producing human-readable explanations. We keep the
readable output and change how it is produced.

The whole component rests on one boundary. We report what the model relied on, and we say nothing
about what will actually break. A language model asked to explain a rise in complexity will
naturally write something like "this loop will degrade throughput under load". That sentence is
fluent, plausible, and a claim the predictor never made. The system would be shipping causation
while the work defends attribution.

Three further problems follow. What the experiments measure would stop being what the reviewer
reads, so the faithfulness numbers would no longer describe the delivered artefact, and the
developer study would partly be measuring writing quality. A sampled generator would add a second
source of variation on top of a mask that is already stochastic. And it costs a generation call per
risk type per pull request.

The compromise, if the templated report proves too rigid in the developer study, is a constrained
rendering where the model receives only the structured result, is forbidden causal wording, and may
not rank, filter or add anything. Numbers are inserted rather than generated, and a check confirms
every name and value in the output appears in the source. The templated version is produced in every
case and is what the evaluation measures.

That compromise is the box on the right of the [explainability diagram](#8-explainability), and it is
worth being precise about why it is safe there. The prompt is not the safeguard, because a prompt is
a request a model can quietly decline. The safeguard is the check that runs after: every number, path
and identifier in the generated text must already appear in the explanation object, no forbidden term
may appear, and the count and order of findings must match. Anything that fails is thrown away and
the template ships instead. The language model is therefore downstream of a fixed structure rather
than in place of one, which is the difference from their slide.

### What we keep from their plan without change

Worth saying explicitly, so the presentation does not read as a list of corrections.

The **base and head anchoring** on their slide 32 is exactly right. Taking both versions from the
inducing PR rather than from a later fix is the only choice available at prediction time, and it is
a genuine improvement on the paper the design draws on. **GumTree-style tree diffing** and
**community-based pruning** are kept. The **overall data collection shape** is kept and re-run
rather than redesigned. The **GitHub plugin** is kept as the delivery surface. And the **leakage
controls** in the inherited feature extractor are kept, particularly computing author history
against the pull request's own creation date.

---

## 12. Architectural and evolutionary features, the deferred decision

Their slide 34 collects five things from the repository. None of it was built, and it is left out of
the diagrams above. This section is the discussion of whether to build it.

### What they planned

| Item | Their tool | What it gives |
|---|---|---|
| Call graph, method fan-in and fan-out | WALA | How many methods call this one, and how many it calls |
| Dependency structure matrix | Moose | Which files depend on which |
| Co-change matrix | PyDriller | Which files are historically changed together |
| Bug proneness per file | PyDriller | How often a file has been involved in a defect |
| Developers who touched a file | PyDriller | How many distinct people have edited it |

### Why it is worth wanting

The strongest reason is specific rather than general. Our graph connects files to each other through
a file-to-file relation, and in the default configuration that relation means **the two files sit in
the same directory**. Directory co-location is a proxy for relatedness, not a measure of it. An
import parser exists behind an opt-in flag and is off by default, so as things stand one of the two
non-trivial relations in the graph is a heuristic.

Co-change would replace that with something measured. Two files repeatedly modified in the same
commit are related in a way that matters for defect prediction, and that relation is recoverable
from history alone.

There is also a natural pairing with the method nodes. Method-level fan-in and fan-out would give
each new method node a measure of how much of the system depends on it, which is exactly the signal
that distinguishes a risky change to a widely-called routine from an identical change to a leaf.

### Why it splits sharply on cost

The five items are not one decision. Three are cheap and two are not.

**The three PyDriller items are close to free.** PyDriller is already a declared dependency in the
data collection requirements. Co-change, bug proneness and developers-per-file all come from a single
pass over commit history, using an API the tracing stage already uses. No new tooling, no build
system, no compilation.

**WALA and Moose are a different order of problem.** Both need the Java to actually compile. WALA
builds a call graph from bytecode, so the project must be built. Moose extracts its model through
VerveineJ, which needs source that resolves. Our corpus is eight large Apache projects, and the
analysis has to run at the historical commit each pull request was opened against, not at the
current head. Reconstructing a working build for eight projects across a decade of history is a
substantial engineering project in its own right, and it would sit on the critical path of every
graph rebuild.

There is a further problem specific to our setting. A whole-program call graph is a property of the
repository at a point in time, so it has to be recomputed whenever the analysis point moves. Caching
helps, but the cost scales with the number of distinct commits in the corpus rather than with the
number of pull requests.

### A middle option worth considering

Fan-in and fan-out do not strictly require WALA. We are already going to parse Java for the change
subtree work, and once a parser is in place, method invocations inside the parsed files can be
counted directly. That gives an approximate call relation among the methods a pull request touched,
without a build system and without whole-program analysis.

It is genuinely weaker. It sees only the files in the change, so a method called from elsewhere in
the system looks like a leaf, and it cannot resolve overloads or dynamic dispatch. What it does give
is a measure of local coupling at a marginal cost of close to zero, since the parse has already
happened.

### Recommendation

**Adopt the three PyDriller items, take the parser-derived call counts if the AST work lands, and
leave WALA and Moose as future work.**

The cheap subset addresses the weakest part of the current graph, the directory-proxy relation, and
does so with a tool already in the project. The expensive subset would buy a stronger dependency
signal at a cost that competes directly with the annotation budget and the representation
experiments, which are what the research questions actually turn on.

Two caveats to record if this is adopted. Co-change edges are computed from history, so they must be
restricted to commits before the pull request under analysis or they leak the future into the graph,
which is the same discipline the sibling pull request edges already follow. And bug proneness is
derived from the tracing stage, so it inherits that stage's noise and its observation window, which
means it should be reported as a feature with a known weakness rather than as ground truth.

### If this is presented

One slide, framed as a scoping decision rather than an omission. The honest version is that the
seniors planned five architectural signals, none were built, three are cheap enough to adopt and two
would cost more than the research questions can justify. That is a defensible position, and it is
better said out loud than discovered by a supervisor who remembers the earlier slide.
