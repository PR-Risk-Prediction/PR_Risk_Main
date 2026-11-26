# Explaining the Risk Predictions with Actionable Counterfactuals

> How a flagged pull request gets an explanation that a developer can act on: what small change to
> the code would make the model stop flagging it, checked by actually making the change and scoring
> it again, and what the reviewer should do when no such change exists.
>
> Prerequisites: [GNN_ARCHITECTURE.md](../inherited/GNN_ARCHITECTURE.md) for what the current model does, and
> [EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md) for the model this document explains.
>
> **Rewritten 2026-10-05 after a requirement change.** Explanations must now be **actionable
> counterfactuals**. The earlier version of this document designed factual explanations, meaning
> masks over the graph that show what the model relied on, and it forbade any wording that
> suggested a change. That design is summarised in
> [Appendix A](#appendix-a-what-changed-from-the-factual-design), where GNNExplainer survives as an
> evaluation baseline. Its supervisor presentation is kept unchanged in
> [Appendix C](#appendix-c-supervisor-presentation-of-september-2026-superseded).
>
> Main references: Karimi, Schölkopf and Valera, *Algorithmic Recourse: from Counterfactual
> Explanations to Interventions* (FAccT 2021). Cito, Dillig, Murali and Chandra, *Counterfactual
> Explanations for Models of Code* (ICSE-SEIP 2022). Chu et al., *Graph Neural Networks for
> Vulnerability Detection: A Counterfactual Explanation* (ISSTA 2024). Lucic et al.,
> *CF-GNNExplainer* (AISTATS 2022). Tan et al., *CF²* (WWW 2022).

---

## Contents

- [In one page](#in-one-page)
1. [What we are asking for](#1-what-we-are-asking-for)
2. [Where the explanation attaches](#2-where-the-explanation-attaches)
   - [When in the schedule this happens](#when-in-the-schedule-this-happens)
   - [The cost does not inherit the loop's shortcut](#the-cost-does-not-inherit-the-loops-shortcut)
3. [What a counterfactual can and cannot claim](#3-what-a-counterfactual-can-and-cannot-claim)
4. [Why edits happen in source, never in the graph](#4-why-edits-happen-in-source-never-in-the-graph)
   - [The incremental rebuild](#the-incremental-rebuild)
5. [How candidates are made](#5-how-candidates-are-made)
   - [The code model](#the-code-model)
6. [The edit policy and the feature provenance registry](#6-the-edit-policy-and-the-feature-provenance-registry)
7. [Targets](#7-targets)
8. [The search](#8-the-search)
9. [Four questions, one engine](#9-four-questions-one-engine)
10. [What a counterfactual resolves to](#10-what-a-counterfactual-resolves-to)
11. [Is the model listening to code?](#11-is-the-model-listening-to-code)
    - [D0, the go or no-go](#d0-the-go-or-no-go)
    - [Better evidence for the labels](#better-evidence-for-the-labels)
12. [Presenting it](#12-presenting-it)
    - [The explanation object](#the-explanation-object)
    - [Language rules](#language-rules)
    - [The templates](#the-templates)
    - [Two worked examples](#two-worked-examples)
13. [Evaluation](#13-evaluation)
14. [A staged plan](#14-a-staged-plan)
15. [The honest difficulties](#15-the-honest-difficulties)
- [Appendix A: What changed from the factual design](#appendix-a-what-changed-from-the-factual-design)
- [Appendix B: Corrections to the proposal](#appendix-b-corrections-to-the-proposal)
- [Appendix C: Supervisor presentation of September 2026 (superseded)](#appendix-c-supervisor-presentation-of-september-2026-superseded)

---

## In one page

Read this first. The rest of the document is the detail behind it.

**What we produce.** For each verdict the model gives on a pull request, up to three
**counterfactuals**. Each one is a small edit to the pull request's own code, shown as a diff, with
the verdict before and after. For example: *"If the null check removed from `method1()` were kept,
the model would no longer flag Bug (High to Low). Behaviour not tested."* When no such edit exists
within the search budget, the report says where the concern is concentrated instead, and why.

**How.** We never edit the graph. We edit the **source** of the pull request, rebuild the graph from
the edited source through our own pipeline, and score it with the frozen model. An edit counts only
if the rebuilt graph actually changes the verdict. Four kinds of edit are allowed: remove code the
pull request added, restore code it removed, change one token, and add one short statement.

**Where candidates come from.** Most need no model at all. Removals and restorations come from the
edit script the AST pipeline already stores. Operator and literal swaps are enumerated. Only
identifier swaps and new statements come from a small code model, which is given the surrounding
code and nothing else, and is never asked to fix anything.

**Four questions, asked every time.** The same engine answers four questions, each with a different
set of things it may change:

| Question | May change | Who it is for |
|---|---|---|
| Code | the code, in the four ways above | the author: what change would clear the flag |
| Fixed context | the author's history and similar past PRs, replaced by typical ones | the reviewer: is the concern about context rather than code |
| Practices | splitting the PR, adding tests | both: would working differently lower the concern |
| Cosmetic | title and description wording | both: is the prediction fragile |

**When.** After all three training phases finish, on the Phase-C model. The machinery is built and
tested much earlier. See [Section 2](#when-in-the-schedule-this-happens).

**The boundary.** A counterfactual is a statement about **the model**: this edit changes what the
model predicts. It is not a tested fix, and the report says so on every counterfactual. The model
may also turn out not to respond to code at all, so a precondition experiment, **D0**, tests that
before any repair wording is allowed ([Section 11](#d0-the-go-or-no-go)).

| Question | Short answer |
|---|---|
| Does this need model changes? | No. The model is frozen. The engine edits code, rebuilds, and calls the model |
| Does it edit the graph? | No. Every edit is made in source, so every candidate is a real, parseable program and every derived feature stays consistent ([Section 4](#4-why-edits-happen-in-source-never-in-the-graph)) |
| Can it suggest adding code? | Yes. Restoring code the PR removed, and one new statement from the code model ([Section 5](#5-how-candidates-are-made)) |
| Is it deterministic? | Yes, by design. The same PR always gives the same counterfactuals (rule R8) |
| Does it ever talk about the author? | Only as context, phrased as a property of the change, never as "if the author were different" ([Section 9](#9-four-questions-one-engine)) |
| Does an LLM write the report? | No. Fixed templates. The code model proposes candidate code and never writes prose ([Section 12](#12-presenting-it)) |
| What blocks it today? | Identity carry-through in the loader, the incremental rebuild, and D0 ([Section 14](#14-a-staged-plan)) |

**The six decisions this design rests on**, taken on 2026-10-05:

| | Decision |
|---|---|
| 1 | **Context is split three ways.** Fixed context is explained factually and drives a reviewer action, allocate more review time. Changeable practices get counterfactuals. Cosmetic features are never suggested; if they alone flip a verdict, the prediction is flagged as fragile |
| 2 | **Edits are revert, replace and infill.** Remove added code, restore removed code, change a token, insert a short statement. Templates and LLM-proposed patches are later options, not version one |
| 3 | **The AST stays, with our own dependence edges as an option.** `flows_to` and `controls` between statement nodes, built from the tree-sitter tree, tested as an ablation arm ([EXTENDING_THE_GNN.md §5.4.4](EXTENDING_THE_GNN.md#544-dependence-edges-and-why-the-ast-stays)) |
| 4 | **One engine, four constrained questions.** All four run for every flagged target. GNNExplainer leaves the report and stays only as an evaluation baseline |
| 5 | **Fix evidence for the labels.** Annotators and the oracle are shown the lines a later fix changed. Static-analysis reports are a baseline, never label evidence ([Section 11](#better-evidence-for-the-labels)) |
| 6 | **The code model gets code only, no prompt.** A small fill-in-the-middle model writes one identifier or one statement into a gap ([Section 5](#the-code-model)) |

---

## 1. What we are asking for

The model gives two kinds of verdict on one pull request. The coarse head says how much concern the
change warrants. The risk head gives four independent verdicts: bug, security, performance and
maintainability risk. Any number of them may fire at once.

A verdict on its own is close to useless at the point of review. The earlier version of this
document answered the reviewer's first question:

> **Which part of this change made you say that?**

That is a factual question, and a mask over the graph answers it. The requirement is now a
different question, asked by the author as much as by the reviewer:

> **What would have to change for you not to say that?**

That is a counterfactual question. It has a precise shape, and every design decision below follows
from it.

**It is per verdict, not per pull request.** If the model says *performance* and *maintainability*,
those are two different claims, possibly about two different parts of the change. Each predicted
risk type gets its own counterfactuals, and so does the coarse head.

**It must be something a person can do.** A counterfactual that says "if feature 412 of the
embedding were lower" is useless. So is "if the author had more experience". An edit counts only if
a developer could make it in their editor, and only if it is expressed in the code they wrote.

**It must be small and nearby.** A counterfactual that rewrites half the pull request explains
nothing. The search looks for the fewest edits, kept close together, because developers find
spread-out edits confusing (Cito et al.'s formative study).

**It is about the model, not about the world.** This distinction runs through the whole document:

| | What it means | Legitimate phrasing |
|---|---|---|
| **Counterfactual** *(what we produce)* | A small change after which the trained model gives a different verdict | "If the null check were kept, the model would no longer flag Bug" |
| **Repair** *(what we cannot produce)* | A change that removes a real defect | "Keeping the null check fixes the bug" |

The two coincide only when the model has learned something true about defects. Whether it has is
an empirical question, and D0 measures it ([Section 11](#d0-the-go-or-no-go)).

**There are two audiences, and they act differently.**

| Reader | Their question | What helps them |
|---|---|---|
| **Author** | What can I change so this stops being flagged? | A code counterfactual, shown as a diff, or practice advice such as splitting the PR |
| **Reviewer** | Where should I look, and how much time should I give this? | Where the concern is concentrated, and whether the concern rests on the code or on context |

The author can act on the code. Nobody can act on an author's history, so context is never turned
into advice. It is reported as a fact and turned into a reviewer action instead: allocate more
review time.

---

## 2. Where the explanation attaches

The extended model is a shared encoder with two heads
([EXTENDING_THE_GNN.md §6](EXTENDING_THE_GNN.md#6-labels-and-active-learning--the-objection-that-decides-it)).
The counterfactual engine sits outside the model. It edits source, calls the graph pipeline and the
model as fixed functions, and checks the result.

```mermaid
graph TB
    SRC[("PR source<br/>base and head versions")]
    EDIT["candidate edit<br/>on the head version"]
    BUILD["rebuild one file<br/>parse, diff, prune,<br/>method and file features"]
    G[("edited PR graph")]
    ENC["shared encoder<br/>FROZEN"]
    HB["coarse head"]
    HR["risk head<br/>4 sigmoids"]
    CHK{"target met?<br/>no other type fires?"}

    SRC --> EDIT --> BUILD --> G --> ENC
    ENC --> HB --> CHK
    ENC --> HR --> CHK

    subgraph ENG["COUNTERFACTUAL ENGINE, no weights of its own"]
      GEN["make candidates<br/>edit script, enumeration,<br/>code model"]
      SEARCH["search<br/>tiers, beam, pruning"]
      Q["four queries<br/>code, context,<br/>practices, cosmetic"]
    end

    GEN --> EDIT
    CHK -->|"score"| SEARCH
    SEARCH -->|"next candidate"| GEN
    Q --> SEARCH
    SEARCH --> OBJ[("explanation object<br/>JSON, the contract")]
    OBJ --> REN["render<br/>templates, diff previews"] --> REP["report"]
    OBJ --> SAR["SARIF"] --> GH["GitHub annotations"]

    style ENG fill:#fff4e6,stroke:#d9822b
    style OBJ fill:#c5cae9,stroke:#3949ab
```

Three consequences follow.

**The model is frozen.** The engine never trains anything. Explaining a pull request does not change
what the model predicts about any other.

**Every candidate is scored, not estimated.** A candidate edit is rebuilt into a real graph and run
through the real model. There is no surrogate, no gradient through a relaxed mask, and no
threshold that turns a soft mask into a discrete answer.

**The quality of the explanation depends on the readout.** If code nodes cannot reach the
classifier, no code edit can change the verdict, and the engine will correctly find nothing. See
[Section 11](#11-is-the-model-listening-to-code).

### When in the schedule this happens

**Explanation comes after all three training phases finish.** The machinery is built long before
that.

```mermaid
graph LR
    A["<b>Phase A</b><br/>pre-train encoder<br/>+ coarse head"]
    B["<b>Phase B</b><br/>annotation loop<br/>encoder FROZEN<br/>risk head retrained<br/>each round"]
    C["<b>Phase C</b><br/>joint fine-tune<br/>everything unfrozen<br/>ONCE"]
    X["<b>EXPLAIN</b><br/>counterfactuals per PR<br/>per flagged verdict"]
    R["reviewer report<br/>+ Group D results"]

    A --> B --> C --> X --> R

    SMOKE["smoke tests on the<br/>current binary model<br/>runnable early"]
    SMOKE -.->|"de-risks"| X

    classDef train fill:#d1c4e9,stroke:#4527a0,color:#000
    classDef expl fill:#fff4e6,stroke:#d9822b,color:#000
    classDef early fill:#e8f0fe,stroke:#4a76c7,color:#000
    class A,B,C train
    class X,R expl
    class SMOKE early
```

**Why not during the loop.** The Phase-B risk heads sit on an encoder optimised for the coarse task
and then held fixed. They are intermediate artefacts, and explaining one would describe a model
nobody ships. Every number reported in Group D belongs to the Phase-C model.

**But the code is not blocked until then.** The engine needs a trained model, the stored graphs, and
the AST pipeline. It does not care which model. The incremental rebuild, the reproduce-the-original
test and a smoke version of D0 can all run against the current binary model. That is stages 0 to 3
of [the staged plan](#14-a-staged-plan).

**One narrow exception.** Running the engine on a Phase-B model is legitimate for debugging the
loop. Those results are a development tool. They are not reported.

### The cost does not inherit the loop's shortcut

The annotation loop is cheap because the encoder is frozen, so every pull request's embedding is
computed once and cached, and each round only runs a small head over stored vectors
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#every-arrow-and-what-travels-on-it)).

**The counterfactual engine cannot use that cache.** The cache holds one vector per pull request for
the unedited graph. Every candidate is a different graph, so every evaluation is a rebuild of one
file plus a full encoder pass over the edited graph.

**A rough figure for the rebuild.** The corpus run built 147,817 Kafka file versions in 188.7
minutes, about 0.08 seconds per file version including `lizard`
([AST_CORPUS_MEASUREMENT.md](../impl/AST/AST_CORPUS_MEASUREMENT.md)). Rebuilding one edited file means
two versions, so the rebuild is on the order of 0.15 seconds on average, before the forward pass.
Large files cost much more. This is an average from a batch run, not a measured per-candidate cost,
and D7 measures the real one.

**The budget is per target.** A target is one flagged verdict: the coarse head, or one predicted risk
type. Each target gets at most 300 evaluations and 120 seconds for the code query. These are
placeholders until D7 has measured the cost. The other three queries add about 25 to 30 forward
passes per target. So a PR with one predicted risk type costs two targets, because the coarse head
is always explained as well.

**The old cost is now the baseline's cost.** GNNExplainer needs on the order of 150 optimisation
steps per mask, each a full encoder pass. That cost now applies only to the evaluation baseline in
[Appendix A](#appendix-a-what-changed-from-the-factual-design).

---

## 3. What a counterfactual can and cannot claim

A counterfactual explanation names a small change to the input after which the model gives a
different output. Three properties decide whether one is worth showing, and only the first is
guaranteed by construction.

| Property | Meaning | How we get it |
|---|---|---|
| **Validity** | The edited input really changes the model's verdict | Guaranteed. Every candidate is rebuilt and scored by the real model |
| **Plausibility** | The edited code looks like code a developer would write | Encouraged, not guaranteed. Candidates come from the PR's own history, from small enumerated swaps, or from a code model's most likely completions, and must pass the edit policy |
| **Realisability** | The change can actually be made, and every consequence of it is accounted for | By design. The edit is made in source, and everything derived from that source is recomputed |

**A counterfactual is not an adversarial example.** Both are small changes that flip a model. Cito
et al. separate them by naturalness. An adversarial example is unnatural input that exposes a
weakness. A counterfactual is natural input that shows what the decision depends on. Their finding
is worth keeping: when the only counterfactuals the search can find are nonsensical, that is a
strong hint that the prediction itself is unreliable. Our cosmetic query turns that hint into a
fragility flag.

**It is recourse with respect to the model, not the world.** Karimi et al. distinguish where a
counterfactual says to get to from the action that gets there. An action is an intervention, and
its downstream effects must be recomputed through the causal model of the system. In our case the
causal model from source to graph features is our own deterministic pipeline, so we can do that
exactly: edit the source and recompute everything. What is not modelled is the link from code to
real defects. So every counterfactual is valid for the model, and none is a verified repair.

**What we can claim, and what we cannot.**

| We can say | We cannot say |
|---|---|
| "If this line were kept, the model would no longer flag Bug" | "Keeping this line fixes the bug" |
| "The Bug concern centres on these added lines" | "These lines are buggy" |
| "The concern rests largely on context. Allocate more review time" | "If the author were more experienced, there would be no risk" |
| "Wording alone changes this prediction" | "This prediction is wrong" |

The language rules in [Section 12](#language-rules) turn this table into checkable rules.

**The search finds some counterfactuals, not all of them.** Many different edits can flip the same
verdict. We report at most three, chosen to be small, close together and different from each other,
and the report says that others may exist.

---

## 4. Why edits happen in source, never in the graph

The graph counterfactual methods in the literature edit the graph directly.

| Method | What it perturbs | Task |
|---|---|---|
| CF-GNNExplainer (Lucic et al., AISTATS 2022) | deletes edges | node classification, synthetic benchmarks |
| CFExplainer (Chu et al., ISSTA 2024) | an edge mask on a program dependence graph of one C function | graph classification, vulnerabilities |
| CF² (Tan et al., WWW 2022) | an edge mask **and** a node-feature mask | graph and node classification |
| CF-HGExplainer (Qiang et al., 2023) | nodes and edges of a heterogeneous graph | graph classification |

So it is not true that graph counterfactuals never touch node features. CF² masks them, and
CF-HGExplainer perturbs nodes on heterogeneous graphs. What none of them handles is the problem we
actually have: **almost every code feature in our graph is derived from the source**, and derived
features cannot be changed one at a time without becoming inconsistent.

Take one edit, restoring a removed `if` statement, and follow what it changes:

| Derived quantity | Recomputed by | What happens |
|---|---|---|
| The parse of the edited file | `parse.JavaParser.parse` | one new statement subtree |
| The edit script against the merge base | `diff.diff_trees` | the restored statement now matches the base, so its `deleted` nodes disappear |
| The retained `ast` nodes | `prune.prune_file` | fewer nodes in that method |
| The `method` measurements | `nodes.build_file_nodes`, with `lizard` | cyclomatic complexity and nloc change |
| The `file` node's additions and deletions | a line diff of the edited file against the base | both change |
| The PR's `src_churn` and `total_churn` | recomputed from the files | both change |
| Normalisation | the fixed training statistics | applied as in training |

Masking a feature to zero, as CF² does, changes one row of this table and leaves the rest
contradicting it. Editing the source changes all of them together, and correctly.

**The reasons, in order of weight.**

1. **It is the correct intervention.** An action's downstream effects must be recomputed through
   the causal model (Karimi et al.). Our pipeline is the exact model from source to every feature,
   so rebuilding is the intervention, and editing a feature tensor is not.
2. **It allows additions.** No graph deletion can express "add a null check". A source insertion
   can. A real fix is often an addition, so a method that can only delete cannot express it.
3. **Every candidate is a real program.** It parses, and the graph it produces is one our pipeline
   would produce. There is no relaxed mask to threshold, and no discretised graph that might not
   correspond to any code.
4. **Node changes have the leverage here.** Under the per-type readout every node feeds the
   classifier directly, and SAGE's root term keeps a node's own features in play even when its edges
   are cut ([Section 11](#11-is-the-model-listening-to-code)). So deleting edges moves our model
   little, and changing what the nodes carry moves it more. This is to be measured, not assumed.

Graph masks are not thrown away. A CFExplainer-style edge mask and a CF²-style joint mask stay as
**baselines** in the evaluation, labelled as masking diagnostics rather than explanations.

### The incremental rebuild

Only the edited file changes, so only that file is rebuilt.

```mermaid
graph LR
    BASE[("base bytes<br/>merge base")]
    HEAD[("head bytes<br/>after the edit")]
    P["parse both"]
    D["diff the trees"]
    PR["prune"]
    N["method and ast nodes<br/>+ lizard"]
    F["file features<br/>additions, deletions"]
    C["PR churn features"]
    S["splice into the stored<br/>HeteroData, replace that<br/>file's nodes and edges"]
    NORM["normalise with the<br/>training statistics"]
    FWD["one forward pass"]

    BASE --> P
    HEAD --> P --> D --> PR --> N --> S
    D --> F --> S
    F --> C --> S
    S --> NORM --> FWD

    classDef io fill:#c5cae9,stroke:#3949ab,color:#000
    classDef step fill:#fff9c4,stroke:#f9a825,color:#000
    class BASE,HEAD io
    class P,D,PR,N,F,C,S,NORM,FWD step
```

The pipeline functions are reused as pure functions on bytes: `parse.JavaParser.parse`,
`diff.diff_trees`, `prune.prune_file` and `nodes.build_file_nodes` in
[ast_pipeline](../../HeterogeneousGraphBuilding/ast_pipeline/). There is no second implementation of
any step, because a second implementation would drift.

Three rules keep the rebuild honest.

- **Only the final state is edited.** The edit is applied to the PR's head version of the file.
  Commit nodes, author nodes and sibling PRs are held exactly as they were. This is an
  approximation: a real change would land in some commit and change that commit's numbers. It is
  stated wherever per-commit features matter.
- **The diff is the one the collector used.** File additions and deletions are recomputed with
  git's line diff, which is what produced the stored numbers in the first place.
- **The first test is the null edit.** Rebuilding the unedited source must reproduce the stored
  graph and the stored score exactly. If it does not, every counterfactual built on the rebuild is
  wrong, so this test comes before anything else (stage 1).

---

## 5. How candidates are made

### The unit is a statement

An edit unit is a statement: a node of tree-sitter's `statement` supertype (expression statement,
local variable declaration, `if`, `for`, `while`, `do`, `try`, `return`, `throw`, `switch`,
`synchronized`, `assert`, `break`, `continue`, `yield`, labelled statement), or a field declaration.
Changes inside an expression are reached through the statement that contains them, because removing
half an expression does not parse.

The units come from the edit script the AST pipeline already stores. Every retained node has an edit
action (`inserted`, `deleted`, `updated`, `moved` or `unchanged`) and a span on each side that it
exists on, in lines and bytes
([nodes.py](../../HeterogeneousGraphBuilding/ast_pipeline/nodes.py)). That is all the information
needed to undo or redo a change.

### Six sources of candidates

The four kinds of edit come from six sources. The first three need no generation at all.

| Kind | Where candidates come from | How a candidate is applied | Extra filters, beyond the edit policy | How many |
|---|---|---|---|---|
| **1 Remove added code** | the edit script: the largest `inserted` subtrees whose root is a statement | delete the statement's head-side span | removes no declaration that is still used later in the method; never a whole added method or class | one per inserted statement in a changed method |
| **2 Restore removed code** | the edit script: the largest `deleted` subtrees whose root is a statement, read from the base side | insert its base-side text after the head-side counterpart of its nearest mapped left sibling, or first in its mapped parent block | every identifier it uses still occurs in the head file; it declares nothing already declared in that block | one per deleted statement |
| **3a Revert a changed expression** | the edit script: `updated` nodes inside a mapped statement | replace the statement's head-side text with its base-side text | as kind 2 | one per updated statement |
| **3b Swap an operator or literal** | enumerated, no model | substitute in place, within the same category only | only inside changed statements of the top 3 methods | at most 6 per position |
| **3c Swap an identifier** | the code model fills a gap the size of one identifier | substitute at that one site | the new name already occurs in the file; a whole-file rename is a cosmetic probe, never a repair | top 5 per position, in changed statements of the top 3 methods |
| **4 Add one statement** | the code model fills an empty gap at an anchor | insert at the anchor | one statement, at most 3 lines; not a copy of a neighbouring statement | top 5 per anchor, at most 5 anchors per method, top 3 methods |

Kind 2 always has a place to go. A deleted node's parent survived the change, so it is mapped, and
the pruner already hangs every deleted fragment beneath its mapped ancestors
([prune.py](../../HeterogeneousGraphBuilding/ast_pipeline/prune.py#L398-L405)).

**The swaps in 3b.**

| Category | Alternatives tried |
|---|---|
| Relational operator | `<` `<=` `>` `>=` `==` `!=` |
| Logical connector | `&&` and `\|\|` |
| Negation | add or remove a `!` on a condition |
| Arithmetic operator | `+` `-` `*` `/` `%` |
| Integer literal | n plus or minus 1, and 0 |
| Other literals | `null`, `true` and `false` where the position allows them |

**Why 3b is enumerated rather than generated.** These are the classic mutation operators. Offutt et
al. (TOSEM 1996) found five of Mothra's 22 operators sufficient. A test suite's ability to detect
mutants correlates with its ability to detect real faults (Just et al., FSE 2014). Mutation has also
been used directly to propose fixes (Debroy and Wong, ICST 2010). An enumeration over a handful of
operators is complete, deterministic and needs no model.

**Anchors for kind 4.** A new statement is tried only at three kinds of position:

- just before a changed statement that dereferences or calls something (a guard position);
- just after a changed declaration or assignment (a validation position);
- at the method's first statement (a precondition position).

If the dependence edges of Decision 3 are built, anchors can follow data dependence instead.
Version one uses these syntactic positions.

**Why "remove added code" ranks last.** "Remove what you added" usually means "do not make the
change". So a counterfactual made only of removals is shown as **localisation**: "the concern
centres on these added lines". It is not shown as a repair direction. This was the original worry
behind Decision 2: a real fix is often an addition, and a method that can only remove things cannot
suggest one.

**What is never edited.** Moved code (about 1.6 percent of edit actions in the provisional corpus
measurement) is not revertible in version one. Test files are not edited by the code query; adding
tests belongs to the practices query. Files outside the pull request are never touched.

### The code model

Kinds 3c and 4 are the only ones that need a model. It is a small open code model trained to fill
in the middle of code. **It is a language model, but it is not a fix generator.**

**It never rewrites the method.** It writes only the contents of one small gap: one identifier, or
one new statement. Everything else in the file stays exactly as it was. The generated text is pasted
into the gap, and the file is rebuilt and re-scored like any other candidate.

**How it learned to do this.** During its training, a random chunk of each file was cut out and
moved to the end, so the model learned to write a missing chunk from the code around it (Bavarian
et al., 2022, *Efficient Training of Language Models to Fill in the Middle*).

**It is never told about risk, and never asked to fix anything.** Its input is the code before and
after the gap, and nothing else. It proposes what code would naturally go there. Our frozen GNN then
decides, through the rebuild, whether a proposal clears the flag. The code model supplies
plausibility. The model being explained supplies the verdict.

**The input.** There is no instruction prompt. For Qwen2.5-Coder the input is

```
<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>
```

and the model writes the middle.

| Part | Contents |
|---|---|
| Prefix | the file's package line, imports, class header and field declarations, then the enclosing method from its start up to the gap; trimmed from the top to fit about 2,000 tokens |
| Suffix | from the gap to the end of the enclosing method, about 500 tokens |
| Stop rule | the end of one statement (a `;` or a closing `}` at the gap's own nesting level), or 64 new tokens; an unfinished statement is discarded. For an identifier gap, the first character that cannot be part of a name |
| Decoding | beam search with 5 beams and no sampling, so the same input always gives the same five candidates |

**An example**, written for illustration rather than taken from Kafka:

```
<|fim_prefix|>package org.example.net;
import java.io.IOException;
import java.nio.channels.SocketChannel;
public class Connection {
    private SocketChannel channel;
    public void close() throws IOException {
        <|fim_suffix|>
        channel.close();
    }
}<|fim_middle|>
```

The model writes only the gap, for example `if (channel == null) return;` or
`if (!channel.isOpen()) return;`. Each proposal is checked against the edit policy, pasted in,
rebuilt and scored.

**The default model** is Qwen2.5-Coder-1.5B, the base model rather than the instruction-tuned one.
It has 1.54 billion parameters, is licensed Apache-2.0, and was trained with fill-in-the-middle
([Qwen2.5-Coder technical report](https://arxiv.org/abs/2409.12186)). It runs on the department
GPU through Hugging Face. Ollama, which the labelling oracle already uses, also supports
fill-in-the-middle through the `suffix` field of `/api/generate`, but only with greedy decoding, so
it gives one candidate per gap. The model name and revision are recorded in every explanation
object.

**Why not an instruction LLM asked to fix the risk.** It was considered and declined for version
one, for four reasons:

1. Its rewrites are larger, which breaks the small-edit rule (R7).
2. Sampling breaks determinism (R8).
3. It needs a 7 to 9 billion parameter model per call.
4. The counterfactual would mix the LLM's opinion of what a fix looks like with our model's verdict.

A one-line hint comment before the gap ("return early if the state is invalid") was also considered
and declined. It would raise the share of useful proposals, but we would then be choosing which
kinds of statement get tried. Both stay possible later arms.

**Revisited on 24 November 2026.** The team raised a concern in the methodology document: these
generators propose only small, local edits, while a developer's real fix may span several methods or
files. The empirical study's Stage 3 therefore measures a large language model given the code context
and a factual explanation against the generators above, together with a masked language model and the
fix templates of program repair
([RQ6 in EMPIRICAL_STUDY_DESIGN.md](../studies/EMPIRICAL_STUDY_DESIGN.md#15-rq6-stage-3-which-candidate-generators-make-the-best-counterfactuals)).
Its Section 15.3 reviews the published ways of proposing edits and how each fits this design. Version
one stays as designed until that evidence is in.

**Contamination.** Kafka's history is very likely in the code model's training data. It may
therefore reproduce the real later fix from memory, which would make an insertion look like
excellent localisation for the wrong reason. D4 reports the insertion arm separately, and flags any
candidate that matches the later fix word for word.

---

## 6. The edit policy and the feature provenance registry

### The edit policy

Every candidate must pass eight machine-checkable rules before it is scored. A rule that cannot be
checked by code is not in this list.

| Rule | Check |
|---|---|
| **R1 Parses** | the edited file parses with tree-sitter, with no new `ERROR` nodes compared with the original. Also, no inserted unconditional `return`, `throw`, `break` or `continue` before another statement in the same block: Java rejects unreachable code and tree-sitter does not |
| **R2 In scope** | an edit introduces no identifier that does not already occur in the file (keywords and literals excepted), removes no declaration that is still used, and adds no declaration that duplicates one in the same block. Identifier swaps apply at one site. A consistent rename of a declaration is a cosmetic probe, reported as fragility, never as a repair |
| **R3 Local** | edits only inside methods the PR changed; never on the merge-base side; never outside the PR's changed files; never in test files |
| **R4 Keeps functionality** | no edit deletes a whole added method or class. A whole-method revert is allowed only for a method that existed before the PR, is flagged, and ranks below finer edits |
| **R5 Protected** | every fixed-context feature is bit-identical in the rebuilt graph |
| **R6 Target** | the target in [Section 7](#7-targets) is met, and no other risk type newly fires |
| **R7 Small** | at most `k = 3` edits. Each revert or replacement costs 1 and each insertion costs 2. Ties are broken by proximity, preferring edits close together (Cito et al.) |
| **R8 Deterministic** | beam decoding without sampling, a fixed code-model version, and a fixed candidate ordering, so the same PR always gives the same counterfactuals |

R1 and R2 are deliberately weaker than compiling. Compiling a pull request needs its whole build,
which is not available per candidate. So a counterfactual is guaranteed to parse and to use only
names already in the file, and nothing more. The report says "behaviour not tested" for that reason.

### The feature provenance registry

Every feature the model reads is classified once, in one table in code. The engine reads the table
to know what a rebuild must recompute, what R5 must protect, and what each query may change.

| Class | Meaning | Which queries may change it |
|---|---|---|
| **Derived** | computed from the source, so it follows any source edit | recomputed after code edits, never set directly |
| **Changeable practice** | reflects how the work was done, and a developer could do it differently | the practices query |
| **Fixed context** | history or identity; nobody can act on it | the fixed-context query only, as a probe, never as advice |
| **Cosmetic** | wording; changing it changes nothing about the code | the cosmetic query only, as a fragility probe, never as advice |

The classification, feature by feature. Feature names are those in
[node_encoders.py](../../HeterogeneousGraphBuilding/graph_building/node_encoders.py) and
[FEATURE_INVENTORY.md §5.1](../impl/Feature/FEATURE_INVENTORY.md#51-the-four-encoders).

| Node type | Feature | Class |
|---|---|---|
| `pr` | `src_churn`, `src_files_count`, `total_churn` | derived |
| `pr` | `test_inclusion`, `test_churn`, `test_files_count`, `test_to_src_ratio` | changeable practice |
| `pr` | `num_commits`, `bug_fix` | fixed context |
| `pr` | `title_word_count`, `description_word_count`, `readability_cli`, `technical_keyword_count` | cosmetic |
| `file` | additions, deletions | derived |
| `file` | test, config and source flags; the status one-hot; the extension | fixed context |
| `commit` | all ten: additions, deletions, total changes, position in the PR, time since PR creation, and the five file-count fields | fixed context, because only the final state is edited |
| `author` | all eight: the seven `author_*` history fields and the commit count in this PR | fixed context |
| sibling `pr` nodes | everything | fixed context |
| `method` | every measurement, edit count, kind histogram and identity token | derived |
| `ast` | every feature | derived |
| embeddings, when enabled | PR text embedding | cosmetic |
| | commit message embedding | fixed context |
| | file patch embedding | derived, re-embedded after an edit |

`total_churn` includes test churn. The code query never edits tests, so in the code query only its
source part moves.

---

## 7. Targets

A target is one flagged verdict, and the counterfactual must clear it.

**Risk head.** For each predicted risk type `t`, the calibrated probability `p_t` must fall below
that type's threshold, and no other risk type may rise above its own threshold (R6). The target is
never the sum of the four scores, because the four outputs are independent and a sum would let one
type's drop hide another's rise.

**Coarse head.** The ChiMerge band must drop by at least one level, for example High to Moderate.

**Where the thresholds come from.** The thresholds and bands are produced by the existing
`fit_temperature_scaling.py` and `construct_risk_bands_chimerge.py` under
`HeterogeneousGraphBuilding/RiskScoring/scripts/`, fitted per output on development data and then
fixed. A counterfactual is judged against the same thresholds the verdict was.

**Types not predicted are not explained by default.** The question "what would make the model flag
Security?" is mechanically available: it is the same search with the target reversed. It is useful
in error analysis, for example when the model misses a risk that a later fix confirms. It is kept
out of the reviewer's report, because a sentence like "here is what would make this a security
risk" invites a reviewer to reason from the model's absence of evidence.

**`Non-risky` is not a target.** It is the all-zeros vector, not an output
([EXTENDING_THE_GNN.md](EXTENDING_THE_GNN.md#non-risky-is-not-a-fifth-output)). "Why is this PR
not risky at all?" is answered by the coarse head instead.

---

## 8. The search

Every candidate is measured, never estimated. It is rebuilt and re-scored, and its drop in the
target probability, `Δp`, is the main criterion for everything the search does. Cheap, grounded
candidates come first, and the code model is used only where the cheap ones have already shown that
the score is concentrated.

```mermaid
graph TB
    T0["<b>Tier 0, always</b><br/>each kind 1, 2, 3a unit alone<br/>gives Δp per unit and<br/>the method ranking"]
    T1["<b>Tier 1, always</b><br/>kind 3b swaps<br/>in the top 3 methods"]
    D{"a counterfactual that<br/>changes or adds code?"}
    L{"did any unit move<br/>the score by ε or more?"}
    T2["<b>Tier 2</b><br/>code model: kinds 3c and 4<br/>only in methods that moved"]
    NL["stop: the score is not<br/>located in the changed code"]
    POOL["pool: units with Δp ≥ ε"]
    BEAM["beam search over<br/>combinations, k ≤ 3"]
    PRUNE["subset-minimal pruning,<br/>diversity, size check"]
    OUT[("counterfactuals,<br/>or a partial result")]

    T0 --> T1 --> D
    D -->|"no"| L
    D -->|"yes"| POOL
    L -->|"yes"| T2 --> POOL
    L -->|"no"| NL
    POOL --> BEAM --> PRUNE --> OUT

    classDef tier fill:#fff9c4,stroke:#f9a825,color:#000
    classDef out fill:#c5cae9,stroke:#3949ab,color:#000
    class T0,T1,T2,POOL,BEAM,PRUNE tier
    class OUT,NL out
```

1. **Tier 0, always: the single-edit pass.** Evaluate every kind 1, 2 and 3a unit alone. Each one's
   `Δp` is an attribution by source occlusion: how much the verdict depends on that change.
   Summed per method, it ranks the methods. This ranking replaces GNNExplainer as the seed of the
   search, and it is also the partial result when no counterfactual is found.
2. **Tier 0 is coarse-to-fine on large pull requests.** When a PR has more deterministic units than
   the tier-0 allowance (150 evaluations), it first reverts each changed file's whole change, then
   each changed method in the top 3 files, then single units in the top 3 methods. These group
   reverts only rank; they are never shown as counterfactuals, because they break R4 and R7. If even
   the file-level probes exceed the allowance, the code query stops with the state "too large to
   search", and the report leads with the practices query's split.
3. **Tier 1, always:** the kind 3b swaps in the top 3 methods, each evaluated alone.
4. **Tier 2, only when needed:** kinds 3c and 4, which use the code model. Tier 2 runs only if tiers
   0 and 1 found no counterfactual that changes or adds code, and only in methods where some tier-0
   unit moved the score by at least `ε`. If no unit moved the score anywhere, the code model is not
   run. The score is then not located in the changed code, and the report says so.
5. **The pool.** A unit enters the combination search only if its own `Δp ≥ ε`, with `ε = 0.01`
   tuned on development data. Edits that do nothing alone but matter together are missed by design.
   D3's exhaustive search on small PRs measures how often that happens.
6. **Beam search** over combinations of up to `k = 3` pool units. Partial sets are ranked by `Δp`
   per unit of cost (R7), then by proximity, then by the code model's likelihood for kinds 3c and 4.
7. **Preference.** The search does not stop at a counterfactual made only of removals. It continues
   until it finds one that changes or adds code, or until the budget runs out. Results are ordered:
   change or add first, mixed second, removal-only last and labelled as localisation.
8. **Subset-minimal pruning.** Drop each edit in turn, and keep it dropped if the target still holds.
   The result is subset-minimal: no edit can be removed. It is not claimed to be the smallest
   counterfactual that exists. FoX (Yu et al., TOSEM 2024) makes the same distinction for its
   formal explanations, and we do not borrow its formal guarantees, because ours is a heuristic
   search.
9. **Diversity.** Up to three counterfactuals, with different methods or different edit kinds.
10. **The size check.** Re-score each counterfactual with the churn features held at their original
    values. If the flip disappears, the counterfactual is labelled **size-driven**. We measured that
    `ast` volume restates PR size, and removing code always lowers churn, so this check is not
    optional.
11. **Budget and failure.** At most 300 evaluations and 120 seconds per target, as placeholders
    until D7 measures the cost. If nothing clears the target, the best partial result is reported:
    "restoring the null check lowers Bug from 0.81 to 0.55, not enough to clear it". If there is
    no partial result worth reporting, the report says "no counterfactual within budget".

---

## 9. Four questions, one engine

The same search runs four times per target, each time with a different set of things it is allowed
to change. One unconstrained search, sorted afterwards, would not work: it returns the cheapest
flip, and fixed context is usually the cheapest lever, so it would often produce no code hint at
all.

| Query | May change | Answers | Shown as |
|---|---|---|---|
| **Code** | the four kinds of code edit; everything else frozen | what change in the code would clear this flag | a repair direction for the author, or localisation |
| **Fixed context** | the author and sibling-PR context, replaced by real typical context; code frozen | does the context alone drive the concern | a factual context note and "allocate more review time" |
| **Practices** | splitting the PR into two; the test features, as a diagnostic | would working differently lower the concern | process advice, with the size caveat |
| **Cosmetic** | the cosmetic features, moved to the development median; whole-file renames | does wording alone flip the verdict | a fragility flag on the prediction |

### The fixed-context query

The question is whether this verdict would survive in a typical context. It is answered with real
contexts, never invented ones.

1. Take the five training-split PRs closest to this one in `total_churn`. Matching on size keeps the
   size confound out of the comparison.
2. For each of them, transplant its author node and its sibling-PR nodes into this PR's graph, as a
   block. The code, the commits and this PR's own fields stay as they are.
3. Score each of the five versions.
4. The verdict is **context-driven** if at least three of the five clear the target.

Transplanting whole blocks from real PRs means every probe is a combination of features that
actually occurred. Changing one author feature at a time would produce profiles no real person has.

**What is reported, and what never is.** The report states the context factually, as a property of
the change: "the contributor's earlier changes in this area have needed follow-up more often than
usual". It attaches the reviewer action, allocate more review time. It never says "if the author
were different". Nobody can act on that sentence, and it reads as a judgement of a person.

### The practices query

**Split.** Try at most ten ways to split the PR in two: by top-level package or module, and at each
commit boundary. Build each half as its own PR graph, recomputing the PR-level features from its
files and commits. The counterfactual holds if neither half is flagged for the target. Splitting
always lowers per-PR size, so this result carries the size caveat by default.

**Tests.** Only for PRs with `test_inclusion = 0`. Set the four test features to those of the
closest PR by `src_churn` that does include tests, and re-score. No test is written, so this is a
feature-level diagnostic, not a realisable edit, and it is labelled as such.

### The cosmetic query

Move the four cosmetic features (and the PR text embedding, when enabled) to their development-set
medians, and re-score. Also rename up to three local variables declared in the top-ranked method,
consistently across the file. If either flips the verdict, the prediction is **fragile**. Cito et
al. found that predictions whose only counterfactuals are nonsensical are unreliable. This query
turns that into a flag.

### All four run every time

The four queries are **not a fallback chain**. They answer different questions for different
readers, so all four run for every flagged target. Running queries 2 to 4 only when the code query
fails would hide the two cases that matter most:

- **A code counterfactual exists, but the score is mainly driven by context.** The reviewer would
  see "change this line" while the real driver is, for example, a first contribution. The reviewer
  needs the context note either way.
- **The prediction is fragile.** A code counterfactual on a prediction that wording alone flips is
  noise, and the reader must be told that first.

Cost is no reason to skip them. Together they need about 25 to 30 forward passes per target, against
hundreds for the code query.

**What depends on the outcomes is the report's lead.** It is chosen by a fixed table:

| Code query | Context drives it | Wording alone flips it | The report leads with |
|---|---|---|---|
| any | any | yes | a fragility warning; everything below it is marked low confidence |
| changes or adds code, not size-driven | no | no | the code counterfactual |
| changes or adds code, not size-driven | yes | no | the code counterfactual for the author, and the context note for the reviewer |
| removal-only, or size-driven | any | no | localisation ("the concern centres on ..."), then the practices result if it clears the flag |
| none or partial | yes | no | the context note and "allocate more review time", then the partial result |
| none or partial | no | no | the partial result and localisation, or "no counterfactual within budget" |
| too large to search | any | no | the practices query's split, if one clears the flag |

The code query's own fallback is inside it: when no counterfactual is found, its partial result and
its tier-0 localisation are still reported.

---

## 10. What a counterfactual resolves to

A counterfactual is a list of edits, and each edit has to be shown to a person as a place in a file
and a diff. That needs two things the graph does not hand over by itself: the identity of every
node, and the spans of the code nodes.

### Identity has to survive to the loaded graph

The graph builder keeps identifying information, and it is good information
([build_hetero_graph_bottom_up.py:960-979](../../HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py#L960-L979)):

```python
'pr':     {'x': ..., 'num_nodes': ..., 'pr_numbers': final_pr_numbers},
'commit': {'x': ..., 'num_nodes': ...},                      # nothing identifying
'file':   {'x': ..., 'num_nodes': ..., 'patch': file_patches,
                                        'filenames': file_names},
'author': {'x': ..., 'num_nodes': ..., 'identifiers': author_identifiers},
```

But `_dict_to_hetero_data` copies `x` and `edge_index` and nothing else
([data_utils.py:154-200](../../HeterogeneousGraphBuilding/graph_training/data_utils.py#L154-L200)).
Every one of `filenames`, `patch`, `pr_numbers` and `identifiers` is dropped at load time.

For the counterfactual engine this matters twice. The report must name the file an edit touches.
And the incremental rebuild must splice a rebuilt file into the right node positions, which is
impossible if nothing says which file node is which file.

| Node type | Identity available in Mongo? | Reaches the loaded graph today? | Needed for |
|---|---|---|---|
| `file` | `filenames`, `patch` | **no** | naming the edited file, splicing the rebuild |
| `pr` (related) | `pr_numbers` | **no** | the context note ("resembles PR #3902") |
| `author` | `identifiers` | **no** | the context query's transplant |
| `commit` | **not stored at all** | no | the split at commit boundaries |
| `method` | name, signature, spans | to be carried | anchoring every edit |
| `ast` | spans on both sides | to be carried | placing every edit |

**Fix 1, carry identity through the loader.** About three lines in `_dict_to_hetero_data`, attaching
the existing lists as non-tensor attributes. No graph rebuild is needed: the data is already in
Mongo. Node ordering is positional and stable, because file node `i` and `file_names[i]` are filled
by the same loop, so the mapping is exact. Under `DataLoader` batching, node indices are offset per
graph, so resolution must go through the `batch` vector. The engine works one PR at a time, which
avoids this.

**Fix 2, store commit SHAs on commit nodes.** This needs a builder change and so a rebuild. It rides
along with the versioned rebuild that the `method` and `ast` nodes need anyway.

**Fix 3, carry the method and `ast` spans.** The spans are bookkeeping, never features, and the
loader must keep them beside the tensors (item B6 of the feature-expansion plan). This is what lets
an edit be placed at all.

### Spans on both sides

Every `ast` node carries a span on each side it exists on: `after_span` for the head version and
`before_span` for the merge base, each with lines and byte offsets
([nodes.py](../../HeterogeneousGraphBuilding/ast_pipeline/nodes.py)). A deleted node has only a base
span; an inserted node has only a head span.

Both sides are used:

| Edit kind | Reads | Writes |
|---|---|---|
| Remove added code | the head span of the inserted statement | deletes those bytes from the head version |
| Restore removed code | the base span of the deleted statement, and the head span of its mapped neighbour | inserts the base text into the head version |
| Revert a changed expression | both spans of the updated statement | replaces the head text with the base text |
| Swaps and insertions | head spans | edits the head version |

Byte offsets make the edit exact. Line numbers make it readable.

### What the edit action adds to the wording

Each edit inherits the edit action of the node it undoes, and that makes the sentence better at no
extra cost:

| Edit | Report reads |
|---|---|
| restore a deleted `if_statement` at base line 22 | "If the `if` statement removed at line 22 were kept, ..." |
| remove an inserted `method_invocation` statement at line 14 | "The Bug concern centres on the call added at line 14" |
| revert an updated `binary_expression` at line 96 | "If the condition at line 96 were as before the change, ..." |

### What the representation can and cannot reach

**Added files.** By default a wholly new file emits `method` nodes but no `ast` nodes
(`AST_NODES_FOR_ADDED_FILES = False`,
[prune.py:96](../../HeterogeneousGraphBuilding/ast_pipeline/prune.py#L96)). Edits inside a new file are
still made in source and rebuilt like any other, but the model sees their effect only through
method measurements and churn, so counterfactuals there are coarser. Turning the flag on is one
flag, but it is a build-time flag: every graph is rebuilt and the model retrained, and on the
measured sample it takes `ast` nodes from 26,351 to 301,029, 11.4 times as many
([prune.py:74-84](../../HeterogeneousGraphBuilding/ast_pipeline/prune.py#L74-L84)). It cannot be
switched on only when explaining, because the model would then meet `ast` nodes in new files that it
never saw in training. The Phase E ablation decides it.

**The pruned region.** Edits may be made anywhere inside a changed method (R3), but the model sees
`ast` nodes only for retained regions. An edit outside the retained region still reaches the model,
because the rebuild re-diffs the file: the edited statement becomes a change, and is retained. What
the model cannot see is unchanged code far from any edit, unless the dependence slice of Decision 3
brings it in.

**No Java at all.** A quarter of Kafka PRs (1,070 of 4,399, 24.3 percent) contain no Java file
([AST_CORPUS_MEASUREMENT.md](../impl/AST/AST_CORPUS_MEASUREMENT.md)). The code query has nothing to
edit there, and says so. The other three queries still run.

### Granularity, stated once

| What the counterfactual edits | Resolves to |
|---|---|
| a statement inside a changed method | a line span in a named method in a named file, with a diff |
| a method in an added file | the same, but the model sees it only through method measurements |
| a file-level group, during tier 0 on a large PR | ranking only, never shown as a counterfactual |
| context, practices or wording | no line at all: a context note, process advice or a fragility flag |

---

## 11. Is the model listening to code?

A counterfactual engine assumes that code edits can change the model's verdict. That assumption can
fail, and it can fail for three separate reasons.

| Cause | Why it matters | What addresses it |
|---|---|---|
| **The labels never see code** | Risk types are assigned by annotators and an LLM oracle that read the PR title, description and linked issue text; `cleaned_diff` is loaded and never put in the prompt ([MULTI_LABEL_PIPELINE.md §6.2](../inherited/MULTI_LABEL_PIPELINE.md#62-prompt-construction)). A model trained on symptom labels may learn little about code | Better label evidence, Decision 5, [below](#better-evidence-for-the-labels) |
| **The coarse head is trained on SZZ** | No annotator is involved at all. Its labels mark which PRs a later fix was traced to, not what in them was wrong | Nothing at the label level. Only D0 can show whether it responds to code |
| **Size** | We measured that `ast` volume restates PR size. The median buggy Kafka PR has 2.90 times as many `ast` nodes as the median clean one, but only 1.11 times as many per file, while churn alone differs 4.39 times (the size-confound table in `GRAPH_FEATURE_EXPANSION_STATUS.md`). A model can flag big changes and look as if it reads code | The size check on every counterfactual, and D8 |

So better labels help with one of the three at most. **D0 tests the trained model directly** and is
needed whatever the labels are.

### The readout is a prerequisite

The inherited model reads out the main PR node only
([model_definition.py:136-145](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L136-L145)),
with two layers. File nodes sit two hops from the PR node, and `method` and `ast` nodes further
still. Under that readout those nodes **cannot reach the decision at all**, so no code edit can
change a verdict, and the engine would correctly find nothing. That result would be
indistinguishable from the interesting negative finding that code does not matter.

The per-type readout of
[EXTENDING_THE_GNN.md §5.5](EXTENDING_THE_GNN.md#55-the-readout-and-why-depth-is-no-longer-the-question)
removes the problem: every node type is pooled straight into the classifier. **Group D depends on the
readout exactly as the representation experiments do.**

### Why deleting graph edges is a weak lever here

Faithfulness tests and edge-based counterfactuals both assume that cutting a node's edges cuts the
node out. For `SAGEConv`, our default, that is false. SAGE computes an aggregation over neighbours
**plus a root transformation of the node's own features**, and the root term is not carried by any
edge. With every edge cut, each node still contributes its own features, and under per-type pooling
it contributes them straight to the decision.

Pooling also shapes what an edit can do:

- under **mean** pooling, removing one `ast` node among hundreds moves the pool by a fraction of a
  percent;
- under **max** pooling, only an edit that changes the most extreme node moves the pool at all;
- a **method measurement** such as cyclomatic complexity moves whenever a branch is added or removed,
  and the method pool reads it directly.

So we expect most of the leverage to come through method measurements and max-pooled outliers, and
little to come from edges. That is an expectation, and D1, broken down by edit kind, measures it.

### D0, the go or no-go

**The question.** Does the trained model respond to the changes developers actually made to fix
these PRs?

**The procedure.**

1. Take the test-set PRs that SZZ traced to a later fixing commit. For each, the fix evidence (the
   lines of this PR that the fix changed, and the fix diff) comes from the extraction described
   [below](#better-evidence-for-the-labels).
2. Apply the fix's changes to the methods this PR changed, on the PR's head version. A fix that does
   not apply cleanly is skipped and counted.
3. Rebuild and re-score. Record the drop `Δp_fix` for each risk type the PR is labelled with, and for
   the coarse head.
4. Draw random edits under the same edit policy, with the same number of statements in the same
   methods, and record `Δp_random`.
5. Compare the two across PRs with a paired Wilcoxon signed-rank test, per risk type.

**What each outcome means.**

| Outcome | Consequence |
|---|---|
| Fixes lower the score clearly more than random edits | Repair-direction counterfactuals are supported. The engine runs as designed |
| No clear difference | Repair-direction wording is **not** supported for this model. The engine still runs, but code counterfactuals are shown only as localisation, and the report never says "if this were changed". That finding is reported, because it says the model is not learning what the labels describe |

**A smoke version runs early.** On the current binary model, the same harness can replay fixes and
rebuild file features. That model has no `method` or `ast` nodes, so the result says little about
the hypothesis. It tests the harness, and it gives a first look at whether churn alone tracks fixes.

### Better evidence for the labels

Code never reaches the labels today, and giving annotators code-level evidence is the right
instinct. The question is which evidence.

**Static-analysis reports are the wrong evidence.** Showing annotators a SonarQube or PMD report
next to the issue text was considered and rejected, for four reasons.

1. **Static analysers rarely point at the defect that actually happened.** Error Prone, Infer and
   SpotBugs together missed over 95 percent of 594 real Java bugs (Habib and Pradel, ASE 2018).
   SonarQube violations classed as bugs "were generally not fault-prone" (Lenarduzzi et al., SANER
   2020). A report would mostly show warnings unrelated to the failure in the issue.
2. **Annotators anchor on machine output.** Annotators who corrected parser output drifted toward it,
   which inflated the parser's measured accuracy and lowered annotation quality (Berzak et al.,
   EMNLP 2016). Our labels would partly encode the tool's output, the model would learn to imitate
   the tool, and our counterfactuals would rediscover warnings the developer already gets for free.
   An evaluation against those labels would overstate the model.
3. **It breaks the label definition.** The oracle's specification says to base every decision on
   empirically observed failures and not to speculate. A warning is a guess about a possible failure.
4. **It does not reach the other two causes.** The coarse head and the size confound are untouched by
   any change to annotation.

**Fix evidence is the right evidence (Decision 5).** For each SZZ-traced PR, show annotators and the
oracle:

- the lines of this PR that the later fixing commit changed, which are the lines SZZ blamed;
- the fix diff itself;

next to the issue text. This is code-level, and it is based on what actually went wrong. It extends
the existing recommendation to give the oracle the diff
([EXTENDING_THE_GNN.md §9](EXTENDING_THE_GNN.md#9-the-data-engineering-blocker)). The same
extraction feeds D0 and D4, so it is shared work.

**Where static analysis does belong.**

- As an evaluation baseline. In D4: do tool warnings land on the fix lines more often than our
  edits? In D6: a user-study arm compares tool warnings with counterfactuals.
- As a candidate feature block for the model, warnings per method, screened like any other block in
  the feature-expansion experiment. As a model input it is not circular, because the labels do not
  come from it.
- If annotators should ever see tool output, only blind-then-reveal: label without the report, then
  with it. Training uses the blind label, and the share of labels the reveal changed is reported.

The labelling pipeline itself is outside this document. The change belongs with the label-pipeline
reconstruction in [EXTENDING_THE_GNN.md §9](EXTENDING_THE_GNN.md#9-the-data-engineering-blocker).

---

## 12. Presenting it

Everything above produces counterfactuals, partial results and probe outcomes. This section is about
the artefact a developer actually reads. Getting it wrong wastes all the work above.

### The pipeline, end to end

```mermaid
graph LR
    S["search results<br/>per target, per query"]
    L["<b>1 lead</b><br/>pick what the report<br/>leads with, by the table"]
    R["<b>2 resolve</b><br/>spans to lines,<br/>edits to diffs,<br/>features to labels"]
    O[("<b>explanation object</b><br/>JSON, the contract")]
    T["<b>3 render</b><br/>templates,<br/>diff previews"]
    OUT["report text"]
    SAR["SARIF"]

    S --> L --> R --> O
    O --> T --> OUT
    O --> SAR

    classDef calc fill:#fff9c4,stroke:#f9a825,color:#000
    classDef obj fill:#c5cae9,stroke:#3949ab,color:#000
    classDef out fill:#e8f0fe,stroke:#4a76c7,color:#000
    class S,L,R,T calc
    class O obj
    class OUT,SAR out
```

**The explanation object is the contract.** Everything before it is the engine, and produces it.
Everything after it is presentation, and only consumes it. That split is what makes the rendering
rules enforceable: "may not add anything" becomes a checkable property against a named structure.

### The explanation object

One per pull request. The renderer, the SARIF writer, the Group D metrics and the developer study
all read it. Values below are illustrative.

```jsonc
{
  "schema_version": "2.0",
  "pr":    { "number": 4127, "repo": "apache/kafka", "head_sha": "a1b2c3d" },
  "model": { "checkpoint": "...", "graph_version": "6.0-ast",
             "engine": "cf-1",
             "code_model": "Qwen2.5-Coder-1.5B@<revision>",
             "budget": { "evaluations": 300, "seconds": 120 } },

  // ---- the verdict, and what the probes found ----
  "verdict": {
    "coarse_probability": 0.68,       // temperature-scaled
    "band": "High",                   // ChiMerge
    "lead": "code_counterfactual",    // code_counterfactual | localisation |
                                      // context | partial | too_large |
                                      // fragile | none
    "context": {                      // the fixed-context query
      "driven": false,
      "donors_cleared": 1, "donors": 5,
      "labels": [ "the contributor's earlier changes in this area have needed follow-up more often than usual" ],
      "raw": [ { "feature": "author_prior_bug_rate", "value": 0.34 } ]   // internal only
    },
    "fragility": { "fragile": false, "wording_flips": false, "rename_flips": false }
  },

  // ---- one entry per target: the coarse head, and each predicted risk type ----
  "targets": [
    {
      "head": "risk", "type": "bug",
      "before": { "probability": 0.81, "band": "High" },
      "search": { "status": "found",          // found | partial | none |
                                              // not_localised | too_large | no_code
                  "tier_reached": 0, "evaluations": 142, "seconds": 37.5 },

      "counterfactuals": [
        {
          "rank": 1,
          "class": "changes_or_adds",          // changes_or_adds | mixed | removal_only
          "after": { "probability": 0.31, "band": "Low" },
          "size_driven": false,
          "checks": { "parses": true, "in_scope": true, "local": true,
                      "keeps_functionality": true, "protected": true,
                      "no_new_type": true },
          "edits": [
            {
              "kind": "restore_removed",       // remove_added | restore_removed |
                                               // revert_expression | swap |
                                               // swap_identifier | add_statement
              "source": "edit_script",         // edit_script | enumerated | code_model
              "file": "src/main/java/pkg/File1.java",
              "method": "method1(String)",
              "at": { "start_line": 88, "end_line": 88 },
              "construct": "if_statement",
              "base_line": 86,                 // where it was before the PR
              "text": "if (entry == null) return;",
              "diff": "@@ -88,1 +88,2 @@\n+    if (entry == null) return;\n     cache.evict(entry);"
            }
          ],
          "measurements": [                    // what the edit changes, readably
            { "name": "cyclomatic", "before": 9, "after": 10 }
          ],
          "note": "behaviour not tested"
        }
      ],

      "partial": null,                         // best result when nothing clears
      "localisation": [                        // the tier-0 ranking, always present
        { "method": "method1(String)", "file": "src/main/java/pkg/File1.java", "share": 0.62 },
        { "method": "method3()",       "file": "src/main/java/pkg/File2.java", "share": 0.21 }
      ]
    }
  ],

  // ---- the practices query ----
  "practices": {
    "split": { "tried": 6, "clears": false },
    "tests": { "applicable": false }
  }
}
```

Six things about this shape are deliberate.

**`verdict` and `targets` are separate.** The verdict carries the probes that apply to the whole PR:
context and fragility. Targets carry what applies to one head or one risk type.

**`lead` is recorded, not re-derived.** The lead table in [Section 9](#all-four-run-every-time)
picks it once. A renderer that re-derived it from empty lists could get it wrong, and an empty
counterfactual list can mean five different things.

**`localisation` is always present.** Even when a counterfactual exists, the tier-0 ranking is
kept, because the reviewer's question ("where should I look?") is answered by it and not by the
counterfactual.

**Every edit carries its `source`.** Edits from the edit script, from enumeration and from the code
model are not equally plausible, and D2 and D4 report them separately.

**`raw` is present in the internal serialisation and absent from the shared one.** Group D needs
the feature values. A reviewer does not need a named colleague's numeric bug rate. See
[Author-derived evidence](#author-derived-evidence-the-object-holds-it-policy-decides-what-is-shown).

**`measurements` say what the edit changes, in numbers a person can read.** "Cyclomatic 9 to 10"
comes from the rebuilt `method` node. This is the reason the readable measurements stay on the
method node even if they add nothing to prediction.

### The report states

| `lead` | Meaning |
|---|---|
| `code_counterfactual` | a counterfactual that changes or adds code, not size-driven |
| `localisation` | only removals or size-driven flips were found; the report says where the concern centres |
| `context` | the fixed-context query says context drives the verdict |
| `partial` | nothing clears the target; the best partial result is reported |
| `too_large` | the PR is too large to search; the split result leads |
| `fragile` | wording alone flips the verdict; everything else is marked low confidence |
| `none` | no counterfactual and no informative partial result within budget |

### Showing an edit

Each counterfactual is shown as a **diff preview** against the PR's head version, with the verdict
change and the checks it passed.

It is **not** offered as a GitHub "commit suggestion" with an apply button by default. A one-click
button nudges people to accept a change whose behaviour nobody has tested, which is exactly the
over-trust the language rules exist to prevent.

### The output format is SARIF

The engine emits **SARIF**, the Static Analysis Results Interchange Format. GitHub ingests it for
code scanning, so line-level annotations appear in the pull request with no custom UI, and the same
file feeds the Group D metrics and the developer study.

| Explanation object | SARIF |
|---|---|
| risk type | a `rule` in `tool.driver.rules`, id `prrisk/bug` and so on |
| a counterfactual | one `result`, with `ruleId` set to the risk type and `locations` at the first edit |
| its edits | `result.fixes[]`: each `fix` has a `description` and `artifactChanges[]`, each with `replacements[]` of a `deletedRegion` and `insertedContent` |
| band | `result.level`: `note` for Low and Moderate, `warning` for High, `error` for Critical |
| before and after probability, `size_driven`, checks | `result.properties`, SARIF's property bag |
| localisation | a `result` with `locations` and no `fixes` |
| the context note and the fragility flag | a `result` under rule `prrisk/concern` with no `locations`, rendered labels only, never `raw` |
| stable identity across runs | `result.partialFingerprints`, so a re-run does not duplicate annotations |

Three honest constraints. **Whether GitHub renders `fixes` is not assumed**; the diff preview in the
check-run summary is the surface we control. **A location-less result is second-class in the GitHub
UI**, so the context note appears in the code-scanning list but not as a diff annotation. And **only
the shared serialisation is ever written to SARIF**, because a SARIF file travels.

### Author-derived evidence: the object holds it, policy decides what is shown

At inference the author is known, so "high prior bug rate" is a statement about a named colleague.
The policy belongs in the presentation layer, so that the same artefact can serve a reviewer and an
evaluation.

**The object carries the raw evidence.** Feature names and values, in the `raw` fields. Group D needs
them, and an artefact that has already been filtered cannot be audited.

**Rendering reports a property of the change, not a judgement of the person.**

| Raw evidence in the object | Default rendering |
|---|---|
| `author_prior_bug_rate = 0.34` | "the contributor's earlier changes in this area have needed follow-up more often than usual" |
| `author_is_first_pr = 1` | "this is a first contribution to this project" |
| `author_is_core_contributor = 0` | "the contributor works mainly in other parts of the codebase" |
| sibling PR 3902 | "this change resembles PR #3902, which required follow-up work" |

**There is no counterfactual about a person.** The fixed-context query asks whether a typical context
would clear the verdict. It is never rendered as "if the author were different", because nobody can
act on that, and it reads as a judgement.

**The gate is at serialisation, not only at rendering.** If the object ships as JSON or SARIF beside
the report, a policy applied only in the renderer is bypassed by anyone who opens the file. So there
are two serialisations of one object:

| | Contains | Who reads it |
|---|---|---|
| **internal** | everything, `raw` included | our metrics, experiments and error analysis |
| **shared** | `raw` stripped, rendered `labels` kept | the report, SARIF, the developer study |

### Language rules

A counterfactual phrased as a fix is the fastest route to a distrusted tool. The rule: **describe
what would change the model's verdict, never what would make the code correct.**

| Do not write | Write instead |
|---|---|
| "Fix: add a null check" | "If a null check were added at line 88, the model would no longer flag Bug (High to Low). Behaviour not tested." |
| "This line is buggy" | "The Bug concern centres on the call added at line 14." |
| "You should split this PR" | "Reviewed as two pull requests, neither part would be flagged for Bug." |
| "If the author were more experienced, ..." | "The concern rests largely on context. Allocate more review time." |
| "Adding tests will prevent bugs" | "With test changes like those in comparable pull requests, the model would no longer flag Bug. This is a diagnostic: no test was written." |
| "This prediction is wrong" | "Wording alone changes this prediction. Treat it with caution." |
| "Confidence 74%" | "Confidence: high. The model is right about this band roughly X% of the time." |

**Never used:** fix, fixes, will prevent, prevents, is buggy, causes, should, must, needs to, if the
author were, if you were.

**Always present:** "Behaviour not tested" on every code counterfactual, and "This is a diagnostic"
on every feature-level practice result.

The last row of the table is the one people skip. A raw probability invites over-reading, and a band
tied to measured accuracy on the held-out set is a claim that can be checked.

### The templates

The default renderer is a handful of fixed forms with fields slotted in. There is no cleverness here
on purpose.

```
verdict       "{type} risk predicted, confidence {band}."
cf            "If {edit_phrase}, the model would no longer flag {type}
               ({band_before} to {band_after}). Behaviour not tested."
cf, 2 edits   "If {edit_phrase_1} and {edit_phrase_2}, the model would no longer
               flag {type} ({band_before} to {band_after}). Behaviour not tested."

edit phrases
  restore_removed    "the {construct} removed at line {base_line} were kept"
  revert_expression  "the {construct} at line {line} were as before the change"
  swap               "`{old}` at line {line} were `{new}`"
  swap_identifier    "`{old}` at line {line} were `{new}`"
  add_statement      "`{text}` were added at line {line}"

localisation  "The {type} concern centres on {method} in {file}, lines {a} to {b}."
size_driven   "This change would clear the flag mainly by making the pull request
               smaller."
partial       "{edit_phrase} lowers {type} from {p_before} to {p_after}, not enough
               to clear it."
not_localised "{type}: the model's verdict is not located in the changed code."
none          "{type}: no counterfactual found within the search budget."
context       "The concern rests largely on context: {labels}. Allocate more review
               time."
split         "Reviewed as two pull requests ({part_a} and {part_b}), neither part
               would be flagged for {type}."
tests         "With test changes like those in comparable pull requests, the model
               would no longer flag {type}. This is a diagnostic: no test was
               written."
fragile       "Wording alone changes this prediction. Treat it with caution."
too_large     "This pull request is too large to search for code changes."
no_code       "{type}: this pull request changes no Java code to search."
```

Removal edits have no `cf` phrase on purpose. A removal-only result renders through `localisation`.

### Does an LLM write the words?

No. The report is rendered from templates, and every token in it traces to a field in the object.

The code model of [Section 5](#the-code-model) is not a writer. It proposes candidate code for a gap,
and the frozen GNN decides what happens to that code. It never sees the explanation object and never
produces prose.

A grounded rendering layer, in which a language model may reword the templated text but may not add,
reorder or invent, stays possible as an optional arm of D6. The constraints are those of the earlier
design, kept in [Appendix A](#appendix-a-what-changed-from-the-factual-design), with the language
rules above replacing the old ones.

### Where it renders

The natural surface is a GitHub check run. The summary panel carries the verdict, the lead, the diff
previews, the context note and the fragility flag. Review comments anchored to lines carry the
localisation. The existing repository already has a webhook path, so integration is formatting
rather than plumbing.

### Two worked examples

Both use illustrative values.

**A located counterfactual.** The model flags Bug. Restoring a null check the PR removed clears it,
and so does tightening a comparison. Context is not the driver.

```
┌──────────────────────────────────────────────────────────────────────┐
│  PR #4127 · Predicted risk                                           │
│                                                                      │
│  CONCERN  HIGH                                                       │
│  ⬤ Bug   HIGH        ○ Security   ○ Performance   ○ Maintainability │
├──────────────────────────────────────────────────────────────────────┤
│  BUG · what would change the model's verdict                         │
│                                                                      │
│  1. If the if statement removed at line 86 were kept, the model      │
│     would no longer flag Bug (High to Low).                          │
│                                                                      │
│       src/main/java/pkg/File1.java, method1(String)                  │
│       +    if (entry == null) return;                                │
│            cache.evict(entry);                                       │
│                                                                      │
│     cyclomatic 9 to 10 · parses · in scope · not size-driven         │
│     Behaviour not tested.                                            │
│                                                                      │
│  2. If `<` at line 96 were `<=`, the model would no longer flag      │
│     Bug (High to Moderate). Behaviour not tested.                    │
├──────────────────────────────────────────────────────────────────────┤
│  Where the concern centres: method1(String), lines 80 to 120         │
│  Context: not the main driver of this verdict.                       │
├──────────────────────────────────────────────────────────────────────┤
│  These are changes that would change the model's prediction.         │
│  They are not tested fixes.                                          │
└──────────────────────────────────────────────────────────────────────┘
```

**A context-driven verdict.** The coarse head is High and no risk type fires. Four of five typical
contexts clear the concern, and no code edit within budget does.

```
┌──────────────────────────────────────────────────────────────────────┐
│  PR #4310 · Predicted risk                                           │
│                                                                      │
│  CONCERN  HIGH                                                       │
│  ○ Bug   ○ Security   ○ Performance   ○ Maintainability              │
│    none of the four code risk types fired                            │
├──────────────────────────────────────────────────────────────────────┤
│  THE CONCERN RESTS LARGELY ON CONTEXT                                │
│  Allocate more review time. In 4 of 5 comparable contexts the model  │
│  would not raise this concern. It drew on:                           │
│                                                                      │
│  · this is a first contribution to this project                      │
│  · the change resembles PR #3902, which required follow-up work      │
├──────────────────────────────────────────────────────────────────────┤
│  Code: no change within the search budget clears the concern.        │
│  It centres most on method2() in File3.java. Removing the retry      │
│  loop added there lowers it from 0.68 to 0.61, not enough to clear.  │
├──────────────────────────────────────────────────────────────────────┤
│  This is not a claim about the code or about the contributor.        │
│  It is a statement about what changes the model's prediction.        │
└──────────────────────────────────────────────────────────────────────┘
```

Three things about the second panel. There is **no suggested change**, because none was found, and
inventing one would be the exact failure the language rules prevent. The four risk types are shown
as **explicitly not flagged** rather than omitted, so a reader can tell this apart from a rendering
failure. And the context is phrased as a property of the change, never as a judgement of the
contributor.

### What never gets shown

| Never shown | Why |
|---|---|
| A cosmetic change as advice ("shorten the title") | It changes nothing about the code. If it flips the verdict, that is a fragility flag |
| A whole-file rename as a counterfactual | Renaming changes no behaviour. It is a cosmetic probe |
| A counterfactual about the author | Nobody can act on it, and it reads as a judgement of a person |
| A removal-only result phrased as advice | "Remove what you added" usually means "do not make the change". It is shown as localisation |
| An individual embedding dimension | Dimension 412 of a text embedding means nothing to anybody |
| `raw` author values in the shared serialisation | A SARIF file travels |

---

## 13. Evaluation

Group D is redesigned for counterfactuals. Validity is guaranteed by construction, because every
counterfactual is checked by the real model, so the questions move to whether the counterfactuals
are found, plausible, small, well placed, stable, useful, affordable, and about code rather than
size.

| | Question | Measure |
|---|---|---|
| **D0** | **Precondition: does the model respond to real fixes?** | Replay the traced later fixes on the PR's methods, rebuild, re-score. Compare `Δp_fix` with random edits of the same size under the same policy, per risk type, with a paired Wilcoxon signed-rank test. The go or no-go in [Section 11](#d0-the-go-or-no-go) |
| D1 | Success | Share of (PR, target) pairs with a counterfactual, by query, head, risk type, edit kind, and whether the prediction was correct. Also per-type distinctness: on PRs with two predicted types, how often their counterfactuals edit different methods |
| D2 | Plausibility | R1 and R2 pass rates of generated candidates; the code model's likelihood of accepted edits against the original code; reviewer ratings of whether an edit is something a developer could write, on a sample |
| D3 | Minimality | Edits per counterfactual after pruning. Against exhaustive search on PRs with at most 8 pooled units (256 subsets): how often the beam misses a smaller counterfactual, and how often individually inert edits matter together |
| D4 | Localisation | Overlap of counterfactual edit locations and tier-0 localisation with the lines a later fix touched. Baselines: GNNExplainer, random, the factual baseline of Appendix A, and static-analysis warnings (PMD, SpotBugs or SonarQube on the PR head). The insertion arm is reported separately, and candidates that match the later fix word for word are flagged. Coverage is reported beside the score |
| D5 | Stability | Repeatability, expected identical, and tested. Input stability: whitespace, comment and local-rename changes in unrelated code should not change the counterfactual |
| D6 | Usefulness | Developer study: counterfactual hint against factual highlight, static-analysis warnings, and nothing. Tasks: find the line the eventual fix changed; rate actionability and trust |
| D7 | Cost | Evaluations and seconds per target, by PR size, including failures, timeouts and the tier reached |
| D8 | Size confound | Share of counterfactuals labelled size-driven, by edit kind; success rates within churn quartiles |

**Generators compared.** D1 to D4, D7 and D8 split by candidate generator, including a large
language model given the code context, are the empirical study's RQ6 (Stage 3,
[EMPIRICAL_STUDY_DESIGN.md Section 15](../studies/EMPIRICAL_STUDY_DESIGN.md#15-rq6-stage-3-which-candidate-generators-make-the-best-counterfactuals)).

**Baselines.** Random edits under the same policy and budget. Revert-only greedy search. A
CFExplainer-style edge mask, adapted from node to graph classification. A CF²-style joint edge and
feature mask. GNNExplainer for D4. Static-analysis warnings for D4 and D6. Chu et al. found their
counterfactual explainer only slightly ahead of GNNExplainer on fix localisation (Table 2: F1 +0.55,
-0.28, +2.94 and +0.01 points on four models, at a precision of about 13 to 14 percent), so D4 is
reported honestly, whatever it shows. The case for counterfactuals is actionability, and D6 is where
that is tested.

**The denominators are small, and shrink at every step.** D0 and D4 are computable only on test PRs
that were later traced to a fix, whose fix applies to the PR's own methods. D1's per-type
distinctness needs PRs with at least two predicted types. Each is an intersection of small sets, so
each needs a count taken before the annotation budget is committed, not after.

**D4 reports its own coverage.** A context-driven verdict has no edit location, so it cannot score.
Scoring it as zero would penalise a correct output, and would push any threshold tuned against D4
toward always emitting a code edit. So:

```
D4 localisation  = mean overlap over PRs with at least one code counterfactual or localisation
D4 coverage      = (PRs with at least one) / (all fix-traced test PRs)
```

Localisation of 0.60 on 40 percent coverage and 0.45 on 90 percent coverage are different results,
and one number hides which we have.

**There is no explanation ground truth.** The lines a later fix touched are an approximate answer key
at best. A fix may touch unrelated code, may be split across commits, and exists only for the PRs
that failed. Every localisation number is an approximation, and the write-up says so where the
number appears.

**How the old Group D maps onto the new one**, for anyone updating the proposal:

| Old | New |
|---|---|
| D0, identity prerequisite check | now stage 0 of the plan; D0 is the fix replay |
| D1, faithfulness of the mask | validity is by construction; D1 is success |
| D2, localisation against the eventual fix | D4 |
| D3, class-conditional distinctness | folded into D1 |
| D4, stability | D5 |
| D5, sparsity against faithfulness | replaced by D3 minimality and D7 cost |
| D6, developer study | D6, with a static-analysis arm |

---

## 14. A staged plan

Ordered so that each stage de-risks the next, and the cheapest things that can invalidate the design
happen first.

| Stage | What | Depends on | Why here |
|---|---|---|---|
| **0** | Identity carry-through: `filenames`, `pr_numbers`, `identifiers`, and the `method` and `ast` spans, through the loader | nothing | Nothing can name or place an edit without it. The first part is about three lines, with no rebuild |
| **1** | The incremental rebuild as a pure function, and the null-edit test: rebuilding the unedited source reproduces the stored graph and score exactly | 0 | Every evaluation goes through the rebuild. If it does not reproduce, every counterfactual is wrong |
| **2** | Edit-unit export; kinds 1, 2, 3a and 3b; rules R1 to R8; the feature provenance registry | 1 | Everything that needs no model |
| **3** | Fix-evidence extraction (the fix lines and the fix diff), then **D0**, the go or no-go | 1, 2, the traced fixes | Decides whether repair wording is supported at all. The extraction is shared with the labels (Decision 5) |
| **4** | The code query with tiers 0 and 1; explanation object 2.0; templates; SARIF | 2, 3 | The first end-to-end artefact anyone outside the team can read |
| **5** | The code model for tier 2: kinds 3c and 4 | 4, D0 passed, the department GPU | The only stage that needs a model, and it is not worth building if D0 fails |
| **6** | The fixed-context, practices and cosmetic queries; the lead table | 4 | Completes the four questions |
| **7** | The evaluation harness and baselines, including static-analysis warnings and the GNNExplainer baseline of Appendix A | 4 to 6 | Measures D1 to D8 |
| **8** | Rendering surfaces (check run, diff previews), then D6 | 7 | The developer study needs the finished surface |

**Dependencies outside this document.** The per-type readout, the `method` and `ast` nodes in the
loader with the empty-type policy, the frozen split and the training-set normaliser, and the Phase-C
model for every reported result. What the graph has to provide is listed in
[EXTENDING_THE_GNN.md §5.7](EXTENDING_THE_GNN.md#57-what-the-counterfactual-explainer-needs-from-the-graph).

**Stages 0 and 1 are the ones to do next.** They need no risk types, no labels and no GPU. They
answer the question that could sink the whole approach early: can the pipeline rebuild one file of a
stored pull request and reproduce the stored graph exactly? A smoke run of D0 on the current binary
model can follow straight after, to test the harness.

---

## 15. The honest difficulties

**The evidence that counterfactuals localise better is thin.** Chu et al.'s counterfactual explainer
was only slightly ahead of GNNExplainer, and behind it on one of four models, with statement
precision around 13 to 14 percent for both. The case for counterfactuals is actionability, and it
has to be evaluated as that, in D6, not assumed from D4.

**The model may not respond to code.** For the three reasons in [Section 11](#11-is-the-model-listening-to-code).
If D0 fails, the engine still produces localisation and context notes, but no repair wording.

**Removal is cheap, and size is the cheapest lever.** Removing code always lowers churn, and churn is
the strongest single size signal. Without the size check, the engine would mostly report "remove
what you added", which is useless. D8 measures how much of the output the size check removes.

**Added files are coarse by default.** With `AST_NODES_FOR_ADDED_FILES` off, edits in new files act
only through method measurements and churn. Turning it on costs a rebuild, a retrain and 11.4 times
the `ast` nodes on the measured sample.

**The cost is real.** Every candidate is a rebuild and a forward pass. Large PRs hit the budget, and
the coarse-to-fine tier 0 and the "too large to search" state exist for that. D7 measures it.

**The code model brings its own problems.** It needs a GPU for beam decoding at a useful speed. Its
training data very likely includes Kafka, so it may remember the real fix. And its likelihood is a
proxy for plausibility, not a measure of it, which is why D2 includes human ratings.

**The edit policy is weaker than compiling.** A counterfactual parses and uses only names already in
the file. It may still fail to type-check, and its behaviour is never tested. That is said on every
counterfactual.

**Some targets may be unreachable.** With four independent outputs and R6, clearing one risk type
without raising another may need more than three edits. Those targets end as partial results, and
D1 reports how often.

**The dependence edges are approximate.** If Decision 3's arm is used, the edges come from an
intra-procedural analysis without types or aliasing. They are checked against Joern on a sample, and
the disagreement is reported.

**The context query touches people.** It compares a contributor's context with typical ones. It is
never phrased as a statement about the person, its raw values never leave the internal
serialisation, and its only action is "allocate more review time". This needs stating in the ethics
section of the thesis, not only here.

**Counterfactual hints can be gamed.** A developer who learns which edits clear a flag can satisfy
the model without lowering the real risk. The size check and the cosmetic query catch the cheapest
forms. The broader answer is that hints are advisory: they must never gate a merge.

**Novelty is plausible but not established.** Source-realisable counterfactuals for a heterogeneous
PR graph, scored through a full rebuild, do not appear in the papers read for this design. A proper
related-work search is needed before claiming it.

**It explains the model, not the world.** The strongest honest claim is: *this edit changes what the
model predicts.* The language rules keep the report inside that claim, and they are a hard
constraint, not a stylistic preference.

---

## Appendix A: What changed from the factual design

The earlier version of this document, presented to the supervisors in September 2026, designed
**factual** explanations: GNNExplainer masks over the graph, one per predicted risk type plus one on
the coarse head, showing what the model relied on. That design is summarised here, because two
parts of it survive. GNNExplainer is now an evaluation baseline, and the library facts it depends on
are still true.

### What changed, and why

| Factual design | Now | Why |
|---|---|---|
| GNNExplainer masks are the explanation | GNNExplainer is a baseline for D4 only | The requirement asks what would change the verdict. A mask says what was relied on |
| The "evidence split", a share of coarse-mask weight on process nodes | the fixed-context query | A direct test with real contexts replaces a share of mask weight, which was never a share of causation |
| The sidebar rule and the three-way abstain | the lead table and the report states | The same intent, decided by query outcomes instead of mask concentration |
| Language rules that forbade any suggestion of change | language rules 2.0: counterfactual conditionals allowed, "fix" still forbidden | A counterfactual is a conditional about the model, not a repair claim |
| Masks are random-initialised, so explanations are only reproducible under a seed | the engine is deterministic by design (R8) | Stability becomes input stability (D5), not seed stability |
| The tightest-node rule turned mask weight into lines | kept for the baseline's line output | Counterfactual edits are statement units, so the engine does not need it |
| PGExplainer, Captum and attention as comparison methods | kept as optional baselines | They describe the factual question, which is still worth comparing against |
| Explanation object 1.0 | object 2.0 | Counterfactuals, partial results and probe outcomes replace findings and masks |

### The baseline still has to run, so these facts stay

Every claim below was checked against the **pinned** `torch-geometric==2.7.0` source.

#### Heterogeneous masks reach our layers

GNNExplainer's paper already anticipates typed edges with one mask per edge type, and PyG 2.7
implements it: `GNNExplainer.forward` branches on `isinstance(x, dict)`, builds a mask dictionary
keyed by node type and by edge type, and returns a `HeteroExplanation`. The masks reach our
convolutions because of how PyG looks them up:

```python
# torch_geometric/explain/algorithm/utils.py, set_hetero_masks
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

It walks the model for any `ModuleDict` and looks up edge types by the `'__'.join(...)` key, which
is how `HeteroConv` stores its per-edge-type convolutions. Our `HeteroGNN` builds a `ModuleList` of
`HeteroConv` layers
([model_definition.py:77-88](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L77-L88)),
so the masks land on the right convolutions with no change to the model.

One near-miss is worth an assertion in any smoke test. The model also has `self.input_projs`, a
`ModuleDict` keyed by node type
([model_definition.py:48-55](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L48-L55)).
`set_hetero_masks` iterates it too, fails every edge-type lookup, and continues. Harmless, but it
would be a silent failure if the key formats ever collided.

#### The library has no multi-label mode

`ModelConfig` accepts exactly three modes:

```python
class ModelMode(Enum):
    binary_classification = 'binary_classification'
    multiclass_classification = 'multiclass_classification'
    regression = 'regression'
```

Our risk head is four independent sigmoids, which neither multi-class mode describes. Each output
genuinely is a binary classifier, so a thin wrapper that exposes one logit at a time makes
`binary_classification` an honest description:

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

The adapter does three jobs: it selects one head output; it translates the calling convention,
because `HeteroGNN.forward` takes a single `HeteroData`
([model_definition.py:103](../../HeterogeneousGraphBuilding/graph_training/model_definition.py#L103));
and it supplies the non-tensor attributes, because `forward` reads `data.y.device` on its first line
and `data['pr'].is_main` for the readout. Reading the device off the label also means the model
cannot run on an unlabelled PR, which is the production case, so taking the device from any node
tensor is worth fixing anyway.

```python
explainer = Explainer(
    model=SingleRiskAdapter(model, RISK["bug"], template=graph),
    algorithm=GNNExplainer(epochs=200),
    explanation_type='model',           # explain the prediction, not the label
    node_mask_type='attributes',        # per node, per dimension
    edge_mask_type='object',            # one scalar per edge
    model_config=dict(
        mode='binary_classification',
        task_level='graph',
        return_type='raw',
    ),
)
explanation = explainer(graph.x_dict, graph.edge_index_dict, target=torch.tensor([1]))
```

`explanation_type='model'` is the right choice for the D4 baseline. Switching to `'phenomenon'`
would let the explainer optimise toward the label and quietly inflate its localisation score.

### What one mask actually contains

GNNExplainer turns two sets of knobs at once. An **edge mask**, one knob per edge, and a **node
feature mask**, one knob per node per feature. Both are optimised against the same objective, keep
the prediction while switching off as much as possible, with a size penalty and an entropy penalty
that pushes each knob toward 0 or 1. In PyG the weights are `edge_size = 0.005`, `edge_ent = 1.0`,
`node_feat_size = 1.0` and `node_feat_ent = 0.1`.

With `node_mask_type='attributes'`, the node feature mask is a matrix with one row per node and one
column per feature, and it answers two questions depending on how it is read:

| Read the matrix | You get | Which answers |
|---|---|---|
| Sum across features, one row at a time | per-node importance | **where**: which file, which method |
| Sum across nodes, one column at a time | per-feature importance | **what about it**: which property |
| A single cell | this node, this property | the line a reviewer reads |

So a factual report line is a join of three things: the mask says which measurement to report, and
the node's stored feature vector says what that measurement contains.

**The columns are not all reportable.** When the text embeddings are enabled, a file node carries
ten named measurements and a 768-dimensional embedding, so over 95 percent of the columns are
embedding dimensions that mean nothing to a person. Those columns are summed into one score standing
for the text as a whole, and only the named columns are reported individually.

### The baseline's selection rules

D4 compares the counterfactual engine with GNNExplainer on the lines a later fix touched, so the
baseline needs a fixed way to turn a mask into lines. These are the three selection rules of the
factual design, kept for that purpose.

**Rule 1: findings are anchored on methods.** A method becomes a finding if its own `method` node
scores above threshold, or if any of its `ast` nodes does. The finding's score is the larger of the
two.

**Rule 2: the tightest node.** Syntax nodes nest, so a parent inherits much of its children's
relevance, and reporting the highest-weight node would often report the outermost one. The rule:

1. Start from the `ast` nodes retained after mask thresholding.
2. For each retained node, if a retained child carries at least `rho` of the parent's score, descend
   to that child. Default `rho = 0.8`.
3. Stop when no child qualifies, and emit that node.
4. Deduplicate by containment: where two emitted spans nest, keep the inner one.
5. Cap at `max_locations = 3` per finding, by score.

Ties go to a node whose edit action is not `unchanged`, then to the smaller span, then to the lower
start line.

**Rule 3: one line per method, not one per node.** Grouping happens before ranking, so the output
length is bounded by the number of methods involved.

### The other factual explainers

Four methods in PyG 2.7 could serve as factual baselines. Every cell was read out of the 2.7.0
source.

| | GNNExplainer | PGExplainer | CaptumExplainer (IG) | AttentionExplainer |
|---|---|---|---|---|
| Heterogeneous graphs | yes | yes, `HeteroConv` is in `SUPPORTED_HETERO_MODELS` | yes | yes |
| Node-feature mask | **yes** | **no**, `node_mask_type` must be `None` | yes | **no** |
| Cost per instance | about 100 to 200 optimisation steps per mask | one MLP forward, after one training run per risk type | about 50 forwards | free, read off the weights |
| Same answer on a re-run | **no**, masks are randomly initialised | yes at inference | yes | yes |
| Hard requirement | none | must be trained; `phenomenon` only, so pass the model's own prediction as target | none | **needs GAT layers**; ours is SAGE |

**PGExplainer** trains one small MLP that predicts edge importance from the two endpoint embeddings,
so it is deterministic at inference and can use the embedding cache. It has no feature mask and no
class input, so per-type explanations need one trained explainer per risk type. **Integrated
gradients** is the standard gradient baseline, the GRAD of the GNNExplainer paper. **Attention**
would explain a different model, a GAT variant we would have to train. **A random mask** of the same
size stays in as the floor.

`torch_geometric.explain.metric` exports `fidelity`, `characterization_score`,
`fidelity_curve_auc`, `unfaithfulness` and `groundtruth_metrics`. For the baseline, fidelity must be
computed with node masks included, because SAGE's root term is not carried by edges
([Section 11](#why-deleting-graph-edges-is-a-weak-lever-here)).

### Grounded rendering, if it is ever used

The report is rendered from templates. A language model that rewords the templated text stays
possible as an optional arm of D6, under the same constraints as before: it receives only the shared
explanation object, it may not rank, filter or add, numbers are copied and never generated, and the
templated version is produced every time and is what Group D measures. The system prompt, updated
for counterfactuals:

```text
You render a pre-computed explanation into prose. You do not analyse code and you
do not form opinions about it.

INPUT
  A JSON explanation object. It is the only information available to you.

RULES
  1. Report only what is in the object. Never introduce a counterfactual, edit,
     file, method, line number or measurement that does not appear in it.
  2. Never reorder, merge or omit counterfactuals. The order in the object is the
     order of your output.
  3. Never generate a number or a code fragment. Copy them verbatim.
  4. Describe what would change the model's verdict. Never state or imply that
     code is defective, or that an edit fixes or prevents anything.
  5. Every code counterfactual ends with: "Behaviour not tested."
  6. Never describe the contributor. Context labels are copied verbatim.
  7. If a field is absent, say nothing about it.

NEVER USE
  fix, fixes, will prevent, prevents, is buggy, causes, should, must, needs to,
  if the author were, if you were, vulnerable, unsafe, dangerous

OUTPUT
  One short paragraph per counterfactual, in order. Plain text.
```

The prompt is a request, not a safeguard. The safeguard is the check that runs afterwards: every
number, path, identifier and code fragment in the output must appear in the object, no NEVER USE term
may appear, and the count and order must match. Anything that fails is discarded, and the templated
sentence is used instead.

---

## Appendix B: Corrections to the proposal

Line numbers refer to `Project Proposal.md`. **No edits have been made to the proposal itself.** The
suggested wording is here to apply. Corrections 1 to 5 were written against the factual design;
their status under the counterfactual design is noted on each. Correction 6 is new, and the largest.

### Correction 1: the line-level claim is right, the cross-reference is not

**Where:** §9.5, line 886. *"The masking mechanism also extends to individual lines once the
syntactic parse tree is linked into the graph, as described in Section 3.6.6, and without change to
the method layer."*

**Status: the cross-reference fix still applies. The suggested wording is superseded by
Correction 6.** §3.6.6 is *Handling code that will not parse*. The section describing syntax nodes
entering the graph is §6.6.

### Correction 2: the determinism claim

**Where:** §9.7, line 898. *"explanations will be created deterministically and repeated under
controlled variation. The result of this is that their stability can be measured rather than
assumed."*

**Status: the claim becomes true, with a different meaning.** For GNNExplainer it was false, because
its masks start random. The counterfactual engine is deterministic by design (R8). What remains to
measure is input stability: whether small, meaningless changes to the input change the explanation.

**Suggested replacement:**

> Explanations are generated deterministically, so the same pull request always receives the same
> explanation, and every explanation is recorded with the model, code-model version and search
> budget that produced it. Determinism is not the same as stability. Stability is measured directly,
> by checking whether changes that should not matter, such as whitespace, comments or renaming a
> local variable in unrelated code, change the explanation.

### Correction 3: a feature mask needs a stated aggregation rule

**Where:** §9.3, line 868, and Table 3 at line 759.

**Status: applies to the GNNExplainer baseline only.** The counterfactual engine never reports
individual features, so the rule in
[What one mask actually contains](#what-one-mask-actually-contains) is needed only for the baseline.

### Correction 4: a broken cross-reference

§9.5 cites "Section 3.6.6" for the parse tree entering the graph. The intended target is §6.6,
*Alternatives considered*, item (b). Two other references to "Section 3.6" in §9.5 and §7.4 use the
chapter-prefixed numbering inconsistently with the section headings, which are unprefixed.

**Status: still applies.**

### Correction 5: §9.2 is right about LIME and SHAP, and overshoots

§9.2 concludes that feature attribution is insufficient and retains it "as a complementary view and
as a baseline only". Correct for LIME and SHAP over the tabular features. But it does not
distinguish those from gradient attribution applied to the graph model itself, which is
deterministic, structural, and the GRAD baseline of the GNNExplainer paper.

**Status: still applies, for the baseline set.**

### Correction 6: §9 needs rewriting around counterfactuals

**Where:** all of §9, which describes the factual design.

**Why:** the requirement changed. The explanation must now say what change would alter the verdict,
in terms a developer can act on.

**Suggested replacement for the core of §9:**

> The explanation component produces counterfactual explanations. For each verdict the model gives
> on a pull request, it searches for a small edit to the pull request's own source code after which
> the model no longer gives that verdict. Edits are made to the source rather than to the graph. Each
> candidate is rebuilt into a graph by the same deterministic pipeline used in training, so every
> derived feature stays consistent and every counterfactual is a parseable program.
>
> Candidates come from three places. The pull request's own edit script supplies removals of added
> statements, restorations of removed ones, and reversions of changed expressions. Operator and
> literal substitutions are enumerated. A small fill-in-the-middle code model proposes single
> identifiers and single statements from the surrounding code. A deterministic search returns up to
> three subset-minimal counterfactuals per verdict.
>
> The same engine answers three further questions, each with a different set of things it may change:
> whether typical context would clear the verdict, whether splitting the pull request or adding tests
> would, and whether a change of wording alone would, which marks the prediction as fragile.
> Counterfactuals are statements about the model and are presented as such. Before any counterfactual
> is presented as a direction for change, a precondition experiment establishes whether the model
> responds to the changes developers actually made to fix these pull requests.

**The experiment numbering in Chapter 4 also changes.** The mapping from the old Group D to the new
one is in [Section 13](#13-evaluation).

---

## Appendix C: Supervisor presentation of September 2026 (superseded)

> **Superseded design.** These are the four slides and the script that presented the factual design
> in September 2026. They are kept unchanged for the record. The only change is that the script's
> headings moved down one level, so that the script sits inside this appendix. The slides describe
> GNNExplainer masks as the explanation, which is now only an evaluation baseline. The current
> design is sections 1 to 15 above, and what changed is in
> [Appendix A](#appendix-a-what-changed-from-the-factual-design).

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

### Presentation script

#### Slide 1 — What an explanation has to answer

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

#### Slide 2 — The approach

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

#### Slide 3 — What the reviewer sees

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

#### Slide 4 — Comparison, and corrections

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

#### Likely questions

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
