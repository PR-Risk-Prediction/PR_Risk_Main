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
| `graph_visualization/` | Renders a graph to PNG for inspection | see below |
| `RiskScoring/` | Temperature scaling, ChiMerge bands, statistical experiments | [README](RiskScoring/README.md) |

## Shared modules at this level

| File | Purpose |
|---|---|
| `prepare_prs_with_files.py` | Builds `PRs_With_Files_*`: copies PRs present in `ML_Features_*`, then fetches per-commit file data |
| `dual_api_fetcher.py` | GitHub REST plus GraphQL fetcher with multi-token rotation. Supplies commit file lists |
| `utils.py` | `save_graph` / `load_graph`, file-type helpers, and the collection-name resolvers |
| `graph_schema.py` | The version 6 graph layout (node and edge types, columns) and a digest that tells whether two graphs are the same. Needs only numpy |
| `run_tests.py` | Runs the unit tests of `ast_pipeline`, `graph_building`, `graph_training` and the study, each in its own process |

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

```powershell
python HeterogeneousGraphBuilding\graph_visualization\visualize_graph.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka `
  --pr-number 4596 --from-mongo --output-dir visualizations
```

Loads from MongoDB, a pickle, or builds fresh. `--hide-reverse-edges` makes the picture readable by
dropping the `rev_*` duplicates.

`quick_visualize.py` is a throwaway with a hardcoded path to `graphs/apache_kafka/PR_639.pkl`. It
does work at import time, so it will fail unless that exact file exists. Low value; ignore it.

## What is coming

**Built: method and AST nodes, and both sides of every changed file.** `build_all_graphs.py --code-nodes`
adds a `method` node per changed method and the pruned change as `ast` nodes beneath it, read from both
versions of each Java file in a local clone. The model has the readout that pools each node type
separately. See the graph_building and graph_training READMEs, and
`docs/studies/S9_BUILD_PLAN.md` for the decisions.

**Not built yet:** the counterfactual explainer, and dependence edges inside methods
(`docs/design/EXTENDING_THE_GNN.md` section 5.4.4).
