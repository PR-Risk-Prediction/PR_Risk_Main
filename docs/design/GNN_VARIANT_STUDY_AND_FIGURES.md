# The missing GNN variant study, and two figures in mermaid

> Two things in one document.
>
> Part 1 answers whether our experimental plan contains anything like the GNN comparison in
> Xu et al., and says what to add if not.
>
> Part 2 gives mermaid source for the two figure placeholders, Figure 11 in Chapter 3 and
> Figure 13 in Chapter 4.
>
> Reference paper: *Defect Prediction With Semantics and Context Features of Codes Based on Graph
> Representation Learning* (Xu, Wang and Ai, IEEE Trans. Reliability 70(2), 2021).

---

## Contents

1. [Part 1: the GNN variant study](#part-1-the-gnn-variant-study)
   - [What Xu et al. actually ran](#what-xu-et-al-actually-ran)
   - [What our plan has](#what-our-plan-has)
   - [The catch: two of their five will not run in our model](#the-catch-two-of-their-five-will-not-run-in-our-model)
   - [The experiment to add](#the-experiment-to-add)
2. [Part 2: the two figures](#part-2-the-two-figures)
   - [Figure 11, class-conditional explanation](#figure-11-class-conditional-explanation)
   - [Figure 13, temporal and cross-repository splits](#figure-13-temporal-and-cross-repository-splits)

---

## Part 1: the GNN variant study

### Short answer

**No. Our experimental plan has no equivalent of their Q1.** It is a real gap, it is cheap to
close, and closing it also settles a question our own Chapter 3 leaves open.

### What Xu et al. actually ran

Their Q1 is stated as "Which GNN model achieves the best performance in our proposed approach?"
and it is run first, as a preliminary study, before anything else.

| Item | What they did |
|---|---|
| Models compared | GIN, GCN, SGC, GAT, SAGE |
| Held constant | Same structure for all five. Only the neighbourhood aggregation differs |
| Metrics | Accuracy, precision, recall, F1, AUC, plus training runtime |
| Repeats | Average over 50 train and test splits |
| Tuning | LR range test for the learning rate, then Bayesian search over layers, hidden size and dropout, 60 iterations |
| Also reported | Training loss convergence curves for all five |

Their result is worth reading carefully, because the headline is not "one model won".

All five reached above 0.75 on accuracy, F1 and AUC. GCN and SGC were the top two on most metrics.
GCN took the best F1 and SGC took the best AUC, with no significant gap between them. **They chose
SGC, and they chose it on cost.** SGC ran 25 per cent faster than GCN and converged to a lower
loss. The choice of aggregation moved cost much more than it moved accuracy.

That is the useful finding for us. It says the experiment is worth running, and it also says what
to expect from it.

### What our plan has

Chapter 4 varies several things. It does not vary the convolution.

| Our experiment | What it varies | Convolution type? |
|---|---|---|
| B1, readout study | Readout strategy, message-passing depth, pooling operation | No |
| C3, training design | Joint training, frozen encoder, risk head alone, cascade | No |
| C5, sensitivity | Loss weighting, thresholds, sibling PR count, depth | No |
| Section 6, infrastructure | Budgeted hyperparameter search, same budget for all variants | Not named |

The closest is B1, which grids over depth and pooling. Depth and pooling are not the same axis as
aggregation. Xu et al. found the aggregation choice mattered for runtime, and runtime is exactly
what B7 and Table 7 are meant to report.

The inherited model already exposes the choice. `HeteroGNN` builds either `SAGEConv` or `GATConv`
depending on a `conv_type` argument
([model_definition.py:72-87](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L72-L87)),
and the default is `"sage"` with mean aggregation
([model_config.py](../../HeterogeneousGraphBuilding/graph_training/model_config.py)). So one of the
two alternatives is a flag away and has apparently never been reported.

Mapping the paper's four questions onto ours, only Q1 is missing:

| Xu et al. | Our equivalent |
|---|---|
| Q1, which GNN performs best | **Nothing** |
| Q2, does it beat traditional ML on static features | C1, against the tabular baselines |
| Q3, does it beat the state of the art | C1, against the graph and language-model baselines |
| Q4, how effective is the code concept information | B2, B3 and B5, which ablate the structural features |

### The catch: two of their five will not run in our model

This is the part that stops the experiment from being a straight repeat, and it is worth stating in
the chapter rather than discovering during implementation.

Their graph is homogeneous. It is one annotated syntax tree with one kind of node and one kind of
edge. Ours is heterogeneous, so every convolution sits inside a `HeteroConv` and is handed a pair
of feature matrices, one for the source node type and one for the target. A convolution that
assumes source and target are the same set of nodes cannot be used.

Checked against the pinned `torch-geometric==2.7.0`:

| Model | Accepts a source and target pair | Usable in our model |
|---|---|---|
| GCN | No. `forward(self, x: Tensor, ...)`, asserts a square adjacency, uses `gcn_norm` | **No** |
| SGC | No. Same signature and the same `gcn_norm` constraint | **No** |
| GIN | Yes. `x: Union[Tensor, OptPairTensor]` | Yes |
| GAT | Yes | Yes, already implemented |
| SAGE | Yes | Yes, the current default |

PyG is explicit about it. `GCNConv` raises an error on tuple input and points the caller at
`SAGEConv` or `GraphConv` instead.

So **the paper's two best models are the two we cannot use**. That is not a problem, but it does
change what the experiment is. It becomes a comparison over the convolutions that work on
heterogeneous graphs, and the paper's result becomes context rather than something to reproduce.

It also affects one line in our own Chapter 3. Where the depth fallback is described as SGC-style
propagation, that has to mean propagation written out by hand for the syntax-node relation, which
is homogeneous, and not `SGConv` dropped into the layer dictionary.

The candidate set for us is therefore:

| Candidate | Why include it |
|---|---|
| SAGE, mean | The inherited default. The reference point |
| SAGE, max | One flag. Max aggregation suits "one bad file spoils the PR", which is plausibly how risk works |
| GAT | Already implemented and unreported. Attention weights also enable the attention explanation baseline in Section 4.4.8 |
| GraphConv | The convolution PyG itself recommends as the bipartite substitute for GCN. Closest available stand-in for the paper's best model |
| GIN | The one model from their five that transfers directly |

Five candidates, matching their count, three of which need no new code.

### The experiment to add

**Placement.** After E0 and before B1, in the preparatory group. Xu et al. ran their comparison
first for the same reason: everything later is reported on the winner, so the winner has to be
chosen before the later work starts. It sits after E0 because E0 fixes the inherited configuration,
and changing the convolution changes that configuration.

**Suggested text for a new Section 4.5.2, E1.**

> **E1, convolution and aggregation comparison**
>
> The inherited model uses one convolution throughout, chosen without a reported comparison, and
> the reference study this work builds on found that this choice affected training cost
> substantially more than it affected accuracy. Since cost is reported as a result in its own right
> under RQ2, and since every later experiment inherits whichever convolution is used here, the
> choice is settled once at the start rather than assumed.
>
> The comparison is restricted to convolutions that operate on a heterogeneous graph, which excludes
> two of the five models compared in the reference study. Those two require the source and target of
> an edge to be the same kind of node, which is not the case for any relation in this graph. The
> reference result is therefore reported as context and not as something reproduced.
>
> * **Compared:** Sampling and aggregation convolution under mean and under max aggregation, an
>   attention convolution, a weighted-sum convolution, and an isomorphism-network convolution. All
>   five keep the same layer count, hidden width, readout and training schedule, so that only the
>   aggregation differs.
> * **Measured by:** The binary prediction metrics from experiment E0, so the comparison is made
>   against a known reference point, together with training time per epoch, peak memory and
>   convergence behaviour. Each configuration is repeated over seeds and reported with a confidence
>   interval, since the differences are expected to be small.
> * **A positive result would be:** A configuration that matches the inherited one on prediction
>   while costing meaningfully less, or one that improves prediction enough to justify carrying a
>   different convolution through the remaining experiments. A result showing no difference between
>   any of them is equally useful, because it removes a free parameter from every later comparison
>   and lets the inherited setting be kept on the record rather than by default.

**Two design points to state with it.**

The first concerns the interaction with B1. Convolution type and readout are not independent, so
running one at a fixed setting of the other is a greedy search that could miss a good pair. Running
the full grid is wasteful, since it multiplies two studies together. The compromise is to run E1
under the inherited readout, which is the reproduction setting and therefore the interpretable one,
then carry the best two configurations into B1's readout grid rather than only the best one. That
should be said explicitly, because a greedy search presented as an exhaustive one is a fair thing
for a reviewer to object to.

The second concerns what E1 is measured on. It runs on the binary task, not the risk-type task,
because at that point in the programme the risk-type labels do not exist yet in quantity. That is
also why it belongs in the preparatory group. The assumption being made is that a convolution good
for the binary task is good for the risk-type task, which is an assumption and should be recorded
as one. Experiment C5 can revisit it cheaply once the risk head exists, by re-running the top two
configurations.

**Small consequential edits elsewhere.**

| Where | What |
|---|---|
| Section 4.1, ordering constraints | Add E1 to the preparatory ordering. It runs after E0 and before B1 |
| Section 4.5 summary table | Add E1 to the preparatory row, which becomes "E0, E1" |
| Section 4.4.8, explanation baselines | The attention baseline currently needs a separately trained attention model. If E1 selects the attention convolution, that confound disappears. If it does not, E1 has at least produced the trained attention model that the baseline needs, so the cost is already paid |
| Section 3.5, Table 7 | No change needed. Training time per epoch and peak memory are already listed and are the measures E1 reports |

---

## Part 2: the two figures

Both blocks below are complete mermaid source. Paste into any mermaid renderer, export as an image,
and place it where the placeholder currently sits.

### Figure 11, class-conditional explanation

Placeholder text being replaced:

> [ FIGURE PLACEHOLDER, for a single pull request, one mask is learned per predicted risk type; each
> highlights a different part of the same graph and resolves to different files and methods. ]

The figure has to show three things at once: that there is one graph and not several, that each
predicted risk type gets its own mask over that same graph, and that the two masks select different
elements and therefore resolve to different code.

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

**Caption to keep:**

> *Figure 11: Class-conditional explanation. Each predicted risk type receives its own mask over the
> same graph. The two masks select different nodes, so the same pull request produces two separate
> and differently located explanations. No mask is learned for a risk type the model did not
> predict.*

**Points the figure is making**, worth one sentence each in the surrounding text if they are not
already there:

- There is one graph, one encoder and one forward pass. Only the masks are per risk type.
- The two masks land on different commits, files and methods. That is the claim experiment D3
  tests, and if it turned out false the class-conditional design would have bought nothing.
- Risk types below threshold get no mask. Explaining a verdict the model did not give costs the
  same as explaining one it did.
- The colouring inside the graph shows which mask retained which node. A node retained by both masks
  is possible, and overlap is measured rather than assumed to be zero, which is what D3 reports.
- **GNNExplainer is named in the figure**, with the two penalties that make its output readable.
  Without the size penalty the trivial answer "keep everything" wins. Without the discreteness
  penalty every knob settles near a half and nothing can be thresholded.
- Each output box carries a **location and a property**, because a mask selects both. See
  [EXPLAINABILITY.md, Appendix A](EXPLAINABILITY.md#what-one-mask-actually-contains) for where the
  property half comes from. Masks are now the evaluation baseline, not the explanation.
- File and method names are placeholders. The risk type names are the real four, because which
  types were predicted and which were not is part of what the figure is showing.

If a simpler version is wanted for a slide, the block below drops the graph interior and keeps only
the fan-out.

```mermaid
graph LR
    G[("PR graph")] --> M["encoder<br/>+ risk head"]
    M --> R1["Performance"]
    M --> R2["Maintainability"]
    R1 --> K1["mask"] --> E1["File1.java<br/>method1()<br/>loop added"]
    R2 --> K2["mask"] --> E2["File2.java<br/>method3()<br/>method grew"]

    classDef a fill:#e8f0fe,stroke:#4a76c7
    classDef b fill:#eaf7ea,stroke:#6aa84f
    class R1,K1,E1 a
    class R2,K2,E2 b
```

---

### Figure 13, temporal and cross-repository splits

Placeholder text being replaced:

> [ FIGURE PLACEHOLDER: diagram comparing temporal split vs. Cross-repository split, with temporal
> showing intra-project splitting and cross-repository showing some projects held out. ]

The figure has to make one contrast clear: the temporal split cuts along time and keeps every
project on both sides, while the cross-repository split cuts along projects and keeps every point
in time on both sides.

```mermaid
graph TB
    subgraph TEMPORAL["TEMPORAL SPLIT: cut along time, every project on both sides"]
        direction LR
        T1["<b>Train</b><br/>earliest PRs<br/>all 8 projects"]
        T2["<b>Validation</b><br/>next PRs<br/>all 8 projects"]
        T3["<b>Test</b><br/>latest PRs<br/>all 8 projects"]
        T1 -->|"time"| T2 -->|"time"| T3
    end

    subgraph CROSSREPO["CROSS-REPOSITORY SPLIT: cut along projects, full time range on both sides"]
        direction LR
        C1["<b>Train and validate</b><br/>Kafka, Camel, Flink<br/>Hadoop, HBase, Beam<br/>full time range"]
        C2["<b>Test</b><br/>WildFly, Hibernate<br/>never seen in training<br/>full time range"]
        C1 -.->|"no overlap"| C2
    end

    T3 --> Q1["<b>Asks:</b> can it predict the future<br/>from the past, in projects it knows?"]
    C2 --> Q2["<b>Asks:</b> does anything learned transfer<br/>to a codebase it has never seen?"]

    Q1 --> W1["Mirrors real deployment.<br/>A random split would let the model<br/>learn from PRs merged after the ones<br/>it is tested on."]
    Q2 --> W2["The harder setting, and the one<br/>where the earlier work found its<br/>clearest advantage for the graph model."]

    classDef temp fill:#e8f0fe,stroke:#4a76c7,color:#000
    classDef cross fill:#fdf0e6,stroke:#d9822b,color:#000
    classDef note fill:#f7f7f7,stroke:#aaa,color:#333

    class T1,T2,T3,Q1 temp
    class C1,C2,Q2 cross
    class W1,W2 note
```

**Caption to keep:**

> *Figure 13: Temporal and cross-repository split designs. The temporal split divides pull requests
> by creation date and keeps every project on both sides. The cross-repository split holds entire
> projects out of training. Every experiment reports under both unless stated otherwise.*

If the two panels are wanted as separate figures, or if the combined one comes out too wide, the
two blocks below split them.

```mermaid
graph LR
    subgraph P1["Project pool: all 8 projects, ordered by PR creation date"]
        direction LR
        A["<b>Train</b><br/>earliest"] -->|"time"| B["<b>Val</b>"] -->|"time"| C["<b>Test</b><br/>latest"]
    end
    classDef t fill:#e8f0fe,stroke:#4a76c7,color:#000
    class A,B,C t
```

```mermaid
graph LR
    K["Kafka"] --> TR["<b>Train + validate</b>"]
    CA["Camel"] --> TR
    FL["Flink"] --> TR
    HA["Hadoop"] --> TR
    HB["HBase"] --> TR
    BE["Beam"] --> TR
    WF["WildFly"] --> TE["<b>Test</b><br/>held out entirely"]
    HI["Hibernate"] --> TE

    classDef tr fill:#e8f0fe,stroke:#4a76c7,color:#000
    classDef te fill:#fdf0e6,stroke:#d9822b,color:#000
    class TR tr
    class TE te
```

**One accuracy check before publishing the figure.** The project names and the six-plus-two division
above are taken from the eight projects in PRismBench. The actual held-out choice is a decision
Chapter 4 has not yet recorded. If a different division is used, or if the split is rotated so that
every project is held out in turn, the figure and the caption should say so, since which projects
are held out affects how the cross-repository result reads.

---

## Where these go

| Item | Destination |
|---|---|
| E1 experiment text | Chapter 4, new Section 4.5.2, after E0 |
| E1 ordering and summary table entries | Chapter 4, Sections 4.1 and 4.5 |
| Note on the two unusable convolutions | Chapter 4 inside E1, and one line in Chapter 3 Section 7 where the depth fallback is described |
| Figure 11 mermaid | Chapter 3, Section 9.4, replacing the placeholder |
| Figure 13 mermaid | Chapter 4, Section 2.4, replacing the placeholder |
