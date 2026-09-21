# `docs/` — analysis and design

Eleven documents. They fall into two groups, and the distinction matters when reading them.

**Analysis of the inherited code.** Written while reading the previous team's implementation, to
work out what it actually does rather than what its README claims. A secondary source: accurate on
mechanism, but recording our reading rather than the original authors' intent. Every claim about
their code cites a file and a line so it can be checked.

**Design for our extensions.** What we intend to build, and why. These are decisions with reasoning
attached, not descriptions of existing code.

## Analysis of inherited code

| Document | Covers |
|---|---|
| `PIPELINE.md` | The six collection stages end to end. Data flow, orchestration contract, collection reference, config reference, and a consolidated discrepancy list |
| `FEATURE_EXTRACTION.md` | All 134 features by group, label provenance, leakage controls, measured data-quality rates, and what code-level features would add |
| `GNN_ARCHITECTURE.md` | The inherited graph and model. Node types, edge types, features, how the diff reaches the model, and four limitations worth knowing |
| `MULTI_LABEL_PIPELINE.md` | The risk-type labelling pipeline: taxonomy, active learning, LLM oracle, consensus, and the gaps that stop it running |
| `TAXONOMY_PROVENANCE_ANALYSIS.md` | Where the four risk types came from, what justifies them, and what the corpus can actually support. Answers the evaluator's taxonomy question with measurements |

## Design for our work

| Document | Covers |
|---|---|
| `EXTENDING_THE_GNN.md` | The core design document. Multi-label risk head, method and AST nodes, the readout, and the labelling loop |
| `EXPLAINABILITY.md` | The explanation component. Masks over a heterogeneous graph, one per risk type, and how a mask becomes a report a developer can act on |
| `METHODOLOGY_DIAGRAMS.md` | Mermaid diagrams for the proposal, mirroring the previous team's slide structure, plus what changed and why |
| `GNN_VARIANT_STUDY_AND_FIGURES.md` | The convolution comparison we are missing, and figure sources |
| `LITREVIEW_INSIGHT5_EXPLAINABILITY.md` | Literature review material on explainability, with verified citations |
| `PR_Risk_Taxonomy_Research_Guide.md` | Proposed process for deriving and validating the risk taxonomy. Read alongside `TAXONOMY_PROVENANCE_ANALYSIS.md`, which corrects parts of it |

## Where to start

Reading in this order gets you from nothing to the current design in four documents:

1. `PIPELINE.md` sections 1 and 2 for the data flow.
2. `GNN_ARCHITECTURE.md` for what the model is today.
3. `EXTENDING_THE_GNN.md` for what we are changing and why.
4. `EXPLAINABILITY.md` for what happens after a prediction.

`FEATURE_EXTRACTION.md` and `MULTI_LABEL_PIPELINE.md` are reference material. Read the section you
need rather than the whole thing.

## Conventions

**Citations are `file:line` links** relative to this directory, so `../SZZAnalysis/szz_orchestrator.py#L138`
resolves from the repository root. All of them were verified after the migration: no missing files,
no out-of-range line numbers, no broken anchors.

**Claims are separated from recommendations.** Where a document says something is broken, it cites
the line. Where it recommends a design, it gives the reasoning and usually the alternative that was
rejected.

**Corrections are marked in place and dated** rather than silently edited. `MULTI_LABEL_PIPELINE.md`
section 11 carries one: an earlier claim that `szz_origin_issues` was produced by nothing turned out
to be wrong, because the script that produces it was deleted from the branch tip rather than never
written.

## Related

- [`../KNOWN_ISSUES.md`](../KNOWN_ISSUES.md) collects the inherited bugs these documents found, in
  one list, ordered by how much damage each does while looking like nothing is wrong.
- [`../ATTRIBUTION.md`](../ATTRIBUTION.md) records what came from where.
- Component READMEs sit in each directory and cover inputs, outputs and commands. These documents
  cover the reasoning.
