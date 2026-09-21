# Explaining the Risk-Type Predictions

> How a predicted risk type gets turned into something a reviewer can act on: which method, which
> file, which lines — and how much of that the current codebase can actually deliver.
>
> Prerequisites: [GNN_ARCHITECTURE.md](GNN_ARCHITECTURE.md) — what the current model does.
> [EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md) — the model this document explains.
>
> Reference paper: *GNNExplainer: Generating Explanations for Graph Neural Networks*
> (Ying, Bourgeois, You, Zitnik & Leskovec — NeurIPS 2019).
>
> Every claim about library behaviour below is checked against the **pinned**
> `torch-geometric==2.7.0` source, not against the paper or from memory.

---

## Contents

- [In one page](#in-one-page)
1. [What we are actually asking for](#1-what-we-are-actually-asking-for)
2. [Where the explanation attaches](#2-where-the-explanation-attaches)
   - [When in the schedule this happens](#when-in-the-schedule-this-happens)
3. [The method: masks over a heterogeneous graph](#3-the-method-masks-over-a-heterogeneous-graph)
4. [One mask per risk type — and why the library forces it anyway](#4-one-mask-per-risk-type--and-why-the-library-forces-it-anyway)
   - [What one mask actually contains](#what-one-mask-actually-contains)
   - [Explaining a label the model did *not* predict](#explaining-a-label-the-model-did-not-predict)
5. [Comparing the available explainers](#5-comparing-the-available-explainers)
   - [PGExplainer, in detail](#pgexplainer-in-detail)
6. [What a mask can and cannot resolve to](#6-what-a-mask-can-and-cannot-resolve-to)
7. [Lines come from the AST nodes](#7-lines-come-from-the-ast-nodes)
8. [Faithfulness is harder here than it looks](#8-faithfulness-is-harder-here-than-it-looks)
9. [Presenting the explanation to a developer](#9-presenting-the-explanation-to-a-developer)
   - [The pipeline, end to end](#the-pipeline-end-to-end)
   - [The explanation object](#the-explanation-object)
   - [Selecting and grouping](#selecting-and-grouping-what-goes-in-it)
   - [The output format is SARIF](#the-output-format-is-sarif)
   - [Two axes, so two explanations](#two-axes-so-two-explanations)
   - [Author-derived evidence](#author-derived-evidence-the-object-holds-it-policy-decides-what-is-shown)
   - [How the words get written](#how-the-words-get-written-and-whether-an-llm-should-write-them)
   - [The system prompt](#the-system-prompt-if-grounded-rendering-is-used)
   - [How the words get written, and whether an LLM should write them](#how-the-words-get-written-and-whether-an-llm-should-write-them)
10. [Corrections to the proposal](#10-corrections-to-the-proposal)
11. [A staged plan](#11-a-staged-plan)
12. [The honest difficulties](#12-the-honest-difficulties)
- [Appendix — Supervisor presentation](#appendix--supervisor-presentation)

---

## In one page

Read this first. The rest of the document is the detail behind it.

**What we produce.** For each risk type the model predicted, a short ranked list of the files and
methods it relied on, each with the measurement that stood out.

**How.** Take the trained model and one pull request's graph. Put a knob on every edge and every
node feature, from 0 to 1. Turn the knobs so that the prediction stays the same while as much of the
graph as possible is switched off. What is still switched on is the explanation. Two penalties keep
it usable: one for size, so the answer stays short, and one that pushes each knob to 0 or 1, so the
result is a clean list rather than a fog of half-values.

**When.** After all three training phases finish. The explanation describes the final model, not the
intermediate ones the annotation loop produces. See
[Section 2](#when-in-the-schedule-this-happens).

**One mask per risk type.** The four outputs are independent, so a pull request can carry two risk
types for two different reasons in two different places. One mask per predicted type keeps those
apart. It is also the only configuration the library accepts.

**What the reviewer sees.** Layers, coarsest first, and they stop when their question is answered.
Which risk types, then which files and methods, then which lines where available. Process evidence
about authors and commits is shown separately, because a reviewer cannot act on it.

**What it emits.** A JSON [explanation object](#the-explanation-object), which is the contract
between the model side and the presentation side, plus **SARIF** so GitHub renders line-level
annotations in the diff with no custom UI. Prose comes from fixed templates. A language model is
optional, constrained, and never allowed to add or reorder anything.

**The one boundary that governs everything.** We report what the model relied on. We do not report
what will actually break. Every wording rule in
[Section 9](#9-presenting-the-explanation-to-a-developer) exists to hold that line.

| Question | Short answer |
|---|---|
| Does this need model changes? | No. The method reads a trained model and changes nothing in it |
| Does the library support our heterogeneous graph? | Yes, natively, in the version we already pin |
| Can it point at a line of code? | Yes. The change subtree is in the graph and every syntax node stores the lines it came from. [Section 7](#7-lines-come-from-the-ast-nodes) |
| Is it deterministic? | No. Same input can give slightly different masks. That is measured, and there is a deterministic alternative to compare against |
| What blocks it today? | The graph loader drops file names, so a mask cannot name what it selects. Three lines to fix. [Section 6](#6-what-a-mask-can-and-cannot-resolve-to) |
| Does an LLM write the report? | No. Templates by default. A constrained rendering layer is specified but not built, and it may never add, reorder or invent. [Section 9](#the-system-prompt-if-grounded-rendering-is-used) |

---

## 1. What we are actually asking for

The model outputs, for one pull request, four independent verdicts: bug risk, security risk,
performance risk, maintainability risk. Any number of them may fire at once — the task is
multi-label, and the golden set contains PRs carrying several. A verdict on its own is close to useless at the point of
review. The reviewer's next question is always the same one:

> **Which part of this change made you say that?**

That question has a precise shape, and it is worth pinning down before choosing a method, because
every design decision below follows from it.

**It is per risk type, not per pull request.** "This PR is risky because of `File1.java`" is
the wrong unit. If the model says *performance* and *maintainability*, those are two different
claims about possibly two different parts of the change, and collapsing them into one highlight
loses the only thing that made fine-grained prediction worth doing.

**It is about parts of a structure, not weights on a list.** The model reads a graph. Its decision
is a function of which nodes exist, which edges connect them, and what those nodes carry. An
explanation shaped like `churn: +0.12, num_commits: −0.03` does not describe how the model decided,
and it does not tell a reviewer where to look.

**And it is attribution, not causation.** This distinction runs through the whole document:

| | What it means | Legitimate phrasing |
|---|---|---|
| **Attribution** *(what we can produce)* | The parts of the input the trained model leaned on to reach this output | "The model's performance verdict rests mainly on `method1()`" |
| **Causation** *(what we cannot produce)* | The parts of the change that will actually cause a defect | "`method1()` will cause a performance bug" |

A post-hoc explainer reports the first and is silent about the second. If the model has learned a
spurious association, a faithful explanation will faithfully report the spurious association — and
that is the explainer working correctly, not failing. Section 9 turns this into concrete rules
about the words that appear in the developer-facing report, because over-claiming is the single
fastest way to get a tool distrusted and switched off.

---

## 2. Where the explanation attaches

The extended model is a shared encoder with two heads
([EXTENDING_THE_GNN.md §6](EXTENDING_THE_GNN.md#6-labels-and-active-learning--the-objection-that-decides-it)).
The explainer attaches after the risk head, once per predicted risk type, and treats everything
upstream as a fixed function.

```mermaid
graph TB
    G[("PR graph<br/>pr, commit, file, author,<br/>method, ast")]
    ENC["shared encoder<br/>input projections + HeteroConv layers"]
    RO["readout<br/>per-type pooling + concat"]
    HB["coarse head<br/>risky / not"]
    HR["risk head<br/>4 sigmoids"]
    OUT["Security 0.81<br/>Performance 0.74<br/>Bug 0.12<br/>Maint. 0.09"]

    G --> ENC --> RO
    RO --> HB --> CO["risky 0.68"]
    RO --> HR --> OUT

    subgraph EXPL["EXPLAINER -- no weights of its own"]
      W["wrap: expose ONE logit"]
      M["learn masks<br/>edge + node feature"]
      R["select, group, resolve"]
    end

    CO -->|"always, 1 mask"| W
    OUT -->|"per predicted type"| W
    W --> M
    M -->|"replays graph"| ENC
    M --> R
    R --> OBJ[("explanation object<br/>JSON, the contract")]
    OBJ --> REN["render<br/>templates"] --> REP["reviewer report"]
    OBJ --> SAR["SARIF"] --> GH["GitHub annotations"]

    style EXPL fill:#fff4e6,stroke:#d9822b
    style M fill:#ffe9c9
    style OBJ fill:#c5cae9,stroke:#3949ab
```

Three consequences follow immediately.

**The model is frozen.** The explainer trains masks, never weights. Nothing about explaining
changes what the model predicts, which is what makes it a *post-hoc* method and what lets it be
bolted on at the end rather than designed in from the start.

**The explanation quality depends on the readout.** This is the least obvious consequence and the
most important, so it gets its own section, see [§8](#8-faithfulness-is-harder-here-than-it-looks).

### When in the schedule this happens

**Short answer: yes, explanation comes after all three training phases finish.** But the machinery
should be built long before that, and the reason is worth understanding.

```mermaid
graph LR
    A["<b>Phase A</b><br/>pre-train encoder<br/>+ coarse head"]
    B["<b>Phase B</b><br/>annotation loop<br/>encoder FROZEN<br/>risk head retrained<br/>each round"]
    C["<b>Phase C</b><br/>joint fine-tune<br/>everything unfrozen<br/>ONCE"]
    X["<b>EXPLAIN</b><br/>masks per PR<br/>per predicted risk type"]
    R["reviewer report<br/>+ Group D results"]

    A --> B --> C --> X --> R

    SMOKE["smoke test on the<br/>current binary model<br/>runnable today"]
    SMOKE -.->|"de-risks"| X

    classDef train fill:#d1c4e9,stroke:#4527a0,color:#000
    classDef expl fill:#fff4e6,stroke:#d9822b,color:#000
    classDef early fill:#e8f0fe,stroke:#4a76c7,color:#000
    class A,B,C train
    class X,R expl
    class SMOKE early
```

**Why not during the loop.** The Phase-B risk heads sit on an encoder that was optimised for the
coarse task and then held fixed. They are intermediate artefacts, and explaining one would describe
a model nobody ships. Every number reported in Group D belongs to the Phase-C model.

**But the code is not blocked until then.** The explainer reads a trained model and a stored graph.
It does not care which model. So the whole component can be built and smoke-tested against the
*current binary model* now, before any risk-type work exists. That is stage 1 of
[the staged plan](#11-a-staged-plan), and it answers the three questions that could sink the
approach while there is still time to react.

**One narrow exception.** Explaining a Phase-B model is legitimate for *debugging the loop*, for
example asking what the model was attending to on a pull request it was very uncertain about. Those
explanations are a development tool. They are not results and do not go in the report.

### The cost does not inherit the loop's shortcut

This is worth flagging because it is easy to assume otherwise.

The annotation loop is cheap because the encoder is frozen, so every pull request's embedding is
computed once and cached, and each round only runs a small head over stored vectors
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#every-arrow-and-what-travels-on-it)).

**Explanation cannot use that cache.** The cache holds one vector per pull request for the
*unmasked* graph. Masking changes the graph, so the encoder has to run again on the masked version,
and it has to run once per optimisation step. A hundred steps means a hundred encoder passes over
that pull request's graph, repeated for each predicted risk type.

The graphs are small, tens to hundreds of nodes, so this is affordable. But it is a different order
of cost from a cached lookup, and it is why explanation time is now reported as its own row in the
experimental plan's cost table rather than folded into inference time.

**And it is one mask more than the obvious count.** The coarse head is explained on every pull
request, not only the ones where no risk type fires, because it is the only output that can carry
process risk ([two axes](#two-axes-so-two-explanations)). So the per-PR count is `1 + (number of
predicted risk types)`. On a PR with a single predicted type that is close to a doubling. The cost
table should carry the coarse mask as its own line rather than averaging it away, since it is the
one mask that is paid on every pull request including the ones the model clears.

---

## 3. The method: masks over a heterogeneous graph

### The idea in one paragraph

Take the trained model and the graph for one pull request. Put a knob on every edge and every node
feature dimension, each running from 0 (delete this) to 1 (keep this). Now turn the knobs by
gradient descent with one goal: **keep the model's output the same while turning off as much as
possible.** Whatever is still switched on at the end is what the model was relying on. It is a
search for the smallest surviving subgraph that reproduces the verdict.

### The same idea, formally

GNNExplainer states the goal as maximising the mutual information between the prediction and the
retained subgraph:

```
max  MI(Y, (G_S, X_S))  =  H(Y) − H(Y | G = G_S, X = X_S)
 G_S
```

`H(Y)` is constant, because the model is already trained and fixed. So maximising mutual
information reduces to *minimising the model's uncertainty when it is only allowed to see `G_S`*.
Enumerating subgraphs is intractable, so the discrete choice is relaxed into a continuous mask `M`
passed through a sigmoid, and the objective becomes an ordinary cross-entropy that gradient descent
can handle (the paper's Eq. 5):

```
min  − Σ 1[y = c] · log P( Y = y | G = A_c ⊙ σ(M), X = X_c )
 M      c
```

Two regularisers do the rest of the work, and both matter to us:

| Term | What it does | Why we need it |
|---|---|---|
| **Size penalty** — sum of mask entries | Shrinks the explanation | Without it the trivial answer "keep everything" wins, since it obviously reproduces the prediction |
| **Entropy penalty** — element-wise entropy | Pushes each entry toward 0 or 1 | Without it you get a fog of 0.5s that no threshold can turn into a list of files |

In PyG the weights on these are `edge_size = 0.005`, `edge_ent = 1.0`, `node_feat_size = 1.0`,
`node_feat_ent = 0.1`. They are hyperparameters, and the size coefficient is the one that trades
sparsity against faithfulness — the trade-off experiment D5 exists to map.

### What changes when the graph is heterogeneous

This is where the proposal expected difficulty, and there is much less of it than expected.

The paper's own footnote already anticipates typed edges: *"For typed edges, we define
`G_S ∈ [0,1]^(C_e × n × n)` where `C_e` is the number of edge types."* One mask per edge type. PyG
2.7 implements exactly this. `GNNExplainer.forward` branches on `self.is_hetero = isinstance(x, dict)`,
builds a mask dictionary keyed by node type and by edge type, and returns a `HeteroExplanation`
carrying `node_mask_dict` and `edge_mask_dict`.

The part worth checking rather than assuming is whether those masks *reach our layers*. They do,
and the reason is worth writing down because it is not obvious:

```python
# torch_geometric/explain/algorithm/utils.py — set_hetero_masks
for module in model.modules():
    if isinstance(module, torch.nn.ModuleDict):
        for edge_type in mask_dict.keys():
            if edge_type in module:
                edge_level_module = module[edge_type]
            elif '__'.join(edge_type) in module:
                edge_level_module = module['__'.join(edge_type)]
            else:
                continue
            set_masks(edge_level_module, mask_dict[edge_type], ...)
```

It walks the model for any `ModuleDict` and looks up edge types by the `'__'.join(...)` key. That
is precisely how `HeteroConv` stores its per-edge-type convolutions. Our `HeteroGNN` builds a
`ModuleList` of `HeteroConv` layers
([model_definition.py:77-88](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L77-L88)),
so the masks land on the right convolutions **with no change to the model**.

One near-miss worth noting: the model also has `self.input_projs`, a `ModuleDict` keyed by *node
type* ([model_definition.py:48-55](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L48-L55)).
`set_hetero_masks` will iterate it too, fail every edge-type lookup, and `continue`. Harmless — but
it is the kind of thing that would be a silent failure if the key formats happened to collide, so
it is worth a one-line assertion in the smoke test ([§11](#11-a-staged-plan)).

---

## 4. One mask per risk type — and why the library forces it anyway

The proposal argues (§9.4) for a separate mask per predicted risk type, on the grounds that a
single mask over a multi-output model would blend the reasons for different verdicts into one
unreadable highlight. That argument is correct. What the proposal does not know is that **PyG makes
this the only option available**, which turns a design preference into a non-decision.

This is the figure that belongs at proposal §9.4. One graph, one forward pass, and a separate mask
for each risk type the model actually predicted. File and method names are placeholders; the risk
type names are the real four.

```mermaid
graph LR
    subgraph IN["ONE pull request, ONE graph, ONE forward pass"]
        PR(("PR"))
        AU(("author"))
        C1(("commit 1"))
        C2(("commit 2"))
        F1(("File1.java"))
        F2(("File2.java"))
        M1(("method1()"))
        M3(("method3()"))
        AU --- PR
        C1 --- PR
        C2 --- PR
        C1 --- F1
        C2 --- F2
        F1 --- M1
        F2 --- M3
    end

    IN --> ENC["shared encoder<br/>FROZEN, not retrained"]
    ENC --> HEAD["risk head<br/>four independent outputs"]

    HEAD --> Y1["<b>Performance</b><br/>predicted"]
    HEAD --> Y2["<b>Maintainability</b><br/>predicted"]
    HEAD --> Y0["Security, Bug<br/>below threshold<br/>no mask is learned"]

    subgraph GE["GNNExplainer, run once per predicted risk type"]
        KNOB["a knob from 0 to 1 on every edge<br/>and every node feature"]
        OPT["turn the knobs: keep the prediction,<br/>switch off as much as possible"]
        PEN1["penalty 1: keep few<br/>elements switched on"]
        PEN2["penalty 2: push each knob<br/>to 0 or 1, never the middle"]
        KNOB --> OPT
        PEN1 --> OPT
        PEN2 --> OPT
    end

    Y1 --> GE
    Y2 --> GE

    GE --> R1["<b>Performance</b><br/>File1.java, method1()<br/>loop added, complexity 4 to 9"]
    GE --> R2["<b>Maintainability</b><br/>File2.java, method3()<br/>method length 21 to 58 lines"]

    classDef node fill:#ffffff,stroke:#555,color:#000
    classDef sel1 fill:#e8f0fe,stroke:#4a76c7,color:#000
    classDef sel2 fill:#eaf7ea,stroke:#6aa84f,color:#000
    classDef off fill:#f4f4f4,stroke:#bbb,color:#888
    classDef core fill:#fff4e6,stroke:#d9822b,color:#000
    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000

    class PR,AU node
    class C1,F1,M1 sel1
    class C2,F2,M3 sel2
    class ENC,HEAD core
    class KNOB,OPT,PEN1,PEN2 calc
    class Y1,R1 sel1
    class Y2,R2 sel2
    class Y0 off
```

**How the explainer keeps only the influential parts.** The trained model is frozen and nothing
about it changes. GNNExplainer puts a knob, a value between 0 and 1, on every edge and on every node
feature, then turns those knobs by gradient descent with one goal: **keep the model's output the
same while switching off as much of the graph as possible.** Whatever is still switched on at the end
is what the model was relying on.

**Two penalties make the result readable, and without them it is useless.**

| Penalty | What it does | What goes wrong without it |
|---|---|---|
| **Size** | Charges for every element left switched on | The trivial answer "keep everything" reproduces the prediction perfectly and wins |
| **Discreteness** | Pushes each knob towards 0 or 1 | Every knob settles near 0.5 and no threshold can turn the result into a list of files |

**Where the answer comes from.** The node mask is a matrix, one knob per node per feature. Adding up
a row says **which node** mattered, which resolves to a file and a method. Adding up a column says
**which measurement** mattered. The node's stored values then supply the number. So a report line is
a join of three things, not a lookup.

**Why one mask per risk type.** The four outputs are independent, so two risk types can point at two
different parts of the same change. A single mask would blend them into one unreadable highlight.
Risk types below threshold get no mask at all, because explaining a verdict the model did not give
costs the same as explaining one it did.

Note that each output box carries **both** a location and a property. That is not two separate
findings stuck together, it is one finding, and the next subsection is where it comes from.

### What one mask actually contains

The figure above stops at "mask A retained these things", which hides the mechanism. This is the
part underneath it.

**GNNExplainer turns two sets of knobs at once, not one.** An edge mask, one knob per edge. And a
**node feature mask**, one knob per node **per feature**. Both are optimised together against the
same objective, keep the prediction while switching off as much as possible, and both get the same
two penalties: one on how much is retained, one pushing each knob towards 0 or 1 rather than
settling in the middle.

The node feature mask is literally a matrix. With `node_mask_type='attributes'` PyG allocates
`torch.randn(N, F)` for each node type, so there is one knob for every node and every feature
dimension of that node.

**That single matrix answers both questions, depending on which way you read it.**

```mermaid
graph LR
    LEARN["GNNExplainer<br/>turns two sets<br/>of knobs"]
    EM["<b>edge mask</b><br/>one knob per edge<br/>which relations carried it"]
    NM["<b>node feature mask</b><br/>one knob per node,<br/>per feature"]
    MAT["a matrix<br/>rows = nodes<br/>cols = features"]
    ROW["add up a ROW<br/>which node mattered<br/>File1.java, method1()"]
    COL["add up a COLUMN<br/>which feature mattered<br/>complexity delta"]
    STORED[("stored feature value<br/>was 4, now 9")]
    JOIN(("+"))
    LINE["<b>report line</b><br/>method1() in File1.java,<br/>complexity 4 to 9"]

    LEARN --> EM
    LEARN --> NM --> MAT
    MAT --> ROW --> JOIN
    MAT --> COL --> JOIN
    STORED --> JOIN --> LINE
    EM -.->|"context"| LINE

    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef store fill:#c5cae9,stroke:#3949ab,color:#000
    classDef out fill:#e8f0fe,stroke:#4a76c7,color:#000
    class LEARN,EM,NM,MAT,ROW,COL,JOIN calc
    class STORED store
    class LINE out
```

| Read the matrix | You get | Which answers |
|---|---|---|
| Sum across features, one row at a time | per-node importance | **where**: which file, which method |
| Sum across nodes, one column at a time | per-feature importance | **what about it**: which property |
| A single cell | this node, this property | the line the reviewer reads |

**So a report line is a join, not a lookup.** The mask says *which* measurement to report. The node's
stored feature vector says *what that measurement contains*. Neither is enough alone. "File1.java"
does not tell a reviewer what to look at, and "complexity increased somewhere" does not tell them
where.

**One practical caveat, and it is the reason the aggregation rule in
[What never gets shown](#what-never-gets-shown) exists.** The columns are not all reportable. A file
node carries ten named measurements and a 768-dimensional CodeBERT vector, so over 95% of the columns
are embedding dimensions that mean nothing to a person. Those columns are summed into one score
standing for the patch text as a whole, and only the named columns are reported individually.

`ModelConfig` accepts exactly three modes:

```python
class ModelMode(Enum):
    binary_classification = 'binary_classification'
    multiclass_classification = 'multiclass_classification'
    regression = 'regression'
```

There is no multi-label mode. Our risk head is **four independent sigmoids** — `Bug`, `Security`,
`Performance`, `Maintainability`, matching the golden set's four-term taxonomy — not a softmax over
four classes, because the golden set contains PRs carrying more than one at once. Neither existing
mode describes it.

Two things follow that are worth stating before the code:

**`risk_index` runs 0–3, and there is no `Non-risky` index.** `Non-risky` is the all-zeros vector,
not an output
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#non-risky-is-not-a-fifth-output)). That is a relief
here, because "explain the `Non-risky` verdict" would otherwise be an ill-defined request, a mask
over the evidence for an *absence*, on a label that is a deterministic function of four others. The
question "why is this PR not risky at all?" is answered by the coarse head instead, which is a
proper binary classifier and can be explained as one.

**The coarse head is explained on every pull request.** Not on request, and not only when no risk
type fires. It is the sole carrier of process risk
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#the-two-axes)), so leaving it unexplained would ship a
whole class of verdict with no reasoning attached. This holds under either of the two designs in
[EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#two-questions-that-turn-out-to-be-one-question), which
differ in how much the coarse head decides, not in whether it needs explaining:

| | Coarse head at prediction time | What the explainer targets |
|---|---|---|
| **Design 1**, risk head gets the free negatives | not a gate, but still the process axis | the coarse head **and** every predicted risk output |
| **Design 2**, risk head trains on annotated rows only | a gate as well as the process axis | the same, and the coarse mask additionally explains why anything was flagged |

An earlier draft made the coarse explanation conditional on the design and on a reviewer asking.
That was written before process risk had anywhere to live. See
[Two axes, so two explanations](#two-axes-so-two-explanations).

The wrapper in the next block is indifferent to all of this. It selects one output from one head, so
pointing it at the coarse head instead of a risk output is a change of argument, not of code.

**`binary_classification` is an honest description once wrapped, not a workaround.** Each of the
four outputs genuinely *is* a binary classifier with its own sigmoid; the head is four of them
sharing an encoder. Selecting one and declaring it binary describes the model exactly.

The fix is a thin wrapper that exposes one logit at a time, which is the class-conditional design
implemented literally:

```python
class SingleRiskAdapter(torch.nn.Module):
    """Expose one risk-type logit, and accept the (x_dict, edge_index_dict)
    calling convention the Explainer uses."""

    def __init__(self, model, risk_index, template):
        super().__init__()
        self.model = model
        self.risk_index = risk_index
        self.template = template          # the HeteroData this PR came from

    def forward(self, x_dict, edge_index_dict, **kwargs):
        data = self.template.clone()
        for nt, x in x_dict.items():
            data[nt].x = x
        for et, ei in edge_index_dict.items():
            data[et].edge_index = ei
        logits = self.model(data)['risk']         # [1, 4]
        return logits[:, self.risk_index]         # [1]
```

The adapter is doing three jobs, all of them forced by details of the current code:

1. **Selecting one head output**, so `binary_classification` becomes an honest description.
2. **Translating the calling convention.** `Explainer.__call__(x, edge_index, ...)` passes tensors
   or dicts; `HeteroGNN.forward` takes a single `HeteroData`
   ([model_definition.py:103](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L103)).
3. **Supplying the non-tensor attributes.** `forward` reads `data.y.device` on its very first line
   ([model_definition.py:104](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L104))
   and later reads `data['pr'].is_main` for the readout
   ([:138](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L138)). Neither travels
   through `x_dict`. Cloning a template `HeteroData` carries both across. *(A tidier long-term fix
   is to take the device from any node tensor rather than from the label — worth doing, since
   reading the device off `y` also means the model cannot run on an unlabelled PR at inference
   time, which is exactly the production case.)*

With the adapter in place, the call is ordinary:

```python
explainer = Explainer(
    model=SingleRiskAdapter(model, RISK["performance"], template=graph),
    algorithm=GNNExplainer(epochs=200),
    explanation_type='model',           # explain the prediction, not the label
    node_mask_type='attributes',        # per-node, per-dimension
    edge_mask_type='object',            # one scalar per edge
    model_config=dict(
        mode='binary_classification',
        task_level='graph',
        return_type='raw',
    ),
)

explanation = explainer(graph.x_dict, graph.edge_index_dict, target=torch.tensor([1]))
```

Run it once per **predicted** risk type by default — not per possible type. Explaining a verdict the
model did not give costs the same as one it did, and four masks per PR when only one fired is three
wasted optimisations.

### Explaining a label the model did *not* predict

This question only exists because the task is multi-label, and it is worth handling deliberately
rather than by omission. Under multi-class, "why not class B?" is answered by "because class A won"
— the outputs compete. Under four independent sigmoids they do not compete, so *"why didn't you flag
security?"* is a separate, legitimate question with its own evidence.

It is also mechanically available: set `target=torch.tensor([0])` on that risk type's adapter and
the same machinery finds the smallest subgraph that keeps the output **low**.

Whether it belongs in the reviewer's report is a different matter, and the recommendation is **not
by default**:

| | |
|---|---|
| **Where it helps** | Debugging and error analysis. When the model misses a security risk that a later fix confirms, the negative explanation shows what it was attending to instead — which is far more useful than a bare false negative in a confusion matrix. |
| **Where it hurts** | The reviewer's report. "The model is confident there is no security risk, and here is why" invites a reviewer to *stop looking*, on the strength of an absence the model has no real evidence for. Absence of evidence renders as evidence of absence. |

So: available on demand and used in error analysis; kept out of the default report. Worth one line
in Chapter 4's D-group as an analysis tool rather than a reported metric.

**`explanation_type` deserves a deliberate choice, not a default.** `'model'` explains what the
model did; `'phenomenon'` explains the ground-truth label. D1 (faithfulness) wants `'model'` —
the question is what the model relied on. D2 (localisation against the eventual fix) is subtler:
the honest reading is still `'model'`, with the fix used only as an external answer key, because
switching to `'phenomenon'` would let the explainer optimise toward the label and quietly inflate
the localisation score. Whichever is chosen must be stated, and it must be the same for every
method being compared.

---

## 5. Comparing the available explainers

Four methods in PyG 2.7 could serve. Every cell below was read out of the 2.7.0 source.

| | GNNExplainer | PGExplainer | CaptumExplainer (IG / Saliency / Shapley) | AttentionExplainer |
|---|---|---|---|---|
| Heterogeneous graphs | **yes** | **yes** — `HeteroConv` is named in `SUPPORTED_HETERO_MODELS` | **yes** — routes dict input to `CaptumHeteroModel` | **yes** |
| Graph-level task | yes | yes | yes | yes |
| Structural (edge) mask | yes | yes | yes | yes |
| Node-feature mask | **yes** | **no** — `node_mask_type` must be `None` | yes | **no** |
| Cost per instance | ~100–200 optimisation steps, × each predicted type | one MLP forward, after one training run **per risk type** | IG ≈ 50 forwards; Shapley far more | free — read off the weights |
| Same answer on a re-run | **no** — masks are randomly initialised | **yes** at inference | yes | yes |
| Hard requirement | none | must be trained first; `phenomenon` only, but pass the model's own prediction as target | none | **needs GAT layers** |

### What that table means for us

**GNNExplainer is the primary method.** It is the only one of the four that produces structure
*and* node features *and* accepts per-class conditioning through `target`. It is also what the
proposal's literature review already commits to, and what IVDetect validated on a software-defect
task, so the write-up has a straight line through the related work.

### PGExplainer, in detail

**First, a correction to how this was previously worded.** PGExplainer is **usable**, and it is the
recommended second method. It is not excluded. The caveats below are reasons it sits behind
GNNExplainer rather than reasons to drop it, and one of them turns out to be weaker than stated.

#### The core idea: learn a function that makes masks, not a mask

This is the whole difference, and everything else follows from it.

**GNNExplainer** starts from scratch for every pull request. Given one PR, it creates a fresh set of
mask values, optimises them for a hundred or so steps against that PR alone, reports the result, and
throws the mask away. Nothing is carried to the next PR.

**PGExplainer** trains one small neural network that *predicts* what the mask should be. Once that
network exists, explaining a new PR is a single forward pass through it. No optimisation at
explanation time.

```mermaid
graph TB
    subgraph GNNE["GNNExplainer: optimise per instance"]
        direction TB
        G1["PR 1"] --> O1["~150 optimisation steps"] --> M1["mask 1"]
        G2["PR 2"] --> O2["~150 optimisation steps"] --> M2["mask 2"]
        N1["nothing is reused between PRs"]
    end

    subgraph PGE["PGExplainer: train once, then predict"]
        direction TB
        TR["training PRs"] --> TRAIN["train a small MLP<br/>ONCE"] --> MLP["the MLP<br/>has weights"]
        MLP --> F1["PR 1: one forward pass"] --> P1["mask 1"]
        MLP --> F2["PR 2: one forward pass"] --> P2["mask 2"]
    end

    classDef slow fill:#ef9a9a,stroke:#c62828,color:#000
    classDef fast fill:#a5d6a7,stroke:#2e7d32,color:#000
    classDef neutral fill:#f4f4f4,stroke:#999,color:#333
    class O1,O2 slow
    class F1,F2 fast
    class TRAIN,MLP neutral
    class N1 neutral
```

#### What the MLP actually does

It scores edges, one at a time, and it is smaller than you would expect.

For each edge in the graph, take the encoder's output vector for the source node and the output
vector for the destination node, concatenate them, and push the pair through a two-layer MLP. Out
comes one number: how important that edge is.

```
edge (i → j)   ⇒   MLP( [ z_i ‖ z_j ] )   ⇒   one importance score

  z_i, z_j  =  the encoder's final-layer output for those two nodes
  MLP       =  Linear(→64) → ReLU → Linear(→1)
```

That is it. Two linear layers. For node-level tasks the target node's own vector is appended too,
but our task is graph-level, so it is just the two endpoints.

**Training it.** During training the predicted mask is applied to the graph, the model is re-run on
the masked graph, and the loss is the same objective GNNExplainer uses: keep the prediction, use few
edges, keep the mask decisive. The difference is that the gradients update the **MLP's weights**
rather than the mask values, and this is repeated across many pull requests, so one set of weights
has to work for all of them.

To keep the mask differentiable during training it uses a concrete relaxation with a temperature
that anneals from 5.0 down to 2.0 across the epochs, which starts the mask soft and hardens it. That
sampling happens only in training. At explanation time the scores are read straight out of the MLP
and passed through a sigmoid, which is why the result is deterministic.

#### What that buys

| Property | Why it matters here |
|---|---|
| **Deterministic at inference** | Same PR, same mask, every time. This is the property [§10 Correction 2](#correction-2--gnnexplainer-is-not-deterministic) says the proposal wrongly claimed for GNNExplainer, and it is genuinely available here |
| **Amortised cost** | One MLP forward per edge instead of ~150 encoder passes |
| **It can use the embedding cache** | GNNExplainer masks the graph, so it must re-encode it every step and [cannot use the cache](#the-cost-does-not-inherit-the-loops-shortcut). PGExplainer at inference only needs the *unmasked* embeddings, which are exactly what the cache already holds |
| **It generalises to unseen graphs** | Because the MLP is a function of embeddings, not of one graph, it can explain a PR it was never trained on |

The cost difference is large enough to be worth stating concretely. For `N` test PRs and four risk
types:

```
GNNExplainer   N × 4 × ~150 encoder passes
PGExplainer    4 one-off training runs, then N × 1 encoder pass + N × 4 tiny MLP passes
```

#### The four honest limitations

**1. It has to be trained, so it can fail to generalise.** This is the real trade-off and it is worth
putting first. GNNExplainer always fits the instance in front of it, because that instance is all it
optimises for. PGExplainer fits a function across many instances, so it can underfit, and its
explanation for a particular PR may be worse than the one GNNExplainer would have produced for that
same PR. Amortisation buys speed and determinism, and pays for them with a generalisation gap. That
gap is measurable, which is exactly what makes the comparison worth running.

**2. No node-feature mask.** `node_mask_type` must be `None`. PGExplainer scores edges and nothing
else.

This is a smaller loss than it first appears, but it is not nothing, and the earlier wording
understated it. Selecting an edge implies selecting both its endpoints, so an edge mask still tells
you *which file and which method*, and the measurement values are stored on the node either way, so
they survive.

What is lost is the column half of
[the matrix](#what-one-mask-actually-contains). Without a feature mask there is nothing saying
*which* of a method's measurements the model leaned on, so the report would have to show all of them
or fall back on a heuristic such as "whichever changed most". That is a real degradation of the
report's second layer, and it is the main reason PGExplainer is a comparison rather than a
replacement.

**3. Not class-conditional, so four separate explainers.** The MLP's only inputs are the two node
embeddings. **No class or target information enters it at all.** So one trained PGExplainer produces
one edge ranking, and it cannot be asked "now explain the Performance output instead".

Getting per-risk-type explanations therefore means training four PGExplainers, one per risk type,
each against its own output. That is four training runs rather than four arguments. Still cheap, but
it is not the one-line change that GNNExplainer's `target` argument is.

**4. `explanation_type` must be `phenomenon`, and this is softer than previously stated.** PyG's
`supports()` rejects `model` explanations. Taken literally that would mean PGExplainer explains the
ground-truth label while GNNExplainer explains the model's output, making the comparison unfair.

In practice it is a naming restriction rather than a capability one. `phenomenon` simply means *the
caller supplies the target*, and nothing requires that target to be the dataset label. Passing the
model's own prediction as the target recovers model-explanation semantics exactly. That is also what
the original PGExplainer paper does, so it is the faithful reading rather than a workaround. **This
should be done, and stated in the write-up**, so that both methods are explaining the same thing.

#### So where does it land

Second, and worth the effort:

- It is the answer to the determinism problem, which turns experiment D4 from "measure how unstable
  the explanations are" into "measure it, and report a method that is not".
- It is cheap enough at inference to be the one that could actually run inside a review workflow,
  with GNNExplainer reserved for offline analysis.
- The comparison between them measures something real, namely what a shared explanation function
  gives up against per-instance optimisation.

The two limitations to carry into the write-up are that it explains edges only, and that four risk
types mean four trained explainers.

**Captum Integrated Gradients is the right attribution baseline.** The proposal's §9.2 dismisses
feature attribution, and it is right about LIME and SHAP over the *tabular* features — those cannot
express structure, and SHAP's independence assumption is badly violated by correlated PR metrics.
But IG applied to the *graph model* is a different animal: it attributes to node features and edges
of the actual model, is deterministic, and is the standard gradient baseline that GNNExplainer's
own paper compares against under the name GRAD. It belongs in the baseline set on its merits.
Shapley Value Sampling is available and more principled, but its cost scales badly and it should be
treated as an optional extra rather than a planned run.

**AttentionExplainer is nearly free but explains a different model.** It reads attention weights
off GAT layers. Our deployed configuration is `CONV_TYPE = "sage"`
([model_config.py](../HeterogeneousGraphBuilding/graph_training/model_config.py)) — `GATConv` is
implemented as an option
([model_definition.py:84-87](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L84-L87))
but is not the default. Using it therefore means training a *separate GAT variant* and explaining
that. The comparison is then "different model, different explanation" rather than "same model, two
explanations", which is a real confound. The GNNExplainer paper found ATT weak for a related
reason — attention weights are shared across the whole graph, so they explain the model in general
rather than this instance. Keep it as a cheap baseline, label the confound.

**And the random mask stays in.** An explanation method that cannot beat a random subgraph of the
same size is not explaining anything. It is the floor that makes every other number readable, and
it costs nothing.

### Metrics come with the library

Worth knowing before anyone writes their own: `torch_geometric.explain.metric` already exports
`fidelity`, `characterization_score`, `fidelity_curve_auc`, `unfaithfulness` and
`groundtruth_metrics`. `fidelity` returns the pair D1 asks for — the drop when the explanation is
*removed* (fid+) and the drop when *only* the explanation is kept (fid−) — and it behaves
differently for `model` and `phenomenon` explanations, comparing against the original prediction in
the first case and the ground-truth label in the second. `fidelity_curve_auc` is D5's
sparsity-versus-faithfulness curve. `groundtruth_metrics` is D2's overlap computation. Group D's
metric implementation is mostly plumbing.

---

## 6. What a mask can and cannot resolve to

A `HeteroExplanation` is a set of numbers indexed by node type and position: *file node 7 scores
0.91*. That is not an explanation until something turns index 7 into a path a human recognises.
This is where the current codebase has a real hole.

### What the graph builder stores

The builder does keep identifying information, and it is good information
([build_hetero_graph_bottom_up.py:960-979](../HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py#L960-L979)):

```python
'pr':     {'x': ..., 'num_nodes': ..., 'pr_numbers': final_pr_numbers},
'commit': {'x': ..., 'num_nodes': ...},                      # ← nothing identifying
'file':   {'x': ..., 'num_nodes': ..., 'patch': file_patches,
                                        'filenames': file_names},
'author': {'x': ..., 'num_nodes': ..., 'identifiers': author_identifiers},
```

### What survives to the model

`_dict_to_hetero_data` copies **`x` and `edge_index`, and nothing else**
([data_utils.py:154-200](../HeterogeneousGraphBuilding/graph_training/data_utils.py#L154-L200)).
Node features in, edge indices in, `is_main` computed on the fly — and every one of `filenames`,
`patch`, `pr_numbers` and `identifiers` dropped on the floor.

So the object the explainer will be handed cannot name a single thing it highlights.

| Node type | Identity available in Mongo? | Reaches the model today? | Explanation can say |
|---|---|---|---|
| `file` | `filenames`, `patch` | **no** | nothing — until fixed |
| `pr` (related) | `pr_numbers` | **no** | nothing — until fixed |
| `author` | `identifiers` | **no** | nothing — until fixed |
| `commit` | **not stored at all** | no | nothing — needs a builder change |
| `method` (planned) | built with the rebuild | n/a | a named method in a named file |
| `ast` (planned) | built with the rebuild | n/a | a line span plus the edit action that produced it |

### The two fixes

**Fix 1 — carry identity through the loader.** Roughly three lines in `_dict_to_hetero_data`,
attaching the existing lists as non-tensor attributes on the `HeteroData`. **No graph rebuild is
needed**: the data is already sitting in Mongo, it is simply not being read. Node ordering is
positional and stable — file node `i` corresponds to `file_names[i]`, both filled by the same loop
— so the mapping is exact, not approximate.

One caveat for anyone implementing it: under `DataLoader` batching, node indices are offset per
graph, so resolution must go through the `batch` vector. Explaining one PR at a time (which is the
normal case) avoids this entirely.

**Fix 2 — store commit SHAs on commit nodes.** This one does need a builder change and therefore a
graph rebuild. It should ride along with the versioned rebuild that
[EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md) already schedules for method nodes, where its marginal
cost is zero. Without it, proposal §9.5's promise that "selecting commit and author nodes maps to
aspects of the pull request's history" holds for authors and fails for commits.

**These two fixes gate everything in Group D.** Not one explanation experiment can report a result
before they land, which is why [§11](#11-a-staged-plan) puts them first and why Chapter 4 now
carries a D0 prerequisite check.

---

## 7. Lines come from the AST nodes

An explanation lands on a line of code because the change subtree is in the graph and every syntax
node in it remembers where it came from.

### The mechanism

Each `ast` node stores `start_line`, `end_line` and its file path as **bookkeeping**, never as
features. They are not fed to the model, because a raw line number is meaningless as a signal and
would invite the model to learn position artefacts. They exist purely so a selected node can be
turned back into a location.

So the resolution chain is a lookup, not an inference:

```mermaid
graph LR
    MASK["node mask over<br/>ast nodes"]
    PICK["rank by weight,<br/>keep the high ones"]
    LOOK["read each node's<br/>stored line span"]
    TIGHT["prefer the tightest<br/>high-weight node"]
    OUT["File1.java lines 88 to 96<br/>inserted if-statement"]

    MASK --> PICK --> LOOK --> TIGHT --> OUT

    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef out fill:#e8f0fe,stroke:#4a76c7,color:#000
    class MASK,PICK,LOOK,TIGHT calc
    class OUT out
```

### Why the tightest node, not the highest-weight one

Syntax nodes nest, so their line spans nest too. A `MethodDeclaration` might span lines 12 to 40
while the `BinaryOperation` inside it sits on line 14 alone. Both can score highly, because in a tree
the parent inherits much of the child's relevance.

Reporting the highest-weight node would often report the outermost one, which is the least useful
answer. The rule is to walk down from a high-weight node while its children remain high-weight, and
report the tightest span that still carries most of the weight. The reviewer gets line 14, not lines
12 to 40.

### The edit action makes the sentence better

Each `ast` node carries which edit action produced it: inserted, deleted, updated, moved, or
unchanged. That turns a location into a description at no extra cost.

| Mask selects | Report reads |
|---|---|
| `IfStatement`, inserted, lines 14 to 16 | "an if-statement was added at line 14" |
| `CatchClause`, deleted, line 22 | "exception handling was removed at line 22" |
| `BlockStatement`, moved, lines 30 to 35 | "this block was moved to line 30" |

An unchanged node scoring highly is worth reporting differently: the model relied on **context the
change did not touch**, which usually means the change interacts with something already there.

### What the pruning rule costs

Only nodes that survived pruning are in the graph, so only their lines can ever be highlighted. A
line inside the changed file but outside every pruned region is unreachable to the explanation, no
matter how relevant it was.

That makes the pruning rule part of the explanation's resolution limit, not just a graph-size
decision, and it is the reason the rule keeps every edited node plus surrounding structure rather
than only the edited nodes themselves. The proportion of changed lines that fall inside a pruned
region is worth reporting as a coverage figure, because it bounds what localisation can achieve
before any model is involved.

### Granularity, stated once

The experimental plan reports localisation against the lines a later fix touched, and the granularity
available depends on which nodes exist:

| Node type selected | Resolves to |
|---|---|
| `file` | a file |
| `method` | a named method in a named file |
| `ast` | a line span, with the edit action that produced it |

All three are available, so an explanation is reported at the finest granularity its mask reaches
rather than at a fixed level.

## 8. Faithfulness is harder here than it looks

Two properties of the current model make the standard faithfulness test misleading if applied
naively. Both are fixable; neither is obvious.

### Problem 1 — masking edges does not silence a node

Faithfulness is usually measured by deleting the explanation and checking that the prediction
moves. In PyG, `edge_mask_type='object'` deletes edges, and for many architectures that is enough
to cut a node out of the computation.

Not for `SAGEConv`, which is our default. SAGE computes, for each node, an aggregation over
neighbours **plus a root transformation of the node's own features**. The root term is not
edge-mediated. Set every edge mask to zero and each node still contributes its own transformed
features to the layer output — and under a pooled readout, straight into the decision.

The consequence is specific: an edge-only fidelity test can report "removing the explanation barely
changed the prediction" for an explanation that was perfectly correct, because the information it
identified travelled by a route the mask never touched.

**The fix is to mask nodes as well as edges.** `node_mask_type='attributes'` (per node, per
dimension) or `'object'` (one scalar per node) zeroes the features that feed the root term, so
removal actually removes. Every fidelity number in D1 must be computed under a masking regime that
includes node masks, and the regime must be stated alongside the number.

### Problem 2 — the readout decides whether a mask can mean anything

The current model reads out the main PR node only
([model_definition.py:136-145](../HeterogeneousGraphBuilding/graph_training/model_definition.py#L136-L145)),
with `num_layers = 2`. Files sit two hops from the PR node, and method and syntax nodes sit further
still. Under that configuration those nodes **cannot reach the decision at all**.

Point an explainer at that model and it will do exactly the right thing: assign the code node a
mask near zero, because removing it genuinely changes nothing. The explanation is faithful and
completely uninformative. Worse, it is indistinguishable from the interesting negative result —
"code structure does not matter here" — when the actual finding is "code structure never arrived".

This is the same confound that
[EXTENDING_THE_GNN.md §5.4](EXTENDING_THE_GNN.md#55-the-readout-and-why-depth-is-no-longer-the-question)
identifies for the representation experiments, and it applies to the explanation experiments for
identical reasons. **Group D depends on the B1 readout study exactly as Group B does**, and Chapter 4
did not previously say so. It does now.

### Problem 3 — the perturbation must match the readout

A smaller point that follows from the fix. Once readout is per-type pooling, removing one node
changes the *mean over its type*, which is a different perturbation from removing a node under
root-only readout, where the effect is felt only through message passing. Neither is wrong, but
they are not comparable, so the fidelity definition has to be fixed against the readout actually
shipped and held constant across every method in the comparison.

---

## 9. Presenting the explanation to a developer

Everything above produces a set of numbers over graph elements. This section is about the artefact
a reviewer actually reads. It is a design in its own right, and getting it wrong wastes all the
work above.

### The pipeline, end to end

The step most often glossed over is the middle one. A mask is a tensor. A report is prose. Between
them sit four distinct stages, and each has its own rules.

```mermaid
graph LR
    M["masks<br/>edge + node feature<br/>per risk type"]
    S["<b>1 select</b><br/>threshold, rank"]
    G["<b>2 group</b><br/>anchor on methods,<br/>nest their AST nodes"]
    J["<b>3 resolve</b><br/>indices to names,<br/>columns to measurements,<br/>AST nodes to line spans"]
    O[("<b>explanation object</b><br/>JSON, the contract")]
    R["<b>4 render</b><br/>templates"]
    OUT["report text"]
    SAR["SARIF"]

    M --> S --> G --> J --> O
    O --> R --> OUT
    O --> SAR

    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef obj fill:#c5cae9,stroke:#3949ab,color:#000
    classDef out fill:#e8f0fe,stroke:#4a76c7,color:#000
    class M,S,G,J,R calc
    class O obj
    class OUT,SAR out
```

**The explanation object is the contract.** Everything before it is model-side and produces it;
everything after it is presentation and only consumes it. That split is what makes the rendering
rules enforceable, because "may not add anything" becomes a checkable property against a named
structure rather than a stylistic instruction.

### The explanation object

One per pull request. This is the schema, and it is what the renderer, the SARIF writer, the Group D
metrics and the developer study all read.

```jsonc
{
  "schema_version": "1.0",
  "pr":    { "number": 4127, "repo": "apache/kafka", "head_sha": "a1b2c3d" },
  "model": { "checkpoint": "...", "graph_version": "6.0-ast",
             "explainer": "GNNExplainer", "seed": 42 },

  // ---- axis 1: how much concern, and where the concern comes from ----
  "verdict": {
    "coarse_probability": 0.68,     // temperature-scaled
    "band": "High",
    "state": "process_risk",        // located_code_risk | process_risk |
                                    // code_pattern_only | routine | abstain
    "evidence_split": {             // shares of retained coarse-mask weight
      "process": 0.71,              // author, commit, sibling_pr node types
      "code": 0.29                  // file, method, ast node types
    },
    "mask": { "sparsity": 0.11, "fidelity_plus": 0.55,
              "fidelity_minus": 0.14, "abstained": false },
    "overlap_with_risk_masks": {    // reuses D3's machinery, see the cross-check
      "performance": 0.12           // Jaccard over retained nodes
    }
  },

  // ---- axis 2: if there is code risk, what kind and where ----
  "risk_types": [
    {
      "type": "performance",
      "predicted": true,
      "probability": 0.74,          // temperature-scaled
      "band": "High",               // ChiMerge
      "mask": {
        "sparsity": 0.08,           // fraction of the graph retained
        "fidelity_plus": 0.61,      // drop when the explanation is removed
        "fidelity_minus": 0.12,     // drop when only it is kept
        "abstained": false          // true => findings is empty by design
      },

      "findings": [
        {
          "rank": 1,
          "score": 0.83,
          "method": {
            "name": "method1",
            "signature": "method1(String)",
            "file": "src/main/java/pkg/File1.java",
            "start_line": 80, "end_line": 120
          },
          "measurements": [         // from the METHOD node's feature mask
            { "name": "cyclomatic",    "before": 4, "after": 9, "delta": 5,
              "mask_weight": 0.91 },
            { "name": "nesting_depth", "before": 2, "after": 3, "delta": 1,
              "mask_weight": 0.44 }
          ],
          "locations": [            // from that method's AST node mask
            { "start_line": 88, "end_line": 96, "ast_kind": "IfStatement",
              "edit_action": "inserted", "score": 0.79 },
            { "start_line": 92, "end_line": 92, "ast_kind": "MethodInvocation",
              "edit_action": "inserted", "score": 0.61 }
          ]
        }
      ]
    }
  ],

  // ---- process evidence. context when code findings exist, the whole
  //      explanation when they do not. never a code finding either way ----
  "process_evidence": [
    { "kind": "author",     "score": 0.71,
      "raw": { "feature": "author_prior_bug_rate", "value": 0.34 },   // internal only
      "label": "the contributor's earlier changes in this area have needed follow-up more often than usual" },
    { "kind": "commit",     "score": 0.55,
      "raw": { "feature": "commits_touching_reverted_files", "value": 2 },
      "label": "2 of 3 commits touch files that changed together in past reverts" },
    { "kind": "sibling_pr", "score": 0.41, "ref": 3902,
      "raw": { "feature": "sibling_similarity", "value": 0.88 },
      "label": "resembles PR #3902, which required follow-up work" }
  ]
}
```

Six things about this shape are deliberate.

**`verdict` and `risk_types` are separate top-level keys, because they answer different questions.**
Nesting the coarse result inside `risk_types` as a fifth entry would say that process risk is a kind
of code risk. It is not, and there is no ground truth that would let it be trained as one
([why](EXTENDING_THE_GNN.md#why-process-risk-is-not-a-fifth-label)).

**`measurements` and `locations` come from different node types.** Measurements are read off the
`method` node, `locations` off its `ast` nodes. Keeping them as separate arrays inside one finding
is what lets the report say "complexity 4 to 9" and "line 88" in the same breath without pretending
they came from the same place.

**`process_evidence` sits outside `risk_types`, and is never a code finding.** Process evidence is
not per risk type, and it has no file, no line and no fix. The structure enforces the separation that
[the sidebar rule](#the-sidebar-rule-and-when-it-is-suspended) argues for, so a renderer cannot
accidentally mix them. What varies is prominence, not category.

**`raw` is present in the internal serialisation and absent from the shared one.** Group D needs the
feature values to compute faithfulness; a reviewer does not need a named colleague's numeric bug
rate. The two serialisations are the same object with one field family stripped, which is why the
policy is enforceable rather than advisory. See
[Author-derived evidence](#author-derived-evidence-the-object-holds-it-policy-decides-what-is-shown).

**`abstained` is explicit, not inferred from an empty list.** An empty `findings` because the mask was
diffuse is a different statement from an empty `findings` because nothing scored. The reviewer needs
to be told which.

**Mask quality travels with the explanation.** `sparsity` and the two fidelity numbers are carried per
risk type, so a report can be audited after the fact and Group D can compute its metrics from the
same artefact the reviewer saw.

### Selecting and grouping what goes in it

The three rules that turn masks into findings. These were previously unstated, and the middle one
resolves a real ambiguity in the two-node-type design.

#### Rule 1: findings are anchored on methods

A method becomes a finding if **either** its own `method` node scores above threshold **or** any of
its `ast` nodes does. The finding's `score` is the larger of the two.

That disjunction matters because the two signals can fire independently, and both cases are
meaningful:

| Method node | Its AST nodes | Meaning | Reported as |
|---|---|---|---|
| high | high | the usual case | measurements and line references |
| high | low | the method's shape matters, no single line does | measurements, `locations` empty |
| low | high | a specific construct matters more than the method's overall shape | line references, `measurements` empty |

A finding with `locations` empty is rendered as "no specific line identified within this method",
which is honest and still actionable, because the reviewer knows which method to read.

#### Rule 2: the tightest node, specified

[Section 7](#7-lines-come-from-the-ast-nodes) argues for reporting the tightest high-weight node
rather than the highest-weight one, because syntax nodes nest and a parent inherits its children's
relevance. That was an argument, not an algorithm. The algorithm:

1. Start from the AST nodes retained after mask thresholding, which PyG's `threshold_config` already
   applies.
2. For each retained node, if a retained child carries at least **`rho`** of the parent's score,
   descend to that child. Default `rho = 0.8`.
3. Stop when no child qualifies. Emit that node.
4. Deduplicate by containment: where two emitted spans nest, keep the inner one.
5. Cap at **`max_locations = 3`** per finding, by score.

Tie-break, in order: prefer a node whose `edit_action` is not `unchanged`; then the smaller span;
then the lower start line.

`rho` and `max_locations` are parameters, and `rho` is worth a sensitivity check. Too low and every
report bottoms out at leaf tokens; too high and it never descends past the method declaration.

#### Rule 3: one line per method, not one per node

Eight retained AST nodes inside one method produce **one** finding with at most three line
references, not eight findings. Grouping happens before ranking, so the report length is bounded by
the number of methods involved rather than by how finely the subtree was pruned.

Without this rule a large refactor produces a report nobody reads.

### The output format is SARIF

The explainer emits **SARIF**, the Static Analysis Results Interchange Format.

The reason is practical. GitHub ingests SARIF natively for code scanning, so **line-level annotations
appear in the pull request diff with no custom UI to build**, and the same file feeds the Group D
metrics and the developer study. One artefact, three consumers, and a published standard rather than
a bespoke shape nobody else can read.

The mapping:

| Explanation object | SARIF |
|---|---|
| risk type | a `rule` in `tool.driver.rules`, id `prrisk/performance` and so on |
| finding | one `result`, with `ruleId` set to the risk type |
| band | `result.level`: `note` for Low and Moderate, `warning` for High, `error` for Critical |
| `locations[]` | `result.locations[].physicalLocation`, with `artifactLocation.uri` and `region.startLine` / `endLine` |
| the rendered sentence | `result.message.text` |
| measurements, scores, probability | `result.properties`, SARIF's property bag |
| stable identity across runs | `result.partialFingerprints`, so a re-run does not duplicate annotations |
| `verdict` | a `result` under rule `prrisk/concern`, with no `locations`, carrying the band and the evidence split in `properties` |
| `process_evidence[]` | `result.properties.evidence` on that verdict result, **rendered labels only, never `raw`** |
| `abstained` | a `result` with `ruleId` set, an empty `locations` array, and a message saying no localised evidence |

Three honest constraints. **A location-less result is a second-class citizen in the GitHub UI**, so
the process verdict appears in the code-scanning list but not as a diff annotation, since there is no
line to annotate. That is the correct behaviour and a presentational limitation at the same time; a
PR-comment surface would show it better, and is worth considering if process verdicts turn out to be
common. **`level` is a coarse projection** of a calibrated probability, so the SARIF view loses
resolution the JSON keeps. And **only the shared serialisation is ever written to SARIF**, because a
SARIF file is an artefact that travels; `raw` author fields must not be in it.

### The governing constraint

A reviewer gives a tool like this a few seconds before deciding whether to trust it. So the report
is built in layers, coarsest first, and **the reviewer is expected to stop as soon as their
question is answered.** Nobody should have to read to the bottom.

```mermaid
graph TB
    L0["<b>Layer 0 — the verdict</b><br/>which risk types, how confident"]
    L1["<b>Layer 1 — the evidence</b><br/>ranked files and methods, per risk type"]
    L2["<b>Layer 2 — the lines</b><br/>where the representation allows"]
    SIDE["<b>Sidebar — process context</b><br/>author, commits, similar past PRs"]
    STOP(["most reviewers stop here"])

    L0 --> L1 --> L2
    L0 -.-> STOP
    L1 -.-> STOP
    L0 --- SIDE

    style L0 fill:#e8f0fe,stroke:#4a76c7
    style L1 fill:#eaf7ea,stroke:#6aa84f
    style L2 fill:#fff4e6,stroke:#d9822b
    style SIDE fill:#f2f2f2,stroke:#999,stroke-dasharray: 4 3
```

### Layer 0 — the verdict, with calibrated confidence

Risk types with a confidence the reviewer can calibrate against. This does not need building: the
repository already has `fit_temperature_scaling.py` and `construct_risk_bands_chimerge.py` under
`HeterogeneousGraphBuilding/RiskScoring/scripts/`. Temperature scaling turns a logit into a
probability that means what it says; ChiMerge turns a probability into a small number of named
bands. Both extend to four sigmoid outputs by fitting per risk type.

Reporting a band rather than a bare number matters more than it looks: "high" survives being
skim-read, whereas `0.74` invites a reviewer to invent their own threshold.

### Layer 1 — the evidence, per risk type

Ranked graph elements resolved back to code, each carrying **the readable measurement that moved**.
This is where the design decision in §6.5 of the proposal — keeping handcrafted structural
measurements alongside the learned subtree summary — pays for itself. A learned summary can rank a
method; it cannot say anything a human can read. The measurements can:

> `method1()` — cyclomatic complexity 4 → 9, nesting depth +1, new loop over `entries`

That sentence is only possible because both halves of the method node's feature vector exist. The
interpretability argument is the strongest justification for carrying the measurements at all, and
experiment B5 is what decides whether they earn their place on prediction grounds too.

### Two axes, so two explanations

The model has two heads and they answer different questions
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#the-two-axes)). The coarse head says how much concern a
change warrants, and it can fire on **process** signal or on code. The risk head says what kind of
**code** risk there is, when there is one.

So the explainer runs on **both heads, on every pull request**:

```
1 mask on the coarse head        ->  why is this flagged at all
1 mask per predicted risk type   ->  what kind of code risk, and where
```

**Not only when no risk type fires.** The two axes coexist. An author with a weak prior track record
in this area can also have introduced a maintainability problem, and those are two separate things a
reviewer needs to be told. Making the coarse explanation conditional on the risk head staying silent
would hide the process signal in exactly the cases where the PR carries both.

#### The evidence split

The coarse mask lands on some mix of node types, and that mix is itself an answer. It reduces to one
number:

```
process share =   retained coarse-mask weight on  author, commit, sibling_pr
                ------------------------------------------------------------
                          total retained coarse-mask weight
```

Reported on the verdict as, for instance, **"concern is 71% process, 29% code"**. It tells a reviewer
in one glance whether to go and read code or to book more review time, and it is computed from a mask
we are producing anyway.

Two cautions. The split is a **share of mask weight, not a share of causation**, so it inherits every
limit in [§12](#12-the-honest-difficulties) and should be worded as "the model drew mostly on"
rather than "the risk is mostly". And it is only meaningful when the coarse mask is
concentrated: on a diffuse mask the ratio is arithmetic over noise, so it is suppressed under the
same sparsity threshold that triggers [abstention](#the-abstain-case-is-three-way).

#### Cross-checking the two masks

Both heads mask the same graph, so comparing the two retained sets costs almost nothing and says
something a single mask cannot:

| Coarse mask points at | Risk mask points at | Reading |
|---|---|---|
| `method1` | `method1` | corroboration. Both heads located the same code |
| author, commits | `method1` | two different stories. Overall concern is process, the code issue is separate and smaller |
| `method1` | nothing fired | a code signal the four-type taxonomy does not cover. Worth logging as taxonomy evidence |
| author, commits | nothing fired | the clean process-risk case |

The machinery already exists. This is D3's mask-overlap computation applied to a different pair, so
it is one extra call rather than a new experiment. The overlap is carried in the object as
`verdict.overlap_with_risk_masks`.

### The sidebar rule, and when it is suspended

The graph contains author, commit and similar-past-PR nodes. Masks select them, sometimes strongly,
because process signal is genuinely predictive. That is the whole reason the inherited model works.

**When a code finding exists, process evidence is context.** "This author has opened few prior PRs in
this project" is not a defect to fix; it is a statement about a person. Rendered in the same list as
`method1()`, it reads as an accusation and invites the wrong response.

| Region | Contains | Verb |
|---|---|---|
| **Findings** | files, methods, lines | "look here" |
| **Context** | author, commits, similar past PRs | "this change resembles others that needed rework" |

**When no code finding exists, the demotion is suspended, because the process evidence is then the
entire explanation.** An earlier draft stated the rule unconditionally. That was written when the
design had nowhere for process risk to live, and it would leave a reviewer holding a confident
verdict with the reasoning deliberately greyed out.

Suspended does not mean promoted into the findings list. It means process evidence gets its own
section with **its own action verb**, which is not "look here" but "allocate more review time".
Prominence scales with the process share above. It never acquires a line number, a severity that
implies a defect, or a suggested fix, because none of those exist for it.

### Author-derived evidence: the object holds it, policy decides what is shown

At inference the author is known, so "high prior bug rate" is a statement about a named colleague
displayed to their reviewer. That needs a policy. The policy belongs in the presentation layer, not
in what gets computed, so that the same artefact can serve a reviewer and an evaluation.

**The object carries the raw evidence.** Feature names, values, mask weights, all of it, in the
`raw` fields. Group D needs them to compute faithfulness, and an artefact that has already been
filtered cannot be audited.

**Rendering applies a phrasing policy.** The default reports the **property of the change, not a
judgement of the person**:

| Raw evidence in the object | Default rendering |
|---|---|
| `author_prior_bug_rate = 0.34`, weight 0.71 | "the contributor's earlier changes in this area have needed follow-up more often than usual" |
| `author_is_first_pr = 1`, weight 0.63 | "this is a first contribution to this project" |
| `author_is_core_contributor = 0`, weight 0.44 | "the contributor works mainly in other parts of the codebase" |
| sibling PR 3902, weight 0.41 | "this change resembles PR #3902, which required follow-up work" |

Same signal, same ordering, same weights. Only the framing changes.

**The gate is at serialisation, not only at rendering.** If the object ships as JSON or SARIF beside
the report, then a policy applied in the renderer is bypassed by anyone who opens the file. So there
are two serialisations of one object:

| | Contains | Who reads it |
|---|---|---|
| **internal** | everything, `raw` included | our metrics, experiments, error analysis |
| **shared** | `raw` stripped from `process_evidence`, rendered `label` retained | the reviewer report, SARIF, the developer study |

Without that split the policy is decorative. With it, the default is conservative and the raw view
stays available to us, which is what makes both auditable.

### Language rules

Attribution phrased as causation is the fastest route to a distrusted tool. The rule: describe what
the model did, never what the code will do.

| Do not write | Write instead |
|---|---|
| "This method causes a performance bug" | "The performance verdict rests mainly on this method" |
| "Fix the loop in `method1()`" | "The added loop in `method1()` is the change the model weighted most" |
| "3 security issues found" | "Security risk predicted — the evidence points at 1 method" |
| "Confidence 74%" | "Confidence: high — the model is right about this band roughly X% of the time" |

The last row is the one people skip. A raw probability invites over-reading; a band tied to
measured accuracy on the held-out set is a claim that can be checked.

### The abstain case is three-way

With two axes there are three outcomes where there used to be two, and only the last is an
abstention:

| Code findings | Process evidence | Report |
|---|---|---|
| present | either | findings, with process evidence as context |
| none | concentrated | **process verdict**, with its own action and no line numbers |
| none | diffuse | **abstain** |

Only the third row is a genuine "we cannot say". Collapsing the middle row into it, which an earlier
draft did by treating any empty findings list as an abstention, throws away a complete and useful
answer. The `verdict.state` field in the object records which of these applies, so the renderer does
not have to re-derive it from empty arrays.

The third row is what the rest of this section is about.

Sometimes the mask stays diffuse: faithfulness is only reachable while retaining most of the graph,
which means the model's decision was distributed and there is no small part to point at.

The tempting move is to show the top-k anyway. **Don't.** A confident-looking highlight of an
arbitrary top-3 is worse than silence, because it is indistinguishable to the reader from a genuine
localisation and it will eventually send someone to the wrong place.

Report instead: *"Risk predicted; no localised evidence — the model's decision draws on the change
as a whole."* The threshold for this case comes out of D5's sparsity-versus-faithfulness curve, so
it is a measured parameter rather than a guess.

### How the words get written, and whether an LLM should write them

The explainer does not produce sentences. It produces
[the explanation object](#the-explanation-object). Something has to turn that into text.

There are three ways to do it, and the choice matters more than it looks.

| | How it works | Risk |
|---|---|---|
| **Templates** | Fixed sentence forms with the numbers slotted in | Reads mechanically. Cannot group related findings |
| **LLM writes freely** | Hand the object to a model and ask for prose | It can invent claims the model never made |
| **Grounded rendering** | LLM allowed to word things, but every claim must trace back to a field in the object | More machinery, needs its own check |

**The recommendation is templates as the default, grounded rendering as an optional layer, and no
free generation at any point.** The reasoning follows.

#### Why free LLM generation is the wrong default here

Four objections, and the first is the one that decides it.

**It breaks the claim the whole component rests on.** Everything from
[Section 1](#1-what-we-are-actually-asking-for) onward is built on one boundary: we report what the
model relied on, and we say nothing about what will actually break. A language model asked to
explain "performance risk, method 1, cyclomatic complexity rose from 4 to 9" will very naturally
write something like "this added loop will degrade throughput under load". That sentence is fluent,
plausible, and a claim the model never made. The system would be shipping causation while the
thesis defends attribution.

**What gets measured stops being what gets read.** D1 to D5 measure the mask. If the reviewer reads
generated prose, the artefact evaluated and the artefact delivered are two different things, and
the faithfulness numbers no longer describe what a developer actually saw. D6 would then be
measuring the model's writing quality as much as the explanation's usefulness, which is a confound
in the one experiment involving participants.

**It reintroduces the non-determinism D4 exists to measure.** The mask is already stochastic. Adding
a sampled generator on top gives a second source of variation in the text the reviewer reads, and
the two would be hard to separate.

**It costs per pull request.** Table 7 now tracks explanation time because mask optimisation is the
binding cost inside a review workflow. A generation call per risk type per PR adds to that.

None of these are arguments against LLMs generally. They are arguments against putting one between
the mask and the reader without constraints.

#### What grounded rendering would look like

If the mechanical tone of templates turns out to be a real problem, and D6 is the experiment that
would show that, the safe version is narrow.

- The model receives **only** the structured explanation object. No repository access, no diff
  beyond the hunks the mask already selected, no issue text.
- It is given a closed vocabulary and is explicitly forbidden causal wording. The phrasing table
  in [Language rules](#language-rules) becomes part of the prompt, which is written out in full
  [below](#the-system-prompt-if-grounded-rendering-is-used).
- **It may not rank, filter, or add.** The mask decides what is important and in what order. The
  model only words it. A model that re-ranks has become a second, unevaluated model in the
  pipeline.
- Numbers are never generated. They are slotted, and a check confirms that every file name, method
  name and figure in the output appears in the source object. Anything that fails the check is
  dropped and the template version is used for that item.
- The template version is produced every time regardless, and is the version the evaluation
  measures. The generated version is a presentation layer over it, not a replacement.

That keeps the property the work depends on while allowing better prose. It also gives a clean
experiment: show reviewers the template version and the grounded version, and measure whether the
difference matters. That is a variant of D6 and costs one extra arm.

Worth noting that the infrastructure already exists. The annotation pipeline runs three local
models through Ollama, so a rendering step needs no new service and no external API.

#### The templates

The default renderer is a handful of fixed forms with fields slotted in. There is no cleverness here
on purpose, and it is worth seeing how little is needed.

```
concern     "Concern: {band}. The model drew {process_pct}% on process signal
             and {code_pct}% on the code."
process     "No specific code location identified. Allocate more review time:
             {label}"

verdict     "{type} risk predicted, confidence {band}."
no-verdict  "{type}: not flagged."

finding     "{signature} in {file}, the model weighted this most."
            + for each measurement:  "{name} {before} to {after}"
            + for each location:     "{edit_action} {ast_kind} at line {start_line}"

no-location "No specific line identified within this method."
abstain     "{type} risk predicted. No localised evidence: the model's decision
             draws on the change as a whole."
context     "Context, not a finding: {label}"
```

Rendered against the object shown above, finding 1 becomes:

> `method1(String)` in `src/main/java/pkg/File1.java`, the model weighted this most.
> Cyclomatic 4 to 9, nesting depth 2 to 3. Inserted IfStatement at line 88, inserted
> MethodInvocation at line 92.

and the verdict line above it becomes:

> Concern: High. The model drew 71% on process signal and 29% on the code.

On a PR in the process-risk state, where `risk_types` is empty, the same object renders as:

> Concern: High. The model drew 88% on process signal and 12% on the code.
> No specific code location identified. Allocate more review time: this is a first contribution to
> this project, and the change resembles PR #3902, which required follow-up work.

Mechanical, and every token in all three is traceable to a field. That traceability is the point, and
it is what the next part checks against. Note that the third example contains no file, no line and no
suggested fix, which is correct rather than incomplete: none exist for this verdict.

#### The system prompt, if grounded rendering is used

Written out here so the constraint can be reviewed rather than described. **Nothing is built against
it yet**; this is the specification for the optional second arm of D6.

```text
You render a pre-computed explanation into prose. You do not analyse code and you
do not form opinions about it.

INPUT
  A JSON explanation object. It is the only information available to you. You have
  no repository access and no other context.

RULES
  1. Report only what is in the object. Never introduce a finding, file, method,
     line number or measurement that does not appear in it.
  2. Never reorder, merge or omit findings. The order in the object is the order
     of your output.
  3. Never generate a number. Copy every figure verbatim from the object.
  4. Describe what the model relied on. Never state or imply that code is
     defective, will fail, is unsafe, or should be changed.
  5. For the model's behaviour use only: relied on, weighted, drew on, pointed at.
  6. Do not speculate about cause, consequence, severity, or how to fix anything.
  7. If a field is absent, say nothing about it. Do not infer it.
  8. If findings is empty and abstained is true, output only the abstain sentence.

NEVER USE
  causes, will cause, leads to, results in, breaks, is buggy, vulnerable,
  insecure, dangerous, unsafe, degrades, will slow, should fix, needs fixing,
  problematic, poor quality

OUTPUT
  One short paragraph per finding, in order. Plain text. No headings, no
  markdown, no preamble, no closing summary.
```

**The prompt is not the safeguard.** A prompt is a request, and a model can decline it silently. The
safeguard is the check that runs afterwards:

1. Extract every number, file path and identifier from the generated text.
2. Assert each appears in the source object.
3. Assert no term from the NEVER USE list appears.
4. Assert the count and order of findings match the object.

Anything failing any check is discarded, and the templated sentence is used for that item. The
templated version is generated every time regardless and is what Group D measures, so a rendering
failure degrades the prose and never the evaluation.

Worth noting the infrastructure already exists. The annotation pipeline runs three local models
through Ollama, so this needs no new service and no external API.

#### Where MCP fits, and where it does not

MCP is a protocol for exposing tools and data to a model. It is not needed to produce a report. One
pull request in, one report out, is a function call, and wrapping it in a protocol adds machinery
without adding capability.

It fits a different feature, and a genuinely attractive one. Suppose the reviewer can ask follow-up
questions instead of reading a fixed report. "Why not security?" would call the negative
explanation described [above](#explaining-a-label-the-model-did-not-predict). "What else is in this
file?" would call the resolver. "Show me a similar past pull request" would call the sibling PR
lookup. Each of those is a tool with a typed input and output, which is exactly what MCP is for,
and the explainer already computes everything they would need.

**But it is out of scope for this work, and should be recorded as future work rather than
attempted.** RQ4 asks whether the explanations are faithful, specific and useful. An interactive
agent does not help answer that, it adds a second system that would itself need evaluating, and
every tool call is another place where a fluent wrong answer can be produced. The right sequence is
to establish that the underlying explanation is faithful first. An interactive layer over an
explanation nobody has validated is worse than no interactive layer.

#### The rule underneath all of this

The mask decides what is important. Anything downstream may only change how that is worded, never
what is said. Any component that can add, remove or reorder findings is a model making decisions,
and a model making decisions has to be evaluated. That is the test to apply to any proposal to put
a language model in this pipeline.

### Where it renders

The natural surface is a GitHub check run: a summary panel for Layer 0 and the sidebar, plus review
comments anchored to lines for Layers 1 and 2, degrading to a single file-level comment when line
anchors are not available. The existing repository already has a webhook path, so integration is a
matter of formatting rather than plumbing.

### A worked example

```
┌──────────────────────────────────────────────────────────────────────┐
│  PR #4127 · Predicted risk                                           │
│                                                                      │
│  CONCERN  HIGH        evidence: 29% process · 71% code               │
│                                                                      │
│  ⬤ Performance      HIGH                                             │
│  ⬤ Maintainability  MEDIUM                                           │
│  ○ Security         —        ○ Bug   —                               │
├──────────────────────────────────────────────────────────────────────┤
│  PERFORMANCE — the model weighted these most                         │
│                                                                      │
│  1. method1()                     src/main/java/pkg/File1.java        │
│     cyclomatic 4 to 9 · nesting +1 · loop added                      │
│     lines 88-96                                                      │
│                                                                      │
│  2. method3()                     src/main/java/pkg/File2.java        │
│     cyclomatic 2 to 3 · exception handling removed                   │
│                                                                      │
│  MAINTAINABILITY — the model weighted these most                     │
│                                                                      │
│  1. method3()                     (same file, different reason)      │
│     method length 21 to 58 lines · 3 new branches                    │
├──────────────────────────────────────────────────────────────────────┤
│  Context (not findings)                                              │
│  · 2 of 3 commits touch files that changed together in past reverts  │
│  · resembles PR #3902, which required follow-up work                 │
├──────────────────────────────────────────────────────────────────────┤
│  These are the parts of the change the model relied on, not a claim  │
│  that they are defective.                                            │
└──────────────────────────────────────────────────────────────────────┘
```

And the same surface in the **process-risk** state, where the coarse head fires and no risk type
does. This is the case an earlier draft had no way to render:

```
┌──────────────────────────────────────────────────────────────────────┐
│  PR #4310 · Predicted risk                                           │
│                                                                      │
│  CONCERN  HIGH        evidence: 88% process · 12% code               │
│                                                                      │
│  ○ Performance   ○ Maintainability   ○ Security   ○ Bug              │
│    none of the four code risk types fired                            │
├──────────────────────────────────────────────────────────────────────┤
│  NO SPECIFIC CODE LOCATION IDENTIFIED                                │
│  Allocate more review time. The model drew mainly on:                │
│                                                                      │
│  · this is a first contribution to this project                      │
│  · the change resembles PR #3902, which required follow-up work      │
├──────────────────────────────────────────────────────────────────────┤
│  This is not a claim about the code or about the contributor.        │
│  It is a statement about what the model relied on.                   │
└──────────────────────────────────────────────────────────────────────┘
```

Three things about the second panel. There is **no line number and no suggested fix**, because
neither exists for this verdict, and inventing one would be the exact failure the language rules
are there to prevent. The four risk types are shown as **explicitly not flagged** rather than
omitted, so a reader can tell this apart from a rendering failure. And the evidence is phrased as
a property of the change, never as a numeric judgement of the contributor
([the policy](#author-derived-evidence-the-object-holds-it-policy-decides-what-is-shown)).

Note what the first example demonstrates: `method3()` appears under **both** risk types, for
**different reasons**. That is the class-conditional design doing the thing it was built for, and
it is exactly what experiment D3 tests for — if the two lists always came out identical, the
per-type masks would have bought nothing.

### What never gets shown

The PR node carries 781 dimensions: 13 named features and a 768-dimensional CodeBERT embedding
([GNN_ARCHITECTURE.md §5](GNN_ARCHITECTURE.md#5-node-features-in-detail)). A feature mask assigns a
weight to every one of them, including dimension 412 of the embedding, which means nothing to
anybody.

The aggregation rule:

| Feature block | How it is reported |
|---|---|
| The 13 named PR features, 10 file features, 8 author features | Individually, by name |
| The 768 CodeBERT dimensions | Summed into **one** score: "the patch text itself" |

PyG's `HeteroExplanation.visualize_feature_importance` accepts
`feat_labels: Dict[NodeType, List[str]]`, so labelling the named dimensions is supported directly.
The embedding block still has to be collapsed by hand — one line of summation, and without it the
feature mask is unreportable.

---

## 10. Corrections to the proposal

Three substantive corrections and two smaller ones. Line numbers refer to `Project Proposal.md`.
**No edits have been made to the proposal itself** — the suggested wording is here for you to apply.

### Correction 1 — the line-level claim is right, the cross-reference is not

**Where:** §9.5, line 886.

**What it says:** *"The masking mechanism also extends to individual lines once the syntactic parse
tree is linked into the graph, as described in Section 3.6.6, and without change to the method
layer."*

**Status:** the substance is **correct**. The change subtree does enter the graph, syntax nodes can
be masked directly, and the method layer is unaffected. Two things still need fixing.

The cross-reference is wrong. §3.6.6 is *Handling code that will not parse*. The section describing
syntax nodes entering the graph is §6.6.

And the sentence understates what is available. Masking gives a line **span** together with the edit
action that produced it, so the report can say that an if-statement was inserted at a given line
rather than only that the line was involved. The limit is the pruning rule: only lines inside a
retained region can be highlighted, and that coverage figure should be reported.

**Suggested replacement:**

> Because the pruned change subtree enters the graph as nodes, the mask extends to individual syntax
> elements without any change to the method layer. Each such node retains the source line span it
> was parsed from, recorded alongside the node rather than as a feature, so a selected element
> resolves directly to a location in the change together with the edit action that produced it. The
> granularity available is bounded by the pruning rule, since only elements retained during pruning
> can be selected, and the proportion of changed lines falling inside a retained region is therefore
> reported as a property of the representation.

### Correction 2 — GNNExplainer is not deterministic

**Where:** §9.7, line 898.

**What it says:** *"explanations will be created deterministically and repeated under controlled
variation. The result of this is that their stability can be measured rather than assumed."*

**Why it is wrong:** GNNExplainer initialises its masks randomly and optimises them by gradient
descent for a fixed number of epochs, over a non-convex objective. Different seeds reach different
local minima. It is *reproducible* under a fixed seed; it is not deterministic. And the two halves
of the sentence contradict each other — if explanations were deterministic there would be no
stability to measure, and experiment D4 would have no purpose.

**Suggested replacement:**

> Explanations are recorded together with the seed and configuration that produced them, so that
> any individual explanation can be reproduced exactly. Reproducibility is not the same as
> stability: the method optimises a non-convex objective from a random initialisation, so different
> seeds may select different elements. That variation is measured directly rather than assumed
> away, and an amortised method which is deterministic at inference is evaluated alongside, so that
> the cost of the instability can be weighed against what is lost by removing it.

### Correction 3 — a feature mask needs a stated aggregation rule

**Where:** §9.3, line 868, and Table 3 at line 759.

**What it says:** the section proposes assigning "each edge and feature element a value between 0
and 1" without saying what a feature element is.

**Why it matters:** the PR node is 781-dimensional — 13 named features plus 768 CodeBERT
dimensions; file nodes are 778 the same way. Over 95% of every feature mask lands on embedding
dimensions that cannot be reported to anybody. Without a stated rule the feature mask is
unreportable, and it is the part of the method most likely to be quietly dropped during
implementation.

**Suggested addition:**

> Because text-bearing nodes carry a pretrained embedding alongside a small number of named
> measurements, feature masks are reported at two granularities: named dimensions individually, and
> the embedding block collapsed into a single score standing for the patch or description text as a
> whole. Reporting individual embedding dimensions would be meaningless to a reviewer, and would
> dominate the explanation by sheer count.

### Correction 4 — a broken cross-reference

§9.5 cites "Section 3.6.6" for the parse tree entering the graph. §6.6 is *Handling code that will
not parse*; the intended target is §6.6 *Alternatives considered*, item (b). Two other references
to "Section 3.6" in §9.5 and §7.4 use the chapter-prefixed numbering inconsistently with the
section headings, which are unprefixed.

### Correction 5 — §9.2 is right about LIME and SHAP, and overshoots

§9.2 concludes that feature attribution is insufficient and retains it "as a complementary view and
as a baseline only". Correct for LIME and SHAP over the tabular features, and for the stated
reasons. But it does not distinguish those from **gradient attribution applied to the graph model
itself** — integrated gradients over node features and edges, which is deterministic, structural,
and is the GRAD baseline that GNNExplainer's own paper measures against. That belongs in the
baseline set on its merits, not merely as a foil. Worth one sentence, because a reviewer familiar
with the GNNExplainer paper will expect GRAD to appear and will notice its absence.

---

## 11. A staged plan

Ordered so that each stage de-risks the next, and so that the cheapest things that can invalidate
the design happen first.

| Stage | What | Depends on | Why here |
|---|---|---|---|
| **0** | Carry `filenames` / `pr_numbers` / `identifiers` through `_dict_to_hetero_data` | nothing | ~3 lines, no rebuild. Every later stage is blocked without it |
| **1** | Smoke test: GNNExplainer on the **current binary model**, one PR | 0 | Runnable today. Proves masks reach `HeteroConv`, and that a mask is non-vacuous, before any risk-type work exists |
| **2** | Add commit SHAs to the builder | 1 | Rides on the rebuild that method nodes need anyway |
| **3** | Fidelity harness — `fidelity`, `unfaithfulness`, random-mask floor | 1 | Build the measuring stick before the thing being measured |
| **4** | Per-risk-type adapter and class-conditional masks | risk head exists | The class-conditional design proper |
| **5a** | Emit the [explanation object](#the-explanation-object): select, group, resolve | 0, 2, 4 | The contract everything downstream reads. Nothing can be built before it exists |
| **5b** | Templated renderer and SARIF writer | 5a | First artefact anyone outside the team can read, and GitHub annotations for free |
| **5c** | Coarse-head mask, evidence split, shared-serialisation gate | 5a | Without it the process-risk verdict ships with no reasoning, and raw author values leak into shared files |
| **6** | PGExplainer as amortised, deterministic comparison | 3 | Turns D4 from a problem statement into a result |
| **7** | Line resolution from `ast` node masks | `ast` nodes exist | Turns a selected syntax node into a line span and an edit action |
| **8** *(optional)* | Grounded rendering, per [the prompt](#the-system-prompt-if-grounded-rendering-is-used) | 5b, and D6 showing templates are too rigid | Better prose without giving up traceability |

**Stage 1 is the one to do next.** It needs no risk types, no code nodes, no annotation — just
the current model and one stored graph. It answers, in an afternoon, the three questions that could
sink the whole approach:

1. Do hetero masks actually attach to `HeteroConv` in our configuration? (Predicted yes, from the
   `'__'.join` key format — but predicted is not observed.)
2. Does a mask on a real PR graph come out *sparse*, or does it stay diffuse? A diffuse mask on
   every PR would mean the abstain case is the common case, which would change the whole report
   design.
3. How long does one explanation take? This is the number Chapter 4's cost table now asks for,
   and nobody has it. Note it cannot be estimated from the training loop's timings, because the
   explainer cannot use the embedding cache
   ([why](#the-cost-does-not-inherit-the-loops-shortcut)).

---

## 12. The honest difficulties

**The denominators are small, and shrink at every step.** D2 (localisation) is computable only on
pull requests that are in the held-out test set **and** later proved defective **and** have a fix
traced with file-level detail. D3 (class-conditional distinctness) is computable only on PRs where
the model predicts at least two risk types. Both are intersections of small sets, and either could
end up too small to support a confidence interval. Both need a count taken *before* the annotation
budget is committed, not after — which is why Chapter 4's §4.2.3 now says so.

**D2 measures code findings only, and must report its own coverage.** D2 asks whether the highlighted
code overlaps the lines a later fix touched. A process verdict has no highlighted code, so it cannot
score, and scoring it as zero would be wrong twice over: it would penalise the explainer for a
correct output, and it would drive any threshold tuned against D2 toward always emitting a code
finding whether or not one is supported.

So the process-risk population is **excluded from D2's denominator and reported alongside it**:

```
D2 localisation  = mean overlap over PRs with at least one code finding
D2 coverage      = (PRs with at least one code finding) / (all defect-proven test PRs)
```

Reporting the second number is what keeps the first honest. Localisation of 0.60 on 40% coverage and
localisation of 0.45 on 90% coverage are different results, and a single number hides which one we
have. This also makes an exclusion that could look like cherry-picking into a stated property of the
method, which is the only way it is defensible in a write-up.

**There is no explanation ground truth.** The GNNExplainer paper could measure explanation accuracy
because it planted the motifs itself. We cannot. The lines a later fix touched are an approximate
key at best: a fix may touch code unrelated to the original mistake, may be split across commits,
and exists only for the PRs that failed. Every localisation number is an approximation, and the
write-up should say so where the number appears, not only in the threats section.

**Explaining a frozen encoder is a slightly different object.** The Phase-C model is fine-tuned
jointly, so this resolves — but if schedule pressure ever means shipping a Phase-B model, its
explanations describe an encoder optimised for the coarse task with a small head bolted on. Worth
stating rather than discovering later.

**The class-conditional masks might come out nearly identical.** If every risk type highlights the
same method, the per-type design added complexity and no information. D3 exists to catch this, and
if it happens the finding must be reported rather than buried — a negative result about an
architectural choice is still a result, and the alternative (quietly reporting one mask) would be
worse.

**Post-hoc explanation is not causal, and no amount of engineering makes it so.** The strongest
honest claim is: *these are the parts of the change the model relied on.* Section 9's language
rules exist to keep the report inside that claim, and they should be treated as a hard constraint
rather than a stylistic preference.

---

## Appendix — Supervisor presentation

Four slides and a script. Same format as the appendix in
[EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#appendix--supervisor-presentation).

---

### SLIDE 1 — What an explanation has to answer

**The question**

> The model says "performance risk". A reviewer's next question is always: *which part of this
> change made you say that?*

**Three properties that question has**

- **Per risk type, not per PR.** If the model flags performance *and* maintainability, those are
  two claims about possibly two different parts of the change.
- **Over structure, not over a feature list.** The model reads a graph. "churn +0.12" does not
  describe how it decided or where to look.
- **Attribution, not causation.** We can report what the model relied on. We cannot report what
  will actually break.

**Why the usual tools do not fit**

LIME and SHAP explain flat feature vectors. Our model's decision lives in which nodes and edges
exist. A weight per feature cannot express "this method, inside this file, changed by this commit".

---

### SLIDE 2 — The approach: masks over the graph

**The mechanism**

> Put a knob on every edge and every node feature. Turn them by gradient descent to keep the
> prediction the same while switching off as much as possible. What stays on is the explanation.

**Two penalties do the work**

- a **size** penalty, or the trivial answer "keep everything" wins
- an **entropy** penalty, or every knob settles at 0.5 and nothing can be thresholded

**Feasibility — checked against the pinned library version**

| | |
|---|---|
| Heterogeneous graphs | supported natively in PyG 2.7 |
| Reaches our `HeteroConv` layers | yes — mask lookup matches how `HeteroConv` keys its convolutions |
| Model changes required | **none** |
| One mask per risk type | required by the library, and what we wanted anyway |
| Fidelity, sparsity, overlap metrics | ship with the library |

**What is not free:** the graph loader currently drops filenames and PR numbers, and commit nodes
carry no identifier at all. So a mask highlights *node 7* and nothing can name it. One is a
three-line fix; the other rides along with a rebuild already planned.

---

### SLIDE 3 — What the reviewer sees

**Layers, coarsest first — the reviewer stops as soon as their question is answered**

| Layer | Content |
|---|---|
| 0 | The verdict: how much concern, and how much of it is process rather than code |
| 1 | Ranked files and methods **per risk type**, each with the measurement that moved |
| 2 | Lines, where the representation allows |
| Process | Author, commits, similar past PRs. Context when there are code findings, **the whole explanation when there are none** |

**Two axes, so two explanations**

The coarse head can flag a change for reasons that are not in the code: a first contribution, a weak
prior track record, a resemblance to work that needed rework. No code risk type can express that, so
we explain **both heads on every pull request** and report the split, for example "71% process, 29%
code". The two coexist. A first-time contributor can also have written a maintainability problem.

**Two rules we are committing to**

- **Language.** "The performance verdict rests mainly on this method", never "this method causes a
  bug".
- **Abstain.** Only when the evidence is genuinely diffuse. Concentrated process evidence with no
  code finding is a **complete answer**, not an abstention, and its action is "allocate more review
  time" rather than "look here".

---

### SLIDE 4 — Method comparison, and what we found in the proposal

**Four candidates, all verified against the library**

| | Structure | Features | Per-class | Deterministic | Note |
|---|---|---|---|---|---|
| **GNNExplainer** | yes | yes | yes | **no** | **primary** |
| PGExplainer | yes | no | one trained per type | **yes** | amortised — near-free per PR |
| Captum IG | yes | yes | yes | yes | baseline |
| Attention | yes | no | no | yes | needs a GAT model, not ours |
| Random mask | — | — | — | — | the floor |

**One thing the multi-label setting changes**

The four outputs are independent sigmoids, so a PR can carry several risk types and each gets its
own mask. `Non-risky` is not an output — it is all four coming out no — which conveniently removes
an otherwise ill-defined explanation target.

**Three corrections to the proposal**

1. **The line-level claim is right, but the cross-reference is wrong and the wording understates
   it.** Syntax nodes are in the graph, so a mask reaches a line span *and* the edit action that
   produced it. The honest limit is the pruning rule, and that is worth stating.
2. **"Explanations will be created deterministically" is false.** Masks start random. Reproducible
   under a seed, yes; deterministic, no — and the same paragraph then proposes measuring stability,
   which would be pointless if it were true. PGExplainer is the honest answer.
3. **The feature mask needs an aggregation rule.** Over 95% of it lands on embedding dimensions
   that mean nothing to a human. Named features individually, embedding collapsed to one score.

**And one dependency the experimental plan was missing:** the explanation experiments depend on the
readout study exactly as the representation experiments do. Explain a model that reads only the PR
node and every code node scores zero — faithfully, and uselessly.

---

## Presentation script

### Slide 1 — What an explanation has to answer

Before choosing a method I want to be precise about the question, because the design follows
from it.

The model outputs up to four verdicts for one pull request. On its own that is close to useless at
review time. The reviewer immediately asks which part of the change caused it.

That question has three properties. First, it is per risk type. If we flag performance and
maintainability, those may be claims about two different parts of the change, and merging them
throws away the only thing that made fine-grained prediction worth doing. Second, it is a question
about structure. The model reads a graph — which nodes exist, which edges connect them. A ranked
feature list cannot say "this method, in this file, changed by this commit". Third, and this one
governs everything later: we are producing attribution, not causation. We can say what the model
leaned on. We cannot say what will actually break. If the model learned something spurious, a good
explainer reports the spurious thing faithfully — that is it working, not failing.

That third point is why the standard tools do not fit. LIME and SHAP explain flat vectors. They
would give us numbers attached to churn and commit counts, which is neither where the decision
lives nor where a reviewer needs to look.

### Slide 2 — The approach

The method is GNNExplainer, and the mechanism is simple to state.

Take the trained model and one pull request's graph. Put a knob on every edge and every node
feature, from zero to one. Then turn the knobs by gradient descent with a single goal: keep the
prediction the same while switching off as much as you can. Whatever is still on at the end is what
the model was relying on.

Two penalties make that work. A size penalty, because otherwise the trivial answer — keep
everything — obviously reproduces the prediction and wins. And an entropy penalty pushing each knob
toward zero or one, because otherwise everything settles near a half and there is no threshold that
turns a fog into a list of files.

I checked feasibility against the exact library version we have pinned rather than against the
paper, because this is where I expected trouble. There is much less than I expected. Heterogeneous
graphs are supported natively. The masks attach to our convolution layers unmodified — I traced the
lookup and the key format matches how our layers are stored. No model changes at all. And the
fidelity and sparsity metrics ship with the library, so Group D is mostly plumbing.

One thing genuinely is missing. The graph builder stores filenames, but the loader that feeds the
model copies only the feature matrices and edge indices, and throws the names away. Commit nodes
never had an identifier stored at all. So today a mask would highlight node seven and nothing could
tell you what node seven is. The first is a three-line fix and needs no rebuild. The second needs a
rebuild, which we already have to do for the method nodes, so it costs nothing extra.

### Slide 3 — What the reviewer sees

This is the part that decides whether any of the rest matters.

A reviewer gives a tool like this a few seconds. So the report is layered coarsest first and the
reviewer is meant to stop as soon as their question is answered. Layer zero is the verdict with a
calibrated confidence band — and we already have temperature scaling and the band construction in
the repository, so that is reuse rather than new work. Layer one is the ranked files and methods,
per risk type, each carrying the readable measurement that moved: complexity four to nine, one more
level of nesting, a loop added. That sentence is only possible because we decided to keep
handcrafted measurements alongside the learned summary — the learned part can rank a method but
cannot say anything a human reads.

Then there is the process evidence, and this is the part of the design we got wrong first time. The
graph contains author and commit nodes, and masks select them, because process signal is genuinely
predictive. It is why the inherited model works at all. Our first version pushed all of it into a
sidebar and said it could never be a finding.

That was right for one case and wrong for another. When we have a method to point at, "this author
has few prior pull requests" does not belong in the same list, because it reads as an accusation and
a reviewer cannot act on it. But when there is no code finding, that evidence is the entire
explanation, and greying it out leaves the reviewer with a confident verdict and no reasoning.

So the model has two axes. The coarse head answers how much concern the change warrants, and it can
fire on process or on code. The risk head answers what kind of code risk, when there is one. We
explain both heads on every pull request and report the split, for example seventy-one per cent
process and twenty-nine per cent code. The two coexist: a first-time contributor can also have
written a maintainability problem, and those are two separate things a reviewer needs to know.

We do not make process risk a fifth label, and the reason settles it. There would be no ground truth
for it. Our four categories come from annotators reading follow-up issue reports, and no Jira issue
has ever said a change broke because its author was new. A fifth output would be trained by nothing.

One consequence for the reviewer's report. Process evidence never gets a line number, a severity or
a suggested fix, because none of those exist for it. What it gets is its own verb: not "look here"
but "allocate more review time".

Two rules we are committing to. On language: we write "the performance verdict rests mainly on this
method", never "this method causes a bug". Attribution, not causation, all the way to the rendered
text. And on abstaining: only when the evidence is genuinely diffuse. Concentrated process evidence
with no code finding is a complete answer, not a failure to answer, and an earlier draft that
collapsed the two was throwing away the useful case.

### Slide 4 — Comparison, and corrections

Four methods could serve, and I checked each against the library rather than the papers.

GNNExplainer is the primary choice — the only one giving structure and features and per-class
conditioning together. PGExplainer is a useful second: it trains once and then produces an
explanation in a single forward pass, and it is deterministic at inference. Integrated gradients is
the standard attribution baseline. The attention method is nearly free but only works on a GAT
model, and ours is GraphSAGE — so it would be explaining a different model, which is a confound we
should state rather than hide. And a random mask stays in as the floor, because a method that
cannot beat random is not explaining anything.

Three corrections to what we wrote in the proposal.

The first one is about wording rather than substance. We claimed line-level explanation and we do
have it, because the syntax subtree is in the graph and every node in it remembers the lines it came
from. Two things need fixing. The cross-reference points at the wrong section. And the sentence
undersells what we get, because a mask returns a line span together with the edit action that
produced it, so we can say an if-statement was inserted at line 14 rather than just that line 14 was
involved. The honest limit is the pruning rule: only lines we kept can be highlighted, and we should
report that coverage.

Second, we wrote that explanations will be created deterministically. They will not — the masks
start from a random initialisation. Reproducible under a fixed seed, yes; deterministic, no. And
the same paragraph goes on to propose measuring stability, which would be pointless if the first
claim were true. PGExplainer is the honest answer, and it turns that experiment from measuring a
problem into measuring a problem and offering a fix.

Third, we proposed a feature mask without saying what a feature is. Our nodes are around seven
hundred and eighty dimensions, of which thirteen are named and the rest are a language-model
embedding. Over ninety-five per cent of the mask would land on dimensions that mean nothing to
anyone. Named features individually, embedding collapsed to a single score.

And one thing the experimental plan was missing, which I have added. The explanation experiments
depend on the readout study exactly as the representation experiments do. If the model still reads
only the pull request node, code nodes cannot influence the decision, so the explainer will score
them at zero — faithfully and uselessly. We would not be able to tell that apart from the
interesting finding that code structure does not help. Same confound, same fix, and it needed
stating.

---

### Likely questions

| Question | Answer |
|---|---|
| "Why not just use attention weights? They're free." | They are shared across the whole graph, so they explain the model in general rather than this pull request — which is the reason the GNNExplainer paper found that baseline weak. And our model is GraphSAGE, so we would have to train a GAT variant and explain a different model. |
| "Isn't a post-hoc explanation just a story you tell afterwards?" | It is a measurable claim: remove what the explanation selected and the prediction should move; keep only that and it should hold. Both are quantified against a random mask of the same size. If it cannot beat random we report that. |
| "Why one mask per risk type instead of one for the PR?" | Because the outputs are independent sigmoids, not competing classes — a PR can carry two risk types, and a single mask would blend the reasons for both into one unreadable highlight. Also, the library has no multi-label mode, so per-type is the only configuration it accepts. Experiment D3 checks whether the per-type masks actually differ — if they do not, we report that the design bought nothing. |
| "Can you explain why it *didn't* flag something?" | Yes, mechanically — the same method finds the evidence for keeping an output low. We use it for error analysis but keep it out of the reviewer's report, because "here is why there is no security risk" invites someone to stop looking on the strength of an absence. |
| "How expensive is this?" | Roughly one to two hundred optimisation steps per predicted risk type per pull request, on a graph of tens to hundreds of nodes. We do not yet have the measured number — getting it is the smoke test, and it is now a reported cost in the experimental plan. |
| "What if the explanation points at the author rather than the code?" | Then we say so, and how prominently depends on whether there is also a code finding. If there is, the process evidence is context beside it. If there is not, it **is** the explanation, and the verdict is "process risk: allocate more review time", with no line number and no suggested fix because neither exists. Either way it never becomes a code finding, and the report states the process-versus-code split as a number. |
| "Can you validate the explanations at all?" | Partially. For pull requests that later proved defective and whose fix we traced, the files the fix touched are an approximate answer key. It is approximate — a fix may touch unrelated code — and it exists only for the failures, so we report it as evidence rather than as accuracy. |
| "What happens if the mask is never sparse?" | Then the abstain case is the common case and the report design changes — Layer 1 becomes rare. That is why the smoke test measures sparsity on the current model before we build any of the presentation layer. |
