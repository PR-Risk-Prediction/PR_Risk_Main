# `docs/`: analysis, design and studies

The documents are grouped by what they are, because that decides how to read them.

```
docs/
  inherited/       analysis of the code we inherited
  design/          what we are building, and why
  impl/            implementation research, specifications and status, by topic
    AST/  Feature/  Graph/
  studies/         empirical studies and discussion papers, with their PDF editions
  presentations/   slide material
    proposal/  progress-2026-10-06/
  report_kit/      the tool that builds the PDF reports, and its guide
  assets/          images used by other documents
```

## `inherited/`: analysis of the inherited code

Written while reading the previous team's implementation, to work out what it actually does rather
than what its README claims. A secondary source: accurate on mechanism, but recording our reading
rather than the original authors' intent. Every claim about their code cites a file and a line.

| Document | Covers |
|---|---|
| [PIPELINE.md](inherited/PIPELINE.md) | The six collection stages end to end: data flow, orchestration, collections, configuration, and a consolidated list of discrepancies |
| [FEATURE_EXTRACTION.md](inherited/FEATURE_EXTRACTION.md) | All 134 features by group, label provenance, leakage controls and measured data-quality rates |
| [GNN_ARCHITECTURE.md](inherited/GNN_ARCHITECTURE.md) | The inherited graph and model: node and edge types, features, how the diff reaches the model, and four limitations |
| [MULTI_LABEL_PIPELINE.md](inherited/MULTI_LABEL_PIPELINE.md) | The risk-type labelling pipeline: taxonomy, active learning, LLM oracle, consensus, and the gaps that stop it running |
| [TAXONOMY_PROVENANCE_ANALYSIS.md](inherited/TAXONOMY_PROVENANCE_ANALYSIS.md) | Where the four risk types came from, what justifies them, and what the corpus can support |

## `design/`: our design

Decisions with their reasoning, not descriptions of existing code.

| Document | Covers |
|---|---|
| [EXTENDING_THE_GNN.md](design/EXTENDING_THE_GNN.md) | The core design: the multi-label risk head, method and AST nodes, the readout, and the labelling loop |
| [EXPLAINABILITY.md](design/EXPLAINABILITY.md) | The explanation component: actionable counterfactuals made by editing the PR's source, rebuilt and re-scored, plus the context, practice and wording checks and the report a developer reads |
| [GNN_VARIANT_STUDY_AND_FIGURES.md](design/GNN_VARIANT_STUDY_AND_FIGURES.md) | The convolution comparison we are missing, and figure sources |
| [Codebase_Design.pdf](design/Codebase_Design.pdf) | The codebase design and file map: every component and file, how they connect, the tests, the known issues, how to run each stage, and a reading order for reviewing S9. Built from [codebase_design_src/](design/codebase_design_src/), whose `inventory.py` keeps Appendix A current |
| [PR_Risk_Taxonomy_Research_Guide.md](design/PR_Risk_Taxonomy_Research_Guide.md) | A process for deriving and validating the risk taxonomy. Read with `inherited/TAXONOMY_PROVENANCE_ANALYSIS.md`, which corrects parts of it |

## `impl/`: implementation research and status

| Document | Covers |
|---|---|
| [GRAPH_FEATURE_EXPANSION_STATUS.md](impl/GRAPH_FEATURE_EXPANSION_STATUS.md) | Status of the feature expansion and the AST extraction: what was built, the defects found, and the measurements that shaped the plan |
| [AST/AST_DATA_AVAILABILITY.md](impl/AST/AST_DATA_AVAILABILITY.md) | Whether the AST can be built from what the pipeline collects, with measured evidence |
| [AST/AST_CORPUS_MEASUREMENT.md](impl/AST/AST_CORPUS_MEASUREMENT.md) | The AST extraction run over 4,399 Kafka PRs, and what it measured |
| [Graph/NODE_FEATURE_DESIGN.md](impl/Graph/NODE_FEATURE_DESIGN.md) | How the AST is computed and what goes in the new node types |
| [Feature/FEATURE_INVENTORY.md](impl/Feature/FEATURE_INVENTORY.md) | Every feature the inherited pipeline collects, and what the new nodes can reuse |
| [Feature/FEATURE_EXPANSION_AND_EXPERIMENT.md](impl/Feature/FEATURE_EXPANSION_AND_EXPERIMENT.md) | The feature catalogue, the fixed experimental setup and the protocol |
| [Feature/Feature_List.md](impl/Feature/Feature_List.md), [Feature/Feature_Explanations.md](impl/Feature/Feature_Explanations.md) | Features found in the literature, and what each means |

## `studies/`: studies and discussion papers

| Document | Covers |
|---|---|
| [S9_BUILD_PLAN.md](studies/S9_BUILD_PLAN.md) | The method and AST nodes in the graph: decisions, what was built, tests, and the commands to build, train and score |
| [EMPIRICAL_STUDY_DESIGN.md](studies/EMPIRICAL_STUDY_DESIGN.md) | The empirical study that tests our methodology: what the model relies on, and whether its explanations reach the code a later fix changed. PDF edition: [Empirical_Study_Design.pdf](studies/Empirical_Study_Design.pdf), built from [report_src/](studies/report_src/) |
| [Process_Features_Two_Head_Design.pdf](studies/Process_Features_Two_Head_Design.pdf) | Discussion paper of 13 October 2026: why author and history signals stay in the model but leave the explanation |

## `presentations/`: slide material

| Document | Covers |
|---|---|
| [proposal/METHODOLOGY_DIAGRAMS.md](presentations/proposal/METHODOLOGY_DIAGRAMS.md) | Mermaid diagrams for the proposal's methodology section, and what changed from the previous team's slides |
| [proposal/LITREVIEW_INSIGHT5_EXPLAINABILITY.md](presentations/proposal/LITREVIEW_INSIGHT5_EXPLAINABILITY.md) | Literature review slides on explainability, with verified citations |
| [progress-2026-10-06/](presentations/progress-2026-10-06/) | The 6 October 2026 progress report: ten draw.io diagrams for the methodology slides, presenter notes, and the three diagrams they revised |

## `report_kit/`: building PDF reports

[report_kit/](report_kit/) builds the PDF reports in the house style. [SKILL.md](report_kit/SKILL.md)
is the guide to writing, styling and drawing them; `template/` is a starting point. Claude Code loads
the guide as the `pdf-report` skill.

## Where to start

Four documents take you from nothing to the current design:

1. [inherited/PIPELINE.md](inherited/PIPELINE.md) sections 1 and 2, for the data flow.
2. [inherited/GNN_ARCHITECTURE.md](inherited/GNN_ARCHITECTURE.md), for what the model is today.
3. [design/EXTENDING_THE_GNN.md](design/EXTENDING_THE_GNN.md), for what we are changing and why.
4. [design/EXPLAINABILITY.md](design/EXPLAINABILITY.md), for what happens after a prediction.

Then [studies/EMPIRICAL_STUDY_DESIGN.md](studies/EMPIRICAL_STUDY_DESIGN.md) for how the design will
be tested. `inherited/FEATURE_EXTRACTION.md` and `inherited/MULTI_LABEL_PIPELINE.md` are reference
material: read the section you need.

## Conventions

**Citations are `file:line` links** relative to the document, so from `inherited/PIPELINE.md` the
link `../../SZZAnalysis/szz_orchestrator.py#L138` resolves to the repository's `SZZAnalysis/`. After
the reorganisation of 19 October 2026 every relative link in the repository was checked: no missing
files, no missing anchors, no line numbers past the end of a file.

**Claims are separated from recommendations.** Where a document says something is broken, it cites
the line. Where it recommends a design, it gives the reasoning and usually the alternative that was
rejected.

**Corrections are marked in place and dated** rather than silently edited. `inherited/MULTI_LABEL_PIPELINE.md`
section 11 carries one: an earlier claim that `szz_origin_issues` was produced by nothing turned out
to be wrong, because the script that produces it was deleted from the branch tip rather than never
written.

**PDF editions sit next to their markdown.** The markdown is the working source; the PDF is the
edition for supervisors, built with `report_kit/`.

## Related

- [`../KNOWN_ISSUES.md`](../KNOWN_ISSUES.md) collects the inherited bugs these documents found, in
  one list, ordered by how much damage each does while looking like nothing is wrong.
- [`../ATTRIBUTION.md`](../ATTRIBUTION.md) records what came from where.
- Component READMEs sit in each directory and cover inputs, outputs and commands. These documents
  cover the reasoning.
