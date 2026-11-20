# Process or Code? An Empirical Study Design

**What a pull request risk model relies on, and whether its explanations can reach the code that was
actually broken**

> **Status: study design for review. Steps S0 and S3 were run on 19 October 2026, and S1, S2, S5 and
> part of S7 by 23 October 2026.** The code for Stage 1 is in [study/](../../study/README.md), and the
> results so far are in `study/results/Stage1_Results.xlsx`. Amended on 23 October 2026: process
> inputs are now studied as a whole, not only through new authors ([Section 1.5](#15-amendment-of-23-october-2026)).
> Numbers marked *measured* were taken from the local PRismBench database on 19 October 2026.
> Everything else is a plan.
>
> Prepared by Thejitha Abeyrathna and Theekshana Wijerathne. The PDF edition for the supervisors is
> [Empirical_Study_Design.pdf](Empirical_Study_Design.pdf).
>
> It builds on [EXPLAINABILITY.md](../design/EXPLAINABILITY.md),
> [EXTENDING_THE_GNN.md](../design/EXTENDING_THE_GNN.md) and the discussion paper
> [*Process Features in the Two-Head Design*](Process_Features_Two_Head_Design.pdf) (13 October 2026).

---

## Contents

- [In one page](#in-one-page)
1. [Why an empirical study](#1-why-an-empirical-study)
2. [Words used in this study](#2-words-used-in-this-study)
3. [What the study is based on](#3-what-the-study-is-based-on)
4. [The research questions](#4-the-research-questions)
5. [The study at a glance](#5-the-study-at-a-glance)
6. [Shared setup](#6-shared-setup)
7. [RQ1: What does the current model rely on?](#7-rq1-what-does-the-current-model-rely-on)
8. [RQ2: What do the current model's counterfactuals change?](#8-rq2-what-do-the-current-models-counterfactuals-change)
9. [RQ3: Do the current model's explanations reach the damaged files?](#9-rq3-do-the-current-models-explanations-reach-the-damaged-files)
10. [RQ4: Does seeing the code add anything beyond size and history?](#10-rq4-does-seeing-the-code-add-anything-beyond-size-and-history)
11. [RQ5: Do the extended model's counterfactuals reach the damaged lines?](#11-rq5-do-the-extended-models-counterfactuals-reach-the-damaged-lines)
12. [Threats to validity](#12-threats-to-validity)
13. [Order of work](#13-order-of-work)
14. [How the results feed back into the methodology](#14-how-the-results-feed-back-into-the-methodology)
- [References](#references)

---

## In one page

**Why this study.** Our methodology so far rests on design arguments. The supervisors asked for
evidence: an empirical study whose results either justify the methodology or show where it is wrong.
They also raised a specific concern. The model may flag a change because its author is new, when what
matters is the damage the change did to the code.

**The question underneath both requests.** Both come down to one question:

> **Does the model, and the explanation it gives, rely on *who wrote* a change, or on *what the change
> does*?**

A second question follows from it:

> **Can the explanation point at the code that was actually broken?**

We can check the second question, because for most risky pull requests we know which files a later
bug fix changed.

**Two stages.**

| Stage | Model studied | Can it start now? | Research questions |
|---|---|---|---|
| 1 | the current model, inherited from the previous team | yes | RQ1, RQ2, RQ3 |
| 2 | our extended model, which also sees the changed code | after the extended model is built | RQ4, RQ5 |

**Five research questions.**

| | In plain words | Tests decision |
|---|---|---|
| **RQ1** Reliance | What does the current model rely on: the author's history, the size of the change, or the change itself? | M1, M2 |
| **RQ2** Counterfactuals | What are the smallest changes that flip the current model's prediction, and could a developer actually make them? | M3 |
| **RQ3** Reaching the damage | Do the current model's explanations point at the files the later fix changed? | M1, M4 |
| **RQ4** Code evidence | Once the model can see the changed code, does that add anything beyond size and author history? | M1, M2 |
| **RQ5** Explanations that reach the code | Does the extended model react to real fixes, and do its counterfactuals point at the lines the fix changed, equally across process profiles such as new and experienced authors? | M3, M4 |

The decisions M1 to M4 are the four parts of our methodology that the study tests. They are listed in
[Section 1.2](#12-what-our-methodology-currently-claims).

**What we expect, and what would change our plans.**

- We expect the current model to rely mostly on size and author history, and its explanations to
  point at authors and big files rather than broken code. If that is wrong, the supervisors' concern
  matters less than we think, and parts of our explanation design can be simplified.
- We expect the changed code to add information that size alone does not. If it does not, the
  syntax-tree part of our graph is not justified and we fall back to simpler method measurements.
- We expect the extended model to react to real fixes. If it does not, our explanations may only say
  *where* the concern sits. They may not suggest *what to change*.

Every RQ states in advance which result would change the methodology
([Section 14](#14-how-the-results-feed-back-into-the-methodology)). That is what lets the study say
"no".

---

## 1. Why an empirical study

### 1.1 What an empirical study is

An **empirical study** collects evidence by observing or experimenting on real data. It then analyses
that evidence to answer questions that were written down before the analysis started.

It is different from the two things we have done so far.

| | Question it answers | Example from our project |
|---|---|---|
| Literature review | What did other researchers find? | CFExplainer localises vulnerable statements only slightly better than GNNExplainer, and not on every model |
| Design argument | Why do we think our approach should work? | Editing the source keeps every derived feature consistent |
| **Empirical study** | **What actually happens when we test it on our data?** | **How often do the model's explanations hit the files a later fix changed?** |

A negative result is still a result. Finding that an explanation method does not beat a simple
baseline is useful, as long as the experiment was fair and stated in advance.

### 1.2 What our methodology currently claims

Our methodology makes four decisions. Each is argued today, and none is measured yet.

| | Decision | Why we believe it today | What has not been measured |
|---|---|---|---|
| **M1** | Show the model the changed code: add **method** and **syntax-tree (AST)** nodes to each pull request's graph | The current model's 41 inputs contain nothing about what the code does. Under its current readout, one AST node would carry about 1 part in 556 of a prediction | Whether seeing the code improves prediction beyond size, and whether it improves explanations |
| **M2** | Keep **process features** (author history, commits, PR size and text) as inputs to the concern score, but never present them as the explanation. Read each node type separately (**per-type readout**) | "The author is new" is a risk factor, not a finding. Process features are standard and useful in defect prediction | How much the current model relies on them, whether code alone is enough, and whether author information distorts the code evidence |
| **M3** | Explain with **counterfactuals made by editing the pull request's source** and scoring it again, limited to changes a developer could make. Never "if the author were different" | Editing the graph directly gives inputs no real pull request could produce, and deleting edges cannot express "add a null check" | How often graph-level counterfactuals are unrealistic or not actionable on our model, and how often realistic ones exist |
| **M4** | Judge explanations against **the actual damage**: the code a later fix changed. Allow "change this" wording only if the model reacts to real fixes more than to random edits | The fix evidence exists for most risky pull requests | Whether any explanation reaches it more often than simple baselines, and whether the model reacts to real fixes at all |

### 1.3 The supervisors' concern, and why it belongs in this study

Paraphrased, the concern was:

> "Process nodes are part of the graph, and new authors may well make more mistakes. But rather than
> saying that the author being new is a risk, the work should find the actual damage the author did to
> the code."

New authors are the example the feedback used, not the limit of the concern. It covers every
**process input**: anything that describes who wrote a change, how it was put together or how it is
described, rather than what the change does. "This author's earlier PRs were often buggy", "this PR
was assembled from many commits" and "the description is short" raise the same question as "the
author is new".

It contains two separate questions, and the study answers both.

| Question | What it asks | Answered by |
|---|---|---|
| **Input** | Should process signals (author history, how the PR was assembled, how it is described) be inputs to the model at all? | RQ1 measures how much the current model relies on them. RQ4 tests whether code alone is enough |
| **Explanation** | When a pull request is flagged, does the reviewer see the damage or the process context? | RQ2 and RQ3 on the current model. RQ5 on the extended model, split by process profile |

A useful distinction runs through the whole study:

- A **risk factor** raises the odds of a problem. "This is a first contribution" and "this author's
  earlier PRs were often buggy" are risk factors. A reviewer cannot check them or act on them, and
  they describe a person or a process rather than the change.
- A **finding** shows what is wrong and where. "A null check was removed at line 86" is a finding. A
  reviewer can check it, and it describes the change itself.

A doctor uses age and smoking history to decide how carefully to screen a patient. The diagnosis comes
from what the scan finds. The study measures how much our model behaves like the first part and how
much like the second.

```mermaid
flowchart LR
    C["Supervisors' concern<br/>find the damage,<br/>not the author"]
    Q1["Input question<br/>should author history<br/>be a model input?"]
    Q2["Explanation question<br/>does the reviewer see<br/>the damage or the author?"]
    R1["RQ1<br/>how much does the<br/>current model use it?"]
    R4["RQ4<br/>is code alone<br/>enough?"]
    R23["RQ2, RQ3<br/>what do the current<br/>model's explanations show?"]
    R5["RQ5<br/>do the new explanations<br/>reach the damage, for new<br/>and experienced authors?"]
    C --> Q1
    C --> Q2
    Q1 --> R1
    Q1 --> R4
    Q2 --> R23
    Q2 --> R5
```

*Figure 1. How the supervisors' concern maps onto the research questions.*
**How to read it:** the concern on the left splits into an input question and an explanation question.
Each is answered on the current model first (RQ1, RQ2, RQ3) and then on the extended model (RQ4, RQ5).

### 1.4 A study that can say "no"

For every RQ we write down, before running anything, which result would make us change the
methodology. This protects against reading the results to suit the design we already like.
[Section 14](#14-how-the-results-feed-back-into-the-methodology) collects these rules in one table.

This document is committed to the repository before any experiment runs. The commit date then shows
that the rules came before the results.

### 1.5 Amendment of 23 October 2026

After the planned RQ1 measurements had run, the team noted that the design narrowed the supervisors'
concern twice: process inputs to author history, and author history to new authors. The concern is
about process inputs in general (Section 1.3). The design is amended as follows. The earlier text is
kept in the repository history.

| Change | Where | Status |
|---|---|---|
| Two GNN and tabular settings that remove all process inputs at once, or keep only them | RQ1 (b), Section 7.3 | added after the first RQ1 results, so **exploratory** |
| A swap of every PR-level process input, next to the author-history swap | RQ1 (c), Section 7.3 | added after the first RQ1 results, so **exploratory** |
| Error rates by six process profiles, each read against the size-only model, in place of the first-time split alone | RQ1 (c), Section 7.3 | added after the first RQ1 results, so **exploratory** |
| RQ5 split by process profile instead of by author experience alone | Section 11 | made before any RQ5 result, so it replaces the plan |

The planned analyses are still run and reported as planned, including the first-time split and the
decision rules in Section 14. Where an exploratory result qualifies a planned one, both are reported.

---

## 2. Words used in this study

Terms are grouped by topic. Each one is also explained where it first matters.

**About pull requests and data**

| Term | Meaning in this study |
|---|---|
| **Pull request (PR)** | A proposed change to a project, made of one or more commits that touch one or more files |
| **Process features** | Facts about *how* the change was made and *who* made it: the author's history, number of commits, timing, the PR's title and description |
| **Code features** | Facts about *what the change does* to the code: which methods changed, which statements were added or removed, how the syntax tree changed |
| **Size** | How big the change is: lines added and deleted (**churn**), files touched, commits |
| **Size confound** | Bigger changes are both more likely to contain a bug and more likely to be labelled buggy. A model can look clever just by noticing size. Any claim that code helps must beat a model that already knows size |
| **SZZ** | A standard method for labelling changes. Start from a bug fix, find the lines it changed, and use `git blame` to find the earlier commit that last touched them. That earlier commit is labelled **bug-introducing**, and so is the PR it belongs to |
| **Fix evidence, "the damage"** | For a buggy PR, the files and lines that the later fix changed inside that PR. This is our ground truth for "the actual damage" |
| **Tangled change** | A commit that mixes unrelated changes, such as a bug fix and a clean-up. SZZ then traces the unrelated lines back too, and blames code that had nothing to do with the bug |

**About the model and its explanations**

| Term | Meaning in this study |
|---|---|
| **Prediction, flag** | The model's output for a PR. "Flagged" means the model predicts it is risky |
| **Counterfactual** | The smallest change to the input after which the model's prediction changes (**flips**). It answers "what would have to be different for this PR not to be flagged?" |
| **Edit space** | The rules for which changes a counterfactual search may try. Different rules give different counterfactuals |
| **Realisable** | A changed input is realisable if a real pull request could produce it. Moving one file's change into a separate PR is realisable. Setting "the author's prior bug rate" to a new value is not |
| **Actionable** | The author could actually make the change before merging. Editing code is actionable. Changing who wrote the PR is not |
| **Cosmetic** | A change to wording only, such as making the PR description longer. It can move the score without lowering the risk |
| **Factual explanation** | An explanation of what the model relied on, such as a **GNNExplainer** mask that highlights important nodes and features |
| **Occlusion** | Remove one part of the input, score again, and see how much the prediction drops. A big drop means that part mattered |
| **Context swap** | Replace only the author's history with that of another real author, keep the change the same, and score again |
| **Localisation** | Whether an explanation points at the place that was actually broken |

**About experiments and statistics**

| Term | Meaning in this study |
|---|---|
| **Baseline** | A simple method that any new method must beat, such as "always pick the largest file" |
| **Ablation** | Train the model with one part removed and see how much worse it gets. The drop shows how much that part mattered |
| **Arm** | One version of the experiment, such as "code only" or "code and process". Arms are compared on the same data |
| **Time-ordered split** | Train on older PRs and test on newer ones, as happens in real use. This stops the model learning from the future |
| **Cold start** | Testing on a project the model has never seen, which has no history yet |
| **Seed** | The number that fixes the random choices in training. Five seeds show how much results move by chance |
| **ROC-AUC** | How well the model ranks buggy PRs above clean ones. 0.5 is a coin toss and 1.0 is perfect |
| **PR-AUC** | Like ROC-AUC but focused on the buggy class. It shows problems that ROC-AUC can hide |
| **MCC** | One number between -1 and 1 summarising all four cells of the confusion table. 0 means no better than chance |
| **Effort-aware recall (Recall@20%Effort)** | Review PRs in the model's order, riskiest per changed line first, until 20% of all changed lines are reviewed. The share of buggy PRs found by then. It rewards finding bugs without reviewing everything |
| **Confidence interval (CI)** | A range that likely contains the true value. Here, computed by **bootstrap**: resample the test PRs many times and see how much the result moves |
| **Paired test** | Compares two methods on the *same* PRs, which is more sensitive than comparing averages. We use the **Wilcoxon signed-rank test** |
| **Effect size (A12)** | How big a difference is, not just whether it exists. 0.5 means no difference. 0.56, 0.64 and 0.71 are the usual small, medium and large thresholds |
| **Cohen's kappa** | How much two human raters agree beyond chance. 0 is chance, above 0.6 is substantial agreement |
| **hit@k, MRR** | Localisation scores. **hit@1**: is the top-ranked place a damaged one? **hit@3**: is one of the top three? **MRR**: the average of 1 divided by the rank of the first damaged place |

---

## 3. What the study is based on

### 3.1 The data

The study uses **PRismBench**, the corpus collected by the previous team, which is held in a local
MongoDB database. It contains merged pull requests with their commits, changed files, author history
and linked Jira issues.

**Kafka is the main project.** *Measured:*

| | Count |
|---|---|
| Kafka PRs in the feature table | 6,993 |
| ...of which have file-level data | **4,399** |
| ...labelled buggy | **2,340 (53.2%)** |
| ...labelled clean | **2,059** |

The other 2,594 Kafka rows have no file data. *Measured:* they are all PRs created between 25 January
2023 and July 2026, so the file fetch stopped around February 2023. They are left out on purpose. A PR
is labelled clean only after two years without a bug, so the newest PRs cannot be clean yet: every
Kafka PR created in 2025 (313) and 2026 (67) is labelled buggy. Adding them would put years in which
only buggy PRs can exist into the test period. The study therefore uses the 4,399 PRs created from
December 2015 to February 2023. A later fetch could add PRs up to mid-2024, the last ones with a full
two-year watch, as a robustness check.

**How the labels are defined.**

- **Buggy:** SZZ traced a later bug fix back to a commit in this PR.
- **Clean:** the PR was merged, then watched for two years, and no bug was traced to it. The two-year
  window guards against calling a PR clean only because its bug has not been found yet.

**Why Kafka, and what else is available.** *Measured:*

| Project | Usable for | Reason |
|---|---|---|
| **Kafka** | everything | the only project with file-level data and enough PRs in both classes |
| **Camel** | second project: tabular parts of RQ1 now, cold-start tests in RQ4 later | 6,996 PRs in the feature table, 1,609 buggy (23.0%). No file-level data yet, so its graphs cannot be built until its files are fetched |
| Flink, Wildfly, Hibernate, Hadoop | not used | too few buggy PRs (52, 35, 0 and 228), and Hadoop has no feature table |

**A caution about the labels.** 53% buggy is high. SZZ labels are known to be noisy [8]. A large
change also has more lines that a later fix can be traced back to, so the noise tends to favour
large changes. In a comparison on HBase recorded in the FYP Journal, a PR-aware variant of SZZ kept
87 bug-inducing PRs where plain SZZ found 822. So the key results are repeated with a stricter label
([Section 6.6](#66-a-stricter-label-check)).

### 3.2 Ground truth for "the damage"

For a buggy PR we can trace exactly which of its files the later fix changed.

```mermaid
flowchart LR
    BUG["Bug report<br/>in Jira"]
    FIX["Fixing commit<br/>changes some lines"]
    BLAME["git blame<br/>who last touched<br/>those lines?"]
    BIC["Bug-introducing<br/>commit"]
    PR["Our pull request<br/>contains that commit"]
    DMG["Damaged files<br/>files of this PR that<br/>the fix changed"]
    LINES["Damaged lines<br/>Stage 2 only"]
    BUG --> FIX --> BLAME --> BIC --> PR
    FIX --> DMG
    PR --> DMG
    DMG --> LINES
```

*Figure 2. From a bug report to the damaged files of a pull request.*
**How to read it:** follow the arrows from the bug report to the PR. The fix and the PR together give
the damaged files: the files this PR changed that the fix later changed again. In Stage 2 this is
narrowed down to individual lines.

*Measured on Kafka:*

| | Value |
|---|---|
| Buggy PRs with at least one damaged file among their changed files | **2,300 of 2,340 (98.3%)** |
| Median number of files a buggy PR changes | 8 |
| Median number of damaged files | 2 |
| Chance that a randomly picked file is a damaged one | **33.1%** on average |

The last row matters. A method that picks one file at random is right a third of the time. So a
file-level hit is weak evidence on its own, and every localisation result is reported against this
random baseline. This is also one reason Stage 2 moves to methods and lines, where guessing is much
harder.

**Line level, for Stage 2.** The damaged lines are computed from the local Kafka clone: the lines of
the PR's final version that the fix changed. Two cautions apply throughout:

- A fix may also change lines that had nothing to do with the bug.
- Some bugs need several fixes, and we see all of them only if all are linked.

So the damaged lines are an approximate answer key, not a perfect one.

### 3.3 The models

**The current model (Stage 1).** A heterogeneous graph neural network:

| Part | Detail |
|---|---|
| Node types | PR, commit, file, author |
| Edge types | 10: four relations in both directions (PR and commit, commit and file, author and commit, author and PR), plus file-to-file and PR-to-PR links |
| Inputs | **41 numbers**: 13 on the PR node, 8 on the author, 10 on each commit, 10 on each file |
| Layers | two message-passing layers (GraphSAGE) |
| How it predicts | it reads only the main PR node at the end |

The graph builder can add two things to these 41 numbers, and the previous team's report used both.
So we study the current model in two configurations:

| | **A: the builder's default** | **B: as the previous team reported it** |
|---|---|---|
| Text and code embeddings | none | a 768-number CodeBERT vector on each PR (title and description), each commit (message) and each file (the first 128 tokens of its patch) |
| Similar past PRs | none | one earlier PR that shares a commit author, attached with its own commits, files and authors |
| What it cannot see | anything about what the code does | the structure of the change: each file is one truncated text vector, with no methods or lines |
| Used for | RQ1 to RQ3, because its inputs can be grouped, removed and swapped exactly | checking that the conclusions also hold for the model as reported, and measuring what the embeddings and the sibling PR add |

We retrain both on our frozen Kafka split with five seeds each. The defects we found in the inherited
code are fixed first: class weights now come from the training split only, a failed run can no longer
report an earlier run's checkpoint, seeds and kernels are fixed so a run can be repeated exactly,
inputs are normalised with statistics from the training split only, and every run saves its per-PR
predictions. The previous team's saved checkpoint is not used. It is the embedding variant, and
neither its training PRs nor its normalisation statistics were recorded, so it cannot be scored on our
split without the risk that it has already seen the test PRs. In model A the author node is the only
part of the graph that describes a person; model B adds the sibling PR.

**Simple baselines (Stage 1 and 2).** Published work shows that simple models are hard to beat in
this task. A model using only the number of added lines was competitive with deep learning approaches
[2]. So every comparison includes:

- **Logistic regression** and **gradient-boosted trees (XGBoost)** on the same 41 numbers. A PR has
  many commits and files, so their numbers are summed or averaged over the PR to give one row. On
  Camel, which has no file data yet, they use the PR and author numbers only.
- A **size-only** model: churn, files and commits. This is the floor any model has to beat.
- **Smallest first:** rank PRs by size, smallest first, with no model at all. For effort-aware
  measures this simple rule is known to beat many trained models [16], so a model must beat it there.

**The extended model (Stage 2).** The same graph plus **method nodes** (one per changed method) and
**AST nodes** (the changed part of each method's syntax tree). It reads each node type separately
(**per-type readout**), so code nodes can reach the prediction. It has two heads:

- the **concern head**, trained on the SZZ labels for every PR;
- the **risk-type head**, for Bug, Security, Performance and Maintainability.

Stage 2 studies the concern head only. Risk-type labels do not exist at scale yet, so the risk-type
head is left out of this study.

### 3.4 Methods borrowed from published work

The study does not invent its evaluation methods. Each part follows established practice.

| What we borrow | From | Used in |
|---|---|---|
| Effort-aware evaluation of change-level defect prediction | Kamei et al. 2013 [1] | every prediction result |
| Strong simple baselines, especially added lines | Zeng et al. 2021 [2] | RQ1, RQ4 |
| "Smallest first" as a baseline for effort-aware measures | Yang et al. 2016 [16] | every prediction result |
| Removing SZZ links that are impossible in time | da Costa et al. 2017 [15] | Section 6.6 |
| Training on the past and testing on the future | McIntosh and Kamei 2018 [3] | the data split |
| Checking explanations against the lines a fix changed | Pornprasit and Tantithamthavorn 2021 [4]; Ni et al. 2022 [5] | RQ3, RQ5 |
| Counterfactual success, edit size, graph edits | Lucic et al. 2022 [6]; Chu et al. 2024 [7] | RQ2 |
| Separating features a person can change from ones they cannot | Ustun et al. 2019 [9]; Karimi et al. 2021 [10] | RQ2 edit spaces |
| Natural, small edits to code | Cito et al. 2022 [11] | RQ5 |
| Factual graph explanations | Ying et al. 2019 [12] | RQ3, RQ5 baselines |
| Statistics for comparing randomised methods | Arcuri and Briand 2011 [13] | all RQs |
| Problems with SZZ labels | Herbold et al. 2022 [8] | Sections 6.6 and 12 |
| Threats to validity | Wohlin et al. 2012 [14] | Section 12 |

---

## 4. The research questions

| RQ | Question | What we expect (hypothesis) | Main measure | Decision it tests |
|---|---|---|---|---|
| **RQ1** | What does the current model rely on? | **H1.** Mostly size and author history. Swapping only the author flips a noticeable share of predictions, mostly for first-time authors. *Amended (1.5):* false flags concentrate on particular process profiles | drop in performance when a feature group is removed; flip rate under a context swap; error rates by process profile | M1, M2 |
| **RQ2** | What are the smallest changes that flip the current model's prediction, and could a developer make them? | **H2.** Most touch author history, size or wording. Few are realistic changes to the code | success rate; what changed; share that is realisable and actionable; human rating | M3 |
| **RQ3** | Do the current model's explanations point at the files the later fix changed? | **H3.** Barely better than "pick the largest file", and much of the explanation falls on the author and commits | hit@1, hit@3 and MRR against damaged files, versus baselines | M1, M4 |
| **RQ4** | Once the model sees the changed code, does that add anything beyond size and author history? | **H4.** Yes: code beats a size-only model on PRs of the same size | the four-arm comparison, overall and by size | M1, M2 |
| **RQ5** | Does the extended model react to real fixes, and do its counterfactuals point at the damaged lines, equally across process profiles? | **H5.** Real fixes lower the score more than random edits do. Counterfactuals hit damaged lines more often than baselines, in every process profile | fix replay test; line-level hit rates; process-profile split | M3, M4 |

---

## 5. The study at a glance

```mermaid
flowchart TB
    subgraph DATA["Shared basis"]
        K[("Kafka PRs<br/>4,399 with files")]
        GT[("Damaged files and lines<br/>from SZZ and git")]
        SPLIT["Time-ordered split<br/>frozen PR lists"]
        K --> SPLIT
    end

    subgraph S1["Stage 1: the current model, starts now"]
        M1["Current model<br/>41 numbers, no code<br/>retrained, 5 seeds"]
        RQ1["RQ1 Reliance<br/>group ablation,<br/>context swap"]
        RQ2["RQ2 Counterfactuals<br/>three edit spaces,<br/>blind rating"]
        RQ3["RQ3 Reaching the damage<br/>file rankings vs<br/>damaged files"]
        M1 --> RQ1
        M1 --> RQ2
        M1 --> RQ3
    end

    subgraph S2["Stage 2: the extended model, after it is built"]
        M2["Extended model<br/>plus method and AST nodes,<br/>per-type readout"]
        RQ4["RQ4 Code evidence<br/>four arms,<br/>size controlled"]
        RQ5["RQ5 Reaching the code<br/>fix replay, line-level<br/>localisation, author split"]
        M2 --> RQ4
        M2 --> RQ5
    end

    SPLIT --> M1
    SPLIT --> M2
    GT --> RQ3
    GT --> RQ5
    RQ1 --> DEC["Decision table<br/>which parts of the<br/>methodology hold"]
    RQ2 --> DEC
    RQ3 --> DEC
    RQ4 --> DEC
    RQ5 --> DEC
```

*Figure 3. The whole study.*
**How to read it:** both stages use the same data and the same frozen split. Stage 1 studies the model
we inherited and can start now. Stage 2 repeats the key questions on our extended model once it
exists. Every RQ feeds one decision table, which says which parts of the methodology the evidence
supports.

**Why study the current model first.** It gives a baseline for everything Stage 2 claims. If the
extended model's explanations reach the damage more often, Stage 1 shows *how much* more often. Stage
1 also needs no new modelling work, so it gives evidence soonest.

---

## 6. Shared setup

These rules apply to every RQ, so that results can be compared.

### 6.1 The split

PRs are ordered by creation date. The oldest 70% are used for training, the next 10% for validation,
and the newest 20% for testing. The lists of PR numbers are frozen in files, and every experiment
reads the same lists.

```mermaid
flowchart LR
    T["Train<br/>oldest 70%"] --> V["Validation<br/>next 10%"] --> TE["Test<br/>newest 20%"]
```

*Figure 4. The time-ordered split.*
**How to read it:** time runs left to right. The model never sees a PR from later than the ones it is
trained on.

**Why not a random split.** In real use the model scores tomorrow's PRs using what it learned from
yesterday's. A random split lets it learn from the future. That usually makes results look better than
they will be in practice [3].

*Measured on the 4,399 Kafka PRs:*

| Part | PRs | Period | Buggy |
|---|---|---|---|
| Train | 3,079 | December 2015 to May 2021 | 56.2% |
| Validation | 440 | May 2021 to December 2021 | 45.9% |
| Test | 880 | December 2021 to February 2023 | 46.4% |

The buggy share falls over time, from 61% of the PRs created in 2018 to 46% of those created in 2022.
Part of this is real change in the project. Part is that older PRs have had longer for their bugs to
be found ([Section 6.6](#66-a-stricter-label-check) deals with that). Either way, a decision threshold
fitted on the training years would be set for a buggier world than the test years. So every threshold
is chosen on the validation set, which sits next to the test period.

**One extra check: author history.** Author history must use only what was known before the PR being
scored. Otherwise the model can learn "this author's later PRs were buggy", which it could never know
in practice.

*Measured* (on all 4,399 PRs, `study/data/author_history_check.md`): the counts do use only earlier
PRs, and all 4,399 match a recount. But they count those earlier PRs' **final** labels, including bugs
that were found later.

| | PRs affected |
|---|---|
| An earlier PR is counted as buggy, but its bug was fixed only after this PR was created | **84.2%** |
| An earlier PR is counted as clean, but its two-year watch had not ended | **85.7%** |

On its own, the stored prior bug rate reaches a ROC-AUC of 0.580. A bug rate built only from labels
known at the time reaches 0.523. So the author-history inputs carry some information from the future.
RQ1 reports every author-history result with this caveat. The next step adds an RQ1 setting in which
author history is recomputed from the labels known at the time.

### 6.2 Seeds

Every model is trained with five seeds (42 to 46). We report the average and how much it varies.
Search methods that use randomness also use fixed, recorded seeds.

### 6.3 How prediction is measured

| Measure | Why it is included |
|---|---|
| ROC-AUC | the standard ranking measure |
| PR-AUC | shows weaknesses on the buggy class that ROC-AUC can hide |
| MCC | one honest summary of correct and wrong flags |
| Recall@20%Effort | how many buggy PRs a reviewer finds after reviewing 20% of the changed lines. PRs are reviewed in order of the model's score per changed line, as in [4, 5]. This is closest to how the tool would be used [1] |

PR-AUC has to be read against the share of buggy PRs in the test set (46.4%), because a model that
guesses gets about that much. Recall@20%Effort has to be read against the smallest-first rule from
[Section 3.3](#33-the-models).

### 6.4 How differences are judged

- Every number comes with a **95% confidence interval**, from 1,000 bootstrap resamples of the test
  PRs.
- Methods are compared on the **same PRs** (paired). For per-PR numbers we use the **Wilcoxon
  signed-rank test** and report the **A12 effect size** [13].
- When one RQ makes several comparisons, p-values are corrected with the **Holm method**, so that
  running many tests does not produce false discoveries.
- With about 880 test PRs, an ROC-AUC difference below about **0.02** is too small to call. We do not
  claim a win below that.

### 6.5 Controlling for size

Because size alone predicts so much, every comparison is also reported **within size quartiles**:
PRs are grouped into four equal bins by churn, and results are shown per bin. A gain that appears
only in the largest bin is probably a size effect, not a code effect.

*Measured on Kafka* (`docs/impl/GRAPH_FEATURE_EXPANSION_STATUS.md`): buggy PRs have a median churn of 509
lines against 116 for clean ones, and touch 11 files against 4. Per line of churn, buggy PRs have no
more AST nodes than clean ones (a median of 3 for both). So raw AST volume mostly restates size, and
any code result has to be checked this way.

### 6.6 A stricter label check

The key comparisons in RQ1, RQ3 and RQ4 are repeated with a **stricter label**. A buggy PR keeps its
label only if at least one of its SZZ links passes all three rules below.

| Rule | What it checks | Why |
|---|---|---|
| **Small fix** | the fixing commit traces back into at most 10 files | large fixes are often **tangled**: they mix the fix with unrelated changes, and SZZ then blames lines that had nothing to do with the bug |
| **Before the report** | the PR's commit is older than the bug report | a commit made after a bug was reported cannot have caused it [15] |
| **Within two years** | the fix came within two years of the PR's merge | a PR only counts as clean after two years without a bug. The same window for buggy PRs means older PRs no longer get extra time for their bugs to be found |

Buggy PRs with no link that passes all three are left out of the stricter analysis. They are not
relabelled clean, because failing a rule only shows that the evidence is weak.

*Measured on Kafka:*

| | Buggy PRs kept |
|---|---|
| Small fix | 1,927 of 2,340 (82.4%) |
| Before the report | 2,147 (91.8%) |
| Within two years | 1,927 (82.4%) |
| **All three, on the same link** | **1,432 (61.2%)** |

The median time from merge to the first fix is 157 days, and one buggy PR in ten waited more than
1,036 days. Every fix linked to a Kafka buggy PR already comes from a Jira issue of type Bug, so the
issue type adds no further filter.

If a PR-aware SZZ becomes available for Kafka, it replaces these rules. If a conclusion holds under
both labels, it does not depend on SZZ's known noise.

### 6.7 What is logged

Every experiment writes one row per PR and per method:

- the scores before and after any change;
- the edits that were tried and kept;
- the runtime, the seed and the configuration;
- the git commit of the code.

Summary tables are always computed from these rows, so any number in the report can be traced back.

---

## 7. RQ1: What does the current model rely on?

### 7.1 Why this question comes first

An explanation can only show what the model uses. If the model mostly uses size and the author's
history, its explanations will mostly talk about size and the author, whatever explanation method we
choose. RQ1 measures this directly. It is also the most direct evidence on the supervisors' input
question.

### 7.2 Grouping the 41 inputs

We sort the 41 numbers into groups by what they describe.

| Group | What it contains | Count |
|---|---|---|
| **Author history** | prior PRs in the project, prior buggy and clean PRs, prior bug rate, prior average PR size, core contributor, first PR | 7 |
| **Assembly and timing** | number of commits, the author's commits in this PR, each commit's position, each commit's time since the PR opened | 4 |
| **Text** | title words, description words, readability, technical keywords | 4 |
| **Intent** | whether the PR is marked as a bug fix | 1 |
| **Tests** | tests included, test churn, test files, test-to-source ratio | 4 |
| **Size** | PR churn (total and source) and source file count; each commit's lines added, deleted and in total; each file's lines added and deleted | 8 |
| **Change shape** | per commit, the number of files changed, added, deleted, modified and renamed; per file, whether it was added, modified, deleted or renamed | 9 |
| **File type** | test, config or source file, and file extension | 4 |

The first four groups are **process**. The last four describe the change from the outside: how big it
is, which kinds of files it touches and whether tests changed. None of them describes what the code
does.

The author node holds eight numbers: the seven history numbers and the author's commit count in this
PR. That last one describes how this PR was put together, not the person's past, so it belongs to the
assembly group.

### 7.3 Four measurements

**(a) Leave one group out.** Retrain the model without one group, for each group in turn. Measure how
much ROC-AUC and Recall@20%Effort drop. A big drop means the model depends on that group.

*Why retrain rather than shuffle a feature.* The same information appears in several places. Size, for
example, is on the PR, commit and file nodes. If we only shuffle one copy, the model falls back on
another copy and the feature looks unimportant when it is not. Retraining without the whole group
avoids that.

**(b) One group only.** Train on size only, on author history only, on text only, and on all 41
numbers. This gives the floors: how far each kind of signal gets on its own.

*How many runs.* The tabular models train in seconds, so they run every group both ways. The GNN runs
the five settings that answer the supervisors' question: all 41 numbers, without author history,
without size, size only and author history only. With five seeds each, that is 25 GNN runs on model
A. Model B runs three settings: all inputs, without the embeddings, and without the sibling PR. That is
15 more runs, and shows what the previous team's two additions contribute.

*Amended (Section 1.5).* Two more settings take process as a whole, on model A and on the tabular
models: without any process input (author history, assembly and timing, text and intent together),
and process inputs only. That is 10 more GNN runs. Removing one group at a time can miss inputs that
stand in for each other, which this setting catches.

*A limit of removing size from a graph.* The graph's shape also carries size: a PR that touches 30
files has 30 file nodes. So "without size" in the GNN removes the size numbers, not every trace of
size. The tabular models have no shape, so they give the cleaner reading of this group.

**(c) Context swap.** Take the trained model and the test PRs it flags. For each PR, replace only the
seven author-history numbers with those of a real author from the training data, and keep everything
else. We draw five such "donors" from the training PRs closest in churn, so the swap does not also
change size. Score the PR again, then record:

- the **flip rate**: how often the flag disappears;
- the **mean score change**;

each split into **first-time** and **experienced** authors.

We also run the swap the other way. On PRs the model does *not* flag, we give the author the history
of a first-time author (no earlier PRs) and count how often the PR becomes flagged. This measures the
newcomer effect directly.

We also report the flag rate, precision and recall for the two author groups. This answers a fairness
question the supervisors raised indirectly: does the model flag newcomers more, and is it right to?

*Amended (Section 1.5).* New authors are one process profile among several, so two further
measurements cover the rest:

- **Swap of every process input.** On every test PR, in both directions, the same donors supply every
  PR-level process input at once: the author's history and commit count, and the PR's commit count,
  title and description measures and bug-fix flag. Set beside the author-only swap, it shows how much
  of a verdict rests on process inputs other than the author.
- **Error rates by process profile.** The test PRs are split by one process input at a time:
  first-time author, the author's prior bug rate, core contributor, commit count, description length
  and the bug-fix flag. For each split we compare the share of clean PRs flagged (the false-positive
  rate) and the share of buggy PRs flagged. A model whose false-positive gap is larger than the
  size-only model's on the same split is judging the process, not the change.

**(d) Node-type occlusion.** Remove all author nodes, or all commit nodes, or all file nodes, at
prediction time, and see how far the score moves. This is descriptive only, because the model never
saw such graphs in training.

```mermaid
flowchart LR
    subgraph A["(a) and (b) retrain"]
        G["8 feature groups"] --> LOO["drop one group,<br/>retrain, 5 seeds"]
        G --> ONLY["keep one group,<br/>retrain, 5 seeds"]
        LOO --> D1["drop in ROC-AUC<br/>and Recall@20%Effort"]
        ONLY --> D2["how far each<br/>group gets alone"]
    end
    subgraph C["(c) context swap, trained model"]
        F["test PR"] --> SW["swap only process inputs<br/>5 donors, same size"]
        SW --> RS["score again"]
        RS --> FR["flip rate, and error<br/>rates by process profile"]
    end
```

*Figure 5. The RQ1 measurements.*
**How to read it:** the left box retrains the model with groups removed or kept, which shows what it
*can* learn from. The right box keeps the trained model fixed and changes only process inputs, which
shows what it *does* rely on for each prediction.

### 7.4 What we expect, and what it means

**H1:** size and author history carry most of the signal. Removing either costs clearly more than
removing text or file type. The context swap flips a noticeable share of flags, mostly for first-time
authors. *Amended (Section 1.5):* more generally, false flags concentrate on particular process
profiles, beyond what size explains.

- **If H1 holds:** the current representation cannot support code findings (supports M1). Its
  explanations will default to the author and to size, which is exactly the supervisors' concern
  (supports M2).
- **If author history matters little:** the supervisors' concern is less pressing for this model.
  The context check in our explanation design (M2) can be simplified.
- **If size alone matches the full model:** we report that the model is mostly a size model. That
  sets a clear bar for Stage 2.

---

## 8. RQ2: What do the current model's counterfactuals change?

### 8.1 The question

A counterfactual is only useful if it describes a change someone could make. RQ2 asks what the
smallest prediction-flipping changes look like on the current model, and whether they are realistic
and actionable. It also tests decision M3, that counterfactuals must be made by editing the source,
within rules a developer could follow.

### 8.2 Which PRs

We take 200 test PRs that the model flags: 100 it flags correctly and 100 it flags wrongly. They are
spread evenly over the four size bins. Including wrong flags shows whether counterfactuals look
different when the model is mistaken.

### 8.3 Three sets of rules (edit spaces)

The same search runs three times, each time with different rules about what it may change.

| Edit space | What may change | Example of a result | Realistic? |
|---|---|---|---|
| **E1 Anything** | any input number (to values seen in training), and any edge may be removed. This is how published graph counterfactual methods work [6, 7] | "if the author's prior bug rate were 0.05" | often not |
| **E2 Changeable numbers** | only numbers a developer could influence: size, tests, PR text. Author history and timing are frozen | "if the description had 120 words" | changes numbers, but no real PR is behind them |
| **E3 Real smaller PRs** | only real versions of the PR: move the whole change to up to three files out into a separate PR. All 41 numbers of both PRs are then recomputed from their files and commits | "if the change to File3.java were sent as its own PR" | yes, by construction |

E3 is the only edit space where every result corresponds to a pull request that could exist. It is the
closest the current model allows to our planned approach of editing the source, because the current
model has no way to see changes inside a file.

For E3 we also score the part that was moved out. If the moved-out part is flagged in turn, the
concern travelled with those files, which points at them. If neither part is flagged, the flag came
from the PR's size as a whole.

```mermaid
flowchart TB
    PR["Flagged PR<br/>score above threshold"]
    E1["E1 Anything<br/>any number, any edge"]
    E2["E2 Changeable numbers<br/>size, tests, text only"]
    E3["E3 Real smaller PRs<br/>move files out,<br/>recompute every number"]
    SEARCH["Same search, same budget<br/>2,000 model calls per PR<br/>greedy, and random as a baseline"]
    MODEL["Current model<br/>frozen"]
    OUT["Counterfactual found?<br/>what changed?<br/>is it consistent and realistic?"]
    PR --> E1
    PR --> E2
    PR --> E3
    E1 --> SEARCH
    E2 --> SEARCH
    E3 --> SEARCH
    SEARCH --> MODEL --> OUT
```

*Figure 6. RQ2 runs one search under three sets of rules.*
**How to read it:** the same flagged PR goes through the same search three times. Only the rules about
what may change differ. Comparing the three results shows what the rules cost and what they buy.

### 8.4 The search

- **Greedy search:** try every single allowed change, keep the one that lowers the score most, and
  repeat, up to three changes in total.
- **Random search:** try random allowed changes until the budget runs out. This is the baseline any
  smarter search must beat.
- **Equal budget:** every search gets at most 2,000 model calls per PR, so the comparison is fair. A
  call here is one pass of a small model with no rebuild, which takes milliseconds. (The planned
  explanation engine allows 300 calls, because each of its calls rebuilds a file's syntax tree.)
- **Realistic values:** for E1 and E2, a changed number may only take values between the 10th and
  90th percentile seen in training, so the model is not fed impossible inputs. Each number is tried
  at five values (the 10th, 30th, 50th, 70th and 90th percentiles). A yes-or-no number is flipped.
- **Published method, if time allows:** a CF-GNNExplainer-style edge-removal search [6], adapted to
  our graph-level prediction, as a further E1 comparison.

### 8.5 What is measured

| Measure | What it shows |
|---|---|
| **Success rate** | share of PRs where a counterfactual is found within the budget |
| **Edit size** | how many changes it needs |
| **What changed** | share of counterfactuals that change author history, size, text, tests, timing, or move a file out |
| **Consistency violations** (E1, E2) | does the changed input break rules that every real PR obeys? For example, PR churn must equal the sum of its files' churn, and prior bug rate must equal prior buggy PRs divided by prior PRs |
| **Realisable share** | share that passes the consistency rules *and* changes only things a real PR could change |
| **Size-driven share** | share whose flip disappears if churn is held at its original value |
| **Runtime** | seconds per PR |
| **Human rating** | see below |

**Blind human rating.** Two team members rate 60 counterfactuals, 20 from each edit space, against a
written rubric with three yes-or-no questions:

1. Could a real pull request look like this?
2. Could the author make this change before merging?
3. Does it say something about what the code does?

The raters see the PR and the proposed change. They are not told which search found it or whether the
flag was correct, and the order is shuffled. Agreement is reported with **Cohen's kappa**, and
disagreements are settled by discussion afterwards. Ratings are done before any results are discussed.

### 8.6 What we expect, and what it means

**H2:**

- E1 counterfactuals mostly change author history, which is not actionable.
- E2 counterfactuals mostly change text or size, which is cosmetic or size-driven.
- E3 succeeds less often, and mostly by moving a large file out, which is size-driven.
- Few counterfactuals in any space say anything about the code.

- **If H2 holds:** graph-level counterfactuals are a poor explanation for this model, and a realistic
  edit space is needed (supports M3). Code-level counterfactuals need a model that sees code
  (supports M1).
- **If realistic, small, code-related counterfactuals turn out to be common:** the current
  representation already supports useful explanations. The explanation argument for M1 weakens, and
  M1 must then be justified by prediction (RQ4) alone.

---

## 9. RQ3: Do the current model's explanations reach the damaged files?

### 9.1 The question

This is the supervisors' "find the actual damage" turned into a measurement. For buggy PRs we know
which files the later fix changed. Do the current model's explanations point at those files more
often than simple rules do?

### 9.2 Which PRs

All buggy test PRs that the model flags and that have damaged-file ground truth. We expect a few
hundred. The exact number depends on the split.

### 9.3 What is compared

Each method ranks the PR's changed files from most to least suspicious.

| Ranker | How it ranks the files |
|---|---|
| **GNNExplainer** (factual) | by the importance its mask gives each file node |
| **File occlusion** (realistic) | move each file's change out in turn, as in E3, recompute the inputs, score again, and rank files by how much the score drops |
| **Counterfactual file** | the file whose moving out clears the flag in RQ2's E3 search |
| **Largest file** (baseline) | by churn, biggest first |
| **Random** (baseline) | a random order. Its expected hit@1 is known exactly for each PR |

We also record **how much of GNNExplainer's weight falls on author and commit nodes rather than file
nodes**. This shows directly whether the factual explanation is about the author or about the code.

```mermaid
flowchart LR
    PR["Flagged buggy PR<br/>median 8 changed files"]
    R1["GNNExplainer"]
    R2["File occlusion"]
    R3["Counterfactual file"]
    R4["Largest file"]
    R5["Random"]
    GT[("Damaged files<br/>median 2")]
    SC["hit@1, hit@3, MRR<br/>lift over random"]
    PR --> R1 & R2 & R3 & R4 & R5
    R1 & R2 & R3 & R4 & R5 --> SC
    GT --> SC
```

*Figure 7. RQ3 ranks each PR's files five ways and checks them against the damaged files.*
**How to read it:** every ranker produces an ordered list of the PR's files. The damaged files from
SZZ decide which lists put a damaged file near the top.

### 9.4 What is measured

- **hit@1, hit@3 and MRR**, as defined in [Section 2](#2-words-used-in-this-study).
- **Lift over random:** hit@1 divided by the chance of hitting by luck. A lift of 1 means no better
  than guessing.
- All results split by how many files the PR changed, because guessing is easy for small PRs and hard
  for large ones.

### 9.5 What we expect, and what it means

**H3:** every ranker beats random, but GNNExplainer and the counterfactual file barely beat "largest
file", and much of GNNExplainer's weight falls on the author and commits.

- **If H3 holds:** the current model cannot point at the damage beyond what size already tells us.
  This supports M1 (the model must see inside files) and M4 (the damage is a usable answer key).
- **If an explanation clearly beats "largest file":** the current model carries more code signal than
  we think. That is reported, and it raises the bar for Stage 2.

---

## 10. RQ4: Does seeing the code add anything beyond size and history?

*Stage 2. Runs once the extended model, with method and AST nodes and the per-type readout, is built.*

### 10.1 The question

Is code alone enough to predict risk? Does author history still help once the model can see the code?
This is the supervisors' input question asked of the model we intend to build.

### 10.2 The four arms

| Arm | Inputs | Why it is needed |
|---|---|---|
| **A** Size only | churn, files, commits | the floor any model must beat |
| **B** Process only | author history, commits and timing, PR size and text | how far history and size get on their own |
| **C** Code only | file, method and AST nodes, with size included | the supervisors' hypothesis: code is enough |
| **D** Code and process | the full graph | our current design |

"Code only" is defined before the experiment, because the boundary is not obvious. Commit nodes carry
timing and the PR node carries size. Arm C keeps size, because code changes have a size, and drops
author history and commit timing.

**Two further comparisons**, each changing one design choice inside arm D:

- **Readout:** reading only the main PR node, as the current model does, against the per-type readout.
  This tests whether the per-type readout is what lets code reach the prediction.
- **Granularity:** method nodes only, against method and AST nodes. This tests whether the syntax tree
  earns its cost.

```mermaid
flowchart LR
    G["Same PRs,<br/>same split,<br/>5 seeds each"]
    A["A Size only"]
    B["B Process only"]
    C["C Code only"]
    D["D Code and process"]
    M["Prediction measures<br/>overall and per size bin"]
    G --> A & B & C & D
    A & B & C & D --> M
```

*Figure 8. The four arms of RQ4.*
**How to read it:** the same PRs train and test four versions of the model, which differ only in their
inputs. Because size is controlled by arm A and by the size bins, a gain for C or D over A shows
information beyond size.

### 10.3 Settings and measures

- **Within Kafka**, with the time-ordered split.
- **Cold start:** train on Kafka and test on Camel, once Camel's files are fetched. History inputs are
  weakest on a new project, so this checks whether the design still works there.
- **Measures:** the prediction measures of [Section 6.3](#63-how-prediction-is-measured), overall and
  per size bin.
- For arm D, also the **context swap flip rate** from RQ1. This shows whether author information
  still drives predictions once code is visible.

### 10.4 How we will read the results

These rules are fixed before the experiment.

| Result | What we conclude |
|---|---|
| C matches D (difference below 0.02 AUC, inside the CI) | code is enough. Process inputs can be removed from the model, and we report this as a finding |
| D beats C overall, but explanations still point at code (RQ5) | keep both. Process stays as context for the concern score and is never the explanation |
| B comes close to D | the model is mostly a history and size model. We report this honestly, and the code channel remains to be proven |
| C does not beat A within size bins | the code channel adds nothing beyond size. The AST nodes are not justified, and we fall back to method measurements |
| per-type readout does not beat PR-node readout for C and D | the readout change is not what makes code useful. Revisit the architecture |

---

## 11. RQ5: Do the extended model's counterfactuals reach the damaged lines?

*Stage 2. Runs on the extended model.*

### 11.1 The question

Two linked questions:

- **Does the model react to real fixes?** If applying the real fix barely moves the score, a
  counterfactual that says "change this" is not trustworthy.
- **Do our counterfactuals point at the damage?** And do they do so equally across process profiles,
  for example for first-time and experienced authors, or for authors with and without a recorded bug
  history? If they do, process inputs are not distorting the code evidence.

### 11.2 Fix replay: the go or no-go test

For each buggy test PR whose fix applies cleanly:

1. Apply the real later fix to the PR's own methods.
2. Rebuild the graph and score it again. Record the score drop.
3. Apply **random edits of the same size** to the same methods, five times, and record the average
   drop.
4. Compare the two drops across all PRs with a paired Wilcoxon test.

**Go** if real fixes lower the score more than random edits, with p below 0.05 after correction and an
A12 effect size of at least 0.56, a small effect. **No-go** otherwise. On no-go, counterfactuals are
still shown, but only to say *where* the concern sits, never *what to change*.

### 11.3 Localisation at method and line level

| Method | What it points at |
|---|---|
| **Our counterfactual engine** | the code edits that clear the flag, through our tiered search |
| **GNNExplainer** (factual baseline) | the most important method and AST nodes |
| **Largest changed method** (baseline) | the method with the most changed lines |
| **Random** (baseline) | a random changed method or line |

We measure hit@1, hit@3 and MRR against the damaged lines and their methods. We also report
**coverage**: the share of PRs for which each method gives any answer at all. A method that answers
only for easy PRs should not look better than one that always answers.

### 11.4 Do process inputs distort the code evidence?

Fix replay and localisation are reported separately for each **process profile** of RQ1 (c): first-time
author, the author's prior bug rate, core contributor, commit count, description length and the
bug-fix flag. This is amended (Section 1.5): the plan split by author experience only. If the model finds the
damage equally well across profiles, process inputs are not getting in the way of the code evidence.
We also measure the **context share** on replayed PRs. Where the real fix clears the flag, swapping the
process inputs should change little.

```mermaid
flowchart TB
    PR["Buggy test PR<br/>with damaged lines"]
    subgraph REPLAY["Fix replay: go or no-go"]
        FX["apply the real fix"] --> SF["score drop from the fix"]
        RD["apply random edits,<br/>same size, 5 times"] --> SR["score drop from random edits"]
        SF --> W{"fix clearly better?<br/>Wilcoxon, A12 at least 0.56"}
        SR --> W
    end
    subgraph LOC["Localisation"]
        CF["counterfactual engine"] --> H["hit@1, hit@3, MRR<br/>against damaged lines"]
        GX["GNNExplainer"] --> H
        BL["largest method, random"] --> H
    end
    PR --> FX
    PR --> RD
    PR --> CF
    PR --> GX
    PR --> BL
    W -->|"go"| ALLOW["explanations may say<br/>what to change"]
    W -->|"no-go"| ONLY["explanations only say<br/>where the concern sits"]
    H --> SPLITA["split by process profile<br/>new authors, bug history, ..."]
```

*Figure 9. RQ5: fix replay decides what explanations may say, and localisation checks whether they
point at the damage.*
**How to read it:** the top box is the go or no-go test. The bottom box compares our counterfactuals
with baselines against the damaged lines. Its results are then split by process profile.

### 11.5 Cost

We record model calls and seconds per PR, including PRs where the search fails. This shows whether
the engine is practical inside a review workflow.

### 11.6 What we expect, and what it means

**H5:** real fixes lower the score clearly more than random edits do. Counterfactuals hit damaged
lines more often than GNNExplainer and the baselines, and the advantage is similar across process
profiles.

- **If both parts hold:** M3 and M4 are supported, and the explanation design stands.
- **If fix replay fails:** the model does not react to what developers actually fix. Explanations are
  limited to localisation, and we report this as a key finding.
- **If localisation is much worse for any process profile** (for example first-time authors): process
  inputs are distorting the code evidence, and the risk path must be made independent of them, as
  planned in the discussion paper.

---

## 12. Threats to validity

A threat to validity is a reason the results might be wrong or might not generalise. We list them with
what the study does about each, following the usual four kinds [14].

| Kind | Threat | What we do about it |
|---|---|---|
| **Construct**: do we measure what we mean? | SZZ labels are noisy and favour large changes | stricter label check (6.6), size bins (6.5), size-only floor |
| | older PRs have had longer for their bugs to be found, so the buggy share falls over time | the two-year rule in the stricter label (6.6); thresholds chosen on validation data next to the test period (6.1) |
| | "Damaged lines" are approximate, because fixes can touch unrelated lines | report against random and simple baselines, not as absolute accuracy |
| | "Actionable" is judged by us | written rubric, blind rating, two raters, Cohen's kappa |
| **Internal**: is the cause what we think it is? | random variation in training and search | five seeds, fixed and recorded search seeds |
| | bugs in recomputing features after an edit | rebuilding an unedited PR must reproduce its stored inputs and score exactly |
| | leakage from the future | time-ordered split, and author history from earlier PRs only (6.1) |
| | author history counts earlier PRs' final labels, including bugs found later (measured, 6.1) | caveat on every author-history result; an extra setting with history from labels known at the time |
| **External**: does it generalise? | one main project, Kafka | Camel as a second project where possible; conclusions stated for Kafka |
| | method and AST nodes exist for Java files only, so Kafka's Scala code is seen only through its size | report Stage 2 results separately for PRs with and without Java changes |
| **Conclusion**: are the statistics sound? | small samples in some RQs | confidence intervals and effect sizes, no claims below 0.02 AUC |
| | many comparisons | Holm correction within each RQ |

---

## 13. Order of work

The study is to run as soon as possible. Stage 1 needs no new model, so it goes first. Several steps
can run in parallel.

```mermaid
flowchart TB
    S0["S0 Freeze the Kafka split<br/>and check author-history timing"]
    S1["S1 Build the current model's graphs,<br/>retrain with 5 seeds"]
    S2["S2 Tabular baselines and<br/>group ablations, Kafka and Camel"]
    S3["S3 Extract damaged files<br/>for every buggy PR"]
    S4["S4 Feature recomputation for<br/>real smaller PRs, plus the<br/>reproduce-the-original test"]
    S5["S5 RQ1 context swap<br/>and node occlusion"]
    S6["S6 RQ2 searches, three edit spaces"]
    S7["S7 RQ3 file rankings"]
    S8["S8 Blind rating"]
    R1["Stage 1 report"]
    S9["S9 Extended model:<br/>per-type readout, method and<br/>AST nodes in the loader"]
    S10["S10 Damaged lines<br/>from the Kafka clone"]
    S11["S11 RQ4 four arms"]
    S12["S12 RQ5 fix replay<br/>and localisation"]
    R2["Stage 2 report"]

    S0 --> S1
    S0 --> S2
    S0 --> S3
    S1 --> S5
    S1 --> S4
    S4 --> S6
    S4 --> S7
    S3 --> S7
    S6 --> S8
    S2 --> R1
    S5 --> R1
    S7 --> R1
    S8 --> R1
    S0 --> S9
    S3 --> S10
    S9 --> S11
    S9 --> S12
    S10 --> S12
    S11 --> R2
    S12 --> R2
```

*Figure 10. Steps and what each depends on.*
**How to read it:** an arrow means "needs". S2 and S3 need only the database and model A's graphs, so
they can start the same day as S0. The Stage 2 work on the extended model (S9) can proceed in parallel
with Stage 1.

**First results.** S0 and S3 were run on 19 October 2026; their numbers appear in
[Section 3.2](#32-ground-truth-for-the-damage) and [Section 6.1](#61-the-split). S2 (tabular baselines
and group ablations) reads only model A's graphs, which build in about ten minutes, and gives the
first RQ1 numbers within a day.

**A dry run first.** Before S6 and S7 run on the full sample, they run on 20 PRs. This only checks
that the code works end to end. Its results are thrown away and never reported, because 20 PRs are too
few to support any claim.

**Where things run.** Steps that read the database (S0, S3 and the graph builds) run on the laptop,
which holds the MongoDB copy. GNN training runs on the laptop GPU or on the department GPU server. The
server has no database, so the built graphs are copied to it. Every long run is started from a
terminal by a team member, with a logged command line. The runbook is `study/README.md`.

---

## 14. How the results feed back into the methodology

This table is the point of the study. It is fixed now, before any result is known.

| If we find | Then for the methodology |
|---|---|
| **RQ1:** the current model relies mostly on size and author history | supports M1 and M2. The current graph cannot give code findings, and its explanations default to the author |
| **RQ1:** author history matters little | the supervisors' concern is weaker for this model. Simplify the context check in M2 |
| **RQ2:** realistic counterfactuals rarely touch code, and graph-level ones are often unrealistic | supports M3. Explanations must be made by editing the source, within actionable rules |
| **RQ2:** realistic, small, code-related counterfactuals are common | the explanation argument for M1 weakens. M1 must stand on prediction alone |
| **RQ3:** explanations barely beat "largest file" | supports M1 and M4. The model must see inside files, and the damage is a usable answer key |
| **RQ4:** code beats size within size bins | supports M1 |
| **RQ4:** code does not beat size | drop the AST nodes and keep method measurements only |
| **RQ4:** code alone matches code and process | remove process inputs from the model, and report it as a finding |
| **RQ5:** fix replay passes and localisation beats baselines | supports M3 and M4. Explanations may suggest changes |
| **RQ5:** fix replay fails | explanations only localise. M3's "what to change" wording is withdrawn |
| **RQ5:** localisation is much worse for a process profile, such as first-time authors (amended, 1.5) | make the risk path independent of process inputs, as planned |

---

## References

[1] Y. Kamei, E. Shihab, B. Adams, A. E. Hassan, A. Mockus, A. Sinha and N. Ubayashi, "A large-scale
empirical study of just-in-time quality assurance," *IEEE Transactions on Software Engineering*, vol.
39, no. 6, 2013.

[2] Z. Zeng, Y. Zhang, H. Zhang and L. Zhang, "Deep just-in-time defect prediction: how far are we?,"
in *Proc. ISSTA*, 2021, pp. 427-438.

[3] S. McIntosh and Y. Kamei, "Are fix-inducing changes a moving target? A longitudinal case study of
just-in-time defect prediction," *IEEE Transactions on Software Engineering*, vol. 44, no. 5, 2018.

[4] C. Pornprasit and C. Tantithamthavorn, "JITLine: a simpler, better, faster, finer-grained
just-in-time defect prediction," in *Proc. MSR*, 2021.

[5] C. Ni, W. Wang, K. Yang, X. Xia, K. Liu and D. Lo, "The best of both worlds: integrating semantic
features with expert features for defect prediction and localization," in *Proc. ESEC/FSE*, 2022.

[6] A. Lucic, M. ter Hoeve, G. Tolomei, M. de Rijke and F. Silvestri, "CF-GNNExplainer:
counterfactual explanations for graph neural networks," in *Proc. AISTATS*, 2022.

[7] Z. Chu, Y. Wan, Q. Li, Y. Wu, H. Zhang, Y. Sui, G. Xu and H. Jin, "Graph neural networks for
vulnerability detection: a counterfactual explanation," in *Proc. ISSTA*, 2024.

[8] S. Herbold, A. Trautsch, F. Trautsch and B. Ledel, "Problems with SZZ and features: an empirical
study of the state of practice of defect prediction data collection," *Empirical Software
Engineering*, vol. 27, 2022.

[9] B. Ustun, A. Spangher and Y. Liu, "Actionable recourse in linear classification," in *Proc. FAT\**,
2019.

[10] A.-H. Karimi, B. Schölkopf and I. Valera, "Algorithmic recourse: from counterfactual explanations
to interventions," in *Proc. FAccT*, 2021.

[11] J. Cito, I. Dillig, V. Murali and S. Chandra, "Counterfactual explanations for models of code," in
*Proc. ICSE-SEIP*, 2022.

[12] R. Ying, D. Bourgeois, J. You, M. Zitnik and J. Leskovec, "GNNExplainer: generating explanations
for graph neural networks," in *Proc. NeurIPS*, 2019.

[13] A. Arcuri and L. Briand, "A practical guide for using statistical tests to assess randomized
algorithms in software engineering," in *Proc. ICSE*, 2011.

[14] C. Wohlin, P. Runeson, M. Höst, M. C. Ohlsson, B. Regnell and A. Wesslén, *Experimentation in
Software Engineering*. Springer, 2012.

[15] D. A. da Costa, S. McIntosh, W. Shang, U. Kulesza, R. Coelho and A. E. Hassan, "A framework for
evaluating the results of the SZZ approach for identifying bug-introducing changes," *IEEE
Transactions on Software Engineering*, vol. 43, no. 7, 2017.

[16] Y. Yang, Y. Zhou, J. Liu, Y. Zhao, H. Lu, L. Xu, B. Xu and H. Leung, "Effort-aware just-in-time
defect prediction: simple unsupervised models could be better than supervised models," in *Proc.
FSE*, 2016.

**Project sources.** PRismBench database (local MongoDB, `prism_kafka_test` and `prism_camel_test`,
queried 19 October 2026); `docs/design/EXPLAINABILITY.md`; `docs/design/EXTENDING_THE_GNN.md`;
`docs/impl/GRAPH_FEATURE_EXPANSION_STATUS.md` (size confound, readout dilution); the graph builder's
encoders (`HeterogeneousGraphBuilding/graph_building/node_encoders.py`) for the 41 inputs; the
discussion paper *Process Features in the Two-Head Design* (13 October 2026,
[Process_Features_Two_Head_Design.pdf](Process_Features_Two_Head_Design.pdf)); the FYP Journal
(PR-SZZ comparison on HBase).
