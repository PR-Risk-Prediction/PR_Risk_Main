# Progress report 2026-10-06: methodology slides, counterfactual revision

Notes for the presenter of the methodology part (graph construction to explanations). They go with
two files:

- `Progress Report - 20261006.pptx`, the edited deck. It is kept outside the repository, with the
  untouched original.
- [diagrams.drawio](diagrams.drawio), one draw.io file with ten pages, one per diagram. The three
  diagrams it revised are kept as they were in [original-diagrams/](original-diagrams/).

The design behind the slides is `docs/design/EXPLAINABILITY.md`.

---

## 1. What changed in the deck

Slides 1 to 5 (the teammate's introduction) are untouched. Every methodology slide keeps the deck's
own fonts, sizes, bullets and positions.

| Slide | Page no. | Title | Change |
|---|---|---|---|
| 6 | 15 | Methodology | page number box no longer wraps in PowerPoint |
| 7 | 17 | Graph construction | old diagram replaced by placeholder D1; your two text boxes kept |
| 8 | 18 | What goes in each node | AST row now says "spans on both versions" |
| 9 | 19 | What an AST diff needs | fourth bullet added; placeholder D2 |
| 10 | 20 | Pruning the tree, and tracing an explanation back to a line | third bullet rewritten for counterfactual edits; placeholder D3 |
| 11 | 21 | Active learning and Model Training | placeholder D4 |
| 12 | 22 | Explainability with counterfactuals | new title; placeholder D5 |
| 13 | 23 | How the design answers the limitations | **new**, table |
| 14 | 24 | Edit the source, rebuild, re-score | **new**, placeholder D6 |
| 15 | 25 | Where candidate edits come from | **new**, placeholder D7 |
| 16 | 26 | The search: cheap edits first | **new**, placeholder D8 |
| 17 | 27 | Four questions, one engine | **new**, table |
| 18 | 28 | What the reviewer sees | **new**, placeholder D9 |
| 19 | 29 | Is the model listening to code? | **new**, placeholder D10 |

**Page numbers are static text** in this deck, as in the Canva export. The new slides continue from
22 to 29. After merging back into the full deck, every later slide number moves by seven.

---

## 2. The diagrams

Open the `.drawio` file in draw.io (desktop, or app.diagrams.net with File, Open from, Device). Each
diagram is a page tab at the bottom.

**To place one:** select the page, then File, Export as, PNG (zoom 200%, border 10, transparent
background off), or SVG. In PowerPoint, insert the picture and size it to the placeholder's frame,
then delete the placeholder. Each placeholder already has the diagram's aspect ratio, so a picture
scaled to its width fills it.

| Placeholder | Slide | draw.io page | Frame (left, top, width, height, inches) | Origin |
|---|---|---|---|---|
| D1 | 7 | 1 Graph construction | 1.71, 1.49, 16.58, 9.51 | your Graph building, rebuilt with your styles |
| D2 | 9 | 2 AST diff | 0.40, 5.84, 19.20, 4.08 | rewritten |
| D3 | 10 | 3 Pruning and placing an edit | 11.30, 1.60, 7.57, 9.65 | rewritten |
| D4 | 11 | 4 Annotations and AL | 2.05, 1.81, 15.90, 8.65 | your Annotations and AL, edited |
| D5 | 12 | 5 Explainability overview | 2.20, 1.75, 15.60, 9.35 | your Explain, edited |
| D6 | 14 | 6 One counterfactual | 0.60, 5.00, 18.80, 4.75 | new |
| D7 | 15 | 7 Candidate edits | 10.20, 2.85, 9.40, 5.90 | new |
| D8 | 16 | 8 Search | 10.67, 1.70, 8.20, 8.04 | new |
| D9 | 18 | 9 Reviewer report | 10.20, 2.30, 9.40, 7.07 | new |
| D10 | 19 | 10 D0 fix replay | 0.60, 5.60, 18.80, 3.35 | new |

On slide 7 the placeholder sits behind your text boxes, as the old picture did. Diagram D1 keeps
its top-right and bottom-left corners empty for "New Node Types" and the readout note.

**What changed in your three diagrams.**

- **Graph construction.**
  - Three commits, four files (one of them `build.gradle`, with no Java and so no method nodes),
    four methods (one in an added file, method node only), two similar past PRs, the AST subtree,
    one optional `controls` dependence edge, and a legend of edge types.
  - The edges now follow the real schema. The PR links to commits and to the author, and files
    link to commits. The old drawing joined the PR straight to a file, which the model has no edge
    for.
- **Annotations and AL.** One new box, "Fix evidence (new)", fed from SZZ and pointing into the LLM
  oracle. The "Active Learning Loop" title moved left so the new arrow does not cross it. Nothing
  else changed.
- **Explain.**
  - The three GNNExplainer panels are now "Counterfactual search" panels. The detailed panel shows
    the loop: candidate edit, edit the source and rebuild, re-score, verdict cleared.
  - The masks became targets.
  - The report cards now show the three report states: a context-driven concern, a code
    counterfactual, and a partial result.
  - A dashed arrow back to the PR graph shows that every candidate is an edit to the PR's source.
  - "Shared Encorder" is corrected to "Shared encoder (frozen)".

The previews were checked with a layout renderer, not with draw.io itself. Open each page once to
confirm the arrows route the way you want; dragging a box re-routes its arrows automatically.

---

## 3. Talk track for the new and changed slides

About 1.5 minutes per slide.

**17, Graph construction.** Each PR becomes one heterogeneous graph. The PR links to its commits and
author, commits link to the files they modified, and similar past PRs attach as extra PR nodes. The
two new node types sit under the files: a method node for each changed method, and its pruned syntax
subtree. Every AST node also links straight to its method, so its depth does not matter. Because the
depth to the PR node varies, we pool each node type separately at the readout.

**19, What an AST diff needs.** Same as before, plus one point. The edit script that GumTree produces
is used twice: once to prune the graph, and again as the source of counterfactual candidates.

**20, Pruning.** Every node keeps its spans on both versions. That is what lets a counterfactual edit
land on an exact line. Removing added code uses the head span, and restoring removed code uses the
base span.

**21, Active learning.** One change since the last report. The LLM oracle and the annotators now also
see the fix evidence: the lines of the PR that the later fix changed, and the fix diff. We considered
showing SonarQube or PMD warnings instead and rejected it. Those tools miss most real bugs, and
annotators anchor on machine output.

**22, Explainability with counterfactuals.** The requirement changed: explanations must now be
actionable counterfactuals. For every flagged verdict, the coarse concern and each predicted risk
type, we run a counterfactual search instead of GNNExplainer. The report says what change would
clear the flag, or where the concern sits, or that context drives it.

**23, How the design answers the limitations.** Each limitation from the related work maps to one
design choice. The key one is the first row: because we edit the source and rebuild, nodes, features
and edges change together and stay consistent.

**24, Edit the source, rebuild, re-score.** We never edit the graph. We edit the PR's code, rebuild
that one file with the same pipeline we train on, and re-score with the frozen model. An edit counts
only if the verdict really changes and no other risk type rises. Otherwise the search picks the next
candidate.

**25, Where candidate edits come from.** Most candidates need no model. Removals, restorations and
reverts come straight from the edit script, and operator swaps are enumerated. Only identifier swaps
and new statements use a small fill-in-the-middle code model. It sees only the code around one gap,
writes one identifier or one statement, and is never asked to fix anything. Our GNN judges every
candidate.

**26, The search.** Tier 0 undoes each change alone. The drop shows where the concern sits and ranks
the methods. Then the enumerated swaps. The code model only runs where the score actually moved.
Beam search combines up to three edits, pruning keeps a minimal set, and the size check labels any
flip that only comes from making the PR smaller.

**27, Four questions, one engine.** The same engine answers four questions with different things it
may change: the code, the fixed context, the practices, and the wording. All four run for every
flagged verdict. A context result becomes "allocate more review time", never a sentence about the
person. A wording flip marks the prediction as fragile.

**28, What the reviewer sees.** Up to three counterfactuals per verdict, each shown as a diff with
the verdict before and after. The wording describes the model, never a fix, and every counterfactual
says "behaviour not tested".

**29, Is the model listening to code?** Before the report may suggest changes, we test whether the
model responds to code at all. D0 replays the real later fixes on each PR, re-scores it, and compares
the drop with random edits of the same size. If fixes do not clearly beat random, the report shows
localisation and context only.

---

## 4. Two things to raise with the teammate

- **Slide 5, first bullet.** "Mostly limited to edge perturbations" holds for CF-GNNExplainer and
  CFExplainer. But CF² (Tan et al., WWW 2022) also masks node features, and CF-HGExplainer (Qiang et
  al., 2023) perturbs nodes on heterogeneous graphs. A safer wording: "Mostly edge perturbations;
  where features change, they are masked to zero rather than changed realistically." The second
  bullet could likewise say "heterogeneous graphs exist, but not PR semantics".
- **Slide 3, the table.** It is an embedded OLE object, and in PowerPoint only a cropped corner of it
  shows (it looks fine in the PDF). Rebuilding it as a native table avoids a surprise if the deck is
  presented from PowerPoint.
