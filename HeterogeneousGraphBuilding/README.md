# `HeterogeneousGraphBuilding/` — graphs, model, risk scores

Everything downstream of the collection pipeline. Turns `ML_Features_*` into one heterogeneous graph
per pull request, trains a GNN on those graphs, and converts its output into calibrated risk bands.

## Where it plugs in

```
ML_Features_*  ──►  prepare_prs_with_files  ──►  PRs_With_Files_*
                                                        │
                                                        ▼
                                            graph_building/  ──►  Hetero_Graphs_*
                                                        │         graphs/{owner}_{repo}/PR_*.pkl
                                                        ▼
                                            graph_training/  ──►  checkpoints/
                                                        │
                                                        ▼
                                              RiskScoring/  ──►  calibrated probabilities, bands
```

Configuration here is CLI flags, `db_name.json` and `graph_training/model_config.py`. It does **not**
read `config/pipeline_config.yml`.

## Sub-packages

| Directory | Role | README |
|---|---|---|
| `ast_pipeline/` | Parses and diffs both versions of a changed Java file, and turns the change into method and ast records | none yet, see [S9_BUILD_PLAN.md](../docs/studies/S9_BUILD_PLAN.md) |
| `graph_building/` | Builds one `HeteroData`-shaped dict per PR | [README](graph_building/README.md) |
| `graph_training/` | The GNN, training loop, splits and tuning | [README](graph_training/README.md) |
| `graph_visualization/` | Draws one PR's graph, legacy or version 6, to PNG with a text summary | see below |
| `RiskScoring/` | Temperature scaling, ChiMerge bands, statistical experiments | [README](RiskScoring/README.md) |

## Shared modules at this level

| File | Purpose |
|---|---|
| `prepare_prs_with_files.py` | Builds `PRs_With_Files_*`: copies PRs present in `ML_Features_*`, then fetches per-commit file data |
| `dual_api_fetcher.py` | GitHub REST plus GraphQL fetcher with multi-token rotation. Supplies commit file lists |
| `utils.py` | `save_graph` / `load_graph`, file-type helpers, and the collection-name resolvers |
| `graph_schema.py` | The version 6 graph layout (node and edge types, columns) and a digest that tells whether two graphs are the same. Needs only numpy |
| `run_tests.py` | Runs the unit tests of `ast_pipeline`, `graph_building`, `graph_training`, `graph_visualization` and the study, each in its own process |

### Collection naming

`utils.resolve_collection_names(db, owner, repo)` returns the ML features, files and graph collection
names, preferring `ML_Features_{owner}_{repo}_corrected` when it exists and falling back to
`ML_Features_{owner}_{repo}`. Use it rather than building names by hand.

## Step 0 — prepare PR file data

```powershell
python HeterogeneousGraphBuilding\prepare_prs_with_files.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka --limit 10
```

Drop `--limit` for a full run. This hits the GitHub API per commit and is slow on large
repositories, so run it once and let the graph builder read the result.

`--max-workers` and `--batch-size` are accepted but not wired up. Processing is sequential and
writes happen per PR.

## Visualisation

`graph_visualization/visualize_graph.py` draws one PR's graph, legacy (version 5) or version 6 with
method and ast nodes. `graph_view.py` works out what to draw, and the visualizer draws it.

```
python HeterogeneousGraphBuilding/graph_visualization/visualize_graph.py --from-pickle study/graphs/kafka_S9/PR_4507.pkl --output-dir visualizations
```

Where the graph comes from:

- `--from-pickle` reads a pickle the batch build wrote. The PR number is read from the graph.
- `--from-mongo` reads the PR's document in `Hetero_Graphs_<owner>_<repo>`. A version 6 build stores
  only an index row there, so the visualizer reads the pickle the row names and checks its sha256.
- With neither, it builds the graph now from MongoDB. It uses the inherited builder, or with `--code-nodes
  --repo-path repos/kafka_repo` it builds exactly as the version 6 batch build does. A legacy build that
  picks sibling PRs by `same_author_recent` writes an author index, so then a `prism_*` database needs
  `--work-db-name prrisk_study` to stay read-only.

What it writes for PR N:

| File | What it shows |
|---|---|
| `graph_full_prN.png` | Every node in layers: the PR and its authors, then commits, files and methods. Lines take the colour of the node they start from, and a border marks an added, removed or renamed file or method |
| `graph_pca_prN.png` | The PR, author and commit layers alone |
| `graph_files_prN.png` | The files joined by file-to-file edges, when the graph has any |
| `graph_method_prN_mM.png` | Version 6: method M's ast nodes as a tree, coloured by edit action and labelled with the syntax kind and an identifier's sub-tokens |
| `graph_summary_prN.txt` | The build, every node and edge type, the files and methods tables, each node's raw features, and the ast trees as a diff-like outline |
| `related_pr_selection_prN.json` and `.txt` | How the sibling PRs were picked, when the graph has any (model B) |

Large graphs stay readable:

- A layer draws at most `--max-row-nodes` nodes per PR (30 by default): the files with the most methods
  and links, and the methods with the most ast nodes. The rest become one grey "+N" node, and their lines
  are dashed. A method is drawn only under a file that is drawn.
- The `--max-methods` methods with the most changed ast nodes get a tree (6 by default). `--method TEXT`
  picks the methods whose name contains the text instead.
- A tree over `--max-tree-nodes` nodes (120) folds its unchanged parts first, then its deepest levels.
  A "+k" beside a node counts what is folded under it.
- A layer of more than 12 files or methods is labelled F3, M12 and so on, the rows of the tables in the
  summary file.

Reverse (`rev_*`) edges are never drawn, because each is the exact transpose of its forward type.
`--hide-reverse-edges` is still accepted. The tests are in `graph_visualization/tests/`.

## What is coming

**Built: method and AST nodes, and both sides of every changed file.** `build_all_graphs.py --code-nodes`
adds a `method` node per changed method and the pruned change as `ast` nodes beneath it, read from both
versions of each Java file in a local clone. The model has the readout that pools each node type
separately. See the graph_building and graph_training READMEs, and
`docs/studies/S9_BUILD_PLAN.md` for the decisions.

**Not built yet:** the counterfactual explainer, and dependence edges inside methods
(`docs/design/EXTENDING_THE_GNN.md` section 5.4.4).
