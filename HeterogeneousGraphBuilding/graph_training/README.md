# `graph_training/` — the GNN

Trains a heterogeneous graph neural network to predict whether a pull request introduced a defect.
Binary classification, one graph per PR.

## Where it plugs in

```
graphs/{owner}_{repo}/PR_*.pkl  ─┐
                                 ├──►  train_gnn  ──►  checkpoints/{name}/best_model.pt
Hetero_Graphs_*  (--use_mongo)  ─┘                     curves, test_results.txt
                                                              │
                                                              ▼
                                                       RiskScoring/
```

## The model

`HeteroGNN` in `model_definition.py`, simpler than it looks.

1. **Per-node-type input projection.** Node types have different widths (781, 778, 778, 8), so each
   gets its own small MLP into `hidden_dim`, default 128.
2. **`num_layers` rounds of `HeteroConv`**, default 2. Each round holds one convolution per edge
   type, ten of them, applied in parallel and summed at each destination node. So one "layer" is
   already ten small networks.
3. **Readout.** `pr_only`, the inherited one, reads the **main PR node only**, selected by the `is_main`
   mask. `per_type` pools every node type separately and is what graphs with method and ast nodes need
   and use by default.
4. **Classifier.** An MLP down to 2 classes.

`conv_type` is `sage` or `gat`; `sage_aggr` is `mean`, `max` or `lstm`. Defaults are SAGE with mean.

### Layers are hops

A GNN layer is one round of message passing, so `num_layers = 2` means information travels at most
two edges. Files already sit two hops from the PR node. **Anything three hops away contributes
nothing at all** under the current root-only readout.

This matters for method and AST nodes: they sit at hop 3 and deeper, so the root-only readout cannot
see them whatever their features. The fix is a readout change, not more layers. It is set out in
`docs/design/EXTENDING_THE_GNN.md` section 5.5 and built as `--readout per_type`.

## Files

| File | Purpose |
|---|---|
| `train_gnn.py` | Main CLI. Loading, caching, splits, training loop, thresholds, checkpoints, plots |
| `model_definition.py` | `HeteroGNN` |
| `model_train.py` | `train_epoch` and `evaluate`, with sklearn metrics |
| `model_util.py` | `FocalLoss` and a checkpoint loader with a PyTorch 2.6 `weights_only` fallback |
| `model_config.py` | Defaults: hidden 128, 2 layers, dropout 0.3, lr 2e-4, batch 16, focal gamma 2, seed 42 |
| `data_utils.py` | `PRGraphDataset`, the dict-to-`HeteroData` conversion, and the split functions |
| `code_graph_data.py` | Version 6 graphs: checks, conversion, sub-tokens, and that a folder is one build |
| `token_vocabulary.py` | Sub-token vocabulary, fitted on the training split, saved with the run |
| `batching.py` | Batches closed at 16 graphs or before a node limit |
| `feature_groups.py` | Feature groups to remove, and train-only normalisation |
| `trained_run.py`, `run_files.py` | Reload a run and score graphs with it, read its predictions |
| `score_pr.py` | Score one PR of MongoDB with a trained run |
| `tests/` | Unit tests |
| `tune_hyperparameters.py` | Optuna search, emits the best training command |

## Splits

Three strategies. **Time-based is the default and the right one**, because a random split lets the
model learn from PRs merged after the ones it is tested on.

| Strategy | Behaviour |
|---|---|
| `time` | Order by `pr_created_at`, train on the past. Falls back to a Mongo lookup keyed by `db_name.json` when the field is missing |
| `stratified` | Random, class-balanced. Leaks time |
| `pr_csv` | Fixed per-repo `train`/`val`/`test` CSVs. The recovered `experimental_data_V2/` splits use this layout |

## Running

```powershell
# from pickles, time split
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --graph_dir "graphs/apache_kafka" --epochs 100 --batch_size 16 `
  --split_strategy time --checkpoint_dir checkpoints/kafka_time

# straight from MongoDB
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --use_mongo --db_name prrisk_kafka --collection_name Hetero_Graphs_apache_kafka --epochs 20

# cross-project: train on some repos, test on unseen ones
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --train_dir "graphs/apache_beam,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka" `
  --val_dir "graphs/apache_camel" `
  --test_dir "graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly" --epochs 100
```

Cross-project is the harder and more informative setting, and the one where the graph model showed
its clearest advantage in the previous work.

| Flag group | Flags |
|---|---|
| Source | `--graph_dir`, `--use_mongo`, `--db_name`, `--collection_name`, `--db_name_map` |
| Splits | `--split_strategy`, `--train_dir`, `--val_dir`, `--test_dir`, `--train_ratio` and siblings |
| Model | `--hidden_dim`, `--num_layers`, `--dropout`, `--conv_type`, `--sage_aggr` |
| Optimiser | `--lr`, `--batch_size`, `--weight_decay`, `--epochs`, `--patience` |
| Loss | `--use_focal_loss`, `--focal_gamma`, `--class_weight`, `--loss_type` |
| Threshold | `--decision_threshold`, `--target_precision` |
| Caching | `--dataset_cache_file`, `--refresh_dataset_cache` |

`--target_precision` picks a threshold on validation data that reaches a given precision while
maximising recall. Useful when a tool that flags too much gets ignored.

Early stopping is **off** by default. Pass `--early_stopping` to enable it with `--patience`.

## Method and AST nodes (version 6 graphs)

A folder of version 6 graphs (`build_all_graphs.py --code-nodes`) needs no extra switch. `train_gnn.py`
sees the version and then:

- **checks** that the folder is one build, and that every graph matches the schema
- **pools** every node type (`--readout per_type`, the default for these graphs)
- **fits** normalisation and a vocabulary of the 5,000 most frequent sub-tokens on the training split
- **limits** a batch to 16 graphs and 100,000 nodes, so one very large PR is a batch of its own
- **builds** the model with a learned embedding per AST node kind, one shared bag of sub-tokens, a width of
  32 for `ast` against 128 elsewhere, and max aggregation in `in_method`

| Option | Default | Meaning |
|---|---|---|
| `--ast_hidden_dim` | 32 | width of ast nodes |
| `--relation_aggr` | `in_method=max` | SAGE aggregation per relation |
| `--max_batch_nodes` | 100000 | the node limit per batch |
| `--token_vocab_size`, `--token_k`, `--token_dim` | 5000, `auto`, 32 | the sub-token vocabulary, sub-tokens per node, and width |
| `--kind_dim` | 32 | width of the kind embedding |
| `--drop_groups method,ast,identifiers` | | remove code nodes or sub-tokens |

Such a run writes `model_config` to `run.json` and the checkpoint, and `token_vocabulary.json` beside it, so
`TrainedRun` (`trained_run.py`) rebuilds it without its arguments. Train one seed per process (`--seed`).

**Scoring one PR** builds its graph as the corpus was built and scores it with a run:

```powershell
python HeterogeneousGraphBuilding\graph_training\score_pr.py --pr 4455 --db-name prism_kafka_test `
  --repo-owner apache --repo-name kafka --repo-path repos\kafka_repo --run-dir study\outputs\gnn\S9\D\seed42
```

It refuses a run whose graphs were built with other versions, schema or kind vocabulary. For a PR in the
run's validation or test split, it shows the stored probability as a check.

### Extra inputs and feature specs (the model study)

The experiments repository's `model-study` builds graphs that hold more than this schema and trains them here.
Such a build says what it adds in its record, under `extras` (`graph_schema.extras`):

| `extras` key | Adds |
|---|---|
| `pr_columns` | stored features, appended to the PR node's 13 numbers |
| `method_embedding_dim` | an embedding of each method's own diff, after the method's 39 numbers |
| `node_types`, `edge_types` | more node types and their relations, such as `stmt` for PDG, DFG and CFG graphs |

The loader, the normalisation, the groups and the model follow the record, and graphs with different extras never
train together. A build that declares nothing is read exactly as before, and the schema digest does not change.

| Option | Meaning |
|---|---|
| `--feature_spec spec.toml` | the inputs each node type keeps, by name (`graph_schema.numeric_columns`). The others are zeroed after normalisation, as a dropped group is. The run record keeps the removed columns, and a reloaded run removes them again |
| `--standardize_code_text` | puts the code's embeddings on the scale of the other inputs (below) |
| `--drop_groups stmt` | removes an extra node type |
| `--drop_groups code_text` | zeroes the embeddings of file diffs, method diffs and extra code nodes, and keeps every number: what the model reads of the code's text. `TrainedRun.without_code_text` does the same for graphs already prepared |

**What standardising does.** For every column, take the mean away and divide by the standard deviation, both measured
on the training graphs. Each column then varies by about 1, whatever its original size. `--normalize train` does this
for the plain numbers only. CodeBERT's columns vary by about 0.007, some 150 times less, so the model hardly sees a
difference between two diffs. With `--standardize_code_text` every embedding column of file diffs, method diffs and
extra code nodes is treated like the numbers. It adds no information and does not change CodeBERT. The statistics are
kept in `normalisation.json`, so a reloaded run applies the same ones. PR text and commit messages stay as they are.

`score_pr.py` builds graphs without extras, so it refuses a run trained on them unless `--graph-file` names a
graph that has them.

## Tuning

```powershell
python HeterogeneousGraphBuilding\graph_training\tune_hyperparameters.py `
  --graph_dir "graphs/apache_kafka" --n_trials 20 --max_epochs 30 `
  --output_dir tuning_results --storage sqlite:///optuna_kafka.db
```

Passing `--storage` lets an interrupted study resume. Output includes the best parameters and a
ready-to-run training command.

## Gotcha that matters most

**`data_utils.py::_dict_to_hetero_data` copies only `x` and `edge_index` (legacy graphs).**

The graph dict on disk carries `file.filenames`, `file.patch`, `pr.pr_numbers` and
`author.identifiers`. **All of them are dropped at load time.** The object the model sees cannot turn
file node 7 into a path.

That is fine for training, where only tensors matter. It is blocking for explanation, because a mask
returns node indices and nothing can name them. Version 6 graphs keep file names, old paths, statuses,
commit SHAs and method names, and their spans when asked (`code_graph_data.py`). See
`docs/design/EXPLAINABILITY.md` section 10.

The loader also returns `None`, dropping the graph, when the file node count is zero or any node
type's features are empty.
