# Literature review, Insight 5: explainability

> Slide content for the explainability part of the proposal presentation, plus an evaluation of the
> supplied context file.
>
> **Insight 5.** Identifying a defect is not enough. Developers need to know where the problem is and
> why the change is considered risky, or they cannot investigate and correct it.
>
> Citation numbers continue from the existing deck, which already uses [21] for GNNExplainer and [22]
> for IVDetect. New numbers start at [23]. Renumber if the deck changes.

---

## Contents

1. [Slide content](#1-slide-content)
2. [Speaker notes](#2-speaker-notes)
3. [Evaluation of the supplied context](#3-evaluation-of-the-supplied-context)
4. [References](#4-references)
5. [Reserve material](#5-reserve-material)

---

## 1. Slide content

Three slides. Slides A and B can be merged into one four-point slide if two slides are wanted, and
[§1.4](#14-two-slide-version) gives that version.

### Slide A: A prediction alone is not actionable

*Four points, no diagram.*

- A risk label says nothing about where the problem is or why it matters.
- Reviewers act on locations and reasons, so a file-level verdict leaves the search undone.
- Defect prediction exists to prioritise limited review effort, which an unexplained score cannot direct.
- Line-level explainers exist to turn a file verdict into a ranked list of lines [23].

### Slide B: Explaining a graph neural network

*Three points plus a diagram.*

- GNNExplainer learns per-instance edge and feature masks by maximising mutual information with the prediction [21].
- PGExplainer trains a shared mask predictor, then explains each new graph in a single pass [24].
- Applied to code: IVDetect and LineFlowDP use GNNExplainer, VulEXplaineR builds on PGExplainer [22][23][25].

**Diagram for the bottom of the slide:**

```mermaid
graph LR
    subgraph A["GNNExplainer: optimise per instance"]
        G1["one PR graph"] --> O1["~100 optimisation steps"] --> M1["its mask"]
    end
    subgraph B["PGExplainer: train once, then predict"]
        TR["many graphs"] --> T1["train a mask predictor"] --> MLP["the predictor"]
        MLP --> F1["one forward pass"] --> M2["a mask"]
    end
    classDef slow fill:#ef9a9a,stroke:#c62828,color:#000
    classDef fast fill:#a5d6a7,stroke:#2e7d32,color:#000
    class O1 slow
    class F1 fast
```

If a picture rather than a flow is preferred, the GNNExplainer basketball and sailing figure already
on the old slide works, with an IVDetect or LineFlowDP pipeline figure beside it.

### Slide C: Do these explanations actually work?

*Four points, no diagram. This is the slide that sets up our contribution.*

- Two studies tested six explainers on four code models, including both methods above [26][27].
- Explanations changed between runs on the same input, so a developer cannot trust them [26].
- An explanation can be true to the model and still point at the wrong lines [27].
- No one has explained risk for a whole pull request, or for several risk types.

### 1.4 Two-slide version

If only two slides are available, merge A and B:

**Slide A+B: From a label to something a developer can act on**

- A risk label says nothing about where the problem is or why it matters.
- Defect prediction exists to prioritise review effort, which an unexplained score cannot direct.
- GNNExplainer learns per-instance edge and feature masks; PGExplainer trains one shared predictor [21][24].
- Applied to code: IVDetect and LineFlowDP use GNNExplainer, VulEXplaineR builds on PGExplainer [22][23][25].

Then keep Slide C unchanged.

---

## 2. Speaker notes

Roughly 40 to 60 seconds per slide.

### Slide A

> The first four insights were about predicting a defect. This one is about what happens afterwards,
> and it is the reason the last part of our work exists.
>
> Telling a developer that a change might be defective is not, on its own, useful. They still have to
> find the problem themselves, and a large pull request is exactly the case where that search is
> expensive. So the label has moved the work rather than reduced it.
>
> There is also a purpose argument. Defect prediction exists to point limited review effort at the
> right places. A score with no reasoning attached cannot do that, because a reviewer has no basis for
> deciding what to look at first.
>
> This is why the field has moved towards finer granularity. LineFlowDP, for instance, predicts at
> file level and then ranks the individual lines within that file by risk, so the developer is given a
> starting point rather than a verdict.

### Slide B

> There are two main ways to explain a graph neural network, and both are relevant to us.
>
> GNNExplainer works one instance at a time. For a single prediction it puts a weight on every edge
> and every node feature, then optimises those weights to keep the prediction the same while switching
> off as much as possible. What stays on is the explanation.
>
> PGExplainer changes what is learned. Instead of learning a mask, it learns a small network that
> predicts masks, trained across many graphs. That makes it much cheaper at explanation time, one
> forward pass instead of a hundred optimisation steps, and it gives the same answer every time.
>
> Both have been used on code. IVDetect uses GNNExplainer to point at the statements behind a
> vulnerability prediction. LineFlowDP uses it to rank lines in a defect-prone file. And VulEXplaineR
> builds on PGExplainer for vulnerability detection on assembly code. So this is established practice
> in our domain, not something we would be inventing.

### Slide C

> The last slide is the one we want to be honest about, because it shapes what we are proposing.
>
> Two groups have taken these explainers and tested them properly on code. Between them they cover six
> methods and four models, including both of the methods on the previous slide. The results were not
> good.
>
> The first problem is that the explanations were not stable. Run the explainer twice on the same
> piece of code and you can get two different answers. A developer cannot act on something that
> changes when nothing changed.
>
> The second problem is more interesting, and it is the one that shaped our plan. There is a standard
> way of checking an explanation, which is to see whether removing the highlighted part changes the
> model's answer. If it does, the explanation is a true account of what the model used. What that
> study found is that explanations can pass this check and still point at the wrong lines. So being
> true to the model is not the same as being useful to a person.
>
> That is why we measure two separate things: whether the explanation is true to the model, and
> whether it lands in the right place. One does not imply the other.
>
> And the gap is on the last line. This work has all been at the level of a function or a file, for a
> single yes or no answer. Nobody has explained risk for a whole pull request, and nobody has
> explained several kinds of risk at once. That is where our contribution sits.

---

## 3. Evaluation of the supplied context

The context file is broadly sound and its framing is good. Six of its claims check out, three could
not be verified at all, and three points need correcting.

### 3.1 Verified, safe to cite

| Claim | Status | What was confirmed |
|---|---|---|
| LineFlowDP uses GNNExplainer for line-level defect prediction | **Verified** | Two-phase method over a flow-augmented program dependency graph, trained with a relational GCN. GNNExplainer plus social network analysis ranks lines by risk. Reports 13% to 404% better cost-effectiveness than four line-level baselines on 32 datasets |
| VulEXplaineR is built on PGExplainer | **Verified** | Vulnerability detection on assembly code. Takes a trained GCNN and returns a small explanatory subgraph. Uses BERT block embeddings with TFIDF |
| CFExplainer is a counterfactual explainer for vulnerability detection | **Verified** | ISSTA 2024. Differentiable edge mask, seeks the minimal perturbation that flips the prediction. Evaluated on GCN, GGNN, GIN and GraphConv |
| Beyond Fidelity compares explainers on vulnerability detectors | **Verified** | TOSEM 2024. Five methods across four detectors |
| GAVulExplainer uses a genetic algorithm for subgraph search | **Verified** | Information and Software Technology 2024. Reports better fidelity than SubGraphX and GNNExplainer |
| The mechanism descriptions of GNNExplainer and PGExplainer | **Verified** | Match both the original papers and the pinned library implementation |

### 3.2 Could not be verified

**PSI-GNN, IC-GraF and LIPSTICK returned nothing.** Searches for each, alone and in combination with
vulnerability and defect prediction terms, produced no matching paper.

They may exist under different spellings, be very recent, or be internal names. **Do not put them on
a slide without a source.** A citation a supervisor cannot find is worse than one fewer example.

### 3.3 Three corrections

**VulExplainer and VulEXplaineR are two different papers.** The context uses both spellings and
treats them as one line of work. They are not.

| | VulExplainer | VulEXplaineR |
|---|---|---|
| Authors | Fu et al. | Mahdavifar, Saqib, Fung, Charland, Walenstein |
| Venue | IEEE TSE 2023 | ECML PKDD 2024 |
| Method | Transformer-based hierarchical distillation | Built on PGExplainer |
| Task | Classifying vulnerability **types** | Detecting and explaining vulnerabilities in assembly |
| A GNN explainer? | **No** | Yes |

The context lists "VulExplainer" as a line-level explainer alongside LineFlowDP. That is the TSE
paper, which is neither a GNN explainer nor line-level. Only the ECML PKDD one belongs in the
PGExplainer row.

**Calling PGExplainer "global, not per-instance" is misleading as written.** What is global is the
*parameter set*: one small network is trained across many graphs. The *output* is still a mask for
the specific graph in front of it. Verified against the pinned library source, the network scores
each edge of the input graph from its two endpoint embeddings.

"Global" invites a reader to think it produces one explanation for the whole dataset, which it does
not. The accurate phrasing is **amortised**: the cost of learning is paid once, and each instance
then costs a single forward pass.

**The context omits the most useful finding available.** It presents a technique inventory, which is
correct but not the strongest material. Both empirical studies conclude that these explainers perform
**poorly** on software engineering tasks, and the "Beyond Fidelity" result that fidelity does not
track line coverage is a genuinely surprising negative finding.

That material is more valuable to our proposal than the inventory, because it turns explanation
quality from an assumption into something we have a stated reason to measure. It is the basis for
Slide C.

### 3.4 What the context gets right and should be kept

The three motivations at the top, trust and adoption, actionability, and resource allocation, map
cleanly onto Insight 5 and are the right framing for Slide A. The observation that line-level and
statement-level explainers exist specifically to make a file-level prediction actionable is exactly
the point the insight is making.

### 3.5 How this connects to our own plan

Worth knowing, because it gives our experimental design external support rather than leaving it as
our own preference.

| Finding in the literature | What it supports in our plan |
|---|---|
| Explainers assessed as weak on stability and robustness [26] | Our stability experiment measures seed variance and input perturbation separately, rather than assuming reproducibility |
| Fidelity does not track vulnerable-line coverage [27] | Our plan measures faithfulness and localisation as separate properties, and neither is taken as evidence for the other |
| Stability, robustness and effectiveness proposed as assessment criteria [26] | Close to the properties our explanation evaluation already reports |
| Both studies compare against a common baseline set | Supports our choice to include a random mask as the floor |

### 3.6 One presentational judgement to make

Slide C reports negative findings about the methods we intend to use. That is the honest position and
it strengthens the work, because it explains why we measure explanation quality rather than assert
it.

A supervisor could read it the other way, as evidence that the chosen method does not work. If that
risk seems real, the mitigation is to keep the fourth bullet, which states the gap, and deliver the
first three as motivation for the evaluation design rather than as doubt about the method. The
speaker notes above are written that way.

---

## 4. References

New entries continue from the existing deck, numbered by first appearance on a slide. Note the
parallel: [21] and [22] are GNNExplainer and one of its applications, [24] and [25] are PGExplainer
and one of its applications.

**[23]** F. Yang, F. Zhong, G. Zeng, P. Xiao and W. Zheng, "LineFlowDP: A deep learning-based
two-phase approach for line-level defect prediction," *Empirical Software Engineering*, vol. 29,
no. 2, art. 50, 2024. <https://link.springer.com/article/10.1007/s10664-023-10439-z>

**[24]** D. Luo, W. Cheng, D. Xu, W. Yu, B. Zong, H. Chen and X. Zhang, "Parameterized explainer for
graph neural network," in *Proc. Advances in Neural Information Processing Systems (NeurIPS)*,
vol. 33, 2020, pp. 19620 to 19631. <https://arxiv.org/abs/2011.04573>

**[25]** S. Mahdavifar, M. Saqib, B. Fung, P. Charland and A. Walenstein, "VulEXplaineR: XAI for
vulnerability detection on assembly code," in *Machine Learning and Knowledge Discovery in Databases,
Applied Data Science Track (ECML PKDD)*, LNCS 14949, Vilnius, Lithuania, 2024, pp. 3 to 20.
<https://link.springer.com/chapter/10.1007/978-3-031-70378-2_1>

**[26]** Y. Hu, S. Wang, W. Li, J. Peng, Y. Wu, D. Zou and H. Jin, "Interpreters for GNN-based
vulnerability detection: Are we there yet?," in *Proc. 32nd ACM SIGSOFT Int. Symp. Software Testing
and Analysis (ISSTA)*, Seattle, WA, USA, 2023, pp. 1407 to 1419.
<https://dl.acm.org/doi/10.1145/3597926.3598145>

**[27]** B. Cheng, S. Zhao, K. Wang, M. Wang, G. Bai, R. Feng, Y. Guo, L. Ma and H. Wang, "Beyond
fidelity: Explaining vulnerability localization of learning-based detectors," *ACM Transactions on
Software Engineering and Methodology*, 2024. <https://dl.acm.org/doi/10.1145/3641543>,
arXiv:2401.02686

Already in the deck, repeated for convenience:

**[21]** Z. Ying, D. Bourgeois, J. You, M. Zitnik and J. Leskovec, "GNNExplainer: Generating
explanations for graph neural networks," in *Proc. Advances in Neural Information Processing Systems
(NeurIPS)*, vol. 32, 2019, pp. 9240 to 9251.

**[22]** Y. Li, S. Wang and T. N. Nguyen, "Vulnerability detection with fine-grained
interpretations," in *Proc. 29th ACM Joint European Software Engineering Conference and Symposium on
the Foundations of Software Engineering (ESEC/FSE)*, 2021, pp. 292 to 303.

Author lists and page ranges were checked against dblp or the arXiv record for every entry. The
volume and article number for [30] were not retrieved and should be filled in from the publisher
page before submission.

---

## 5. Reserve material

Not on the slides, held in case the counterfactual direction is adopted or a fourth slide becomes
available.

### Counterfactual explanation

**CFExplainer** asks a different question from GNNExplainer and PGExplainer. Rather than finding the
part of the graph that *supports* the prediction, it finds the smallest change to the graph that
would *flip* it.

That difference matters for our setting. A factual explanation says which part of the change the
model relied on. A counterfactual says what would have had to be different for the model not to flag
it, which is closer to a repair hint than to an attribution. For a reviewer deciding what to do
about a flagged pull request, that is arguably the more useful of the two.

It also sidesteps one problem in our own design. We are careful throughout to say that we report
attribution and not causation, because a factual explanation cannot support a causal claim. A
counterfactual is still not a causal claim about the code, but it is a causal claim about the
*model*, which is a stronger and cleaner statement than a mask.

Two cautions. It answers a different question, so it is a complement rather than a replacement, and
reporting both to a reviewer risks confusion about which is which. And it was evaluated on
homogeneous code graphs, so its behaviour on a heterogeneous graph with six node types is unknown.

Two references are needed, because the method and its software engineering application are separate
papers. Reference [29] is the original method, proposed on generic graphs. Reference [28] is the
application to vulnerability detection, which is the one to cite if only one is used.

Suggested bullets if a slide is found:

- Counterfactual explainers find the smallest change that flips the verdict, closer to a repair hint [29].
- Applied to vulnerability detection, this points at the root cause rather than the evidence [28].

**[28]** Z. Chu, Y. Wan, Q. Li, Y. Wu, H. Zhang, Y. Sui, G. Xu and H. Jin, "Graph neural networks for
vulnerability detection: A counterfactual explanation," in *Proc. 33rd ACM SIGSOFT Int. Symp.
Software Testing and Analysis (ISSTA)*, Vienna, Austria, 2024, pp. 389 to 401.
<https://dl.acm.org/doi/10.1145/3650212.3652136>, arXiv:2404.15687

**[29]** A. Lucic, M. ter Hoeve, G. Tolomei, M. de Rijke and F. Silvestri, "CF-GNNExplainer:
Counterfactual explanations for graph neural networks," in *Proc. 25th Int. Conf. Artificial
Intelligence and Statistics (AISTATS)*, PMLR vol. 151, 2022, pp. 4499 to 4511.
<https://proceedings.mlr.press/v151/lucic22a.html>, arXiv:2102.03322

**How the two relate.** CF-GNNExplainer established the approach on generic graphs, using edge
deletions only, and reported that it could flip the prediction for most instances while removing
fewer than three edges on average. CFExplainer carries the idea to code graphs, replacing the
discrete search with a differentiable edge mask, and evaluates it on four vulnerability-detection
GNNs: GCN, GGNN, GIN and GraphConv.

### Search-based subgraph extraction

**GAVulExplainer** formulates explanation as a search problem and uses a genetic algorithm to find a
compact subgraph, reporting better fidelity than SubGraphX and GNNExplainer. Worth knowing as an
alternative family, but it is slower per instance than either method on the slides and it produces no
feature-level explanation.

**[30]** H. Q. Nguyen, T. Hoang, H. K. Dam and A. Ghose, "Graph-based explainable vulnerability
prediction," *Information and Software Technology*, 2024.
<https://doi.org/10.1016/j.infsof.2024.107566>

### Statement localisation without a general explainer

**SliceLocator** locates vulnerable statements from graph-based detectors by a different route,
choosing the most vulnerability-relevant program slice rather than learning a mask. Relevant to our
localisation experiment as a comparison point for how far a task-specific method beats a general
explainer.

**[31]** B. Cheng, K. Wang, C. Gao, X. Luo, L. Li, Y. Guo, X. Chen and H. Wang, "SliceLocator:
Locating vulnerable statements with graph-based detectors," arXiv:2401.02737, 2024.
<https://arxiv.org/abs/2401.02737>
