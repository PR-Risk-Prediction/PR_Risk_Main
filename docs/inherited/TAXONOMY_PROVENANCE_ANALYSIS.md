# Where the Four Risk Types Came From

> An evidence-based answer to one question: what justifies Bug, Security, Performance and
> Maintainability as the risk taxonomy?
>
> Written after reading the predecessor final report cover to cover, the inherited oracle code, our
> own proposal, and after querying the live MongoDB corpus directly.
>
> Companion to [PR_Risk_Taxonomy_Research_Guide.md](../design/PR_Risk_Taxonomy_Research_Guide.md), which this
> document partly corrects. Background on the labelling machinery is in
> [MULTI_LABEL_PIPELINE.md](MULTI_LABEL_PIPELINE.md).

---

## Contents

1. [The short answer](#1-the-short-answer)
2. [What the predecessor report actually says](#2-what-the-predecessor-report-actually-says)
3. [What the taxonomy actually is](#3-what-the-taxonomy-actually-is)
4. [Where it plausibly came from](#4-where-it-plausibly-came-from)
5. [Testing the issue-label hypothesis against the data](#5-testing-the-issue-label-hypothesis-against-the-data)
6. [What the evidence base can and cannot support](#6-what-the-evidence-base-can-and-cannot-support)
7. [Accuracy audit of the research guide](#7-accuracy-audit-of-the-research-guide)
8. [What can honestly be claimed as justification](#8-what-can-honestly-be-claimed-as-justification)
9. [A defensible answer to the evaluator](#9-a-defensible-answer-to-the-evaluator)
10. [Minimum work to make the claim stand up](#10-minimum-work-to-make-the-claim-stand-up)
11. [Verified sources](#11-verified-sources)

---

## 1. The short answer

**The taxonomy is the predecessor team's own.** It is not inherited from a published paper. It is
not derived from GitHub or Jira issue labels. No derivation of any kind is recorded anywhere in
their report.

Three findings support this, and each is checkable:

1. **No citation exists.** The predecessor report has 39 numbered references. None of them is a
   quality model, a defect taxonomy, or a classification standard. ISO/IEC 25010, Orthogonal Defect
   Classification, CWE and every published bug-type taxonomy are all absent from the reference list.
   The taxonomy is introduced in one sentence with no source attached.

2. **They said so themselves.** Section 1.6.2 of their report states there is a "lack of
   pre-existing, universally accepted industry golden standards for PR-level multi-risk profiles".
   That is an admission that they were not adopting an established taxonomy.

3. **The issue-label hypothesis fails on the data.** The corpus uses Apache Jira, not GitHub issues.
   Jira issue types in these projects are Bug, Improvement, Sub-task, Task, Test, New Feature and
   Wish. There is no Security type, no Performance type and no Maintainability type. More decisively,
   the SZZ stage filters to `issue_type: "Bug"` only, so **100 percent of the origin issues that
   supply the labelling evidence are of a single Jira type**. Measured in section 5.

So the answer to "is there valid research behind selecting those exact types" is: **no, not in the
work we inherited.** What exists is a reasonable engineering choice with written operational
definitions and decision rules. That is worth something, but it is not a taxonomy study, and the
evaluator is right to press on it.

The rest of this document works out what can still be claimed honestly, and what would have to be
done to claim more.

---

## 2. What the predecessor report actually says

### Every mention of the taxonomy, in full

The taxonomy appears in five places in `PR_Score_final_report.pdf`. Together they are the entire
recorded justification.

| Location | Wording |
|---|---|
| Abstract, p. iv | "we introduce a fine-grained taxonomy that groups PR risks into Bug, Security, Performance, and Maintainability profiles" |
| §1.6.2, p. 3 | "Due to the lack of pre-existing, universally accepted industry golden standards for PR-level multi-risk profiles, scaling the dataset relies strictly on rigorous internal cross-annotator verification" |
| §1.7, p. 4 | "the manual multi-label risk profiling taxonomy (Bug, Security, Performance, and Maintainability)" |
| §3.3.2.2, p. 38 | "Annotations are restricted to a **predefined** taxonomy consisting of Bug, Security, Performance, and Maintainability" |
| §4.3.1.2, p. 61 | "Each model predicts the presence or absence of the **predefined** risk categories" |

The word doing the work is "predefined". It is used twice, and in neither case is a definer named.
The word "introduce" in the abstract is the closest thing to an ownership claim, and it points back
at the authors.

### The one cited taxonomy in the report is a different taxonomy

Their literature review does cite a four-category taxonomy, at §2.2.1.5, p. 10. It is easy to
mistake for the source, and it is not. It comes from Isik, Caglar and Tuzun [15] and classifies
**PR to issue alignment**:

> I. Exact alignment, II. Missing alignment, III. Tangling alignment, IV. Missing and tangling
> alignment.

That has no relationship to Bug, Security, Performance and Maintainability. It is a separate
construct that happens to have four categories.

### What is missing, and matters

The report never reports **inter-annotator agreement among the three human annotators** on the
200-PR Golden Set. Section 3.3.2.2 states the majority-vote rule and nothing more. Every kappa
figure in the report (Tables 4.5 and 4.6) measures **human against LLM**, not human against human.
So there is no published evidence that the four categories can be applied consistently by people,
which is the first thing a taxonomy paper would report.

---

## 3. What the taxonomy actually is

The report prose is thin. The implementation is not. The authoritative definition is the oracle
prompt, still in the repository at
[prompt_builder.py:5-104](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L5-L104),
and reproduced as Figure 4.7 on p. 64 of the report.

Reading it changes the picture, so it is worth quoting exactly.

### The task statement

> "Analyze a pull request (PR) and determine its **symptom-level** risk types based strictly on
> SZZ-linked origin issues and **observable failure evidence**."
> ([prompt_builder.py:6-9](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L6-L9))

And the core principle:

> "You must base ALL risk decisions on empirically observed failures reported in SZZ origin issues.
> Do NOT speculate, predict, or infer hypothetical risks."
> ([prompt_builder.py:33-36](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L33-L36))

This is the single most important fact about the taxonomy, and it is absent from the report prose.
**The four types are not quality attributes of the code change. They are symptom classes of the
bug report that later blamed the change.** The unit being classified is the follow-up Jira issue,
not the diff.

### The five labels as implemented

| Label | Definition given to the annotator and to the oracle |
|---|---|
| Bug Risk | Observable functional or logical failures such as incorrect behavior, wrong outputs, crashes, exceptions, test failures, deadlocks, race conditions or broken features |
| Security Risk | Observable failures related to vulnerabilities such as authentication flaws, authorization bypasses, data leaks, privilege escalation, or policy violations |
| Performance Risk | Observable failures involving performance degradation, increased latency, resource exhaustion, throughput reduction, or scalability regressions |
| Maintainability Risk | Failures caused by design or maintainability problems that later resulted in regressions, fragile behavior, or difficulty fixing bugs |
| Non-risky | The PR has NO SZZ origin issues and NO observable failures attributed to it |

### The decision rules

These matter because they pre-empt part of the criticism in the research guide
([prompt_builder.py:77-97](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L77-L97)):

- If SZZ origin issues exist, never return Non-risky, and assign at least one label.
- Select Performance Risk only if the issue explicitly reports latency, throughput, memory, CPU or
  scalability degradation.
- Multiple labels only if the failures are independent and observable.
- **If one risk is a downstream consequence of another, select only the primary symptom-level risk.**

The last rule is a deliberate answer to the overlap problem. Whether it works is an empirical
question, but it is not an oversight.

### The one label that breaks the pattern

Bug, Security and Performance are all defined the same way: an observable failure of a named kind.
Maintainability is defined differently. It is "failures **caused by** design or maintainability
problems". That is a cause, not a symptom.

So the taxonomy has exactly one member defined on a different axis from the other three, and it is
**Maintainability, not Bug**. This matters for section 7, because the research guide identifies the
right problem and attributes it to the wrong label.

The consequence is visible in the results. Maintainability is the worst-performing class in both of
the predecessor's annotation experiments: kappa 0.0798 under consensus and 0.33 under convergence
(Tables 4.5 and 4.6, pp. 65 and 67). A category defined circularly is hard to apply, and the numbers
say so.

### The definition has already drifted in our proposal

Our own proposal §4.1 redefines the same four labels on the **prospective** axis:

> "Security: The PR **introduces or weakens** a security property, such as authentication,
> authorization, confidentiality, integrity, input validation, secret handling, or protection
> against known attack patterns."

Compare with the inherited definition: "Observable failures related to vulnerabilities".

These are different questions. One asks what the change did to the code. The other asks what the
later bug report described. **The 200-PR Golden Set was annotated under the second definition and
our proposal plans to reuse it as the seed set under the first.** That is a label-definition
mismatch, not a rename, and it is a bigger practical problem than the number of labels. It is
flagged again in section 10.

---

## 4. Where it plausibly came from

No derivation is recorded, so everything in this section is reconstruction. It is offered because
"we do not know" is a weak thing to tell an evaluator, and because two of these candidates are
citable after the fact.

### Candidate A: SonarQube's issue types, extended

SonarQube classifies every issue as **Bug**, **Vulnerability** or **Code Smell**, mapping onto the
software qualities **Reliability**, **Security** and **Maintainability**. That is three of the four,
under almost the same names.

Supporting evidence: SonarQube is named in the predecessor's own introduction, p. 2, as the
canonical static-analysis baseline they are positioning against. Anyone writing that paragraph has
the three-way split in mind.

Against: SonarQube has no Performance category, so the fourth label still needs an explanation.

### Candidate B: Rasheed et al., which they cite

Rasheed et al. [12] is summarised in their own literature review at §2.2.1.1, p. 8. Its framework
has four LLM agents:

> "code review (identifies potential issues), bug report (detects bugs), **code smell** (flags
> design/code quality issues), and **code optimization** (suggests performance improvements)"

That is Bug, Maintainability and Performance as three of four agent roles, in a paper they read and
cited. Security is the gap.

### Candidate C: their own feature extractor

This is the most interesting one, because it is in the code rather than the prose.
`analyze_issue_complexity()` at
[comprehensive_feature_extractor.py:375-416](../../FeatureExtraction/comprehensive_feature_extractor.py#L375-L416)
buckets linked-issue text with four keyword lists:

```python
error_keywords       = ['error', 'exception', 'fail', 'crash', 'bug', 'broken', 'wrong', 'incorrect']
performance_keywords = ['slow', 'performance', 'speed', 'optimization', 'memory', 'cpu', 'timeout', 'latency']
security_keywords    = ['security', 'vulnerability', 'exploit', 'authentication', 'authorization', 'injection', 'xss']
data_loss_keywords   = ['data loss', 'corruption', 'lost data', 'missing data', 'data inconsistency']
```

Three of these four buckets are Bug, Performance and Security, and the vocabulary in each is close
to the wording of the later label definitions. Compare `security_keywords` with "authentication
flaws, authorization bypasses" in the Security Risk definition. The overlap is not proof of
derivation, but the feature extractor predates the labelling pipeline in their build order, and
these are the only five features in the entire 134-feature schema that carry risk-**type** semantics
(noted independently in [FEATURE_EXTRACTION.md §6.6](FEATURE_EXTRACTION.md#66-group-5--linked-jira-issue-39)).

Against: the fourth bucket is data loss, not maintainability.

### Candidate D: ordinary engineering vocabulary

Their own introduction, p. 1, before any method is described, lists what slips through rushed
reviews:

> "bugs, performance degradation, security vulnerabilities, and code maintainability issues"

That sentence is the taxonomy, written on page 1 as a motivating phrase rather than as a
construct. The most economical explanation is that the taxonomy was lifted from their own framing
sentence and then given definitions later. That is not a criticism of the choice. It is a statement
about what evidence exists for it.

### Verdict

No single candidate explains all four labels. The combination that explains the most is
**SonarQube's three qualities plus Performance**, which is also the combination easiest to defend in
writing, because SonarQube's mapping to Reliability, Security and Maintainability is documented and
citable. But this remains a reconstruction. The honest statement is that the four labels were
selected by the predecessor team from common quality vocabulary, not derived.

---

## 5. Testing the issue-label hypothesis against the data

Your hypothesis was that the taxonomy might be justified by the issue labels actually available in
the repositories. That is a good hypothesis, because it would be a legitimate justification: a
taxonomy grounded in what the tracker can actually tell you. It can be tested directly, so it was.

All figures below come from the live corpus in MongoDB, queried for this document.

### 5.1 The corpus uses Jira, not GitHub issues

Report §3.2.1, p. 35, lists the selection criteria, and one of them is "Use Jira for issue
tracking". The projects are Apache Kafka, Camel, Hadoop, Flink, HBase, Beam, WildFly and Hibernate
ORM. Issue data comes from the Jira API, §3.2.2.

So GitHub's default label set (`bug`, `documentation`, `duplicate`, `enhancement`, `good first
issue`, `help wanted`, `invalid`, `question`, `wontfix`) is not the vocabulary in play at all. It
also contains no Security, Performance or Maintainability label, so it would not have supported the
taxonomy even if it had been.

### 5.2 Jira issue types do not contain the taxonomy

Issue-type distribution, `Issues_KAFKA`, 19,618 issues:

| Issue type | Count |
|---|---:|
| Bug | 8,946 |
| Improvement | 5,044 |
| Sub-task | 3,345 |
| Task | 882 |
| Test | 657 |
| New Feature | 609 |
| Wish | 135 |

Hadoop and Flink have the same vocabulary. Flink adds one issue of type `Technical Debt`, out of
3,000.

**There is no Security type, no Performance type and no Maintainability type in any of them.** The
taxonomy cannot have come from here, and cannot be validated against here.

### 5.3 The evidence base is a single issue type, by construction

This is the finding that settles the question.

The SZZ stage selects fixing issues with a hard filter at
[szz_orchestrator.py:94](../../SZZAnalysis/szz_orchestrator.py#L94):

```python
{"issue_type": "Bug", "status": {"$in": ["Closed", "Resolved", "Done"]}, ...}
```

Consequently, every origin issue reaching the labelling pipeline is of type Bug. Measured across
three repositories:

| Repository | Distinct SZZ origin issues | Of Jira type Bug |
|---|---:|---:|
| Kafka | 3,744 | 3,744 (100%) |
| Hadoop | 2,307 | 2,307 (100%) |
| Flink | 556 | 556 (100%) |

**The tracker's own type field carries zero information for this task.** Every one of the four risk
types has to be read out of the free-text title and description of an issue that Jira already calls
a Bug. That is precisely why the categories are hard to separate, and it is the structural reason
behind the low per-class kappa in the predecessor's results.

### 5.4 Free-form Jira labels are too sparse to ground anything

Jira also has a user-applied `labels` field, which is the closest analogue to GitHub labels. In
Kafka:

- Only **4,244 of 19,618 issues (21.6 percent) carry any label at all.**
- The most common labels are workflow and community tags, not risk types: `newbie` (583),
  `flaky-test` (413), `needs-kip` (369), `kip` (297).
- Risk-relevant labels are rare: `reliability` 81, `performance` 34, `security` 24, `optimization`
  23. That is 24 security-labelled issues out of 19,618, or 0.12 percent.

The `Security Level` field, which Jira uses to restrict sensitive issues, is **empty on all 19,618
issues**. Apache handles disclosed vulnerabilities through its security mailing lists, so
security defects are systematically under-represented in the public tracker that this project mines.
That is a real sampling bias affecting the Security class specifically, and it is not mentioned
anywhere in the predecessor report or in the research guide.

### 5.5 Conclusion on the hypothesis

The issue-label hypothesis is **refuted as a justification**. Neither Jira issue types, nor Jira
labels, nor GitHub labels provide the four categories, and none of them has the coverage to validate
them.

It survives in one weaker form, which is still worth saying out loud: the taxonomy uses vocabulary
that **resembles** the informal labels practitioners apply, which is part of why it reads as
natural. Resemblance is not grounding.

---

## 6. What the evidence base can and cannot support

Before deciding whether to extend the taxonomy, it is worth measuring what the available evidence
could support even in principle. A category with no observable instances cannot be learned however
well it is defined.

Loose keyword matching over the title and description of the 3,744 Kafka SZZ origin issues gives an
**upper bound** on how many could carry each risk type. These are deliberately generous patterns, so
true prevalence is lower.

| Pattern family | Matching origin issues | Share |
|---|---:|---:|
| error, exception, fail, crash, bug, broken, wrong, incorrect, NPE | 2,294 | 61.3% |
| slow, performance, latency, throughput, memory leak, CPU, timeout, scalability, degrade | 550 | 14.7% |
| security, vulnerability, exploit, authentication, authorization, injection, XSS, privilege, credential, CVE | 259 | 6.9% |
| refactor, technical debt, code smell, cleanup, maintainability, readability, duplication | 170 | 4.5% |

Read carefully, this says three things.

**Bug will dominate.** A class present in at most 61 percent and realistically most of the rest as
well is close to a constant. Macro-averaged metrics will be driven by the other three.

**Security and Maintainability are at the edge of learnability.** 6.9 and 4.5 percent are upper
bounds before any manual filtering. On the current risky pool these are hundreds of PRs at best, and
the real figure after reading the issues will be far lower. Section 5.4's disclosure bias pushes
Security lower still.

**Adding categories makes this worse, not better.** Any new top-level class (Reliability,
Compatibility, Usability) would be carved out of the same 3,744 issues and would be rarer than the
four that exist. The research guide's own caution about rare categories applies most forcefully to
its own suggestion to extend.

This is the strongest argument available for **keeping four**, and it is an evidence-based argument
rather than an appeal to inheritance. It is developed into a position in section 8.

---

## 7. Accuracy audit of the research guide

[PR_Risk_Taxonomy_Research_Guide.md](../design/PR_Risk_Taxonomy_Research_Guide.md) is broadly sound and its
recommended process is standard practice. Its references were spot-checked and hold up. The points
below are the ones that need correcting or qualifying before any of it goes into the proposal.

### What it gets right

- **"Inherited from the predecessor project rather than selected through a dedicated taxonomy
  study"** (§1). Confirmed independently in section 2 above, by three separate lines of evidence.
- **"There does not appear to be a widely accepted pull-request risk taxonomy consisting of exactly
  Bug, Security, Performance, and Maintainability"** (§2). Confirmed. Searching the code review and
  defect classification literature turns up nothing with that exact four-way structure.
- **The ISO/IEC 25010:2023 characteristic list** (§4). Accurate. The 2023 revision does have nine
  characteristics, and usability and portability were indeed replaced by interaction capability and
  flexibility, with safety added.
- **The methodology it recommends** (§6): literature-derived candidates, open coding, agreement
  measurement, expert review, explicit retention criteria. This is the Nickerson and Usman
  taxonomy-development approach and it is the right shape for the work.
- **The reference list.** Every entry spot-checked resolves to a real paper with the stated venue
  and year.

### Correction 1: the abstraction critique targets the wrong label

§3 argues that Bug is the odd one out, because it is a general term while the others describe
quality impacts, and recommends renaming it to Functional Correctness.

Under the definitions actually in force, this is backwards. Bug, Security and Performance are all
defined as **observable failures** of a stated kind. They sit at the same level. Maintainability is
defined as "failures **caused by** design or maintainability problems", which is a cause. It is the
only label on a different axis, and it is the only one with a circular definition.

The evidence agrees. Maintainability, not Bug, is the class the predecessor's own experiments
handled worst: kappa 0.0798 and 0.33.

Renaming Bug to Functional Correctness is harmless. It does not fix the actual inconsistency, and
doing it while leaving Maintainability alone would make the report look like it addressed the
problem when it did not.

### Correction 2: the symptom critique ignores what evidence is available

§8 states that risk type is different from symptom, and that a symptom "should not automatically
become a top-level category".

As general taxonomy advice this is correct. Applied here it misses a constraint that decides the
matter. The only evidence available for retrospective labelling is **a bug report written after the
fact**, filtered to Jira type Bug (section 5.3). Bug reports describe symptoms. They rarely name the
quality attribute that was harmed, and they almost never name the mechanism.

The predecessor team chose symptom-level labels because that is what the evidence can support. That
is a defensible methodological choice, and the research guide does not acknowledge that it is a
choice at all. Moving to quality-impact labels is not a refinement of the same target. It changes
the target to one that the available evidence may not be able to observe, which would then have to
be demonstrated rather than assumed.

This is the single most consequential omission in the guide.

### Correction 3: it silently changes what the labels mean

§3's proposed table redefines the labels prospectively. Security becomes "a weakness in
authentication, authorization, confidentiality..." rather than "observable failures related to
vulnerabilities".

Our proposal §4.1 has already adopted this prospective phrasing. The 200-PR Golden Set was annotated
under the retrospective phrasing. Nobody has recorded that these are different questions.

If the Golden Set is reused as the active-learning seed without re-annotation, the seed labels
answer a different question from the ones the loop will go on to collect. The guide recommends
reusing it and does not raise this.

### Correction 4: the decision rules already in place are not engaged with

§3's worked example is a PR whose inefficient loop causes latency, where "one annotator may assign
only Performance, while another may assign both Bug and Performance".

The inherited protocol already has a rule for exactly this:

> "If one risk is a downstream consequence of another, select ONLY the primary symptom-level risk."
> ([prompt_builder.py:89](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L89))

The rule may be insufficient, and testing it would be a real contribution. But a report that
presents the ambiguity as unaddressed will be weaker in front of anyone who has read the
predecessor's prompt, and the supervisors have.

### Correction 5: extending the taxonomy is argued without checking class support

§4 and §7 Option B propose adding Reliability, Compatibility and possibly others, subject to them
having "enough positive instances".

Section 6 above measures the ceiling. Security is at most 6.9 percent of origin issues and
Maintainability at most 4.5 percent, before manual filtering, on a pool of 3,744. Any new class
would be carved from the same pool and would be rarer.

The guide states the caution in §8 but does not apply it to its own recommendation, and it makes no
attempt to measure. The measurement takes one query and it points firmly the other way.

### Correction 6: a published precedent for the recommended design is not cited

§5 and §7 Option C recommend a two-dimensional taxonomy with quality impact as the primary labels
and defect mechanism as subtypes. This is a good recommendation, and it has a directly relevant
published precedent the guide does not mention.

**CR-Bench** (arXiv:2603.11078) uses exactly this structure for code review agent evaluation: a root
cause dimension (Structural, Interface and Integration, Requirements and Features, Data, Concurrency,
Memory, Security, Coding bugs) crossed with an impact dimension taken directly from ISO/IEC 25010
(Functional Suitability, Performance Efficiency, Compatibility, Usability, Reliability, Security,
Maintainability, Portability), plus a severity level.

Citing it turns "we propose a hierarchical design" into "we adopt the structure used by recent code
review benchmarks". That is a much stronger sentence, and it costs one citation.

### Correction 7: minor factual points

- **Unterkalmsteiner and Abdeen** is cited as a 2024 preprint. It has a peer-reviewed version:
  *Expert Systems*, 2023, doi:10.1111/exsy.13098. Cite the journal version. Its seven taxonomy
  quality attributes (comprehensiveness, robustness, conciseness, extensibility, explanatory power,
  mutual exclusiveness, reliability) are also directly usable as the retention criteria that §8 of
  the guide writes from scratch.
- **§2's framing of the contribution** slightly overstates the gap. Published defect-type taxonomies
  are plentiful, including Catolino et al.'s nine bug types and Khoshnoud et al.'s ten missed-bug
  groups. What is missing is a taxonomy defined at **pull-request level for prospective risk
  prediction**. Stating the gap that precisely is both more accurate and more defensible than
  stating it broadly.
- **§5.3's "Unknown must never be converted into absent"** is correct and important, and it is
  already reflected in our proposal §4.2 and in
  [EXTENDING_THE_GNN.md §6](../design/EXTENDING_THE_GNN.md#the-mask-has-to-be-per-label-not-per-pr). Worth
  noting as settled rather than open.

### Correction 8: the proposal's own §4.1 is self-contradictory

The guide opens by saying "the proposal currently uses four risk labels". The actual state is worse
than that and should be fixed first, because it may be part of what the evaluator reacted to.

Proposal §4.1 contains two consecutive paragraphs that contradict each other:

> "Each PR will be assigned **exactly one class**... The categories are **mutually exclusive**, so
> this is a **multiclass** classification task."
>
> "Each PR is assigned a **set of labels**... The types are **not mutually exclusive**... so this is
> a **multi-label** classification task rather than a multi-class one."

§4.2 has the same problem in its rule list: two numbered lists are interleaved, one prescribing
"Primary Symptom, pick the single best class" and the other prescribing "Independent assessment, do
not rank the four against one another".

This is leftover text from an edit that replaced a multiclass design with a multi-label one. An
evaluator reading §4.1 top to bottom sees a document that does not know what task it is defining.
Deleting the superseded paragraphs is a ten-minute fix and should happen before any taxonomy
argument is added.

---

## 8. What can honestly be claimed as justification

Four justifications are available. They differ in strength, and it is worth being clear which is
which.

### Available now, and genuine

**1. Evidence-boundedness.** The labels were chosen to be observable in the only evidence the
retrospective design has, which is the SZZ-linked fixing issue. Symptom classes are what a bug report
records. This is a methodological justification, it is defensible, and it is currently unwritten
anywhere. Section 5.3 supplies the measurement that makes it concrete.

**2. Reviewer actionability.** Each of the four routes a pull request to a different kind of
attention: a functional reviewer, a security reviewer, a performance engineer, a maintainer
concerned with structure. A taxonomy for review triage is judged by whether its categories lead to
different actions, and these do. This is the justification the predecessor report gestures at in its
motivation on p. 1 without ever stating.

**3. Class support.** Section 6 shows that four is already near the practical floor for the rarer
classes on this corpus. Extending would produce classes that cannot be evaluated. This turns "why
only four" from a defensive answer into an evidence-based one.

### Available after one citation each, and worth adding

**4. Correspondence to an established quality model.** Three of the four map onto SonarQube's
documented software qualities, Reliability, Security and Maintainability, which is the vocabulary
practitioners already use. All four map onto a subset of ISO/IEC 25010:2023: Functional Suitability
or Reliability, Security, Performance Efficiency, Maintainability. Stating this as **post-hoc
correspondence** is honest and useful. Stating it as the origin would not be true.

### Not available, and should not be claimed

- That the four labels come from a published taxonomy. They do not.
- That they were derived from issue labels or issue types. Section 5 refutes this.
- That they were validated. No inter-annotator agreement was reported for the human Golden Set.
- That they are exhaustive. No open coding was ever run, so nothing is known about what falls
  outside them.

---

## 9. A defensible answer to the evaluator

The research guide's §11 suggested response concedes the point and promises a full taxonomy study.
That is a reasonable stance, but it gives away more than necessary and commits to a large amount of
work. The version below concedes exactly what is true, defends what is defensible, and commits only
to work that can actually be finished.

> The four categories were introduced by the predecessor project. We have checked their report and
> confirmed that no derivation or source is recorded for them, so we do not claim they are an
> established taxonomy and we agree that inheritance alone is not a justification.
>
> What the predecessor did define is an operational protocol: written definitions for each category,
> a decision rule for overlapping risks, and an evidence requirement tying every positive label to a
> specific post-merge failure report. We treat that as a preliminary taxonomy with a stated
> annotation procedure, not as a validated one.
>
> Two properties of the data constrain what the final taxonomy can be, and we have measured both.
> First, the labelling evidence is the SZZ-linked fixing issue, and our pipeline restricts those to
> Jira type Bug, so 100 percent of origin issues carry a single tracker type and every risk type has
> to be read from free text. Second, the achievable prevalence of the rarer categories is low:
> generous keyword matching over 3,744 Kafka origin issues puts an upper bound of 6.9 percent on
> security and 4.5 percent on maintainability. Adding top-level categories would create classes we
> could not evaluate.
>
> We are therefore validating rather than expanding. We will re-derive the category definitions
> against ISO/IEC 25010 and prior defect taxonomies, run open coding on a stratified sample of pull
> requests with an explicit "other" option so that missing categories can surface, report per-label
> inter-annotator agreement, which the predecessor never did, and apply explicit retention criteria.
> If open coding shows a recurring category outside the four with enough instances to learn, we will
> add it. If it does not, we will report the four as empirically confirmed rather than inherited,
> and record the defect mechanisms we observed as a secondary dimension in the way recent code
> review benchmarks do.

The difference from the guide's version is that this one contains measurements. It also makes a
falsifiable commitment that can be completed in the time available.

---

## 10. Minimum work to make the claim stand up

In priority order. The first three are cheap and remove most of the exposure.

**1. Fix proposal §4.1 and §4.2.** Delete the superseded multiclass paragraph and the duplicated
rule list. Ten minutes, and it removes a visible contradiction from the section the evaluator is
questioning. See correction 8.

**2. Decide the definitional axis, and write it down once.** Retrospective symptom, as inherited, or
prospective code property, as the proposal now says. Not both. If prospective is chosen, the Golden
Set needs re-annotation and that must be planned, not discovered later. See section 3 and correction
3.

**3. Reconstruct the per-label unknown mask for the Golden Set.** The per-annotator votes still
exist, so a label that failed 2-of-3 agreement can be marked unknown rather than written as a
negative. This has to happen before the votes are collapsed. It also yields the first
inter-annotator agreement figures anyone has for this taxonomy, which closes the gap identified in
section 2. Already specified in
[EXTENDING_THE_GNN.md §6](../design/EXTENDING_THE_GNN.md#the-mask-has-to-be-per-label-not-per-pr) and proposal
§4.2, so this is execution, not design.

**4. Run open coding on 100 to 150 origin issues with an "other" option.** This is the one
experiment that can actually answer "why not more categories". Stratify by repository and period.
Two coders. Record, for each issue, which of the four fits, whether none fits, and what the missing
category would be. The outcome is a number: the percentage of cases the four categories do not
cover. Under 5 percent is a defensible completeness claim. Over 15 percent means the taxonomy needs
extending and you will know which way.

This is a manageable amount of work and it converts every claim in section 8 from argument to
measurement.

**5. Add the post-hoc correspondence table.** One table mapping each of the four labels to its
ISO/IEC 25010:2023 characteristic and its SonarQube software quality, captioned as correspondence
rather than derivation. Cheap, and it answers "where do these come from" with something concrete.

**6. Record the security disclosure bias as a limitation.** Apache vulnerabilities are handled off
the public tracker, and `Security Level` is empty on all 19,618 Kafka issues. Security Risk is
therefore under-sampled for a structural reason, not a modelling one. This belongs in the
limitations section, and nobody has written it yet.

---

## 11. Verified sources

Every item below was checked during this analysis. Venue, year and identifier are as verified, not
as quoted from the guide.

### Directly usable for justification

- ISO/IEC 25010:2023, *Systems and software engineering, SQuaRE, Product quality model*. Nine
  characteristics. <https://www.iso.org/standard/78176.html>
- Sonar, *ISO/IEC 25010 Explained: 9 Software Quality Characteristics That Matter*.
  <https://www.sonarsource.com/resources/library/iso-iec-25010-explained/>
- SonarQube Server documentation, *Issues*. Bug, Vulnerability and Code Smell, mapped to Reliability,
  Security and Maintainability. <https://docs.sonarsource.com/sonarqube-server/10.5/user-guide/issues>

### Taxonomy development method

- Usman, Britto, Börstler and Mendes, *Taxonomies in Software Engineering: A Systematic Mapping Study
  and a Revised Taxonomy Development Method*, Information and Software Technology 85, 43-59, 2017.
  doi:10.1016/j.infsof.2017.01.006
- Nickerson, Varshney and Muntermann, *A Method for Taxonomy Development and Its Application in
  Information Systems*, European Journal of Information Systems 22, 336-359, 2013.
  doi:10.1057/ejis.2012.26
- Unterkalmsteiner and Abdeen, *A compendium and evaluation of taxonomy quality attributes*, Expert
  Systems, 2023. doi:10.1111/exsy.13098. Preprint: <https://arxiv.org/abs/2403.00111>. Seven quality
  attributes usable directly as retention criteria.

### Defect and bug type taxonomies

- Chillarege et al., *Orthogonal Defect Classification*, IEEE TSE 18(11), 943-956, 1992.
  doi:10.1109/32.177364
- Catolino, Palomba, Zaidman and Ferrucci, *Not all bugs are the same: Understanding, characterizing,
  and classifying bug types*, Journal of Systems and Software 152, 2019. Nine categories:
  Configuration, Network, Database, GUI, Performance, Permission/Deprecation, Security, Program
  Anomaly, Test. doi:10.1016/j.jss.2019.03.002. The closest published taxonomy to ours that contains
  both Performance and Security as first-class categories.
- Khoshnoud, Rezaei Nasab, Toudeji and Sami, *Which bugs are missed in code reviews: An empirical
  study on SmartSHARK dataset*, MSR 2022. Ten domain groups, with semantic 51.34 percent, build
  15.5 percent and analysis checks 9.09 percent dominant.
  doi:10.1145/3524842.3527997. <https://arxiv.org/abs/2205.09428>
- Mäntylä and Lassenius, *What Types of Defects Are Really Discovered in Code Reviews?*, IEEE TSE,
  2009. Functional versus evolvability defects, with 75 percent of review findings being evolvability.
  The foundational argument for keeping a maintainability category at all.

### Two-dimensional design precedent

- *CR-Bench: Evaluating the Real-World Utility of AI Code Review Agents*, arXiv:2603.11078, 2026.
  Root-cause dimension crossed with an ISO/IEC 25010 impact dimension plus severity. The published
  precedent for the impact-plus-mechanism structure recommended in the research guide.

### Primary material analysed

- `PR_Score_final_report.pdf`, predecessor final report, 91 pages, 39 references. Taxonomy at §3.3.2,
  p. 38. Prompt template at Figure 4.7, p. 64. Results at Tables 4.5 and 4.6, pp. 65 and 67.
- [prompt_builder.py:5-104](../../Multi-Label-pipeline/llm_oracle_labeling/prompt_builder.py#L5-L104),
  the authoritative operational definitions.
- [szz_orchestrator.py:94](../../SZZAnalysis/szz_orchestrator.py#L94), the `issue_type: "Bug"` filter.
- [comprehensive_feature_extractor.py:375-416](../../FeatureExtraction/comprehensive_feature_extractor.py#L375-L416),
  the four keyword buckets.
- MongoDB databases `prism_kafka_test`, `prism_hadoop_test`, `prism_flink_test`, queried
  2026-09-18 for all counts in sections 5 and 6.
