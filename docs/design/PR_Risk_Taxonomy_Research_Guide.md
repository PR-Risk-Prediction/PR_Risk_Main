# Developing and Validating a Pull-Request Risk Taxonomy

## 1. Context and correction to the proposal

The proposal currently uses four risk labels:

1. Bug
2. Security
3. Performance
4. Maintainability

These labels were inherited from the predecessor project rather than selected through a dedicated taxonomy study. There is also **no requirement to retain exactly four labels**. The evaluator's questions—why these four categories were chosen and why the taxonomy was not extended—are therefore valid.

The four inherited labels should be treated as a **preliminary taxonomy**, not as the final taxonomy. The research should systematically determine whether they should be renamed, extended, merged, divided into subcategories, or removed.

## 2. What previous research tells us

There is extensive research on software-quality models, defect classification, code-review findings, security weaknesses, performance bugs, and technical debt. However, there does not appear to be a widely accepted pull-request risk taxonomy consisting of exactly Bug, Security, Performance, and Maintainability.

This creates both a problem and an opportunity:

- The project cannot claim that the four inherited labels are already an established taxonomy.
- The project can make **taxonomy development and empirical validation** a meaningful research contribution.

## 3. Weakness in the current four-label taxonomy

The present categories are not all at the same level of abstraction.

**Bug** is a general term. A security vulnerability, performance regression, concurrency fault, or memory problem may also be called a bug. By contrast, Security, Performance, and Maintainability describe particular quality impacts. Consequently, annotators may apply the labels inconsistently.

For example, if a PR introduces an inefficient loop that causes severe latency, one annotator may assign only `Performance`, while another may assign both `Bug` and `Performance`.

A more consistent preliminary taxonomy would replace **Bug** with **Functional Correctness**:

| Preliminary category | Operational meaning |
|---|---|
| Functional correctness | Incorrect output, crash, failed operation, data corruption, unhandled exception, or functional regression. |
| Security | A weakness in authentication, authorization, confidentiality, integrity, availability, input validation, secret handling, or protection against attacks. |
| Performance efficiency | A degradation in response time, throughput, CPU, memory, I/O, resource consumption, or scalability. |
| Maintainability | A change that makes the software harder to understand, test, modify, reuse, or extend. |

These categories correspond closely to quality characteristics in ISO/IEC 25010. Nevertheless, they should remain candidates until they have been tested against real PR data.

## 4. Why the taxonomy may need to be extended

ISO/IEC 25010:2023 contains a broader set of product-quality characteristics, including:

- Functional suitability
- Performance efficiency
- Compatibility
- Interaction capability
- Reliability
- Security
- Maintainability
- Flexibility
- Safety

Empirical studies of software defects and code reviews also identify categories such as:

- Build and dependency problems
- Compatibility and portability problems
- Configuration problems
- Concurrency problems
- API misuse
- Memory and resource-management problems
- User-interface and usability problems
- Testing-related problems
- Documentation problems
- Architecture and design debt

This does not mean that every category should automatically become a model output. A large taxonomy can create severe class imbalance, uncertain labels, excessive annotation cost, and categories with too few examples for learning.

The final number of labels should therefore be determined by evidence rather than fixed in advance.

## 5. Recommended taxonomy structure

A useful design is a **hierarchical, multi-dimensional taxonomy** rather than one flat list containing everything.

### 5.1 Primary dimension: affected quality attribute

These are the candidate labels predicted by the model:

- Functional correctness
- Security
- Performance efficiency
- Maintainability
- Reliability
- Compatibility
- Interaction capability/usability
- Flexibility/portability
- Safety, if relevant to the selected repositories

Only categories that pass the validation criteria described later should remain final prediction labels.

### 5.2 Secondary dimension: defect mechanism or technical subtype

These explain how the problem occurs:

- Concurrency
- Configuration
- Build/dependency
- API misuse
- Memory/resource management
- Data handling
- Exception handling
- Interface/integration
- Architecture/design
- Testing
- Documentation

These are not necessarily alternatives to the primary labels. For example:

```text
Primary quality impact: Functional correctness
Technical subtype: Concurrency
Observed symptom: Incorrect shared state
Evidence: Post-merge issue and fixing PR
```

Another example is:

```text
Primary quality impacts: Security + Functional correctness
Technical subtype: Input validation
Observed symptom: Unauthorized operation
Evidence: Security report, regression test, and fixing PR
```

Keeping impact and mechanism separate avoids mixing categories at different abstraction levels.

### 5.3 Annotation status fields

The following should not be treated as ordinary risk labels:

- **No demonstrated risk:** all assessed risk categories are absent after an adequate observation period.
- **Unknown/insufficient evidence:** the available evidence does not support either presence or absence. This must be recorded separately for each label.
- **Other candidate risk:** used during pilot annotation to discover missing categories.

Unknown must never be converted into absent.

## 6. How to derive the final taxonomy

### Step 1: Define the purpose and classification dimension

The study should first define exactly what is being classified:

> The taxonomy classifies the software-quality attributes negatively affected by a change introduced through a pull request, based on repository evidence available for retrospective labelling.

This statement separates quality impact from cause, symptom, severity, and technical location.

### Step 2: Conduct a focused literature review

Review four groups of sources:

1. Software-quality standards, especially ISO/IEC 25010.
2. General software-defect taxonomies, including Orthogonal Defect Classification.
3. Empirical taxonomies of defects missed during code review or introduced through commits and PRs.
4. Domain-specific research on security weaknesses, performance bugs, technical debt, maintainability, compatibility, and reliability.

For each candidate category, record:

- Definition used in the source
- Classification dimension represented
- Unit of analysis
- Required evidence
- Reported frequency
- Relationship with other categories
- Relevance to the selected repositories

### Step 3: Construct an initial candidate taxonomy

Create a traceability table before annotation:

| Candidate category | Theoretical basis | Empirical support | Expected evidence | Initial decision |
|---|---|---|---|---|
| Functional correctness | ISO functional suitability | Defect and review studies | Issue, test, fix, failure report | Retain for pilot |
| Security | ISO security; CWE | Secure-code-review studies | Vulnerability, weakness, security fix | Retain for pilot |
| Performance efficiency | ISO performance efficiency | Performance-bug studies | Benchmark, profiling, regression report | Retain for pilot |
| Maintainability | ISO maintainability | Evolvability and technical-debt studies | Structural/design evidence and review discussion | Retain for pilot |
| Reliability | ISO reliability | Failure and dependability studies | Recurring/intermittent failure evidence | Test in pilot |
| Compatibility | ISO compatibility | Missed-bug studies | Platform, API, version, or integration evidence | Test in pilot |
| Usability/interaction | ISO interaction capability | UI and review studies | User-facing evidence | Test or exclude by scope |
| Build/configuration | Empirical defect taxonomies | PR and CI evidence | Failed build or configuration failure | Consider as subtype |

### Step 4: Pilot open coding

Select a representative pilot sample, for example 100–200 PRs, stratified by:

- Repository
- Time period
- SZZ/PR-SZZ status
- Change size
- File or subsystem
- Availability of issues, reviews, tests, and fixes

At least two annotators should independently examine each PR. During this stage, do not force every finding into the inherited four labels. Annotators should be able to choose `Other candidate risk` and describe the missing category.

They should answer:

1. What negative consequence did the PR introduce?
2. Which quality attribute was affected?
3. What mechanism caused the problem?
4. What evidence supports the decision?
5. Does an existing category cover the case clearly?
6. Is another category required?
7. How confident is the annotator?

### Step 5: Refine categories and decision rules

After the pilot:

- Add categories that occur repeatedly and represent a distinct quality impact.
- Merge categories that annotators cannot reliably distinguish.
- Convert mechanism-oriented categories into subtypes rather than primary outputs.
- Remove categories that are irrelevant to the project scope.
- Retain rare but important categories only if enough examples can be collected.
- Rewrite unclear definitions and add positive, negative, and borderline examples.

### Step 6: Measure inter-annotator agreement

Agreement should be calculated separately for every candidate label. Suitable measures include:

- Cohen's kappa for two annotators
- Fleiss' kappa for three or more annotators
- Krippendorff's alpha when missing or unknown decisions are common
- Raw percentage agreement as a supporting result

Low agreement suggests that the definition is ambiguous, the evidence is insufficient, or two categories need to be merged or reorganized.

### Step 7: Obtain expert validation

Ask supervisors or experienced software engineers/security or performance specialists to review:

- Category definitions
- Coverage of important risks
- Overlap between categories
- Practical usefulness for code review
- Examples and boundary cases

The review can use a short Delphi-style process: independent feedback, revision, and a second confirmation round.

### Step 8: Apply explicit finalization criteria

A primary category should be retained only when it is:

- Conceptually supported by standards or literature
- Relevant to PR-level review
- Distinguishable from the other categories
- Observable using the available repository evidence
- Reliably annotatable
- Represented by enough positive cases for evaluation or learning
- Actionable for reviewers

The taxonomy can be considered stable when:

- No important new category emerges in the latest annotation round.
- `Other` cases become uncommon.
- Definitions cover the intended domain.
- Inter-annotator agreement is acceptable.
- Each retained class has adequate support.
- The categories remain understandable and practically useful.

## 7. How to decide the number of model labels

There is no theoretically correct number such as four. The final number should balance coverage, distinguishability, data availability, and usefulness.

Three possible outcomes are defensible:

### Option A: Retain four revised labels

Use Functional Correctness, Security, Performance Efficiency, and Maintainability if the pilot shows that they cover nearly all relevant cases and can be annotated reliably.

### Option B: Extend the top-level taxonomy

Add categories such as Reliability or Compatibility if they repeatedly occur, are not adequately covered by the existing labels, have clear evidence, and contain enough positive instances.

### Option C: Use a hierarchical taxonomy

Predict a manageable set of top-level quality impacts while recording detailed mechanisms as subtypes. This is the recommended design because it increases explanatory detail without producing too many sparse top-level prediction labels.

For example:

```text
Quality impact
├── Functional correctness
│   ├── Semantic/logic
│   ├── Concurrency
│   ├── API misuse
│   └── Data handling
├── Security
│   ├── Authentication
│   ├── Authorization
│   ├── Input validation
│   └── Secret handling
├── Performance efficiency
│   ├── CPU/time
│   ├── Memory
│   ├── I/O
│   └── Scalability
└── Maintainability
    ├── Complexity
    ├── Coupling
    ├── Duplication
    ├── Testability
    └── Architectural violation
```

The branches shown above are starting examples, not a final hierarchy. Pilot evidence must determine the final contents.

## 8. Important methodological cautions

### Risk type is different from severity

Security and functional risks can both be minor or critical. Therefore, severity should be a separate field rather than encoded through the risk category.

### Risk type is different from cause

Concurrency, configuration, and API misuse frequently describe how a defect occurred, not the quality attribute harmed. Store them as mechanisms or subtypes unless the research question explicitly targets defect mechanisms.

### Risk type is different from symptom

Crash, incorrect output, timeout, and excessive memory consumption are observable symptoms. A symptom may help justify a label, but it should not automatically become a top-level category.

### Maintainability requires careful evidence

Maintainability is more subjective than a demonstrated crash or security vulnerability. Require structural/design evidence, an established metric or rule, reviewer discussion, refactoring/fixing evidence, or agreement among trained annotators. Do not label every code smell as an introduced maintainability risk without context.

### Rare categories create a modelling problem

Security, performance, and other specialized risks may be rare. Before adding a class, estimate its prevalence and determine whether sufficient positive examples can be obtained. Active learning can improve sampling efficiency, but it cannot create examples that do not exist in the population.

## 9. Suggested research questions for the taxonomy work

The taxonomy component could be expressed using questions such as:

> **T-RQ1:** Which categories of software-quality risk are introduced by pull requests in the selected repositories?

> **T-RQ2:** To what extent do the risk categories derived from software-quality standards and prior defect taxonomies cover the observed pull-request risks?

> **T-RQ3:** How reliably can independent annotators identify each risk category using repository and post-merge evidence?

> **T-RQ4:** What level of taxonomy granularity provides the best balance among coverage, annotator agreement, class support, and reviewer usefulness?

These may be treated as preliminary studies under the existing taxonomy objective rather than added as four major project-level research questions.

## 10. Recommended revision to the research objective

Instead of assuming the four categories in advance, revise the taxonomy objective to:

> **RO1:** Systematically derive and empirically validate a multi-label taxonomy of pull-request risks using software-quality standards, prior defect taxonomies, open coding of repository evidence, and inter-annotator agreement analysis.

A corresponding prediction research question could be written as:

> **RQ3:** How accurately and generalisably can the proposed model predict the empirically validated pull-request risk categories compared with tabular, textual, and graph-based baselines under temporal and cross-repository evaluation?

This prevents the proposal from committing prematurely to exactly four outputs.

## 11. Suggested response to the evaluator

> The four categories in the proposal were inherited from the predecessor project and should be regarded as an initial taxonomy rather than a finalized one. We agree that inheritance alone does not provide sufficient scientific justification and that there is no requirement to restrict the model to exactly four labels. We will therefore derive the final taxonomy systematically. ISO/IEC 25010 will provide the initial quality-model framework, while defect-classification, code-review, security, performance, and maintainability studies will provide empirical candidate categories. We will then conduct open coding on a representative sample of pull requests, allowing annotators to propose categories outside the initial set. The taxonomy will be refined using category frequency, conceptual distinction, evidence availability, inter-annotator agreement, expert review, and suitability for model training. Therefore, the final taxonomy may retain four revised categories, introduce additional categories such as reliability or compatibility, or use a hierarchical structure with quality impacts as primary labels and defect mechanisms as subtypes.

## 12. Recommended papers and standards

### Taxonomy-development methodology

1. Muhammad Usman, Ricardo Britto, Jürgen Börstler, and Emilia Mendes. **“Taxonomies in Software Engineering: A Systematic Mapping Study and a Revised Taxonomy Development Method.”** *Information and Software Technology*, 85, 43–59, 2017.  
   DOI: <https://doi.org/10.1016/j.infsof.2017.01.006>

2. Robert C. Nickerson, Upkar Varshney, and Jan Muntermann. **“A Method for Taxonomy Development and Its Application in Information Systems.”** *European Journal of Information Systems*, 22, 336–359, 2013.  
   DOI: <https://doi.org/10.1057/ejis.2012.26>

3. Michael Unterkalmsteiner and Waleed Abdeen. **“A Compendium and Evaluation of Taxonomy Quality Attributes.”** 2024.  
   Preprint: <https://arxiv.org/abs/2403.00111>

### Software-quality and general defect classification

4. **ISO/IEC 25010:2023 — Systems and Software Engineering: Product Quality Model.**  
   Standard information: <https://www.iso.org/standard/78176.html>

5. Ram Chillarege et al. **“Orthogonal Defect Classification—A Concept for In-Process Measurements.”** *IEEE Transactions on Software Engineering*, 18(11), 943–956, 1992.  
   DOI: <https://doi.org/10.1109/32.177364>

6. Fatemeh Khoshnoud et al. **“Which Bugs Are Missed in Code Reviews: An Empirical Study on SmartSHARK Dataset.”** *MSR 2022*.  
   DOI: <https://doi.org/10.1145/3524842.3527997>  
   Preprint: <https://arxiv.org/abs/2205.09428>

### Code review and maintainability

7. Eros Fregnan et al. **“The Evolution of the Code During Review: An Investigation on Review Changes.”** *Empirical Software Engineering*, 2022.  
   Open article: <https://pmc.ncbi.nlm.nih.gov/articles/PMC9227288/>

8. Valentina Lenarduzzi et al. **“Does Code Quality Affect Pull Request Acceptance? An Empirical Study.”**  
   Preprint: <https://arxiv.org/abs/1908.09321>

9. Zengyang Li, Paris Avgeriou, and Peng Liang. **“A Systematic Mapping Study on Technical Debt and Its Management.”** *Journal of Systems and Software*, 101, 193–220, 2015.  
   DOI: <https://doi.org/10.1016/j.jss.2014.12.027>

### Performance risk

10. Guoliang Jin et al. **“Understanding and Detecting Real-World Performance Bugs.”** *PLDI 2012*.  
    DOI: <https://doi.org/10.1145/2254064.2254075>

### Security risk

11. Wachiraphan Charoenwet et al. **“Toward Effective Secure Code Reviews: An Empirical Study of Security-Related Coding Weaknesses.”**  
    Preprint: <https://arxiv.org/abs/2311.16396>

12. Jiaxin Yu et al. **“Security Defect Detection via Code Review: A Study of the OpenStack and Qt Communities.”**  
    Preprint: <https://arxiv.org/abs/2307.02326>

13. **Common Weakness Enumeration (CWE).** A maintained vocabulary of software and hardware weakness types that can support security subtyping.  
    Official resource: <https://cwe.mitre.org/>

## 13. Final recommendation

Do not finalize the taxonomy as four labels before empirical investigation. Use **Functional Correctness, Security, Performance Efficiency, and Maintainability** as literature-grounded starting categories, then actively search for missing quality impacts during pilot annotation.

The strongest likely solution is a hierarchical multi-label taxonomy:

- A manageable number of quality-impact labels predicted by the model
- More detailed defect mechanisms recorded as subtypes
- Separate fields for severity, evidence, confidence, and unknown status

This structure directly answers both evaluator questions: the categories are no longer blindly inherited, and the taxonomy is explicitly allowed to expand when literature and repository evidence justify doing so.
