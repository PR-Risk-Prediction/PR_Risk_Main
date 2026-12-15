# S9 plan: method and AST nodes in the graph

**Status:** built and tested, 25 November 2026, on branch `feature/s9-code-nodes`. What remains are the
long runs of [section 6](#6-what-a-team-member-runs): the full graph build, the copy to the server and the
training. A team member runs them.

**Where it sits:** step S9 of the [empirical study](EMPIRICAL_STUDY_DESIGN.md#13-order-of-work). S11
(RQ4) and S12 (RQ5) need its graphs and its trained model. It implements
[EXTENDING_THE_GNN.md §5](../design/EXTENDING_THE_GNN.md#5-idea-2--one-unified-graph) and
[NODE_FEATURE_DESIGN.md](../impl/Graph/NODE_FEATURE_DESIGN.md).

**Decided:** D2 (file and commit nodes follow the real change) was chosen on 24 November 2026. The other
decisions stand. S9 is a step of the main project pipeline, not only of the study. So it also has a
function that builds one PR's graph, a command that scores one PR, and storage as one pickle per PR with a
small index row in MongoDB. These were chosen on the same day.

---

## 1. What existed before S9, and what was missing

| Part | State |
|---|---|
| AST pipeline (`ast_pipeline/`): parse, tree diff, prune, method and ast records per file | built and tested. It reads the stored file list and `merge_base`, which S4 showed to be wrong for many PRs |
| Model readout: pooled per node type, mean and max for method and ast, presence flags | built |
| Model relations | the ten inherited ones, hard-coded. No relation reaches a method or ast node |
| Model inputs | one linear projection per type. No kind embedding, no sub-token input, one aggregator for every relation |
| Graph builder | adds no method or ast nodes |
| Loader (`data_utils.py`) | knows four node types and ten relations, and keeps only the features, the edges and a few PR fields. File names and spans are lost |
| Batching | a fixed 16 graphs per batch |
| Feature groups and normalisation | four node types only |

---

## 2. Decisions

### D1. The code comes from the PR's real change

The base and head are S4's anchors (`study/real_pr.py`, `Clone.anchors`), found from the PR's own
commits. The changed files and the old paths of renamed files come from `git diff -M base head` in the
clone. The AST pipeline's current source, the stored file list with `merge_base`, is not used.

Why:

- S4 found that 1,085 of 4,395 PRs (24.7%) hold files they never changed, and that 82.3% of all file
  nodes are such files. Stored rows also lack the old path of a renamed file, so a renamed file looked
  new.
- S4's anchors reproduce the stored PR numbers for 4,393 of 4,395 PRs.
- The explainer rebuilds a PR from its base and head bytes. Training must start from the same two
  versions.

The four PRs whose real change cannot be found (their recorded commit list stops at 100) are left out
and counted.

### D2. File and commit nodes also follow the real change (decided 24 November 2026)

**Example.** PR 4455 (KAFKA-6464, a Base64 fix) changed 2 files. Its branch merged trunk twice, so
the stored rows Stage 1 used list 125 files. The two merge commits hold 62 and 76 trunk files and
+4,087 -1,131 lines, none of them in the PR's change. With this decision the graph has 2 file nodes,
with GitHub's line counts (Base64.java +64 -5, Base64Test.java +45 -0), and the merge commits keep no
file rows.

**Decision:**

- **File nodes:** one per file of the real change, with its status and line counts from the clone.
  These are the numbers GitHub's PR file list shows.
- **Commit nodes:** the stored commits. A merge commit keeps only its rows for files of the real
  change, and its line totals are recomputed from those rows. Other commits stay as stored.
- **File to commit edges:** by file name, with S4's rename matching.
- A real-change file that no stored commit touches (38 PRs, 150 files) still gets its file node,
  without a commit edge.

**Why:**

- Method nodes come from the real change (D1) and must attach to file nodes of the same change. With
  the stored list, most file nodes of the affected PRs would be trunk files that a merge commit
  brought in.
- In use, the model sees GitHub's PR file list, which is the real change.
- S12's fix replay rebuilds a PR after editing its code. File line counts from the clone can be
  recomputed after an edit. Stored rows cannot.

**What it costs:** Stage 2's file and commit inputs differ from Stage 1's. RQ4's readout row bridges
the two. It is arm D read from the PR node alone, and at two layers no method or ast node reaches the
PR node, so that row is the inherited model on the new graphs. Its gap to Stage 1's model A shows how
much the stray files mattered.

**Alternative:** keep Stage 1's file and commit nodes and attach methods to them by path. The two
stages then share the inherited part exactly, but the stray files stay, and the fix replay can
recompute only the code nodes.

### D3. Node features

| Node | Model inputs | Kept beside the inputs, never fed to the model |
|---|---|---|
| `method` | the 35 numbers of `METHOD_FEATURE_ORDER` (complexity, size, nesting, relative churn, edit summary, parse flag, the file's test, config and source flags, a 10-construct histogram), the change kind as 4 flags (added, modified, deleted, renamed), and the sub-tokens of the method name, return type and parameter types | file index, method name, spans on both sides, the degraded-diff flag |
| `ast` | the kind as an id into a learned embedding (142 kinds), the edit action as 5 flags, depth, number of children, sibling index, subtree size, the leaf flag, and the sub-tokens of identifiers and declared types | file index, spans on both sides in lines and bytes (-1 for a missing side) |

- The kind vocabulary is the committed `java_kinds.json`. Its digest is stored with every graph,
  because a shifted mapping would silently change the meaning of every row.
- The PR's vector is not copied onto method and ast nodes ("broadcast context" in NODE_FEATURE_DESIGN
  §3). The readout already places the PR vector beside the code pools, and a copy would carry process
  inputs into arm C (code only).
- Commit SHAs are stored on commit nodes, and file paths are carried through the loader. The explainer
  needs both.

### D4. Sub-tokens as a bag of words

The graphs store the sub-tokens as text. At training time, the 5,000 most frequent sub-tokens of the
training split form the vocabulary, plus one entry for unknown words. A learned 32-wide bag-of-words
embedding, shared by method and ast nodes, turns each node's sub-tokens into numbers. A prefix keeps
type sub-tokens apart from identifier sub-tokens. The vocabulary is saved with each run, beside
`normalisation.json`.

Why: this is arm A1 of NODE_FEATURE_DESIGN §4.1, the encoding JITGNN found to beat CodeBERT. Fitting it
on the training split keeps test PRs out of it. CodeBERT (A2) is not built. Dropping the sub-tokens
(A3) is one feature group, so it can be an extra S11 row if time allows.

Each node keeps at most k sub-tokens. k is set from the 99th percentile measured during the build, and
the share cut off is reported.

### D5. Edges

Three relations, each with a reverse, as designed:

- `ast child_of ast`, the tree itself
- `ast in_method method`, from every ast node to its method, not only from the root
- `method part_of file`

That makes six new edge types and 16 in all. The reverse names follow the inherited pattern
(`rev_child_of`, `rev_in_method`, `rev_part_of`). Dependence edges (`flows_to`, `controls`) are an
ablation arm and are not built in S9.

### D6. How a method summarises its AST nodes: max

The `in_method` relation uses max aggregation. Every other relation keeps mean, as in Stage 1.

Why: a method holds from 1 to 9,189 ast nodes (median 23). A mean over thousands of nodes looks much
the same for every large method, and large methods are where defects tend to be. Max lets one alarming
node decide what the method reports.

**Check, with its rule fixed now:** before S11, arm D trains with max and with mean, 3 seeds each,
judged on the validation split only. Mean replaces max only if it is ahead by 0.02 AUC or more.

### D7. PRs with no Java change stay in

1,216 of 4,395 PRs (27.7%) change no Java file, and 821 of those change Scala. Their method and ast
types have zero rows of the right width, and the readout gives zeros with a presence flag of 0. The
loader drops a graph only when it has no file node. Stage 2 results are reported separately for PRs
with and without Java changes, as the design's threats table requires.

### D8. Size: no cap, a node limit per batch, a narrower ast width

- **No cap** on nodes per PR ([EXTENDING_THE_GNN §5.4.2](../design/EXTENDING_THE_GNN.md#542-does-it-need-bounding-at-all)).
- **Batches:** 16 graphs, as in Stage 1, but a batch closes early when the next graph would take it
  past 100,000 nodes. A graph larger than that is a batch on its own. The design asks for batches
  formed by node count alone. This keeps Stage 1's batch size for almost every batch, so the
  optimiser settings carry over, and the limit still catches the large-graph tail. The provisional
  measurement gives a median of 542 nodes per graph, a 99th percentile of 14,120 and a maximum of
  98,965.
- **The ast type is 32 wide**, not 128, and widens to 128 where it meets the method node. The status
  report estimates that this cuts the extra cost from about 23 times the current model to about 3
  times. Stage 1's model A took about 7 seconds per epoch, so the estimate is roughly 20 seconds
  against nearly 3 minutes per epoch.

The node limit and the width are settings. One epoch is timed on the server before S11, the values
are recorded, and they do not change after that.

### D9. Normalisation

Method and ast numbers are z-scored with training-split statistics, as the inherited types already
are with `--normalize train`. Their columns that are not flags (sizes, depths, counts) first get a
signed log, because they reach thousands. Kind ids and sub-token ids are not normalised. The stored
values stay raw, so reports can quote real numbers.

### D10. One code path for the build and the explainer

A pure function takes one file's base bytes, head bytes, path and status, and returns its method and
ast nodes. It has no database access and no global state. The corpus build calls it for every file.
The explainer will call the same function for each candidate edit
([EXTENDING_THE_GNN §5.7](../design/EXTENDING_THE_GNN.md#57-what-the-counterfactual-explainer-needs-from-the-graph)).

Added files keep the current rule: method nodes, but no ast nodes (`AST_NODES_FOR_ADDED_FILES = False`).
The flag is recorded with the graph.

### D11. Storage and version

- One pickle per PR, as in Stage 1, in `study/graphs/kafka_S9/`. Spans are integer arrays, not one
  dictionary per node.
- MongoDB gets only a small index row per PR, and only when the build saves to MongoDB. The graphs
  themselves are the pickles.
- Each graph carries `graph_version = "6.0-code-nodes"` and a build record: the digests of the schema, the
  graph-shaping source files, the configuration and the tool versions, the kind vocabulary digest, the
  added-files flag, the lizard, tree-sitter and git versions, the PR's base and head, and the git commit of
  the code. The loader refuses a folder that mixes versions or builds.
- A rerun of the build keeps a PR's graph only if all of those digests are the same. A PR that fails on a
  rerun has its old graph renamed to `PR_<n>.pkl.stale`.
- `requirements-graph.txt` pins lizard 1.21.0. The laptop's `.venv` had 1.24.0, and one of four PRs built
  with both versions had a method whose token counts differed. The build refuses a version that is not the
  pinned one.
- From a 49-PR smoke build, the corpus should take about 1 GB (0.2 MB per graph on average, the largest 6 MB).

---

## 3. The runs S11 will need

S9 prepares them and S11 runs them. `feature_groups.py` has three groups for code: `method` and `ast`
remove the whole node type with its edges, and `identifiers` removes the sub-tokens. Zeroing their columns
would not be enough, because the nodes, their number and their edges would still be there. Keeping only
`size`, or `process` and `size`, also removes the code, so arms A and B hold no method or ast node.

| Setting | Inputs | Purpose |
|---|---|---|
| `A` | keep `size` | arm A, size only |
| `B` | keep `process` and `size` | arm B, process only |
| `C` | drop `process` | arm C, code only |
| `D` | everything | arm D, the extended model |
| `D_pr_node` | D, read from the PR node alone | readout row, and the bridge to Stage 1 (D2) |
| `D_no_ast` | D without `ast` | granularity row |
| `D_mean` | D with mean in `in_method` | the D6 check only, never reported as an arm |

Each runs with 5 seeds on the frozen split. Arm D is the extended model, and its five runs serve both
S11 and S12.

---

## 4. What was built

| Part | Where |
|---|---|
| Version 6 schema, and a digest that tells whether two graphs are the same graph | `HeterogeneousGraphBuilding/graph_schema.py` |
| AST pipeline fixes (issues 33 to 41, 43 and 45 to 47 of [KNOWN_ISSUES.md](../../KNOWN_ISSUES.md)), strict checks of versions and vocabulary | `ast_pipeline/` |
| A PR's real change from its own commits, read from the clone | `ast_pipeline/source_provider.py` (`PRClone`) |
| The stored documents made consistent with the real change (D2) | `graph_building/real_change.py` |
| The per-file function of D10, and attaching its nodes to a graph | `graph_building/code_nodes.py` |
| One PR's graph, used by the build, the score command and later the explainer | `graph_building/pr_graph.py` (`build_pr_graph`) |
| The Kafka build: pickles, summary, restart, two processes | `graph_building/build_code_graphs.py`, called by `build_all_graphs.py --code-nodes` |
| Loading version 6 graphs, with checks on version, widths, edges and builds | `graph_training/code_graph_data.py` |
| The sub-token vocabulary of D4 | `graph_training/token_vocabulary.py` |
| Kind embedding, token bag, relations from the data, width and aggregator per relation | `graph_training/model_definition.py` |
| Batches with the node limit of D8 | `graph_training/batching.py` |
| Groups and normalisation for the code types (D9) | `graph_training/feature_groups.py` |
| Training with all of the above, and the run record | `graph_training/train_gnn.py` |
| Reloading a run, and scoring one PR | `graph_training/trained_run.py`, `graph_training/score_pr.py` |
| Configuration S9 with the settings above | `study/run_gnn.py` |
| Checks on real data | `study/s9_checks.py` |

The inherited four-type path stays as it is. `study/tests` and the tests of the training folder lock it:
the same Stage 1 commands, the same model parameters and scores, the same normalisation. A Stage 1
training run gives byte-identical predictions and weights before and after S9.

---

## 5. Tests

The unit tests run with `python HeterogeneousGraphBuilding/run_tests.py`. They need no database:

1. **Determinism.** The same base and head bytes give identical arrays twice. This is the explainer's
   first test.
2. **Wiring.** Every ast node has exactly one `in_method` edge, `child_of` forms a tree inside each
   method, every reverse edge is the exact transpose of its relation, and each method points to the
   file node with its path, renames included. A method whose old and new declarations the differ did not
   pair has two trees, rooted at its old declaration and at its new one (142 of 90,463 methods with ast
   nodes in the final build). In 137 of them the new tree still holds parts of the old body that the
   differ matched.
3. **No Java.** A PR with only non-Java files gives empty method and ast types of the right width. The
   loader keeps it, and the model gives a presence flag of 0.
4. **Batches.** Every graph is in exactly one batch per epoch, no batch passes the node limit except a
   single large graph, and the same seed gives the same batches.
5. **Model.** A forward and backward pass with all six types. `in_method` really uses max. The readout
   width matches, kind ids stay in range, and unknown sub-tokens map to the unknown entry.
6. **Settings.** Each setting removes exactly the intended columns and node types.
7. **Stage 1 unchanged.** A Stage 1 graph loads and scores as before.

Checks on real data, with `study/s9_checks.py`:

8. **Rebuild.** 50 PRs are built again, in a fresh process. Every graph must be identical.
9. **Inherited part.** For single-commit PRs, the four inherited types equal the Stage 1 graph, up to
   file order, apart from the commit SHAs and paths that D3 adds.
10. **Stage 1 builder.** 50 Stage 1 graphs are built again and must equal the stored ones.
11. **No file left out.** Every Java file without a method node changed only comments, whitespace or a
    stray semicolon (`s9_checks.py unseen`).
12. **No method left out.** Every method of every changed Java file is compared before and after, token by
    token and without the differ. Each one whose code changed must have a method node. Unchanged methods that
    have one are counted (`s9_checks.py methods`).

The checks found five defects in the graph code on 25 November 2026
([KNOWN_ISSUES.md](../../KNOWN_ISSUES.md) issues 43 to 47). All are fixed and tested, and every fix came before
any training.

| Build | Result | Found by its checks |
|---|---|---|
| First | 4,395 graphs, 4 counted skips, 0 errors, 68 minutes, 794 MB | Edits to whitespace inside string literals were ignored, and 15 Java files had no other change (43). Two Java files ported from Scala were compared with their Scala source (44) |
| Second | The same counts. The fixes changed the nodes of 27 PRs | A keyword next to an annotation could change unseen (45). 121 of 46,079 changed methods only lost code to another method and had no node (46). 4% of the methods had no lizard numbers or those of another method (47) |
| Third | 4,395 graphs, 4 counted skips, 0 errors, 58 minutes, 794 MB. Against the second build, 94 PRs gained 135 method nodes and 181 PRs gained 510 AST nodes, and no other count changed | Nothing. Every check passes (`study/data/S9_build_check.md`) |

The third build ran on the fixed code, so one version of the code made all the graphs.

---

## 6. What a team member runs

All commands run from the repository root with the `.venv`, except the build, which runs from
`HeterogeneousGraphBuilding/graph_building`.

| # | Where | Step | Command |
|---|---|---|---|
| 1 | laptop | Pinned packages | `python -m pip install lizard==1.21.0` |
| 2 | laptop | Full build, about an hour, restartable | `python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_S9 --no-save-to-mongo --work-db-name prrisk_study --pr-list ../../study/data/kafka_prs.csv --code-nodes --repo-path ../../repos/kafka_repo` |
| 3 | laptop | Build report | `python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka --output-dir ../../study/graphs/kafka_S9 --summarise` |
| 4 | laptop | Checks, then `study/data/S9_build_check.md` | `python study/s9_checks.py rebuild --n 50`, then `inherited`, `unseen`, `methods`, `legacy --n 50` and `summary` |
| 5 | laptop | Copy to the server, minutes | `tar cf - study/graphs/kafka_S9 \| ssh cse-fyp "cd ~/FYP_PR_Risk/PR_Risk_Main && tar xf -"` |
| 6 | server | Smoke test and timing, after updating the code there (`git pull` or the copy in [study/README.md](../../study/README.md)) and `nvidia-smi` | `python study/run_gnn.py --config S9 --settings D --seeds 42 --epochs 2 --out study/outputs/gnn_smoke` |
| 7 | server | D6 check | `python study/run_gnn.py --config S9 --settings D,D_mean --seeds 42-44`, then `python study/s9_checks.py d6` |
| 8 | server | Extended model, 5 seeds | `python study/run_gnn.py --config S9 --settings D` |
| 9 | laptop | Score one PR with a trained run | `python HeterogeneousGraphBuilding/graph_training/score_pr.py --pr 4455 --db-name prism_kafka_test --repo-owner apache --repo-name kafka --repo-path repos/kafka_repo --run-dir study/outputs/gnn/S9/D/seed42` |

- **Before a build on the laptop:** close Chrome and Steam, and check free disk (about 1 GB of pickles). Two
  processes (`--parallel --workers 2`) are faster and need more memory.
- **On the server:** check `nvidia-smi` first, because the GPU is shared.
- **Peak memory and epoch time** are in each run's `run.json` (`peak_gpu_mb`, `epoch_seconds`).
- **Score command:** it refuses a run built with other versions, schema or kind vocabulary, and warns when
  the graph-building code has changed since the run.

---

## 7. Not in S9

- The review-comment node, left out of the study on 24 November 2026.
- Dependence edges, and ast nodes inside added files. Both are later ablations.
- Camel, which has no file data yet.
- The feature provenance registry and the edit-unit export. They are built with the explainer in S12.
- A new measurement report. The build summary gives the size distribution on the real change, which
  replaces the provisional counts in
  [AST_CORPUS_MEASUREMENT.md](../impl/AST/AST_CORPUS_MEASUREMENT.md).
- Feature extraction for PRs that are not labelled, and a service. The score command works on PRs already
  collected in MongoDB.
